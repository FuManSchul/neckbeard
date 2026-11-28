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
    """Numbers citations [n] in order of first display and drops unknown (hallucinated) ids.

    Each point shows at most `max_shown` citations, highest-scored first, then "+N more". Hidden citations get
    no number and don't appear in Sources; the JSON output keeps all of them.
    """

    def __init__(self, sources: dict[str, SourceRef], max_shown: int = 3):
        self.sources = sources
        self.max_shown = max_shown
        self.order: list[str] = []

    def __call__(self, ids: list[str]) -> str:
        valid = list(dict.fromkeys(cid for cid in (raw.strip().strip("[]").lower() for raw in ids)
                                   if cid in self.sources))
        if not valid:
            return ""
        shown = sorted(valid, key=lambda cid: -self.sources[cid].score)[: self.max_shown]
        shown.sort(key=lambda cid: valid.index(cid))  # keep the model's order among the ones shown
        refs = []
        for cid in shown:
            if cid not in self.order:
                self.order.append(cid)
            refs.append(f"[[{self.order.index(cid) + 1}]]({self.sources[cid].permalink})")
        more = len(valid) - len(shown)
        return " " + "".join(refs) + (f" *+{more} more*" if more else "")


def _points(title: str, pts: list[CitedPoint], cite: _Citer, numbered: bool = False) -> list[str]:
    if not pts:
        return []
    lines = [f"## {title}", ""]
    for i, p in enumerate(pts, start=1):
        bullet = f"{i}." if numbered else "-"
        lines.append(f"{bullet} {p.text}{cite(p.cite_ids)}")
    return lines + [""]


def _sources_by_thread(cite: _Citer) -> list[str]:
    """One entry per thread (ordered by first citation), listing the cited post/comments with their numbers."""
    threads: dict[str, list[tuple[int, SourceRef]]] = {}
    for n, cid in enumerate(cite.order, start=1):
        s = cite.sources[cid]
        threads.setdefault(s.thread_url or s.permalink, []).append((n, s))
    lines = []
    for i, refs in enumerate(threads.values(), start=1):
        t = refs[0][1]
        lines.append(f"{i}. [“{t.thread_title.strip()}”]({t.thread_url or t.permalink}) — "
                     f"r/{t.subreddit} · {_age(t.thread_created_utc or t.created_utc)} ago")
        cited = " · ".join(f"[[{n}]]({s.permalink}) u/{s.author}{' (OP)' if s.kind == 'post' else ''} {s.score} pts"
                           for n, s in refs)
        lines.append(f"   - {cited}")
    return lines


def render_markdown(result: ResearchResult) -> str:
    a = result.answer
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
        lines += _sources_by_thread(cite)
        if result.recency_matters:
            stale = {s.thread_url for s in (result.sources[c] for c in cite.order)
                     if s.thread_created_utc and (time.time() - s.thread_created_utc) / 86400 > STALE_DAYS}
            if stale:
                lines += ["", f"> ⚠️ {len(stale)} cited thread(s) are over 2 years old; this topic changes fast."]
    for note in result.notes:
        lines += ["", f"> {note}"]
    return "\n".join(lines).strip() + "\n"


def result_to_json(result: ResearchResult) -> dict[str, Any]:
    """JSON form with only the sources actually cited, keyed by citation id."""
    data = result.model_dump(exclude={"sources"})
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
        if c.snippet:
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
    if thread.source == "arctic":
        lines += ["> Read from the Arctic Shift archive (a third-party copy of Reddit); recent scores may lag.", ""]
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
