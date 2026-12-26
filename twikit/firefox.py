"""Read-only History pagination in a temporary tab of an existing Firefox session."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from contextlib import AsyncExitStack
from urllib.parse import parse_qs, urlsplit

from .client.history import PATHS, Source, history_entries, timeline_entries
from .errors import TooManyRequests, TwitterException, Unauthorized

_OPERATIONS = {"bookmarks": "BookmarkTimeline", "likes": "likesQuery"}


def _response_key(request: dict, source: Source) -> str | None:
    """Use an empty key for the document and the exact request cursor for JSON."""
    if request.get("method") != "GET":
        return None
    url = urlsplit(request["url"])
    if url.scheme != "https":
        return None
    if url.hostname == "x.com" and url.path == PATHS[source]:
        return ""
    if url.hostname not in ("api.x.com", "x.com") or "/graphql/" not in url.path:
        return None
    if url.path.rsplit("/", 1)[-1] != _OPERATIONS[source]:
        return None
    try:
        variables = json.loads(parse_qs(url.query)["variables"][0])
    except (KeyError, ValueError):
        return None
    cursor = variables.get("cursor") if isinstance(variables, dict) else None
    return cursor if isinstance(cursor, str) and cursor else None


class FirefoxHistory:
    """One forward-only History stream. Firefox retains all session credentials."""

    def __init__(self, url: str = "ws://127.0.0.1:9222/session"):
        self.url = url
        self._stack = AsyncExitStack()
        self._sequence = 0
        self._responses: dict[str, tuple[int, str]] = {}
        self._limited = False
        self._source = None
        self._tab = None
        self._last_action = 0.0

    async def __aenter__(self):
        try:
            from websockets.asyncio.client import connect
        except ImportError as exc:
            raise ImportError("Install twikit[firefox] for Firefox History") from exc

        try:
            self._ws = await self._stack.enter_async_context(
                connect(self.url, max_size=16_000_000, proxy=None)
            )
            if urlsplit(self.url).path.rstrip("/") == "/session":
                if not (await self._command("session.status"))["ready"]:
                    raise TwitterException("Firefox already has an automation session")
                await self._command("session.new", capabilities={})
                self._stack.push_async_callback(self._command, "session.end")
            contexts = (await self._command("browsingContext.getTree", maxDepth=0))[
                "contexts"
            ]
            for ctx in contexts:
                if urlsplit(ctx["url"]).hostname == "x.com" and await self._evaluate(
                    ctx["context"],
                    """Boolean(document.querySelector('a[href="/home"]'))""",
                ):
                    break
            else:
                raise Unauthorized("Open a signed-in X tab in Firefox first")
            tab = await self._command(
                "browsingContext.create",
                type="tab",
                referenceContext=ctx["context"],
                background=True,
            )
            self._tab = tab["context"]
            self._stack.push_async_callback(
                self._command, "browsingContext.close", context=self._tab
            )
            collector = await self._command(
                "network.addDataCollector",
                contexts=[self._tab],
                dataTypes=["response"],
                maxEncodedDataSize=10_000_000,
            )
            self._collector = collector["collector"]
            self._stack.push_async_callback(
                self._command, "network.removeDataCollector", collector=self._collector
            )
            sub = await self._command(
                "session.subscribe",
                contexts=[self._tab],
                events=["network.responseCompleted"],
            )
            self._stack.push_async_callback(
                self._command,
                "session.unsubscribe",
                subscriptions=[sub["subscription"]],
            )
            return self
        except BaseException:
            await self.__aexit__(None, None, None)
            raise

    async def __aexit__(self, *exc):
        self._tab = None
        await self._stack.aclose()

    async def _receive(self):
        message = json.loads(await self._ws.recv())
        if message.get("method") == "network.responseCompleted":
            params = message["params"]
            if self._tab and self._source and params.get("context") == self._tab:
                status = params["response"]["status"]
                if status == 429:
                    self._limited = True
                request = params["request"]
                key = _response_key(request, self._source)
                if key is not None:
                    self._responses[key] = (status, request["request"])
        return message

    async def _command(self, method: str, **params):
        self._sequence += 1
        await self._ws.send(
            json.dumps({"id": self._sequence, "method": method, "params": params})
        )
        deadline = time.monotonic() + 30
        while True:
            message = await asyncio.wait_for(
                self._receive(), deadline - time.monotonic()
            )
            if message.get("type") == "event":
                continue
            if message.get("id") != self._sequence or message.get("type") != "success":
                raise TwitterException(f"Firefox BiDi command failed: {method}")
            self._check_limit()
            return message["result"]

    def _check_limit(self):
        if self._tab and self._limited:
            raise TooManyRequests("X returned HTTP 429")

    async def _evaluate(self, context, expression):
        result = await self._command(
            "script.evaluate",
            target={"context": context},
            expression=expression,
            awaitPromise=True,
        )
        if result["type"] != "success":
            raise TwitterException("Firefox History evaluation failed")
        return result["result"].get("value")

    async def _wait_for_page(self, key: str):
        while key not in self._responses:
            await self._receive()
            self._check_limit()

    async def read(self, source: Source, cursor: str | None = None) -> list[dict]:
        if self._tab is None or (self._source, bool(cursor)) not in (
            (None, False),
            (source, True),
        ):
            raise TwitterException("Use a fresh FirefoxHistory context for each list")
        self._check_limit()
        self._source = source
        key = cursor or ""
        if not cursor:
            self._last_action = time.monotonic()
            await self._command(
                "browsingContext.navigate",
                context=self._tab,
                url="https://x.com" + PATHS[source],
                wait="complete",
            )
        # Allow virtualized lists to render more rows before scrolling again.
        for _ in range(3 if cursor else 1):
            if key in self._responses:
                break
            if cursor:
                await asyncio.sleep(max(0, self._last_action + 15 - time.monotonic()))
                if not await self._evaluate(
                    self._tab, "location.pathname === " + json.dumps(PATHS[source])
                ):
                    raise Unauthorized("Firefox left the requested History page")
                if key in self._responses:
                    break
                self._last_action = time.monotonic()
                await self._evaluate(
                    self._tab,
                    "window.scrollTo(0,document.documentElement.scrollHeight)",
                )
            try:
                await asyncio.wait_for(self._wait_for_page(key), 15)
                break
            except asyncio.TimeoutError:
                continue
        if key not in self._responses:
            raise TwitterException(f"No matching Firefox {source} page arrived")
        status, request = self._responses.pop(key)
        if status in (401, 403):
            raise Unauthorized("Firefox could not access the requested X History page")
        if status != 200:
            raise TwitterException(f"X History returned HTTP {status}")
        data = (
            await self._command(
                "network.getData",
                request=request,
                dataType="response",
                collector=self._collector,
                disown=True,
            )
        )["bytes"]
        raw = (
            base64.b64decode(data["value"]).decode()
            if data["type"] == "base64"
            else data["value"]
        )
        if not cursor:
            return history_entries(raw, source)
        return timeline_entries(json.loads(raw), source)
