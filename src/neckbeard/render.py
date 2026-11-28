"""Turn results into Markdown (terminal + MCP) or JSON. Citation ids are resolved to real permalinks here."""

from __future__ import annotations

import time
from typing import Any

from .models import Candidate, CitedPoint, ResearchResult, SourceRef, Thread

STALE_DAYS = 730


def _age(ts: float | None) -> str:
    if not ts:
        return "?"
    days = (time.time() - ts) / 86400
    if days < 60:
        return f"{int(days)}d"
    if days < 730:
        return f"{int(days / 30)}mo"
    return f"{days / 365:.1f}y"


class _Citer:
    """Assigns stable [n] numbers to citation ids in order of first use; unknown ids are dropped."""

    def __init__(self, sources: dict[str, SourceRef]):
        self.sources = sources
        self.order: list[str] = []

    def __call__(self, ids: list[str]) -> str:
        refs = []
        for raw in ids:
            cid = raw.strip().strip("[]").lower()
            if cid not in self.sources:
                continue
            if cid not in self.order:
                self.order.append(cid)
            n = self.order.index(cid) + 1
            refs.append(f"[[{n}]]({self.sources[cid].permalink})")
        return (" " + "".join(refs)) if refs else ""


def _points(title: str, pts: list[CitedPoint], cite: _Citer, numbered: bool = False) -> list[str]:
    if not pts:
        return []
    lines = [f"## {title}", ""]
    for i, p in enumerate(pts, start=1):
        bullet = f"{i}." if numbered else "-"
        lines.append(f"{bullet} {p.text}{cite(p.cite_ids)}")
    return lines + [""]


def render_markdown(result: ResearchResult) -> str:
    if result.mode == "lite":
        lines = [f"> **Lite mode** — {result.notes[0] if result.notes else ''}", "", result.lite_markdown or ""]
        if result.lite_sources:
            lines += ["", "## Threads surfaced by search", ""]
            lines += [f"- [{c.title or c.url}]({c.url})" + (f" — r/{c.subreddit}" if c.subreddit else "")
                      for c in result.lite_sources[:15]]
        return "\n".join(lines).strip() + "\n"

    a = result.answer
    assert a is not None
    cite = _Citer(result.sources)
    lines = ["## TL;DR", "", a.tldr, ""]

    if a.recommendations:
        lines += ["## Recommendations", ""]
        for i, r in enumerate(a.recommendations, start=1):
            sentiment = r.sentiment.replace("_", " ")
            lines.append(f"### {i}. {r.name}{cite(r.cite_ids)}")
            lines.append(f"*~{r.mentions} mention{'s' if r.mentions != 1 else ''} · {sentiment}*")
            lines.append("")
            lines.append(r.summary)
            if r.pros:
                lines.append("")
                lines += [f"- 👍 {p}" for p in r.pros]
            if r.cons:
                lines += [f"- 👎 {c}" for c in r.cons]
            lines.append("")

    lines += _points("Steps", a.steps, cite, numbered=True)
    lines += _points("Hard-won insights", a.key_insights, cite)
    lines += _points("Dissent & caveats", a.dissent, cite)

    lines += [f"**Confidence:** {a.confidence} — {a.confidence_reason}", ""]
    lines.append(f"*Read {result.threads_read} threads out of {result.candidates_considered} candidates.*")

    if cite.order:
        lines += ["", "## Sources", ""]
        stale = 0
        for n, cid in enumerate(cite.order, start=1):
            s = result.sources[cid]
            if s.created_utc and (time.time() - s.created_utc) / 86400 > STALE_DAYS:
                stale += 1
            who = f"u/{s.author}" + (" (OP)" if s.kind == "post" else "")
            lines.append(f"{n}. [{who}, {s.score} pts, {_age(s.created_utc)} ago — r/{s.subreddit}: "
                         f"“{s.thread_title}”]({s.permalink})")
        if result.recency_matters and stale:
            lines += ["", f"> ⚠️ {stale} cited source(s) are over 2 years old; this topic changes fast."]
    for note in result.notes:
        lines += ["", f"> {note}"]
    return "\n".join(lines).strip() + "\n"


def result_to_json(result: ResearchResult) -> dict[str, Any]:
    """JSON form with only the sources actually cited, keyed by citation id."""
    data = result.model_dump(exclude={"sources"})
    if result.answer:
        used: set[str] = set()
        a = result.answer
        for group in (a.recommendations, a.steps, a.key_insights, a.dissent):
            for item in group:
                used.update(i.strip("[]").lower() for i in item.cite_ids)
        data["sources"] = {k: v.model_dump() for k, v in result.sources.items() if k in used}
    return data


def render_candidates(cands: list[Candidate]) -> str:
    if not cands:
        return "No threads found."
    lines = []
    for i, c in enumerate(cands, start=1):
        meta = []
        if c.subreddit:
            meta.append(f"r/{c.subreddit}")
        if c.score is not None:
            meta.append(f"{c.score} pts")
        if c.num_comments is not None:
            meta.append(f"{c.num_comments} comments")
        if c.created_utc:
            meta.append(f"{_age(c.created_utc)} ago")
        lines.append(f"{i}. [{c.title or c.url}]({c.url})" + (f" — {' · '.join(meta)}" if meta else ""))
        if c.snippet and c.sources == ["reddit"]:
            snippet = " ".join(c.snippet.split())[:200]
            lines.append(f"   > {snippet}")
    return "\n".join(lines) + "\n"


def render_thread(thread: Thread, max_comments: int = 50) -> str:
    p = thread.post
    lines = [
        f"# {p.title}",
        f"*r/{p.subreddit} · u/{p.author} · {p.score} pts · {p.num_comments} comments · {_age(p.created_utc)} ago*",
        f"<{p.permalink}>",
        "",
    ]
    if p.selftext.strip():
        lines += [p.selftext.strip(), ""]
    lines += ["---", ""]
    for c in thread.comments[:max_comments]:
        indent = "  " * c.depth
        body = " ".join(c.body.split())
        lines.append(f"{indent}- **u/{c.author}** ({c.score} pts): {body}")
    if len(thread.comments) > max_comments:
        lines.append(f"\n*…{len(thread.comments) - max_comments} more comments omitted*")
    return "\n".join(lines) + "\n"
