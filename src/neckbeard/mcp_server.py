"""MCP server (stdio) exposing neckbeard to other agents."""

from __future__ import annotations

import json
import logging
import sys
from typing import Literal

import anthropic
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .config import get_settings
from .llm import LLMError, describe_api_error
from .pipeline import ResearchError
from .serper import SerperError
from .reddit import RedditError, RedditNotConfigured
from .render import render_candidates, render_markdown, render_thread, result_to_json
from .service import open_researcher, search_threads

log = logging.getLogger("neckbeard.mcp")

server = MCPServer(
    name="neckbeard",
    version="0.1.0",
    instructions=(
        "neckbeard researches Reddit discussions. Use ask_reddit for a synthesized, cited answer to a practical "
        "question (which tool/product is best, how people actually do X, common pitfalls). It runs its own "
        "multi-step research with Claude, so it is slower (30-90s) and costs API credits. If you prefer to do "
        "the reasoning yourself, use search_reddit to find threads and get_thread to read them."
    ),
)


def _nsfw(flag: bool | None) -> bool:
    return get_settings().allow_nsfw if flag is None else flag


@server.tool()
async def ask_reddit(
    question: str,
    depth: Literal["quick", "normal", "deep"] = "normal",
    subreddits: list[str] | None = None,
    time_filter: Literal["day", "week", "month", "year", "all"] = "all",
    response_format: Literal["markdown", "json"] = "markdown",
    allow_nsfw: bool | None = None,
) -> str:
    """Research a question across Reddit and return a synthesized answer citing the threads and comments used.

    Args:
        question: A natural-language question, e.g. "best way to frame a 10x12 shed floor?".
        depth: quick (~4 threads), normal (~8), or deep (~15 threads plus a gap-filling follow-up round).
        subreddits: Optional subreddit names (without r/) to make sure are searched.
        time_filter: Restrict Reddit API search to posts from this window.
        response_format: "markdown" (readable, with numbered source links) or "json" (structured answer + sources).
        allow_nsfw: Include NSFW (18+) posts. Defaults to the server's NECKBEARD_ALLOW_NSFW setting (off).
            Quarantined subreddits are always excluded.
    """
    try:
        async with open_researcher() as r:
            result = await r.research(question, depth=depth, subreddits=subreddits, time_filter=time_filter,
                                      allow_nsfw=_nsfw(allow_nsfw), progress=lambda m: log.info(m))
    except (LLMError, RedditError, ResearchError, SerperError) as e:
        raise ToolError(str(e)) from e
    except anthropic.AnthropicError as e:
        raise ToolError(describe_api_error(e)) from e
    if response_format == "json":
        return json.dumps(result_to_json(result))
    return render_markdown(result)


@server.tool()
async def search_reddit(
    query: str,
    subreddit: str | None = None,
    time_filter: Literal["day", "week", "month", "year", "all"] = "year",
    limit: int = 10,
    allow_nsfw: bool | None = None,
) -> str:
    """Find Reddit threads matching a query, without reading or summarizing them.

    Uses the Reddit API when configured; otherwise Google (via Serper, if SERPER_API_KEY is set); otherwise the
    Arctic Shift archive, which needs `subreddit` and is date-ordered rather than ranked. No Claude credits used.
    Returns a Markdown list of thread titles, links, subreddit, score, comment count and age.

    Args:
        query: Search terms.
        subreddit: Optional single subreddit (without r/) to restrict the search to.
        time_filter: Time window (Reddit API backend only).
        limit: Maximum number of threads to return (1-50).
        allow_nsfw: Include NSFW (18+) posts. Defaults to the server setting (off).
    """
    limit = max(1, min(limit, 50))
    try:
        async with open_researcher() as r:
            cands, backend = await search_threads(r, query, subreddit=subreddit, time_filter=time_filter, limit=limit,
                                                  allow_nsfw=_nsfw(allow_nsfw))
    except (LLMError, RedditError, ResearchError, SerperError) as e:
        raise ToolError(str(e)) from e
    except anthropic.AnthropicError as e:
        raise ToolError(describe_api_error(e)) from e
    return f"<!-- backend: {backend} -->\n" + render_candidates(cands)


@server.tool()
async def get_thread(url_or_id: str, max_comments: int = 50, allow_nsfw: bool | None = None) -> str:
    """Read a Reddit thread: the post plus its top comments (best replies nested), as Markdown.

    Deleted, removed and AutoModerator comments are dropped. Uses the Reddit API when configured, otherwise
    the Arctic Shift archive (a third-party copy of Reddit whose scores on recent posts may lag).

    Args:
        url_or_id: A reddit.com thread URL, redd.it short link, or post id.
        max_comments: Maximum number of comments to include (1-200).
        allow_nsfw: Allow reading a thread marked NSFW (18+). Defaults to the server setting (off).
    """
    max_comments = max(1, min(max_comments, 200))
    try:
        async with open_researcher() as r:
            t = await r.reddit.get_thread(url_or_id, allow_nsfw=_nsfw(allow_nsfw))
    except RedditNotConfigured as e:
        raise ToolError(f"{e} Use search_reddit or ask_reddit instead.") from e
    except RedditError as e:
        raise ToolError(str(e)) from e
    return render_thread(t, max_comments)


def main() -> None:
    # stdout carries the MCP protocol; all logging must go to stderr.
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    server.run("stdio")


if __name__ == "__main__":
    main()
