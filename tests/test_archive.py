from __future__ import annotations

from typing import Any

import httpx
import pytest

from neckbeard.archive import ArchiveNotFound, ArchiveThrottled, ArcticShiftClient
from neckbeard.pipeline import Researcher
from neckbeard.reader import RedditReader
from neckbeard.reddit import RedditClient, RedditNotConfigured, ThreadNotAllowed
from neckbeard.service import search_threads

from .conftest import FakeClaude, FakeReddit, FakeSerper, comment, google, post_data

TIMEOUT = {"data": None, "error": "Timeout. Maybe slow down a bit"}


class FakeArctic:
    """httpx.MockTransport handler emulating the Arctic Shift endpoints neckbeard uses."""

    def __init__(self, posts: dict[str, dict[str, Any]], trees: dict[str, list[dict[str, Any]]],
                 search_results: list[dict[str, Any]] | None = None, throttle: int = 0):
        self.posts, self.trees = posts, trees
        self.search_results = search_results or []
        self.throttle = throttle  # how many requests to throttle before answering
        self.requests: list[tuple[str, dict[str, str]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api")
        params = dict(request.url.params)
        self.requests.append((path, params))
        if self.throttle > 0:
            self.throttle -= 1
            return httpx.Response(422, json=TIMEOUT)
        if path == "/posts/search":
            return httpx.Response(200, json={"data": self.search_results})
        if path == "/posts/ids":
            ids = params["ids"].split(",")
            return httpx.Response(200, json={"data": [self.posts[i] for i in ids if i in self.posts]})
        if path == "/comments/tree":
            pid = params["link_id"].removeprefix("t3_")
            return httpx.Response(200, json={"data": self.trees.get(pid, [])})
        if path == "/subreddits/search":
            return httpx.Response(200, json={"data": [{"display_name": "AskReddit"}]})
        return httpx.Response(404, json={"data": None, "error": "not found"})


# Unsorted top-level comments, the way the archive returns them.
TREE = [
    comment("low", "Meh.", score=3),
    comment("best", "Get the SawStop PCS.", score=40, replies=[comment("r1", "Agreed.", score=9)]),
    comment("mid", "Used Unisaw.", score=12),
]


def _arctic(fake: FakeArctic) -> ArcticShiftClient:
    return ArcticShiftClient("ua", transport=httpx.MockTransport(fake), fallback_throttle_wait=0)


def _fake(**kw: Any) -> FakeArctic:
    posts = {"abc123": post_data("abc123", title="Table saw advice"),
             "nsfw22": post_data("nsfw22", over_18=True)}
    return FakeArctic(posts, {"abc123": TREE}, **kw)


async def test_get_thread_sorts_top_level_and_marks_source() -> None:
    async with _arctic(_fake()) as a:
        t = await a.get_thread("https://www.reddit.com/r/woodworking/comments/abc123/x/")
    assert t.source == "arctic"
    assert [c.id for c in t.comments] == ["best", "r1", "mid", "low"]


async def test_get_thread_not_found_and_nsfw() -> None:
    async with _arctic(_fake()) as a:
        with pytest.raises(ArchiveNotFound):
            await a.get_thread("zzzzzz")
        with pytest.raises(ThreadNotAllowed):
            await a.get_thread("nsfw22")
        assert (await a.get_thread("nsfw22", allow_nsfw=True)).post.over_18


async def test_search_needs_subreddit_and_maps_time_filter() -> None:
    fake = _fake(search_results=[post_data("abc123"), post_data("nsfw22", over_18=True)])
    async with _arctic(fake) as a:
        assert await a.search("table saw") == []
        assert fake.requests == []  # no request without a subreddit
        posts = await a.search("table saw", subreddit="r/woodworking", time_filter="year")
    assert [p.id for p in posts] == ["abc123"]  # NSFW filtered
    path, params = fake.requests[0]
    assert path == "/posts/search" and params["subreddit"] == "woodworking" and params["after"] == "365d"


async def test_throttle_retried_once() -> None:
    fake = _fake(throttle=1)
    async with _arctic(fake) as a:
        t = await a.get_thread("abc123")
    assert t.post.id == "abc123" and len(fake.requests) == 3  # throttled ids, ids, tree


async def test_all_time_search_falls_back_to_window_when_throttled() -> None:
    fake = _fake(search_results=[post_data("abc123")], throttle=2)
    async with _arctic(fake) as a:
        posts = await a.search("table saw", subreddit="woodworking")
    assert [p.id for p in posts] == ["abc123"]
    assert "after" not in fake.requests[0][1] and fake.requests[-1][1]["after"] == "1095d"


async def test_persistent_throttle_raises() -> None:
    async with _arctic(_fake(throttle=10)) as a:
        with pytest.raises(ArchiveThrottled):
            await a.search("x", subreddit="woodworking", time_filter="year")


# --------------------------------------------------------------------------- reader routing


async def test_reader_uses_archive_without_credentials(sample_threads) -> None:  # type: ignore[no-untyped-def]
    reddit_fake = FakeReddit(sample_threads, [])
    unconfigured = RedditClient(None, None, "ua", transport=httpx.MockTransport(reddit_fake))
    async with RedditReader(unconfigured, _arctic(_fake())) as reader:
        assert reader.configured and reader.backend == "arctic"
        t = await reader.get_thread("abc123")
    assert t.source == "arctic" and reddit_fake.calls == []


async def test_reader_falls_back_to_archive_when_api_fails(sample_threads) -> None:  # type: ignore[no-untyped-def]
    reddit_fake = FakeReddit({}, [])  # official API has no threads → 404 → RedditError
    official = RedditClient("id", "s", "ua", transport=httpx.MockTransport(reddit_fake))
    async with RedditReader(official, _arctic(_fake())) as reader:
        t = await reader.get_thread("abc123")
    assert t.source == "arctic"


async def test_reader_does_not_bypass_nsfw_via_archive(sample_threads) -> None:  # type: ignore[no-untyped-def]
    threads = {"nsfw22": [
        {"data": {"children": [{"kind": "t3", "data": post_data("nsfw22", over_18=True)}]}},
        {"data": {"children": []}},
    ]}
    arctic_fake = _fake()
    official = RedditClient("id", "s", "ua", transport=httpx.MockTransport(FakeReddit(threads, [])))
    async with RedditReader(official, _arctic(arctic_fake)) as reader:
        with pytest.raises(ThreadNotAllowed):
            await reader.get_thread("nsfw22")
    assert arctic_fake.requests == []


# --------------------------------------------------------------------------- pipeline + service on the archive


async def test_pipeline_reads_threads_from_archive() -> None:
    claude = FakeClaude()
    async with RedditReader(None, _arctic(_fake())) as reader:
        r = Researcher(claude, reader, FakeSerper([google("abc123", "Table saw advice", "woodworking")]))  # type: ignore[arg-type]
        result = await r.research("best table saw?", depth="quick")
    assert result.threads_read == 1
    assert claude.calls == ["plan", "triage", "synthesize"]
    assert any("Arctic Shift" in n for n in result.notes)


async def test_archive_keyword_search_only_without_serper() -> None:
    fake = _fake(search_results=[post_data("abc123")])
    async with RedditReader(None, _arctic(fake)) as reader:
        await Researcher(FakeClaude(), reader, FakeSerper([google("abc123")])).research("q", depth="quick")  # type: ignore[arg-type]
        assert not any(path == "/posts/search" for path, _ in fake.requests)  # throttled source skipped
        result = await Researcher(FakeClaude(), reader, None).research("q", depth="quick")  # type: ignore[arg-type]
    assert any(path == "/posts/search" for path, _ in fake.requests)
    assert result.threads_read == 1


async def test_search_threads_backends() -> None:
    serper = FakeSerper([google("abc123", "Table saw advice", "woodworking")])
    async with RedditReader(None, _arctic(_fake(search_results=[post_data("abc123")]))) as reader:
        cands, backend = await search_threads(Researcher(FakeClaude(), reader, serper), "table saw")  # type: ignore[arg-type]
        assert backend == "google" and [c.id for c in cands] == ["abc123"] and cands[0].num_comments is not None
        cands, backend = await search_threads(Researcher(FakeClaude(), reader, None), "table saw",  # type: ignore[arg-type]
                                              subreddit="woodworking")
        assert backend == "arctic"
        with pytest.raises(RedditNotConfigured, match="SERPER_API_KEY"):
            await search_threads(Researcher(FakeClaude(), reader, None), "table saw")  # type: ignore[arg-type]
