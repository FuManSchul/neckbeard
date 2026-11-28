from __future__ import annotations

import time

from neckbeard.models import Answer, CitedPoint, Recommendation, ResearchResult, SourceRef
from neckbeard.render import render_markdown

NOW = time.time()


def _src(cid: str, thread: str, score: int, kind: str = "comment") -> SourceRef:
    url = f"https://www.reddit.com/r/sheds/comments/{thread}/x/"
    return SourceRef(cite_id=cid, kind=kind, permalink=url + (f"{cid}/" if kind == "comment" else ""),
                     author=f"user_{cid}", score=score, subreddit="sheds", thread_title=f"Thread {thread}",
                     thread_url=url, thread_created_utc=NOW - 86400 * 400, created_utc=NOW - 86400 * 400)


def _result(**answer_kw) -> ResearchResult:  # type: ignore[no-untyped-def]
    sources = {s.cite_id: s for s in [
        _src("p1", "aaa", 50, kind="post"), _src("c1", "aaa", 311), _src("c2", "aaa", 4), _src("c3", "aaa", 42),
        _src("c4", "aaa", 2), _src("c5", "bbb", 335), _src("c6", "bbb", 1),
    ]}
    base = dict(tldr="t", recommendations=[], steps=[], key_insights=[], dissent=[], confidence="medium",
                confidence_reason="r", follow_up_queries=[])
    return ResearchResult(question="q", depth="normal", answer=Answer(**{**base, **answer_kw}), sources=sources,
                          threads_read=2, candidates_considered=10)


def test_caps_citations_to_top_scored_and_counts_the_rest() -> None:
    rec = Recommendation(name="Wet wall", summary="s", pros=[], cons=[], mentions=6, sentiment="positive",
                         cite_ids=["c2", "c1", "c4", "c5", "c3", "c6", "nope"])
    md = render_markdown(_result(recommendations=[rec]))
    heading = next(line for line in md.splitlines() if line.startswith("### 1. Wet wall"))
    # Top 3 by score (c1 311, c5 335, c3 42), kept in the model's order; 3 more hidden; "nope" dropped.
    assert heading == ("### 1. Wet wall [[1]](https://www.reddit.com/r/sheds/comments/aaa/x/c1/)"
                       "[[2]](https://www.reddit.com/r/sheds/comments/bbb/x/c5/)"
                       "[[3]](https://www.reddit.com/r/sheds/comments/aaa/x/c3/) *+3 more*")


def test_sources_grouped_by_thread() -> None:
    md = render_markdown(_result(key_insights=[CitedPoint(text="a", cite_ids=["c1", "c5"]),
                                               CitedPoint(text="b", cite_ids=["c3", "p1"])]))
    src = md.split("## Sources", 1)[1].strip().splitlines()
    assert src[0].startswith("1. [“Thread aaa”](https://www.reddit.com/r/sheds/comments/aaa/x/) — r/sheds · 13mo ago")
    assert src[1].startswith("   - [[1]]") and "[[3]]" in src[1] and "[[4]]" in src[1] and "u/user_p1 (OP) 50 pts" in src[1]
    assert src[2].startswith("2. [“Thread bbb”]") and "[[2]]" in src[3] and "u/user_c5 335 pts" in src[3]
    assert len(src) == 4  # two threads, not one line per citation


def test_stale_warning_counts_threads() -> None:
    r = _result(key_insights=[CitedPoint(text="a", cite_ids=["c1", "c2", "c5"])])
    r.recency_matters = True
    for s in r.sources.values():
        s.thread_created_utc = NOW - 86400 * 1000
    assert "2 cited thread(s) are over 2 years old" in render_markdown(r)
