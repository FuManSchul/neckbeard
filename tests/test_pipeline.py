from __future__ import annotations

import httpx

from neckbeard.models import Candidate
from neckbeard.pipeline import Researcher, merge_candidates
from neckbeard.reddit import RedditClient
from neckbeard.render import render_markdown, result_to_json

from .conftest import FakeClaude, FakeReddit, comment, post_data, thread_payload


def _researcher(fake_reddit: FakeReddit, claude: FakeClaude, configured: bool = True) -> Researcher:
    rc = RedditClient("id" if configured else None, "s" if configured else None, "ua",
                      transport=httpx.MockTransport(fake_reddit))
    return Researcher(claude, rc)  # type: ignore[arg-type]


def test_merge_candidates_dedupes_and_merges() -> None:
    web = [Candidate(id="abc123", title="t", url="u", sources=["web"])]
    native = [Candidate(id="abc123", title="t", subreddit="sheds", url="u", score=5, num_comments=9, sources=["reddit"]),
              Candidate(id="zzz999", title="other", url="u2", num_comments=50, sources=["reddit"])]
    merged = merge_candidates(web, native)
    assert [c.id for c in merged] == ["abc123", "zzz999"]  # found by both sources ranks first
    assert merged[0].sources == ["reddit", "web"] and merged[0].num_comments == 9 and merged[0].subreddit == "sheds"


async def test_full_pipeline_maps_citations_to_permalinks(sample_threads) -> None:  # type: ignore[no-untyped-def]
    fake = FakeReddit(sample_threads, [post_data("abc123")])
    web = [Candidate(id="def456", title="Shed foundation help", url="https://www.reddit.com/r/sheds/comments/def456/x/",
                     sources=["web"])]
    claude = FakeClaude(web_candidates=web)
    r = _researcher(fake, claude)
    progress: list[str] = []
    result = await r.research("how should I frame my shed floor?", depth="quick", progress=progress.append)
    await r.reddit.aclose()

    assert result.mode == "full" and result.threads_read == 2
    assert claude.calls == ["plan", "discover_web", "triage", "synthesize"]
    assert "/api/info" in fake.calls  # web-only candidate got enriched
    # Thread text given to Claude is tagged with citation ids and wrapped as untrusted data.
    text = claude.synth_inputs[0]
    assert '<thread id="p1"' in text and "[c1] u/someone (300 pts)" in text
    md = render_markdown(result)
    # c5 = "Skids on gravel" top-level comment of thread 1; cited first so it becomes [1]
    assert "[[1]](https://www.reddit.com/r/sheds/comments/abc123/slug/c_two/)" in md
    assert "c999" not in md  # hallucinated id dropped
    assert "## Sources" in md and "## Steps" in md
    js = result_to_json(result)
    assert set(js["sources"]) == {"c1", "c3", "c4", "c5"}
    assert progress[0] == "Planning searches"


async def test_lite_mode_when_reddit_not_configured(sample_threads) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(web_candidates=[Candidate(id="abc123", title="T", url="https://www.reddit.com/r/x/comments/abc123/",
                                                  subreddit="x", sources=["web"])])
    r = _researcher(FakeReddit(sample_threads, []), claude, configured=False)
    result = await r.research("best table saw?")
    await r.reddit.aclose()
    assert result.mode == "lite" and claude.calls == ["lite_answer"]
    md = render_markdown(result)
    assert "Lite mode" in md and "lite answer" in md and "r/x" in md


async def test_falls_back_to_lite_when_nothing_found(sample_threads) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude()
    r = _researcher(FakeReddit(sample_threads, []), claude)
    result = await r.research("obscure question")
    await r.reddit.aclose()
    assert result.mode == "lite" and "No Reddit threads found" in result.notes[0]


async def test_deep_runs_follow_up_round(sample_threads, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude()
    orig = claude.synthesize

    async def synth_with_followup(q, plan, text):  # type: ignore[no-untyped-def]
        a = await orig(q, plan, text)
        return a.model_copy(update={"follow_up_queries": ["shed foundation"]}) if len(claude.synth_inputs) == 1 else a

    claude.synthesize = synth_with_followup  # type: ignore[method-assign]
    fake = FakeReddit(sample_threads, [post_data("abc123")])
    r = _researcher(fake, claude)
    # Second round should surface def456 only (abc123 already seen).
    fake.search_posts = [post_data("abc123")]
    calls = {"n": 0}
    orig_discover = claude.discover_web

    async def discover(plan, max_searches=5):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 2:
            return [Candidate(id="def456", title="Shed foundation help", url="https://www.reddit.com/comments/def456",
                              sources=["web"])]
        return await orig_discover(plan, max_searches)

    claude.discover_web = discover  # type: ignore[method-assign]
    result = await r.research("q", depth="deep")
    await r.reddit.aclose()
    assert result.threads_read == 2
    assert claude.calls.count("synthesize") == 2
    assert '<thread id="p2"' in claude.synth_inputs[1]


async def test_enrichment_drops_nsfw_web_candidates(sample_threads) -> None:  # type: ignore[no-untyped-def]
    threads = {**sample_threads, "nsfw22": thread_payload("nsfw22", [comment("n1", "x", score=5)], over_18=True)}
    web = [Candidate(id="nsfw22", title="t", url="https://www.reddit.com/comments/nsfw22", sources=["web"]),
           Candidate(id="def456", title="t", url="https://www.reddit.com/comments/def456", sources=["web"])]
    claude = FakeClaude(web_candidates=web)
    r = _researcher(FakeReddit(threads, []), claude)
    result = await r.research("q", depth="quick")
    assert result.threads_read == 1
    assert not any("nsfw22" in s.permalink for s in result.sources.values())

    claude2 = FakeClaude(web_candidates=web)
    r2 = _researcher(FakeReddit(threads, []), claude2)
    result2 = await r2.research("q", depth="quick", allow_nsfw=True)
    await r.reddit.aclose()
    await r2.reddit.aclose()
    assert result2.threads_read == 2


async def test_lite_mode_passes_nsfw_setting(sample_threads) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude()
    r = _researcher(FakeReddit(sample_threads, []), claude, configured=False)
    await r.research("q", allow_nsfw=True)
    await r.reddit.aclose()
    assert claude.lite_allow_nsfw is True
