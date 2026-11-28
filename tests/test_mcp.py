from __future__ import annotations

from contextlib import asynccontextmanager

import httpx
import pytest

from neckbeard import mcp_server
from neckbeard.pipeline import Researcher
from neckbeard.reader import RedditReader
from neckbeard.reddit import RedditClient

from .conftest import FakeClaude, FakeReddit, post_data


def _patch(monkeypatch, sample_threads, configured: bool = True) -> FakeClaude:  # type: ignore[no-untyped-def]
    claude = FakeClaude()
    fake = FakeReddit(sample_threads, [post_data("abc123")])

    @asynccontextmanager
    async def fake_open(settings=None):  # type: ignore[no-untyped-def]
        rc = RedditClient("id" if configured else None, "s" if configured else None, "ua",
                          transport=httpx.MockTransport(fake))
        try:
            yield Researcher(claude, RedditReader(rc, None))  # type: ignore[arg-type]
        finally:
            await rc.aclose()

    monkeypatch.setattr(mcp_server, "open_researcher", fake_open)
    return claude


def _text(result) -> str:  # type: ignore[no-untyped-def]
    return "".join(getattr(c, "text", "") for c in result.content)


async def test_tools_registered() -> None:
    names = {t.name for t in await mcp_server.server.list_tools()}
    assert names == {"ask_reddit", "search_reddit", "get_thread"}


async def test_ask_reddit(monkeypatch, sample_threads) -> None:  # type: ignore[no-untyped-def]
    _patch(monkeypatch, sample_threads)
    res = await mcp_server.server.call_tool("ask_reddit", {"question": "shed floor?", "depth": "quick"})
    assert "## TL;DR" in _text(res)


async def test_search_and_get_thread(monkeypatch, sample_threads) -> None:  # type: ignore[no-untyped-def]
    _patch(monkeypatch, sample_threads)
    res = await mcp_server.server.call_tool("search_reddit", {"query": "shed floor"})
    assert "backend: reddit" in _text(res) and "abc123" in _text(res)
    res = await mcp_server.server.call_tool("get_thread", {"url_or_id": "abc123", "max_comments": 2})
    t = _text(res)
    assert "# Best shed floor framing?" in t and "more comments omitted" in t


async def test_get_thread_without_credentials(monkeypatch, sample_threads) -> None:  # type: ignore[no-untyped-def]
    _patch(monkeypatch, sample_threads, configured=False)
    with pytest.raises(Exception) as ei:
        await mcp_server.server.call_tool("get_thread", {"url_or_id": "abc123"})
    assert "search_reddit" in str(ei.value)
