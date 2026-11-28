"""Official Reddit API client (app-only OAuth), plus URL helpers and comment-tree pruning."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Literal

import httpx

from .cache import Cache
from .models import Candidate, Comment, Post, Thread

log = logging.getLogger(__name__)

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API_BASE = "https://oauth.reddit.com"
WEB_BASE = "https://www.reddit.com"

TimeFilter = Literal["hour", "day", "week", "month", "year", "all"]

_POST_URL_RE = re.compile(r"reddit\.com/(?:r/(?P<sub>[A-Za-z0-9_]+)/)?comments/(?P<id>[a-z0-9]{4,10})", re.I)
_SHORT_URL_RE = re.compile(r"redd\.it/(?P<id>[a-z0-9]{4,10})", re.I)
_BARE_ID_RE = re.compile(r"^(?:t3_)?(?P<id>[a-z0-9]{4,10})$", re.I)

SKIP_AUTHORS = {"AutoModerator"}
SKIP_BODIES = {"[deleted]", "[removed]", ""}


class RedditError(RuntimeError):
    pass


class RedditNotConfigured(RedditError):
    pass


class ThreadNotAllowed(RedditError):
    pass


def extract_post_id(url_or_id: str) -> str | None:
    """Return the base-36 post id from a Reddit URL, short link, `t3_` fullname, or bare id."""
    s = url_or_id.strip()
    for rx in (_POST_URL_RE, _SHORT_URL_RE, _BARE_ID_RE):
        m = rx.search(s)
        if m:
            return m.group("id").lower()
    return None


def _abs(permalink: str) -> str:
    return permalink if permalink.startswith("http") else f"{WEB_BASE}{permalink}"


def parse_post(d: dict[str, Any]) -> Post:
    return Post(
        id=d["id"],
        subreddit=d.get("subreddit", ""),
        title=d.get("title", ""),
        selftext=d.get("selftext", "") or "",
        author=d.get("author") or "[deleted]",
        score=int(d.get("score") or 0),
        num_comments=int(d.get("num_comments") or 0),
        created_utc=float(d.get("created_utc") or 0),
        permalink=_abs(d.get("permalink", "")),
        url=d.get("url", "") or "",
        over_18=bool(d.get("over_18")),
        quarantine=bool(d.get("quarantine")),
    )


def is_allowed(post: Post, allow_nsfw: bool) -> bool:
    """Quarantined posts are never allowed; NSFW posts only when explicitly enabled."""
    return not post.quarantine and (allow_nsfw or not post.over_18)


def post_to_candidate(p: Post) -> Candidate:
    return Candidate(
        id=p.id,
        title=p.title,
        subreddit=p.subreddit,
        url=p.permalink,
        score=p.score,
        num_comments=p.num_comments,
        created_utc=p.created_utc,
        snippet=p.selftext[:400],
        over_18=p.over_18,
        sources=["reddit"],
    )


def prune_comments(
    children: list[dict[str, Any]],
    *,
    char_budget: int = 24_000,
    max_replies_per_comment: int = 3,
    min_reply_score: int = 2,
    max_depth: int = 4,
    sort_top_level: bool = False,
) -> list[Comment]:
    """Flatten a Reddit comment listing into a pre-ordered, pruned list.

    Top-level comments are kept in API order (we request sort=top from Reddit), or sorted by score when
    `sort_top_level` is set (the archive returns them unsorted). Each comment keeps at most
    `max_replies_per_comment` of its highest-scoring replies. Deleted/removed/bot comments are dropped.
    Stops once `char_budget` characters of comment text have been collected.
    """
    out: list[Comment] = []
    used = 0

    def usable(c: dict[str, Any]) -> bool:
        body = (c.get("body") or "").strip()
        return body not in SKIP_BODIES and c.get("author") not in SKIP_AUTHORS and not c.get("stickied")

    def walk(nodes: list[dict[str, Any]], depth: int) -> bool:
        nonlocal used
        items = [n["data"] for n in nodes if n.get("kind") == "t1"]
        items = [c for c in items if usable(c)]
        if depth > 0 or sort_top_level:
            items = sorted(items, key=lambda c: c.get("score") or 0, reverse=True)
        if depth > 0:
            items = [c for c in items if (c.get("score") or 0) >= min_reply_score][:max_replies_per_comment]
        for c in items:
            body = c["body"].strip()
            if used + len(body) > char_budget and out:
                return False
            used += len(body)
            out.append(
                Comment(
                    id=c["id"],
                    author=c.get("author") or "[deleted]",
                    body=body,
                    score=int(c.get("score") or 0),
                    created_utc=float(c.get("created_utc") or 0),
                    permalink=_abs(c.get("permalink", "")),
                    depth=depth,
                )
            )
            replies = c.get("replies")
            if depth + 1 < max_depth and isinstance(replies, dict):
                if not walk(replies.get("data", {}).get("children", []), depth + 1):
                    return False
        return True

    walk(children, 0)
    return out


def parse_thread(payload: list[dict[str, Any]], **prune_kwargs: Any) -> Thread:
    post_data = payload[0]["data"]["children"][0]["data"]
    comments = payload[1]["data"]["children"] if len(payload) > 1 else []
    return Thread(post=parse_post(post_data), comments=prune_comments(comments, **prune_kwargs))


def check_thread_allowed(thread: Thread, allow_nsfw: bool) -> Thread:
    if thread.post.quarantine:
        raise ThreadNotAllowed(f"Thread {thread.post.id} is in a quarantined subreddit; neckbeard never reads those.")
    if thread.post.over_18 and not allow_nsfw:
        raise ThreadNotAllowed(f"Thread {thread.post.id} is marked NSFW; enable NSFW results to read it.")
    return thread


class RedditClient:
    """Async client for the official Reddit API using application-only OAuth."""

    def __init__(
        self,
        client_id: str | None,
        client_secret: str | None,
        user_agent: str,
        *,
        cache: Cache | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        max_concurrency: int = 4,
    ):
        self._id = client_id
        self._secret = client_secret
        self._ua = user_agent
        self._cache = cache or Cache(None, enabled=False)
        self._http = httpx.AsyncClient(
            headers={"User-Agent": user_agent},
            timeout=httpx.Timeout(20.0),
            transport=transport,
            follow_redirects=True,
        )
        self._token: str | None = None
        self._token_expires = 0.0
        self._token_lock = asyncio.Lock()
        self._sem = asyncio.Semaphore(max_concurrency)
        self._ratelimit_remaining: float | None = None
        self._ratelimit_reset_at = 0.0

    @property
    def configured(self) -> bool:
        return bool(self._id and self._secret)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> RedditClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    # ------------------------------------------------------------------ auth + transport

    async def _get_token(self) -> str:
        if not self.configured:
            raise RedditNotConfigured(
                "Reddit API credentials are not configured (REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET)."
            )
        async with self._token_lock:
            if self._token and time.time() < self._token_expires - 60:
                return self._token
            resp = await self._http.post(
                TOKEN_URL,
                auth=(self._id or "", self._secret or ""),
                data={"grant_type": "client_credentials"},
            )
            if resp.status_code != 200:
                raise RedditError(f"Reddit token request failed: HTTP {resp.status_code} {resp.text[:200]}")
            data = resp.json()
            if "access_token" not in data:
                raise RedditError(f"Reddit token request failed: {data}")
            self._token = data["access_token"]
            self._token_expires = time.time() + float(data.get("expires_in", 3600))
            return self._token

    def _note_ratelimit(self, resp: httpx.Response) -> None:
        rem = resp.headers.get("x-ratelimit-remaining")
        reset = resp.headers.get("x-ratelimit-reset")
        if rem is not None:
            try:
                self._ratelimit_remaining = float(rem)
            except ValueError:
                pass
        if reset is not None:
            try:
                self._ratelimit_reset_at = time.time() + float(reset)
            except ValueError:
                pass

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        params = {**(params or {}), "raw_json": 1}
        async with self._sem:
            for attempt in range(4):
                if self._ratelimit_remaining is not None and self._ratelimit_remaining < 2:
                    wait = max(0.0, self._ratelimit_reset_at - time.time())
                    if wait:
                        log.info("Reddit rate limit reached; sleeping %.1fs", wait)
                        await asyncio.sleep(min(wait, 60))
                    self._ratelimit_remaining = None
                token = await self._get_token()
                resp = await self._http.get(
                    f"{API_BASE}{path}", params=params, headers={"Authorization": f"bearer {token}"}
                )
                self._note_ratelimit(resp)
                if resp.status_code == 401 and attempt == 0:
                    self._token = None  # token revoked/expired early; refresh once
                    continue
                if resp.status_code == 429 or resp.status_code >= 500:
                    delay = float(resp.headers.get("retry-after") or 2 ** attempt)
                    await asyncio.sleep(min(delay, 30))
                    continue
                if resp.status_code != 200:
                    raise RedditError(f"Reddit GET {path} failed: HTTP {resp.status_code} {resp.text[:200]}")
                return resp.json()
        raise RedditError(f"Reddit GET {path} failed after retries")

    # ------------------------------------------------------------------ public API

    async def search(
        self,
        query: str,
        *,
        subreddit: str | None = None,
        time_filter: TimeFilter = "all",
        sort: Literal["relevance", "top", "comments", "new"] = "relevance",
        limit: int = 25,
        allow_nsfw: bool = False,
    ) -> list[Post]:
        key = f"search:{subreddit}:{time_filter}:{sort}:{limit}:{allow_nsfw}:{query}"
        cached = self._cache.get(key)
        if cached is None:
            params: dict[str, Any] = {"q": query, "sort": sort, "t": time_filter, "limit": limit, "type": "link",
                                      "include_over_18": "on" if allow_nsfw else "off"}
            if subreddit:
                path = f"/r/{subreddit}/search"
                params["restrict_sr"] = 1
            else:
                path = "/search"
            data = await self._get(path, params)
            cached = [c["data"] for c in data.get("data", {}).get("children", []) if c.get("kind") == "t3"]
            self._cache.set(key, cached, ttl_seconds=6 * 3600)
        # Filter client-side too: Reddit's include_over_18 flag alone is not a guarantee.
        return [p for p in (parse_post(d) for d in cached) if is_allowed(p, allow_nsfw)]

    async def info(self, post_ids: list[str]) -> list[Post]:
        """Look up post metadata for up to 100 ids in one request."""
        if not post_ids:
            return []
        out: list[Post] = []
        for i in range(0, len(post_ids), 100):
            chunk = post_ids[i : i + 100]
            data = await self._get("/api/info", {"id": ",".join(f"t3_{p}" for p in chunk)})
            out += [parse_post(c["data"]) for c in data.get("data", {}).get("children", []) if c.get("kind") == "t3"]
        return out

    async def get_thread(self, url_or_id: str, *, char_budget: int = 24_000, comment_limit: int = 200,
                         allow_nsfw: bool = False) -> Thread:
        post_id = extract_post_id(url_or_id)
        if not post_id:
            raise RedditError(f"Could not find a Reddit post id in {url_or_id!r}")
        key = f"thread:{post_id}"
        raw = self._cache.get(key)
        if raw is None:
            raw = await self._get(f"/comments/{post_id}", {"sort": "top", "depth": 5, "limit": comment_limit})
            self._cache.set(key, raw, ttl_seconds=24 * 3600)
        return check_thread_allowed(parse_thread(raw, char_budget=char_budget), allow_nsfw)

    async def check(self) -> dict[str, Any]:
        """Connectivity check used by `neckbeard doctor`."""
        await self._get_token()
        data = await self._get("/r/AskReddit/about")
        return {
            "ok": True,
            "probe_subreddit": data.get("data", {}).get("display_name"),
            "ratelimit_remaining": self._ratelimit_remaining,
        }
