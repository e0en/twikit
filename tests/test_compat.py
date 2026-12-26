import json
import sys
import unittest
from unittest.mock import Mock, patch

import httpx

from twikit import (
    Client,
    TooManyRequests,
    TweetNotAvailable,
    TwitterException,
    Unauthorized,
)
from twikit.guest import GuestClient
from twikit.tweet import Tweet
from twikit.ui_metrics import solve_ui_metrics
from twikit.user import User


class RuntimeTests(unittest.TestCase):
    def test_document(self):
        script = (
            "function demo() {"
            "var b=document.getElementsByTagName('body')[0];"
            "var a=document.createElement('div');b.appendChild(a);"
            "var tag=b.lastElementChild.tagName;b.removeChild(a);"
            "return {tag:tag, count:b.children.length};}"
        )
        self.assertEqual(
            json.loads(solve_ui_metrics(script)), {"tag": "div", "count": 0}
        )

    @unittest.skipUnless(sys.version_info >= (3, 14), "QuickJS backend")
    def test_json_roundtrip(self):
        script = """function example() {return {name:"O'Neil", active:true};}"""
        self.assertEqual(
            json.loads(solve_ui_metrics(script)), {"name": "O'Neil", "active": True}
        )

    def test_missing_optional_flags(self):
        legacy = dict.fromkeys(
            [
                "created_at",
                "name",
                "screen_name",
                "profile_image_url_https",
                "location",
                "description",
                "pinned_tweet_ids_str",
                "verified",
                "possibly_sensitive",
                "default_profile",
                "default_profile_image",
                "has_custom_timelines",
                "followers_count",
                "fast_followers_count",
                "normal_followers_count",
                "friends_count",
                "favourites_count",
                "listed_count",
                "media_count",
                "statuses_count",
                "is_translator",
                "translator_type",
                "withheld_in_countries",
            ],
            0,
        )
        legacy["entities"] = {"description": {"urls": []}}
        user = User(
            None, {"legacy": legacy, "rest_id": "12", "is_blue_verified": False}
        )
        self.assertIsNone(user.can_dm)
        self.assertIsNone(user.can_media_tag)
        self.assertIsNone(user.want_retweets)
        tweet = Tweet(None, {"legacy": {}})
        self.assertIsNone(tweet.bookmarked)
        self.assertIsNone(tweet.favorited)


class RequestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Even if a client loses its custom transport, never contact a real server.
        guard = patch.object(
            httpx.AsyncHTTPTransport,
            "handle_async_request",
            side_effect=AssertionError("unexpected network"),
        )
        guard.start()
        self.addCleanup(guard.stop)

    def client(self, handler, cls=Client, ready=True):
        client = cls("en-US", transport=httpx.MockTransport(handler), trust_env=False)
        self.addAsyncCleanup(client.http.aclose)
        if ready:
            client.client_transaction = Mock(
                home_page_response=True,
                generate_transaction_id=Mock(return_value="mock"),
            )
        return client

    async def test_failed_init_is_retryable_and_restores_cookie_scope(self):
        def login(request):
            return httpx.Response(
                200,
                text='<input autocomplete="username">',
                headers={"Set-Cookie": "temporary=1; Path=/"},
            )

        for cls in (Client, GuestClient):
            handler = Mock(side_effect=login)
            client = self.client(handler, cls, ready=False)
            client.http.cookies.set("test", "value", domain="x.com", path="/foo")
            for _ in range(2):
                with self.assertRaises(Unauthorized):
                    await client.get("https://x.com/test")
                self.assertIsNone(client.client_transaction.home_page_response)
                self.assertEqual(
                    [(c.name, c.domain, c.path) for c in client.http.cookies.jar],
                    [("test", "x.com", "/foo")],
                )
            self.assertEqual(handler.call_count, 2)

    async def test_stop_on_rate_limit(self):
        for ready in (False, True):
            handler = Mock(
                return_value=httpx.Response(429, headers={"x-rate-limit-reset": "42"})
            )
            client = self.client(handler, ready=ready)
            with self.assertRaises(TooManyRequests) as failure:
                await client.get_bookmarks()
            self.assertEqual(failure.exception.rate_limit_reset, 42)
            handler.assert_called_once()

    async def test_graphql_errors_are_not_success(self):
        client = self.client(
            lambda _: httpx.Response(
                200, json={"errors": [{"message": "failed"}], "data": {"partial": True}}
            )
        )
        for fn, args in [
            (client.delete_bookmark, ("20",)),
            (client.unfavorite_tweet, ("20",)),
            (client.get_bookmarks, ()),
            (client.get_user_tweets, ("12", "Likes")),
        ]:
            with self.subTest(method=fn.__name__), self.assertRaises(TwitterException):
                await fn(*args)

    async def test_target_and_explicit_state(self):
        def handler(req):
            self.assertEqual(req.method, "POST")
            self.assertEqual(json.loads(req.content)["variables"], {"tweet_id": "20"})
            return httpx.Response(200, json={"data": {"result": "Done"}})

        client = self.client(handler)
        for fn in (client.delete_bookmark, client.unfavorite_tweet):
            response = await fn("20")
            self.assertEqual(response.status_code, 200)
        tweet = Tweet(client, {"legacy": {"bookmarked": False, "favorited": False}})
        self.assertIs(tweet.bookmarked, False)
        self.assertIs(tweet.favorited, False)

    async def test_missing_detail_never_confirms_removal(self):
        for data in ({}, {"entries": []}, {"entries": [{"entryId": "tweet-20"}]}):
            client = self.client(
                lambda _, data=data: httpx.Response(200, json={"data": data})
            )
            with self.assertRaises(TweetNotAvailable):
                await client.get_tweet_by_id("20")

    async def test_empty_timelines(self):
        timeline = {"instructions": [{"entries": []}]}
        client = self.client(
            lambda _: httpx.Response(200, json={"data": {"timeline": timeline}})
        )
        self.assertEqual(len(await client.get_bookmarks()), 0)
        self.assertEqual(len(await client.get_user_tweets("12", "Likes")), 0)

    async def test_wrong_post_id_never_confirms_removal(self):
        timeline = {"entries": [{"entryId": "tweet-20"}]}
        client = self.client(lambda _: httpx.Response(200, json={"data": timeline}))
        other = Tweet(client, {"rest_id": "21", "legacy": {"bookmarked": False}})
        substitute = patch("twikit.client.client.tweet_from_data", return_value=other)
        with substitute, self.assertRaises(TweetNotAvailable):
            await client.get_tweet_by_id("20")
