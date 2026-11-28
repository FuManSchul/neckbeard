"""Shared entry points used by both the CLI and the MCP server."""

from __future__ import annotations

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from .cache import Cache
from .config import Settings, get_settings
from .llm import Claude
from .models import Candidate, QueryPlan
from .pipeline import Researcher
from .reddit import RedditClient, TimeFilter, post_to_candidate


@asynccontextmanager
async def open_researcher(settings: Settings | None = None) -> AsyncIterator[Researcher]:
    s = settings or get_settings()
    cache = Cache(s.cache_dir / "cache.sqlite3", enabled=s.cache_enabled)
    reddit = RedditClient(s.reddit_client_id, s.reddit_client_secret, s.reddit_user_agent, cache=cache)
    claude = Claude(s.model, s.effective_triage_model, api_key=s.anthropic_api_key)
    try:
        yield Researcher(claude, reddit)
    finally:
        await reddit.aclose()
        await claude.client.close()
        cache.close()


async def search_threads(r: Researcher, query: str, *, subreddit: str | None = None,
                         time_filter: TimeFilter = "year", limit: int = 10,
                         allow_nsfw: bool = False) -> tuple[list[Candidate], str]:
    """Find threads without synthesis. Uses Reddit's API when configured, else Claude web search.

    Returns (candidates, backend) where backend is "reddit" or "web". NSFW filtering is enforced on the
    Reddit backend; the web backend has no NSFW metadata to filter on.
    """
    if r.reddit.configured:
        posts = await r.reddit.search(query, subreddit=subreddit.removeprefix("r/") if subreddit else None,
                                      time_filter=time_filter, limit=limit, allow_nsfw=allow_nsfw)
        return [post_to_candidate(p) for p in posts][:limit], "reddit"
    q = f"{query} subreddit:{subreddit.removeprefix('r/')}" if subreddit else query
    plan = QueryPlan(restated_question=query, search_queries=[q], subreddits=[subreddit] if subreddit else [],
                     recency_matters=False, answer_shape="factual")
    cands = await r.claude.discover_web(plan, max_searches=1)
    return cands[:limit], "web"
