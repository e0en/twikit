import json
import unittest
from unittest.mock import Mock, patch

import httpx

from twikit import (
    Client,
    TooManyRequests,
    TwitterException,
    Unauthorized,
    UnsupportedTransactionMetadata,
)
from twikit.client.history import history_entries


def entry(number, **flags):
    user = {
        "rest_id": "10",
        "core": {"name": "Example", "screen_name": "example"},
        "avatar": {"image_url": "https://example.org/profile.jpg"},
        "relationship_counts": {"followers": 3, "following": 4},
        "privacy": {"protected": True},
        "tweet_counts": {"tweets": 5},
    }
    post = {
        "rest_id": str(number),
        "legacy": {"lang": "en", "bookmarked": True},
        "details": {"created_at_ms": 1000, "full_text": 'quoted "text" \\ 🌱'},
        "perspective": flags,
        "counts": {"favorite_count": 0, "reply_count": 1, "retweet_count": 2},
        "core": {"user_results": {"result": user}},
        "media_entities2": [
            {"type": "photo", "media_url_https": "https://example.org/1.jpg"}
        ],
    }
    return {
        "entry_id": f"tweet-{number}",
        "content": {"itemContent": {"tweet_results": {"result": post}}},
    }


def page(entries, likes=False):
    timeline = {"timeline": {"instructions": [{"entries": entries}]}}
    data = {"bookmark_timeline_v2": timeline}
    if likes:
        user = {"favorites_by_time_timeline_v2": timeline}
        data = {"user_result_by_rest_id": {"result": user}}
    value = json.dumps(json.dumps({"data": data}))
    return f"<script>render({{kind:1,value:{value}}})</script>"


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        guard = patch.object(
            httpx.AsyncHTTPTransport,
            "handle_async_request",
            side_effect=AssertionError("unexpected network"),
        )
        guard.start()
        self.addCleanup(guard.stop)
        self.paths = []
        self.responses = {"/": httpx.Response(200, text="<html></html>")}

        def serve(req):
            self.assertEqual(req.method, "GET")
            self.assertEqual(req.url.host, "x.com")
            self.paths.append(req.url.path)
            return self.responses[req.url.path]

        self.client = Client(transport=httpx.MockTransport(serve), trust_env=False)
        self.client.http.cookies.set("twid", '"u%3D123"', domain="x.com")
        self.addAsyncCleanup(self.client.http.aclose)

    async def test_bookmarks_snapshot(self):
        self.responses["/i/history"] = httpx.Response(
            200, text=page([entry(1, bookmarked=True), entry(2)])
        )
        rows = await self.client.get_bookmarks(count=1)
        self.assertEqual(self.paths, ["/", "/i/history"])
        self.assertEqual(len(rows), 1)
        post = rows[0]
        self.assertEqual(post.id, "1")
        self.assertEqual(post.user.screen_name, "example")
        self.assertEqual(post.user.followers_count, 3)
        self.assertIsNone(post.user.created_at_datetime)
        self.assertTrue(post.user.protected)
        self.assertEqual(post.full_text, 'quoted "text" \\ 🌱')
        self.assertEqual(post.created_at_datetime.timestamp(), 1)
        self.assertEqual(post.favorite_count, 0)
        self.assertEqual(post.media[0].media_url, "https://example.org/1.jpg")
        self.assertIs(post.bookmarked, True)
        self.assertIsNone(post.favorited)
        self.assertIsNone(rows.next_cursor)
        self.assertEqual(len(await rows.next()), 0)

    async def test_own_likes_use_perspective_before_legacy(self):
        self.responses["/i/history/likes"] = httpx.Response(
            200, text=page([entry(2, bookmarked=False, favorited=True)], likes=True)
        )
        rows = await self.client.get_user_tweets("123", "Likes")
        self.assertEqual(self.paths, ["/", "/i/history/likes"])
        self.assertIs(rows[0].favorited, True)
        self.assertIs(rows[0].bookmarked, False)

    async def test_no_snapshot_for_other_users_folders_or_continuations(self):
        for method, kwargs in [
            (self.client.get_user_tweets, {"user_id": "999", "tweet_type": "Likes"}),
            (self.client.get_bookmarks, {"folder_id": "42"}),
            (self.client.get_bookmarks, {"cursor": "next"}),
        ]:
            with self.assertRaises(UnsupportedTransactionMetadata):
                await method(**kwargs)
        self.assertEqual(self.paths, ["/"] * 3)

    async def test_auth_and_rate_limit_do_not_trigger_fallback(self):
        for status, error in [(401, Unauthorized), (429, TooManyRequests)]:
            self.responses["/"] = httpx.Response(status)
            with self.assertRaises(error):
                await self.client.get_bookmarks()
        self.assertEqual(self.paths, ["/", "/"])

    async def test_broken_page_is_not_an_empty_timeline(self):
        self.assertEqual(history_entries(page([]), "bookmarks"), [])
        for document in [page([], likes=True), "<html></html>", page([])[:50]]:
            with self.assertRaises(TwitterException):
                history_entries(document, "bookmarks")
        with self.assertRaises(Unauthorized):
            history_entries('<input autocomplete="username">', "likes")

    async def test_graphql_both_entry_formats_and_reordered_cursors(self):
        self.client.client_transaction = Mock(
            home_page_response=True, generate_transaction_id=Mock(return_value="mock")
        )
        old = entry(1)
        old["entryId"] = old.pop("entry_id")
        entries = [
            {
                "entry_id": "cursor-bottom",
                "content": {"value": "next", "cursor_type": "Bottom"},
            },
            old,
            entry(2, favorited=True),
            {"entryId": "cursor-top", "content": {"value": "prev"}},
        ]
        from twikit.client.gql import Endpoint

        for endpoint in (Endpoint.USER_LIKES, Endpoint.BOOKMARKS):
            self.responses[httpx.URL(endpoint).path] = httpx.Response(
                200, json={"data": {"instructions": [{"entries": entries}]}}
            )
        for rows in [
            await self.client.get_bookmarks(),
            await self.client.get_user_tweets("123", "Likes"),
        ]:
            self.assertEqual([post.id for post in rows], ["1", "2"])
            self.assertEqual((rows.next_cursor, rows.previous_cursor), ("next", "prev"))

    async def test_direct_snapshot_rejects_mismatched_ids(self):
        item = entry(1)
        item["entry_id"] = "tweet-2"
        self.responses["/i/history"] = httpx.Response(200, text=page([item]))
        with self.assertRaisesRegex(TwitterException, "mismatched"):
            await self.client.get_history("bookmarks")
        self.assertEqual(self.paths, ["/i/history"])

    async def test_no_fallback_for_delegated_accounts(self):
        self.client.set_delegate_account("999")
        with self.assertRaises(TwitterException):
            await self.client.get_history("likes")
        self.assertEqual(self.paths, [])

    async def test_history_rate_limit_stops(self):
        self.responses["/i/history"] = httpx.Response(429)
        with self.assertRaises(TooManyRequests):
            await self.client.get_bookmarks()
        self.assertEqual(self.paths, ["/", "/i/history"])

    async def test_old_graphql_user_and_post(self):
        self.client.client_transaction = Mock(
            home_page_response=True, generate_transaction_id=Mock(return_value="mock")
        )
        from twikit.client.gql import Endpoint

        user = {
            "rest_id": "42",
            "legacy": {"name": "Profile", "screen_name": "profile"},
        }
        post = {
            "rest_id": "1",
            "legacy": {"full_text": "test", "favorited": False},
            "core": {"user_results": {"result": user}},
        }
        item = {
            "entryId": "tweet-1",
            "content": {"itemContent": {"tweet_results": {"result": post}}},
        }
        payload = {"data": {"instructions": [{"entries": [item]}]}}
        self.responses[httpx.URL(Endpoint.USER_LIKES).path] = httpx.Response(
            200, json=payload
        )
        rows = await self.client.get_user_tweets("123", "Likes")
        self.assertEqual(rows[0].text, "test")
        self.assertEqual(rows[0].user.screen_name, "profile")
        self.assertIs(rows[0].favorited, False)
        self.assertIsNone(rows.next_cursor)

    async def test_browser_cursor_and_buffered_rows(self):
        from unittest.mock import AsyncMock, call

        bottom = {
            "entry_id": "cursor-bottom",
            "content": {"cursor_type": "Bottom", "value": "opaque"},
        }
        browser = Mock()
        browser.read = AsyncMock(
            side_effect=[
                [entry(1), entry(2), entry(3), bottom],
                [entry(3), entry(4), entry(5)],
            ]
        )
        first = await self.client.get_history("bookmarks", count=2, browser=browser)
        self.assertEqual([t.id for t in first], ["1", "2"])
        buffered = await first.next()
        self.assertEqual([t.id for t in buffered], ["3"])
        self.assertEqual(buffered.next_cursor, "opaque")
        browser.read.assert_awaited_once_with("bookmarks", None)
        following = await buffered.next()
        self.assertEqual([t.id for t in following], ["4", "5"])
        self.assertEqual(len(await following.next()), 0)
        self.assertEqual(
            browser.read.await_args_list,
            [call("bookmarks", None), call("bookmarks", "opaque")],
        )
        with self.assertRaises(TwitterException):
            await first.next()
        self.assertEqual(self.paths, [])

    async def test_browser_rejects_repeated_cursor_and_duplicate_page(self):
        from unittest.mock import AsyncMock

        def bottom(value):
            return {
                "entryId": "cursor-bottom",
                "content": {"cursorType": "Bottom", "value": value},
            }

        for second in [[entry(2), bottom("a")], [entry(1), bottom("b")]]:
            browser = Mock()
            browser.read = AsyncMock(side_effect=[[entry(1), bottom("a")], second])
            first = await self.client.get_history("likes", browser=browser)
            with self.assertRaises(TwitterException):
                await first.next()

    async def test_terminal_cursor_only_response(self):
        from unittest.mock import AsyncMock

        bottom = {
            "entry_id": "cursor-bottom",
            "content": {"cursor_type": "Bottom", "value": "end"},
        }
        browser = Mock()
        browser.read = AsyncMock(side_effect=[[entry(1), bottom], [bottom]])
        first = await self.client.get_history("bookmarks", browser=browser)
        last = await first.next()
        self.assertEqual(len(last), 0)
        self.assertEqual(len(await last.next()), 0)
        self.assertEqual(browser.read.await_count, 2)
