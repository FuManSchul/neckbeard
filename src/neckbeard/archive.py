"""Arctic Shift archive client: keyless reads of Reddit posts and comment trees.

Arctic Shift (https://github.com/ArthurHeitmann/arctic_shift) is a free, volunteer-run, third-party archive of
Reddit. It serves Reddit's own JSON shapes, so neckbeard's parsers and pruning work on it unchanged. Caveats:
scores on recent posts lag (often 0/1), search needs a subreddit and is date-ordered rather than ranked, and
it throttles expensive keyword searches. Reddit closes its public API in March 2027, and the archive collects
through that API, so new posts may stop arriving after that.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from .cache import Cache
from .models import Post, Thread
from .reddit import (
    RedditError,
    TimeFilter,
    check_thread_allowed,
    extract_post_id,
    is_allowed,
    parse_post,
    parse_thread,
)

log = logging.getLogger(__name__)

ARCTIC_BASE = "https://arctic-shift.photon-reddit.com/api"
MAX_LIMIT = 100
MAX_TREE_LIMIT = 500
# Reddit time filters map to Arctic Shift's relative `after` offsets.
TIME_OFFSETS: dict[str, str] = {"hour": "1hour", "day": "1d", "week": "7d", "month": "30d", "year": "365d"}
# Unbounded keyword searches on big subreddits often time out; retry them over this window instead.
ALL_TIME_FALLBACK_WINDOW = "1095d"


class ArchiveThrottled(RedditError):
    pass


class ArchiveNotFound(RedditError):
    pass


def _listing(children: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": "Listing", "data": {"children": children}}


class ArcticShiftClient:
    """Async client exposing the same read methods as RedditClient."""

    source = "arctic"
    configured = True

    def __init__(
        self,
        user_agent: str,
        *,
        cache: Cache | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        max_concurrency: int = 2,
        max_throttle_wait: float = 10.0,
        fallback_throttle_wait: float = 3.0,
    ):
        self._cache = cache or Cache(None, enabled=False)
        self._http = httpx.AsyncClient(headers={"User-Agent": user_agent}, timeout=httpx.Timeout(30.0),
                                       transport=transport)
        self._sem = asyncio.Semaphore(max_concurrency)
        self._max_wait = max_throttle_wait
        self._fallback_wait = fallback_throttle_wait

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> ArcticShiftClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    # ------------------------------------------------------------------ transport

    def _throttle_wait(self, resp: httpx.Response) -> float:
        reset = resp.headers.get("x-ratelimit-reset")
        if resp.status_code == 429 and reset:
            try:
                return min(float(reset), self._max_wait)
            except ValueError:
                pass
        return self._fallback_wait

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        async with self._sem:
            for attempt in range(2):
                try:
                    resp = await self._http.get(f"{ARCTIC_BASE}{path}", params=params)
                except httpx.HTTPError as e:
                    raise RedditError(f"Arctic Shift request failed: {e}") from e
                try:
                    body = resp.json()
                except ValueError:
                    body = {}
                error = (body or {}).get("error") if isinstance(body, dict) else None
                throttled = resp.status_code == 429 or (error and "timeout" in error.lower())
                if throttled:
                    if attempt == 0:
                        wait = self._throttle_wait(resp)
                        log.info("Arctic Shift throttled %s; retrying in %.1fs", path, wait)
                        await asyncio.sleep(wait)
                        continue
                    raise ArchiveThrottled("The Arctic Shift archive is throttling requests; wait a few seconds "
                                           "and retry.")
                if resp.status_code != 200 or error:
                    raise RedditError(f"Arctic Shift {path} failed: HTTP {resp.status_code} {error or resp.text[:200]}")
                return body.get("data")
        raise ArchiveThrottled("The Arctic Shift archive is throttling requests.")  # pragma: no cover

    # ------------------------------------------------------------------ public API (mirrors RedditClient)

    async def search(
        self,
        query: str,
        *,
        subreddit: str | None = None,
        time_filter: TimeFilter = "all",
        sort: str = "relevance",  # accepted for interface parity; the archive orders by date only
        limit: int = 25,
        allow_nsfw: bool = False,
    ) -> list[Post]:
        """Keyword search within one subreddit. The archive can't search all of Reddit, so no subreddit → []."""
        if not subreddit:
            return []
        sub = subreddit.removeprefix("r/")
        key = f"arctic:search:{sub}:{time_filter}:{limit}:{query}"
        cached = self._cache.get(key)
        if cached is None:
            params: dict[str, Any] = {"subreddit": sub, "query": query, "limit": min(max(limit, 1), MAX_LIMIT),
                                      "sort": "desc"}
            if time_filter in TIME_OFFSETS:
                params["after"] = TIME_OFFSETS[time_filter]
            try:
                cached = await self._get("/posts/search", params) or []
            except ArchiveThrottled:
                if "after" in params:
                    raise
                params["after"] = ALL_TIME_FALLBACK_WINDOW
                cached = await self._get("/posts/search", params) or []
            self._cache.set(key, cached, ttl_seconds=6 * 3600)
        return [p for p in (parse_post(d) for d in cached) if is_allowed(p, allow_nsfw)]

    async def info(self, post_ids: list[str]) -> list[Post]:
        out: list[Post] = []
        for i in range(0, len(post_ids), MAX_LIMIT):
            chunk = post_ids[i : i + MAX_LIMIT]
            data = await self._get("/posts/ids", {"ids": ",".join(chunk)}) or []
            out += [parse_post(d) for d in data]
        return out

    async def get_thread(self, url_or_id: str, *, char_budget: int = 24_000, comment_limit: int = 200,
                         allow_nsfw: bool = False) -> Thread:
        post_id = extract_post_id(url_or_id)
        if not post_id:
            raise RedditError(f"Could not find a Reddit post id in {url_or_id!r}")
        key = f"arctic:thread:{post_id}"
        raw = self._cache.get(key)
        if raw is None:
            posts = await self._get("/posts/ids", {"ids": post_id}) or []
            if not posts:
                raise ArchiveNotFound(f"Post {post_id} is not in the Arctic Shift archive.")
            tree = await self._get("/comments/tree", {"link_id": f"t3_{post_id}",
                                                      "limit": min(comment_limit, MAX_TREE_LIMIT)}) or []
            raw = [_listing([{"kind": "t3", "data": posts[0]}]), _listing(tree)]
            self._cache.set(key, raw, ttl_seconds=24 * 3600)
        thread = parse_thread(raw, char_budget=char_budget, sort_top_level=True)
        thread.source = "arctic"
        return check_thread_allowed(thread, allow_nsfw)

    async def check(self) -> dict[str, Any]:
        data = await self._get("/subreddits/search", {"subreddit_prefix": "AskReddit", "limit": 1})
        return {"ok": bool(data)}
