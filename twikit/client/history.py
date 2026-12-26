"""Read the initial timeline embedded in an authenticated X History page."""

from __future__ import annotations

import json
import re
from typing import Literal

from bs4 import BeautifulSoup
from httpx import AsyncClient

from ..constants import DOMAIN
from ..errors import TwitterException, Unauthorized
from ..x_client_transaction.utils import check_response


def history_entries(document: str, source: Literal['bookmarks', 'likes']) -> list[dict]:
    page = BeautifulSoup(document, 'lxml')
    if page.select_one('input[autocomplete="username"]'):
        raise Unauthorized('X returned a sign-in page for History')

    key = 'bookmark_timeline_v2' if source == 'bookmarks' else 'favorites_by_time_timeline_v2'
    decoder = json.JSONDecoder()
    for script in page.find_all('script'):
        text = script.string or ''
        if key not in text:
            continue
        # The server streams JSON as a JS string. Decode both layers, never execute it.
        for match in re.finditer(r'\bvalue\s*:\s*(?="\{)', text):
            try:
                serialized, _ = decoder.raw_decode(text, match.end())
                payload = json.loads(serialized)
            except ValueError:
                continue
            if not isinstance(payload, dict) or not isinstance(payload.get('data'), dict):
                continue
            data = payload['data']
            if source == 'likes':
                user = data.get('user_result_by_rest_id')
                if not isinstance(user, dict):
                    continue
                data = user.get('result')
            if not isinstance(data, dict) or key not in data:
                continue
            if payload.get('errors'):
                raise TwitterException('X History returned errors')
            container = data[key]
            timeline = container.get('timeline') if isinstance(container, dict) else None
            if not isinstance(timeline, dict):
                continue
            for instruction in timeline.get('instructions') or []:
                if not isinstance(instruction, dict):
                    continue
                entries = instruction.get('entries')
                if isinstance(entries, list) and all(isinstance(e, dict) for e in entries):
                    return entries
    raise TwitterException(f'No {source} timeline in X History response')


async def read_history(http: AsyncClient, source: Literal['bookmarks', 'likes']) -> list[dict]:
    path = '/i/history' if source == 'bookmarks' else '/i/history/likes'
    response = await http.get(
        f'https://{DOMAIN}{path}', headers={'Accept': 'text/html'}, follow_redirects=False
    )
    if response.is_redirect:
        raise Unauthorized('X redirected the History request')
    check_response(response)
    return history_entries(response.text, source)
