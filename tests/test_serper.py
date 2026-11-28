from __future__ import annotations

import json

import httpx
import pytest

from neckbeard.cache import Cache
from neckbeard.serper import SerperClient, SerperError, clean_title, parse_results

ORGANIC = {"organic": [
    {"title": "10x20 shed layout ideas? : r/sheds - Reddit", "snippet": "Loft over the door...",
     "link": "https://www.reddit.com/r/sheds/comments/abc123/10x20_shed_layout_ideas/"},
    {"title": "Shed office build - Reddit", "link": "https://www.reddit.com/r/DIY/comments/def456/shed_office/"},
    {"title": "r/sheds", "link": "https://www.reddit.com/r/sheds/"},  # subreddit page, not a thread
    {"title": "dupe", "link": "https://old.reddit.com/r/sheds/comments/abc123/x/"},
    {"title": "Plans", "link": "https://example.com/shed-plans"},
]}


@pytest.mark.parametrize("raw, expected", [
    ("10x20 shed layout ideas? : r/sheds - Reddit", "10x20 shed layout ideas?"),
    ("Shed office build - Reddit", "Shed office build"),
    ("Best floor framing | Reddit", "Best floor framing"),
    ("No suffix here", "No suffix here"),
])
def test_clean_title(raw: str, expected: str) -> None:
    assert clean_title(raw) == expected


def test_parse_results_keeps_only_threads() -> None:
    cands = parse_results(ORGANIC)
    assert [(c.id, c.subreddit, c.title) for c in cands] == [
        ("abc123", "sheds", "10x20 shed layout ideas?"), ("def456", "DIY", "Shed office build")]
    assert cands[0].snippet == "Loft over the door..." and cands[0].sources == ["google"]


def _client(handler, cache: Cache | None = None) -> SerperClient:  # type: ignore[no-untyped-def]
    return SerperClient("key123", cache=cache, transport=httpx.MockTransport(handler))


async def test_request_shape_and_cache(tmp_path) -> None:  # type: ignore[no-untyped-def]
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.headers["X-API-KEY"], json.loads(req.content)))
        return httpx.Response(200, json=ORGANIC)

    c = _client(handler, Cache(tmp_path / "c.sqlite3"))
    cands = await c.search("10x20 shed layout", subreddit="r/sheds", time_filter="year")
    await c.search("10x20 shed layout", subreddit="r/sheds", time_filter="year")  # cached
    await c.search("10x20 shed layout")
    await c.aclose()
    assert len(cands) == 2 and c.queries_sent == 2
    assert seen[0] == ("key123", {"q": "site:reddit.com/r/sheds 10x20 shed layout", "num": 10, "tbs": "qdr:y"})
    assert seen[1][1] == {"q": "site:reddit.com 10x20 shed layout", "num": 10}


@pytest.mark.parametrize("status, body, match", [
    (403, "Unauthorized", "rejected the API key"),
    (400, '{"message":"Not enough credits"}', "out of credits"),
    (429, "slow down", "rate limit"),
    (500, "boom", "HTTP 500"),
])
async def test_errors(status: int, body: str, match: str) -> None:
    c = _client(lambda req: httpx.Response(status, text=body))
    with pytest.raises(SerperError, match=match):
        await c.search("x")
    await c.aclose()
