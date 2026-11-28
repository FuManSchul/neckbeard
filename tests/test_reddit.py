from __future__ import annotations

import httpx
import pytest

from neckbeard.cache import Cache
from neckbeard.reddit import (
    RedditClient,
    RedditNotConfigured,
    ThreadNotAllowed,
    extract_post_id,
    parse_thread,
    prune_comments,
)

from .conftest import SAMPLE_COMMENTS, FakeReddit, comment, post_data, thread_payload


@pytest.mark.parametrize(
    "s, expected",
    [
        ("https://www.reddit.com/r/sheds/comments/abc123/best_floor/", "abc123"),
        ("https://old.reddit.com/r/DIY/comments/1xyz9q/title/kf8a2b1/?context=3", "1xyz9q"),
        ("https://reddit.com/comments/abc123", "abc123"),
        ("https://redd.it/abc123", "abc123"),
        ("t3_abc123", "abc123"),
        ("abc123", "abc123"),
        ("https://example.com/nope", None),
        ("https://www.reddit.com/r/sheds/", None),
    ],
)
def test_extract_post_id(s: str, expected: str | None) -> None:
    assert extract_post_id(s) == expected


def test_prune_drops_junk_and_caps_replies() -> None:
    out = prune_comments(SAMPLE_COMMENTS)
    ids = [c.id for c in out]
    assert ids == ["c_top", "c_r1", "c_r2", "c_r3", "c_two"]
    assert [c.depth for c in out] == [0, 1, 1, 1, 0]
    assert out[0].permalink.startswith("https://www.reddit.com/r/sheds/")


def test_prune_respects_char_budget() -> None:
    big = [comment(f"x{i}", "y" * 1000, score=100 - i) for i in range(10)]
    out = prune_comments(big, char_budget=3500)
    assert len(out) == 3


def test_prune_always_keeps_first_comment_even_if_over_budget() -> None:
    out = prune_comments([comment("huge", "z" * 50_000, score=5)], char_budget=100)
    assert [c.id for c in out] == ["huge"]


def test_parse_thread() -> None:
    payload = [
        {"data": {"children": [{"kind": "t3", "data": post_data("abc123")}]}},
        {"data": {"children": SAMPLE_COMMENTS}},
    ]
    t = parse_thread(payload)
    assert t.post.id == "abc123" and t.post.permalink.endswith("/r/sheds/comments/abc123/slug/")
    assert len(t.comments) == 5


def _client(fake: FakeReddit, cache: Cache | None = None, configured: bool = True) -> RedditClient:
    return RedditClient("id" if configured else None, "secret" if configured else None, "test-agent",
                        cache=cache, transport=httpx.MockTransport(fake))


async def test_client_search_and_thread(sample_threads) -> None:  # type: ignore[no-untyped-def]
    fake = FakeReddit(sample_threads, [post_data("abc123"), post_data("def456", title="Foundation")])
    async with _client(fake) as rc:
        posts = await rc.search("shed floor", subreddit="sheds", time_filter="year")
        assert [p.id for p in posts] == ["abc123", "def456"]
        t = await rc.get_thread("https://www.reddit.com/r/sheds/comments/abc123/x/")
        assert t.post.title == "Best shed floor framing?"
        assert rc._ratelimit_remaining == 99
    assert fake.token_calls == 1  # token reused
    assert "/r/sheds/search" in fake.calls


async def test_client_refreshes_token_on_401(sample_threads) -> None:  # type: ignore[no-untyped-def]
    fake = FakeReddit(sample_threads, [])
    first = {"done": False}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.startswith("/comments/") and not first["done"]:
            first["done"] = True
            return httpx.Response(401)
        return fake(req)

    async with RedditClient("id", "secret", "ua", transport=httpx.MockTransport(handler)) as rc:
        t = await rc.get_thread("abc123")
    assert t.post.id == "abc123"
    assert fake.token_calls == 2


async def test_client_uses_cache(tmp_path, sample_threads) -> None:  # type: ignore[no-untyped-def]
    fake = FakeReddit(sample_threads, [])
    cache = Cache(tmp_path / "c.sqlite3")
    async with _client(fake, cache) as rc:
        await rc.get_thread("abc123")
        await rc.get_thread("abc123")
    assert fake.calls.count("/comments/abc123") == 1


async def test_client_not_configured(sample_threads) -> None:  # type: ignore[no-untyped-def]
    async with _client(FakeReddit(sample_threads, []), configured=False) as rc:
        assert not rc.configured
        with pytest.raises(RedditNotConfigured):
            await rc.get_thread("abc123")


async def test_info_lookup(sample_threads) -> None:  # type: ignore[no-untyped-def]
    async with _client(FakeReddit(sample_threads, [])) as rc:
        posts = await rc.info(["abc123", "def456", "zzzzzz"])
    assert sorted(p.id for p in posts) == ["abc123", "def456"]


# --------------------------------------------------------------------------- NSFW / quarantine filtering


async def test_search_excludes_nsfw_and_quarantined_by_default(sample_threads) -> None:  # type: ignore[no-untyped-def]
    posts = [post_data("sfw111"), post_data("nsfw22", over_18=True), post_data("quar33", quarantine=True)]
    fake = FakeReddit(sample_threads, posts)
    async with _client(fake) as rc:
        default = await rc.search("q")
        allowed = await rc.search("q", allow_nsfw=True)
    assert [p.id for p in default] == ["sfw111"]
    assert [p.id for p in allowed] == ["sfw111", "nsfw22"]  # quarantined never returned
    assert fake.search_params[0]["include_over_18"] == "off"
    assert fake.search_params[1]["include_over_18"] == "on"


async def test_search_cache_respects_nsfw_setting(tmp_path, sample_threads) -> None:  # type: ignore[no-untyped-def]
    fake = FakeReddit(sample_threads, [post_data("sfw111"), post_data("nsfw22", over_18=True)])
    async with _client(fake, Cache(tmp_path / "c.sqlite3")) as rc:
        assert len(await rc.search("q", allow_nsfw=True)) == 2
        assert len(await rc.search("q")) == 1  # a cached NSFW-inclusive result must not leak


async def test_get_thread_nsfw_requires_opt_in(sample_threads) -> None:  # type: ignore[no-untyped-def]
    threads = {**sample_threads,
               "nsfw22": thread_payload("nsfw22", [], over_18=True),
               "quar33": thread_payload("quar33", [], quarantine=True)}
    async with _client(FakeReddit(threads, [])) as rc:
        with pytest.raises(ThreadNotAllowed, match="NSFW"):
            await rc.get_thread("nsfw22")
        assert (await rc.get_thread("nsfw22", allow_nsfw=True)).post.over_18
        with pytest.raises(ThreadNotAllowed, match="quarantined"):
            await rc.get_thread("quar33", allow_nsfw=True)
