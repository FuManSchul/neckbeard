from __future__ import annotations

import httpx
import pytest

from neckbeard.models import Candidate
from neckbeard.pipeline import Researcher, ResearchError, merge_candidates
from neckbeard.reader import RedditReader
from neckbeard.reddit import RedditClient
from neckbeard.render import render_markdown, result_to_json

from .conftest import FakeClaude, FakeReddit, FakeSerper, comment, google, post_data, thread_payload


def _researcher(fake_reddit: FakeReddit, claude: FakeClaude, serper: FakeSerper | None = None,
                configured: bool = True) -> Researcher:
    rc = RedditClient("id" if configured else None, "s" if configured else None, "ua",
                      transport=httpx.MockTransport(fake_reddit))
    return Researcher(claude, RedditReader(rc, None), serper)  # type: ignore[arg-type]


def test_merge_candidates_dedupes_and_merges() -> None:
    web = [Candidate(id="abc123", title="t", url="u", sources=["google"])]
    native = [Candidate(id="abc123", title="t", subreddit="sheds", url="u", score=5, num_comments=9, sources=["reddit"]),
              Candidate(id="zzz999", title="other", url="u2", num_comments=50, sources=["reddit"])]
    merged = merge_candidates(web, native)
    assert [c.id for c in merged] == ["abc123", "zzz999"]  # found by both sources ranks first
    assert merged[0].sources == ["google", "reddit"] and merged[0].num_comments == 9 and merged[0].subreddit == "sheds"


async def test_full_pipeline_maps_citations_to_permalinks(sample_threads) -> None:  # type: ignore[no-untyped-def]
    fake = FakeReddit(sample_threads, [post_data("abc123")])
    claude, serper = FakeClaude(), FakeSerper([google("def456", "Shed foundation help")])
    r = _researcher(fake, claude, serper)
    progress: list[str] = []
    result = await r.research("how should I frame my shed floor?", depth="quick", progress=progress.append)
    await r.reddit.aclose()

    assert result.threads_read == 2
    assert claude.calls == ["plan", "triage", "synthesize"]
    assert len(serper.calls) == 2  # one Google query per planned search (quick allows 3; plan has 2)
    assert "/api/info" in fake.calls  # Google-only candidate got enriched
    text = claude.synth_inputs[0]
    assert '<thread id="p1"' in text and "[c1] u/someone (300 pts)" in text
    md = render_markdown(result)
    assert "[[1]](https://www.reddit.com/r/sheds/comments/abc123/slug/c_two/)" in md
    assert "c999" not in md  # hallucinated id dropped
    assert "## Sources" in md and "## Steps" in md
    assert set(result_to_json(result)["sources"]) == {"c1", "c3", "c4", "c5"}
    assert progress[0] == "Planning searches"


async def test_user_subreddits_get_restricted_google_searches(sample_threads) -> None:  # type: ignore[no-untyped-def]
    serper = FakeSerper([google("abc123")])
    r = _researcher(FakeReddit(sample_threads, []), FakeClaude(), serper)
    await r.research("q", depth="quick", subreddits=["r/sheds"], time_filter="year")
    await r.reddit.aclose()
    assert {"query": "shed floor framing", "subreddit": "sheds", "time_filter": "year"} in serper.calls


async def test_no_threads_found_without_serper_explains_key(sample_threads) -> None:  # type: ignore[no-untyped-def]
    r = _researcher(FakeReddit(sample_threads, []), FakeClaude(), serper=None)
    with pytest.raises(ResearchError, match="SERPER_API_KEY"):
        await r.research("obscure question")
    await r.reddit.aclose()


async def test_no_threads_found_with_serper(sample_threads) -> None:  # type: ignore[no-untyped-def]
    r = _researcher(FakeReddit(sample_threads, []), FakeClaude(), FakeSerper([]))
    with pytest.raises(ResearchError, match="No Reddit threads matched"):
        await r.research("obscure question")
    await r.reddit.aclose()


async def test_no_reddit_source_at_all(sample_threads) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude()
    r = _researcher(FakeReddit(sample_threads, []), claude, FakeSerper([google("abc123")]), configured=False)
    with pytest.raises(ResearchError, match="archive is disabled"):
        await r.research("q")
    await r.reddit.aclose()
    assert claude.calls == []  # fails before spending anything


async def test_candidates_found_but_unreadable(sample_threads) -> None:  # type: ignore[no-untyped-def]
    r = _researcher(FakeReddit(sample_threads, []), FakeClaude(), FakeSerper([google("gone99")]))
    with pytest.raises(ResearchError, match="couldn't read any"):
        await r.research("q")
    await r.reddit.aclose()


async def test_deep_runs_follow_up_round(sample_threads) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude()
    orig = claude.synthesize

    async def synth_with_followup(q, plan, text):  # type: ignore[no-untyped-def]
        a = await orig(q, plan, text)
        return a.model_copy(update={"follow_up_queries": ["shed foundation"]}) if len(claude.synth_inputs) == 1 else a

    claude.synthesize = synth_with_followup  # type: ignore[method-assign]
    # Round 1: two planned queries → abc123; round 2: one follow-up query → def456 (abc123 already seen).
    serper = FakeSerper(per_call=[[google("abc123")], [], [google("def456"), google("abc123")]])
    r = _researcher(FakeReddit(sample_threads, []), claude, serper)
    result = await r.research("q", depth="deep")
    await r.reddit.aclose()
    assert result.threads_read == 2
    assert claude.calls.count("synthesize") == 2
    assert '<thread id="p2"' in claude.synth_inputs[1]


async def test_enrichment_drops_nsfw_candidates(sample_threads) -> None:  # type: ignore[no-untyped-def]
    threads = {**sample_threads, "nsfw22": thread_payload("nsfw22", [comment("n1", "x", score=5)], over_18=True)}
    found = [google("nsfw22"), google("def456")]
    r = _researcher(FakeReddit(threads, []), FakeClaude(), FakeSerper(found))
    result = await r.research("q", depth="quick")
    assert result.threads_read == 1
    assert not any("nsfw22" in s.permalink for s in result.sources.values())
    r2 = _researcher(FakeReddit(threads, []), FakeClaude(), FakeSerper(found))
    result2 = await r2.research("q", depth="quick", allow_nsfw=True)
    await r.reddit.aclose()
    await r2.reddit.aclose()
    assert result2.threads_read == 2
