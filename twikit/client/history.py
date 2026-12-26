"""Parse authenticated X History HTML and subsequent timeline responses."""

from __future__ import annotations

import json
import re
from typing import Literal

from bs4 import BeautifulSoup
from httpx import AsyncClient

from ..constants import DOMAIN
from ..errors import TwitterException, Unauthorized
from ..x_client_transaction.utils import check_response

Source = Literal["bookmarks", "likes"]
PATHS = {"bookmarks": "/i/history", "likes": "/i/history/likes"}
KEYS = {"bookmarks": "bookmark_timeline_v2", "likes": "favorites_by_time_timeline_v2"}


def timeline_entries(payload: dict, source: Source) -> list[dict]:
    """Only parse the requested timeline, never a sidebar or a quoted post."""
    if not isinstance(payload, dict) or payload.get("errors"):
        raise TwitterException("X History returned errors")
    data = payload.get("data")
    if source == "likes" and isinstance(data, dict):
        user = data.get("user_result_by_rest_id")
        data = user.get("result") if isinstance(user, dict) else None
    container = data.get(KEYS[source]) if isinstance(data, dict) else None
    timeline = container.get("timeline") if isinstance(container, dict) else None
    instructions = timeline.get("instructions") if isinstance(timeline, dict) else None
    if isinstance(instructions, list):
        for instruction in instructions:
            if not isinstance(instruction, dict):
                continue
            entries = instruction.get("entries")
            if isinstance(entries, list) and all(isinstance(e, dict) for e in entries):
                return entries
    raise TwitterException(f"No {source} timeline in X History response")


def history_entries(document: str, source: Source) -> list[dict]:
    page = BeautifulSoup(document, "lxml")
    if page.select_one('input[autocomplete="username"]'):
        raise Unauthorized("X returned a sign-in page for History")

    decoder = json.JSONDecoder()
    for script in page.find_all("script"):
        text = script.string or ""
        if KEYS[source] not in text:
            continue
        # The server streams JSON as a JS string. Decode both layers, never execute it.
        for match in re.finditer(r'\bvalue\s*:\s*(?="\{)', text):
            try:
                serialized, _ = decoder.raw_decode(text, match.end())
                if KEYS[source] not in serialized:
                    continue
                payload = json.loads(serialized)
            except ValueError:
                continue
            return timeline_entries(payload, source)
    raise TwitterException(f"No {source} timeline in X History response")


async def read_history(http: AsyncClient, source: Source) -> list[dict]:
    response = await http.get(
        f"https://{DOMAIN}{PATHS[source]}",
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    if response.is_redirect:
        raise Unauthorized("X redirected the History request")
    check_response(response)
    return history_entries(response.text, source)
