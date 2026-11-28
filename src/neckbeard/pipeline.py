"""The research pipeline: plan → discover → triage → fetch → synthesize (→ one follow-up round on deep)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from .llm import Claude, format_thread
from .models import Answer, Candidate, QueryPlan, ResearchResult, SourceRef, Thread
from .reader import RedditReader
from .reddit import RedditError, TimeFilter, is_allowed, post_to_candidate
from .serper import SerperClient

log = logging.getLogger(__name__)

Depth = Literal["quick", "normal", "deep"]


@dataclass(frozen=True)
class DepthProfile:
    threads: int
    web_searches: int
    reddit_subs: int
    chars_per_thread: int


DEPTHS: dict[str, DepthProfile] = {
    "quick": DepthProfile(threads=4, web_searches=3, reddit_subs=2, chars_per_thread=16_000),
    "normal": DepthProfile(threads=8, web_searches=5, reddit_subs=3, chars_per_thread=24_000),
    "deep": DepthProfile(threads=15, web_searches=6, reddit_subs=5, chars_per_thread=24_000),
}

Progress = Callable[[str], None]


def _noop(_: str) -> None:
    pass


def merge_candidates(*groups: list[Candidate]) -> list[Candidate]:
    """Dedupe by post id, merging metadata; candidates found by more sources sort first."""
    merged: dict[str, Candidate] = {}
    for group in groups:
        for c in group:
            if c.id not in merged:
                merged[c.id] = c.model_copy(deep=True)
                continue
            m = merged[c.id]
            m.sources = sorted(set(m.sources) | set(c.sources))
            for field in ("score", "num_comments", "created_utc", "over_18"):
                if getattr(m, field) is None and getattr(c, field) is not None:
                    setattr(m, field, getattr(c, field))
            if not m.subreddit and c.subreddit:
                m.subreddit = c.subreddit
            if len(c.snippet) > len(m.snippet):
                m.snippet = c.snippet
    return sorted(merged.values(), key=lambda c: (-len(c.sources), -(c.num_comments or 0)))


class ResearchError(RuntimeError):
    """The pipeline couldn't find or read any threads; the message says why and what to do."""


class Researcher:
    def __init__(self, claude: Claude, reddit: RedditReader, serper: SerperClient | None = None):
        self.claude = claude
        self.reddit = reddit
        self.serper = serper

    # ------------------------------------------------------------------ discovery

    async def _google_search(self, plan: QueryPlan, prof: DepthProfile, time_filter: TimeFilter,
                             user_subs: list[str]) -> list[Candidate]:
        """Google results via Serper: the main discovery source (Reddit blocks most other indexes)."""
        if self.serper is None:
            return []
        jobs = [self.serper.search(q, time_filter=time_filter) for q in plan.search_queries[: prof.web_searches]]
        # Subreddits the user asked for get a restricted search each, so they're actually covered.
        jobs += [self.serper.search(plan.search_queries[0], subreddit=s, time_filter=time_filter) for s in user_subs]
        return self._collect(await asyncio.gather(*jobs, return_exceptions=True), "google")

    async def _native_search(self, plan: QueryPlan, prof: DepthProfile, time_filter: TimeFilter,
                             user_subs: list[str], allow_nsfw: bool) -> list[Candidate]:
        """Reddit API search when configured. Otherwise the archive's keyword search, but only when there's no
        Serper key: it is per-subreddit, date-ordered and heavily throttled, so it's a last resort."""
        subs = list(dict.fromkeys(user_subs + plan.subreddits))[: prof.reddit_subs + len(user_subs)]
        if self.reddit.official is not None:
            src = self.reddit.official
            jobs = [src.search(q, time_filter=time_filter, limit=15, allow_nsfw=allow_nsfw)
                    for q in plan.search_queries[:3]]
        elif self.reddit.archive is not None and self.serper is None:
            src = self.reddit.archive
            jobs = []
        else:
            return []
        jobs += [src.search(plan.search_queries[0], subreddit=s, time_filter=time_filter, limit=10,
                            allow_nsfw=allow_nsfw) for s in subs]
        results = await asyncio.gather(*jobs, return_exceptions=True)
        return self._collect([[post_to_candidate(p) for p in r] if isinstance(r, list) else r for r in results],
                             "reddit")

    @staticmethod
    def _collect(results: list, name: str) -> list[Candidate]:  # type: ignore[type-arg]
        out: list[Candidate] = []
        for r in results:
            if isinstance(r, BaseException):
                log.warning("%s search failed: %s", name, r)
            else:
                out += r
        return out

    async def _enrich(self, candidates: list[Candidate], allow_nsfw: bool) -> list[Candidate]:
        """Fill in score/comment counts/NSFW flags for search-only candidates; drop NSFW/quarantined ones."""
        missing = [c.id for c in candidates if c.num_comments is None]
        if not missing or not self.reddit.configured:
            return candidates
        try:
            posts = {p.id: p for p in await self.reddit.info(missing)}
        except RedditError as e:
            log.info("enrich failed: %s", e)
            return candidates
        kept = []
        for c in candidates:
            p = posts.get(c.id)
            if p and not is_allowed(p, allow_nsfw):
                continue
            kept.append(c)
            if p:
                c.score, c.num_comments, c.created_utc, c.over_18 = p.score, p.num_comments, p.created_utc, p.over_18
                c.subreddit = c.subreddit or p.subreddit
                c.title = p.title or c.title
                c.snippet = p.selftext[:400] or c.snippet
        return kept

    async def discover(self, plan: QueryPlan, prof: DepthProfile, time_filter: TimeFilter,
                       subreddits: list[str], seen: set[str], allow_nsfw: bool = False) -> list[Candidate]:
        google, native = await asyncio.gather(
            self._google_search(plan, prof, time_filter, subreddits),
            self._native_search(plan, prof, time_filter, subreddits, allow_nsfw),
        )
        merged = [c for c in merge_candidates(google, native) if c.id not in seen]
        merged = await self._enrich(merged, allow_nsfw)
        # Drop threads with no discussion at all; they can't tell us anything.
        return [c for c in merged if c.num_comments is None or c.num_comments > 0]

    async def fetch(self, ids: list[str], prof: DepthProfile, allow_nsfw: bool = False) -> list[Thread]:
        results = await asyncio.gather(
            *(self.reddit.get_thread(i, char_budget=prof.chars_per_thread, allow_nsfw=allow_nsfw) for i in ids),
            return_exceptions=True,
        )
        threads = []
        for i, r in zip(ids, results):
            if isinstance(r, BaseException):
                log.warning("failed to fetch thread %s: %s", i, r)
            else:
                threads.append(r)
        return threads

    def _no_threads_found(self) -> ResearchError:
        if self.serper is None:
            return ResearchError(
                "No Reddit threads found. neckbeard finds threads through Google via Serper, and SERPER_API_KEY "
                "isn't set, so only the Arctic Shift archive's keyword search was tried (it is often throttled). "
                "Get a free key at https://serper.dev and set SERPER_API_KEY.")
        return ResearchError("No Reddit threads matched. Try rephrasing the question, or widen --time.")

    # ------------------------------------------------------------------ main entry

    async def research(
        self,
        question: str,
        *,
        depth: Depth = "normal",
        subreddits: list[str] | None = None,
        time_filter: TimeFilter = "all",
        allow_nsfw: bool = False,
        progress: Progress = _noop,
    ) -> ResearchResult:
        subreddits = [s.removeprefix("r/") for s in (subreddits or [])]
        if not self.reddit.configured:
            raise ResearchError("No way to read Reddit threads: the Arctic Shift archive is disabled "
                                "(NECKBEARD_ARCHIVE=false) and no Reddit API credentials are set.")

        prof = DEPTHS[depth]
        progress("Planning searches")
        plan = await self.claude.plan(question, subreddits)
        progress(f"Searching Reddit ({len(plan.search_queries)} queries, subs: {', '.join(plan.subreddits[:5])})")

        threads: list[Thread] = []
        seen: set[str] = set()
        considered = 0
        rounds = 2 if depth == "deep" else 1
        answer: Answer | None = None
        sources: dict[str, SourceRef] = {}
        text_blocks: list[str] = []

        for rnd in range(rounds):
            candidates = await self.discover(plan, prof, time_filter, subreddits, seen, allow_nsfw)
            considered += len(candidates)
            if not candidates:
                if rnd == 0:
                    raise self._no_threads_found()
                break
            budget = prof.threads if rnd == 0 else max(3, prof.threads // 2)
            progress(f"Triaging {len(candidates)} candidate threads")
            picked = await self.claude.triage(question, candidates, budget)
            seen.update(c.id for c in candidates)
            progress(f"Reading {len(picked)} threads")
            new_threads = await self.fetch(picked, prof, allow_nsfw)
            for t in new_threads:
                text_blocks.append(self._register_thread(t, len(threads) + 1, sources))
                threads.append(t)
            if not threads:
                raise ResearchError(f"Found {len(candidates)} candidate threads but couldn't read any of them "
                                    "(the Arctic Shift archive may be down or missing them). Retry in a minute.")

            progress(f"Synthesizing answer from {len(threads)} threads")
            answer = await self.claude.synthesize(question, plan, "\n\n".join(text_blocks))
            if rnd + 1 < rounds and answer.follow_up_queries:
                progress("Filling coverage gaps with follow-up searches")
                plan = plan.model_copy(update={"search_queries": answer.follow_up_queries[:4]})
            else:
                break

        assert answer is not None
        notes = []
        archived = sum(1 for t in threads if t.source == "arctic")
        if archived:
            notes.append(f"{archived} of {len(threads)} threads were read from the Arctic Shift archive, a "
                         "third-party copy of Reddit; scores on recent posts may lag.")
        return ResearchResult(
            question=question,
            depth=depth,
            answer=answer,
            sources=sources,
            recency_matters=plan.recency_matters,
            threads_read=len(threads),
            candidates_considered=considered,
            notes=notes,
        )

    @staticmethod
    def _register_thread(reddit_thread: Thread, n: int, sources: dict[str, SourceRef]) -> str:
        p = reddit_thread.post
        post_cite = f"p{n}"
        thread = {"thread_title": p.title, "thread_url": p.permalink, "thread_created_utc": p.created_utc,
                  "subreddit": p.subreddit}
        sources[post_cite] = SourceRef(cite_id=post_cite, kind="post", permalink=p.permalink, author=p.author,
                                       score=p.score, created_utc=p.created_utc, **thread)
        comment_cites = []
        base = sum(1 for s in sources.values() if s.kind == "comment")
        for i, c in enumerate(reddit_thread.comments, start=1):
            cid = f"c{base + i}"
            comment_cites.append(cid)
            sources[cid] = SourceRef(cite_id=cid, kind="comment", permalink=c.permalink, author=c.author,
                                     score=c.score, created_utc=c.created_utc, **thread)
        return format_thread(reddit_thread, post_cite, comment_cites)
