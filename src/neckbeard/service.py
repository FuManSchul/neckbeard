"""Shared entry points used by both the CLI and the MCP server."""

from __future__ import annotations

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from .cache import Cache
from .config import Settings, get_settings
from .llm import Claude
from .models import Candidate
from .archive import ArcticShiftClient
from .pipeline import Researcher
from .reader import RedditReader
from .reddit import RedditClient, RedditNotConfigured, TimeFilter, post_to_candidate
from .serper import SerperClient

ARCHIVE_USER_AGENT = "neckbeard/0.1.0 (+https://github.com/FuManSchul/neckbeard)"


@asynccontextmanager
async def open_researcher(settings: Settings | None = None) -> AsyncIterator[Researcher]:
    s = settings or get_settings()
    cache = Cache(s.cache_dir / "cache.sqlite3", enabled=s.cache_enabled)
    official = (RedditClient(s.reddit_client_id, s.reddit_client_secret, s.reddit_user_agent, cache=cache)
                if s.reddit_configured else None)
    archive = ArcticShiftClient(ARCHIVE_USER_AGENT, cache=cache) if s.archive_enabled else None
    reddit = RedditReader(official, archive)
    serper = SerperClient(s.serper_api_key, cache=cache) if s.serper_api_key else None
    claude = Claude(s.model, s.effective_triage_model, api_key=s.anthropic_api_key, profile=s.anthropic_profile)
    try:
        yield Researcher(claude, reddit, serper)
    finally:
        await reddit.aclose()
        if serper:
            await serper.aclose()
        await claude.client.close()
        cache.close()


async def search_threads(r: Researcher, query: str, *, subreddit: str | None = None,
                         time_filter: TimeFilter = "year", limit: int = 10,
                         allow_nsfw: bool = False) -> tuple[list[Candidate], str]:
    """Find threads without synthesis. Returns (candidates, backend): "reddit", "google" or "arctic".

    Order: the Reddit API if configured; else Google via Serper; else the archive (needs a subreddit).
    NSFW filtering is enforced for every backend (Google results are checked against the archive's flags).
    """
    sub = subreddit.removeprefix("r/") if subreddit else None
    official, archive = r.reddit.official, r.reddit.archive
    if official is not None:
        posts = await official.search(query, subreddit=sub, time_filter=time_filter, limit=limit,
                                      allow_nsfw=allow_nsfw)
        return [post_to_candidate(p) for p in posts][:limit], "reddit"
    if r.serper is not None:
        found = await r.serper.search(query, subreddit=sub, time_filter=time_filter, num=max(limit, 10))
        return (await r._enrich(found, allow_nsfw))[:limit], "google"
    if archive is not None and sub:
        posts = await archive.search(query, subreddit=sub, time_filter=time_filter, limit=limit,
                                     allow_nsfw=allow_nsfw)
        return [post_to_candidate(p) for p in posts][:limit], "arctic"
    raise RedditNotConfigured("Searching all of Reddit needs SERPER_API_KEY (free at https://serper.dev). "
                              "Without it, pass a subreddit to search the Arctic Shift archive.")
