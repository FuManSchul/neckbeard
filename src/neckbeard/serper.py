"""Thread discovery via Serper (https://serper.dev), which returns Google results as JSON.

Reddit blocks most crawlers (including Anthropic's), so Google is the index with the freshest Reddit coverage.
neckbeard sends `site:reddit.com` queries and keeps only results that are Reddit threads. Each query costs one
Serper credit.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import httpx

from .cache import Cache
from .models import Candidate
from .reddit import TimeFilter, extract_post_id

log = logging.getLogger(__name__)

SERPER_URL = "https://google.serper.dev/search"
# Google's `tbs` time filter, keyed by Reddit-style time filter.
TBS = {"hour": "qdr:h", "day": "qdr:d", "week": "qdr:w", "month": "qdr:m", "year": "qdr:y"}

_TITLE_SUFFIX_RE = re.compile(r"\s*(?::\s*r/[A-Za-z0-9_]+)?\s*(?:[-–|:]\s*Reddit)?\s*$", re.I)
_SUB_RE = re.compile(r"reddit\.com/r/([A-Za-z0-9_]+)/", re.I)


class SerperError(RuntimeError):
    pass


def clean_title(title: str) -> str:
    """'Shed layout ideas? : r/sheds - Reddit' → 'Shed layout ideas?'"""
    return _TITLE_SUFFIX_RE.sub("", title or "").strip() or title


def parse_results(data: dict[str, Any]) -> list[Candidate]:
    out: dict[str, Candidate] = {}
    for r in data.get("organic", []) or []:
        url = r.get("link") or ""
        pid = extract_post_id(url)
        if not pid or pid in out:
            continue
        m = _SUB_RE.search(url)
        out[pid] = Candidate(id=pid, title=clean_title(r.get("title", "")), subreddit=m.group(1) if m else "",
                             url=url, snippet=r.get("snippet", "") or "", sources=["google"])
    return list(out.values())


class SerperClient:
    def __init__(self, api_key: str, *, cache: Cache | None = None, transport: httpx.AsyncBaseTransport | None = None,
                 max_concurrency: int = 4):
        self._key = api_key
        self._cache = cache or Cache(None, enabled=False)
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(20.0), transport=transport)
        self._sem = asyncio.Semaphore(max_concurrency)
        self.queries_sent = 0

    async def aclose(self) -> None:
        await self._http.aclose()

    async def search(self, query: str, *, subreddit: str | None = None, time_filter: TimeFilter = "all",
                     num: int = 10) -> list[Candidate]:
        site = f"site:reddit.com/r/{subreddit.removeprefix('r/')}" if subreddit else "site:reddit.com"
        body: dict[str, Any] = {"q": f"{site} {query}", "num": num}
        if time_filter in TBS:
            body["tbs"] = TBS[time_filter]
        key = f"serper:{body}"
        cached = self._cache.get(key)
        if cached is None:
            async with self._sem:
                try:
                    resp = await self._http.post(SERPER_URL, json=body,
                                                 headers={"X-API-KEY": self._key, "Content-Type": "application/json"})
                except httpx.HTTPError as e:
                    raise SerperError(f"Could not reach Serper: {e}") from e
                self.queries_sent += 1
            if resp.status_code in (401, 403):
                raise SerperError("Serper rejected the API key (SERPER_API_KEY). Check it at https://serper.dev.")
            if resp.status_code == 429:
                raise SerperError("Serper rate limit reached; wait a moment and retry.")
            if resp.status_code != 200:
                detail = resp.text[:200]
                if "credit" in detail.lower():
                    raise SerperError(f"Serper account is out of credits ({detail}). Top up at https://serper.dev.")
                raise SerperError(f"Serper search failed: HTTP {resp.status_code} {detail}")
            cached = resp.json()
            self._cache.set(key, cached, ttl_seconds=6 * 3600)
        return parse_results(cached)
