"""Shared builders for fake Reddit API payloads and a fake Claude."""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

from neckbeard.models import Answer, Candidate, CitedPoint, QueryPlan, Recommendation

NOW = time.time()


def post_data(pid: str, title: str = "Best shed floor framing?", sub: str = "sheds", **kw: Any) -> dict[str, Any]:
    return {
        "id": pid, "subreddit": sub, "title": title, "selftext": kw.get("selftext", "Building a 10x12 shed."),
        "author": kw.get("author", "op_user"), "score": kw.get("score", 120), "num_comments": kw.get("num_comments", 40),
        "created_utc": kw.get("created_utc", NOW - 86400 * 30), "permalink": f"/r/{sub}/comments/{pid}/slug/",
        "url": f"https://www.reddit.com/r/{sub}/comments/{pid}/slug/",
        "over_18": kw.get("over_18", False), "quarantine": kw.get("quarantine", False),
    }


def comment(cid: str, body: str, score: int = 10, author: str = "someone", replies: list | None = None,
            **kw: Any) -> dict[str, Any]:
    return {
        "kind": "t1",
        "data": {
            "id": cid, "body": body, "score": score, "author": author, "created_utc": NOW - 86400 * 20,
            "permalink": f"/r/sheds/comments/abc123/slug/{cid}/", "stickied": kw.get("stickied", False),
            "replies": {"kind": "Listing", "data": {"children": replies}} if replies else "",
        },
    }


def thread_payload(pid: str, comments: list[dict[str, Any]], **post_kw: Any) -> list[dict[str, Any]]:
    return [
        {"kind": "Listing", "data": {"children": [{"kind": "t3", "data": post_data(pid, **post_kw)}]}},
        {"kind": "Listing", "data": {"children": comments}},
    ]


def listing(posts: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": "Listing", "data": {"children": [{"kind": "t3", "data": p} for p in posts]}}


SAMPLE_COMMENTS = [
    comment("c_top", "Use pressure-treated 2x6 joists 16in on center on concrete blocks.", score=300, replies=[
        comment("c_r1", "Agree, and add a rim joist.", score=50),
        comment("c_r2", "Gravel pad first!", score=40),
        comment("c_r3", "Hurricane ties too.", score=30),
        comment("c_r4", "Fourth reply gets dropped by the cap.", score=20),
        comment("c_low", "low score reply", score=1),
    ]),
    comment("c_del", "[deleted]", score=5),
    comment("c_bot", "Please read the rules.", author="AutoModerator", score=1),
    comment("c_sticky", "Mod note", stickied=True),
    comment("c_two", "Skids on gravel are simplest for small sheds.", score=150),
]


class FakeReddit:
    """httpx.MockTransport handler emulating the subset of the Reddit API we use."""

    def __init__(self, threads: dict[str, list[dict[str, Any]]], search_posts: list[dict[str, Any]]):
        self.threads = threads
        self.search_posts = search_posts
        self.calls: list[str] = []
        self.search_params: list[dict[str, str]] = []
        self.token_calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if path == "/api/v1/access_token":
            self.token_calls += 1
            return httpx.Response(200, json={"access_token": f"tok{self.token_calls}", "expires_in": 3600})
        headers = {"x-ratelimit-remaining": "99", "x-ratelimit-reset": "300"}
        if path.endswith("/search"):
            self.search_params.append(dict(request.url.params))
            return httpx.Response(200, json=listing(self.search_posts), headers=headers)
        if path == "/api/info":
            ids = [i.removeprefix("t3_") for i in request.url.params["id"].split(",")]
            posts = [self.threads[i][0]["data"]["children"][0]["data"] for i in ids if i in self.threads]
            return httpx.Response(200, json=listing(posts), headers=headers)
        if path.startswith("/comments/"):
            pid = path.split("/")[2]
            if pid in self.threads:
                return httpx.Response(200, json=self.threads[pid], headers=headers)
            return httpx.Response(404, json={"error": 404})
        if path.startswith("/r/") and path.endswith("/about"):
            return httpx.Response(200, json={"data": {"display_name": "AskReddit"}}, headers=headers)
        return httpx.Response(404)


class FakeSerper:
    """Stands in for neckbeard.serper.SerperClient; returns canned candidates per call."""

    def __init__(self, candidates: list[Candidate] | None = None, per_call: list[list[Candidate]] | None = None):
        self.candidates = candidates or []
        self.per_call = per_call  # if set, the n-th search call returns per_call[n] (or [] beyond)
        self.calls: list[dict[str, Any]] = []

    async def search(self, query: str, *, subreddit: str | None = None, time_filter: str = "all",
                     num: int = 10) -> list[Candidate]:
        self.calls.append({"query": query, "subreddit": subreddit, "time_filter": time_filter})
        if self.per_call is not None:
            n = len(self.calls) - 1
            return [c.model_copy() for c in self.per_call[n]] if n < len(self.per_call) else []
        return [c.model_copy() for c in self.candidates]


def google(pid: str, title: str = "t", sub: str = "sheds") -> Candidate:
    return Candidate(id=pid, title=title, subreddit=sub, url=f"https://www.reddit.com/r/{sub}/comments/{pid}/x/",
                     sources=["google"])


class FakeClaude:
    """Stands in for neckbeard.llm.Claude; records calls and returns canned structured outputs."""

    def __init__(self) -> None:
        self.synth_inputs: list[str] = []
        self.calls: list[str] = []

    async def plan(self, question: str, subreddits: list[str] | None = None) -> QueryPlan:
        self.calls.append("plan")
        return QueryPlan(restated_question=question, search_queries=["shed floor framing", "shed foundation"],
                         subreddits=["sheds", "DIY"], recency_matters=False, answer_shape="how_to")

    async def triage(self, question: str, candidates: list[Candidate], n: int) -> list[str]:
        self.calls.append("triage")
        return [c.id for c in candidates][:n]

    async def synthesize(self, question: str, plan: QueryPlan, threads_text: str) -> Answer:
        self.calls.append("synthesize")
        self.synth_inputs.append(threads_text)
        return Answer(
            tldr="Use PT 2x6 joists on blocks or skids on gravel.",
            recommendations=[Recommendation(name="Skids on gravel", summary="Simplest.", pros=["cheap"], cons=["less level"],
                                            mentions=3, sentiment="positive", cite_ids=["c5", "[c1]", "c999"])],
            steps=[CitedPoint(text="Lay a gravel pad.", cite_ids=["c3"])],
            key_insights=[CitedPoint(text="Add hurricane ties.", cite_ids=["c4"])],
            dissent=[], confidence="medium", confidence_reason="Two threads agree.", follow_up_queries=[],
        )


@pytest.fixture
def sample_threads() -> dict[str, list[dict[str, Any]]]:
    return {
        "abc123": thread_payload("abc123", SAMPLE_COMMENTS),
        "def456": thread_payload("def456", [comment("d1", "Blocks are fine.", score=12)], title="Shed foundation help"),
    }
