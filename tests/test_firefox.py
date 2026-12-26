import json
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, call, patch
from urllib.parse import urlencode

from twikit import TooManyRequests, TwitterException
from twikit.firefox import FirefoxHistory, _response_key


def request(operation, cursor):
    query = urlencode({"variables": json.dumps({"cursor": cursor})})
    return {
        "url": f"https://api.x.com/graphql/example/{operation}?{query}",
        "method": "GET",
        "request": "test",
    }


def event(req, status=200, context="work"):
    return json.dumps(
        {
            "type": "event",
            "method": "network.responseCompleted",
            "params": {
                "request": req,
                "response": {"status": status},
                "context": context,
            },
        }
    )


class FirefoxTests(unittest.IsolatedAsyncioTestCase):
    def test_exact_request_match(self):
        req = request("BookmarkTimeline", "+/=1")
        self.assertEqual(_response_key(req, "bookmarks"), "+/=1")
        self.assertIsNone(_response_key(req, "likes"))
        self.assertIsNone(_response_key({**req, "method": "OPTIONS"}, "bookmarks"))
        self.assertIsNone(
            _response_key(
                {**req, "url": req["url"].replace("api.x.com", "example.com")},
                "bookmarks",
            )
        )
        self.assertIsNone(_response_key(request("likesQuery", None), "likes"))
        self.assertEqual(_response_key(request("likesQuery", "abc"), "likes"), "abc")

    async def test_match_source_context_and_cursor(self):
        browser = FirefoxHistory()
        browser._source = "likes"
        browser._tab = "work"
        browser._ws = Mock()
        req = request("likesQuery", "new")
        browser._ws.recv = AsyncMock(
            side_effect=[
                event(req, context="unrelated"),
                event(request("BookmarkTimeline", "new")),
                event(request("likesQuery", "old")),
                event(req),
            ]
        )
        await browser._wait_for_page("new")
        self.assertEqual(browser._ws.recv.await_count, 4)
        self.assertEqual(browser._responses["new"], (200, "test"))

    async def test_rate_limit_stops_before_more_actions(self):
        browser = FirefoxHistory()
        browser._source = "likes"
        browser._tab = "work"
        browser._ws = Mock()
        browser._ws.recv = AsyncMock(
            return_value=event(request("likesQuery", "a"), 429)
        )
        with self.assertRaises(TooManyRequests):
            await browser._wait_for_page("a")
        with self.assertRaises(TooManyRequests):
            await browser.read("likes", "a")
        browser._ws.send.assert_not_called()

    async def test_closed_stream_cannot_load_more(self):
        browser = FirefoxHistory()
        with self.assertRaises(TwitterException):
            await browser.read("bookmarks", "next")

    async def test_uses_exact_captured_page_without_another_scroll(self):
        browser = FirefoxHistory()
        browser._source = "likes"
        browser._tab = "work"
        browser._collector = "collector"
        browser._responses = {"old": (200, "other"), "next": (200, "matching")}
        entries = [{"entry_id": "tweet-123"}]
        timeline = {"timeline": {"instructions": [{"entries": entries}]}}
        user = {"result": {"favorites_by_time_timeline_v2": timeline}}
        payload = {"data": {"user_result_by_rest_id": user}}
        browser._command = AsyncMock(
            return_value={"bytes": {"type": "string", "value": json.dumps(payload)}}
        )
        self.assertEqual(await browser.read("likes", "next"), entries)
        browser._command.assert_awaited_once_with(
            "network.getData",
            request="matching",
            dataType="response",
            collector="collector",
            disown=True,
        )
        with self.assertRaises(TwitterException):
            await browser.read("bookmarks", "old")

    async def test_exits_in_reverse_order_after_failure(self):
        browser = FirefoxHistory()
        commands = {
            "session.status": {"ready": True},
            "browsingContext.getTree": {
                "contexts": [{"url": "https://x.com/home", "context": "original"}]
            },
            "browsingContext.create": {"context": "temporary"},
            "network.addDataCollector": {"collector": "c"},
            "session.subscribe": {"subscription": "s"},
        }
        browser._command = AsyncMock(
            side_effect=lambda method, **kwargs: commands.get(method, {})
        )
        browser._evaluate = AsyncMock(return_value=True)
        connection = MagicMock()
        module = Mock(connect=Mock(return_value=connection))
        modules = patch.dict(sys.modules, {"websockets.asyncio.client": module})
        with modules, self.assertRaises(TooManyRequests):
            async with browser:
                browser._limited = True
                await browser.read("likes")
        self.assertIsNone(browser._tab)
        self.assertEqual(
            browser._command.await_args_list[-4:],
            [
                call("session.unsubscribe", subscriptions=["s"]),
                call("network.removeDataCollector", collector="c"),
                call("browsingContext.close", context="temporary"),
                call("session.end"),
            ],
        )
        connection.__aexit__.assert_awaited_once()
