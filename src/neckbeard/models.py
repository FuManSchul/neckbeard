"""Data models: Reddit content, LLM structured outputs, and research results."""

from __future__ import annotations

import time
from typing import Literal

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------- Reddit content


class Post(BaseModel):
    id: str
    subreddit: str
    title: str
    selftext: str = ""
    author: str = "[deleted]"
    score: int = 0
    num_comments: int = 0
    created_utc: float = 0.0
    permalink: str = ""  # absolute URL
    url: str = ""  # link target (may equal permalink for self posts)
    over_18: bool = False
    quarantine: bool = False

    @property
    def age_days(self) -> float:
        return (time.time() - self.created_utc) / 86400 if self.created_utc else 0.0


class Comment(BaseModel):
    id: str
    author: str
    body: str
    score: int = 0
    created_utc: float = 0.0
    permalink: str = ""
    depth: int = 0


class Thread(BaseModel):
    post: Post
    comments: list[Comment] = Field(default_factory=list)  # pruned, pre-order (parents before replies)
    source: Literal["reddit", "arctic"] = "reddit"  # official API, or the Arctic Shift archive


class Candidate(BaseModel):
    """A thread that discovery surfaced but that has not been read yet."""

    id: str
    title: str
    subreddit: str = ""
    url: str
    score: int | None = None
    num_comments: int | None = None
    created_utc: float | None = None
    snippet: str = ""
    over_18: bool | None = None  # None = unknown (e.g. web-search-only candidate not yet enriched)
    sources: list[str] = Field(default_factory=list)  # "google", "reddit"


# --------------------------------------------------------------------------- LLM structured outputs

AnswerShape = Literal["recommendation", "how_to", "opinion", "factual"]


class QueryPlan(BaseModel):
    restated_question: str = Field(description="The user's question restated precisely, with implied constraints made explicit.")
    search_queries: list[str] = Field(description="3-6 diverse search queries phrased the way Redditors title posts.")
    subreddits: list[str] = Field(description="3-8 subreddit names (without r/) most likely to discuss this.")
    recency_matters: bool = Field(description="True if answers go stale (tools, products, software, prices).")
    answer_shape: AnswerShape


class TriagePick(BaseModel):
    id: str
    reason: str


class TriageResult(BaseModel):
    selected: list[TriagePick]


class CitedPoint(BaseModel):
    text: str
    cite_ids: list[str] = Field(description="Ids like p1 or c12 from the supplied threads that support this point.")


class Recommendation(BaseModel):
    name: str
    summary: str
    pros: list[str]
    cons: list[str]
    mentions: int = Field(description="Approximate number of distinct commenters recommending it.")
    sentiment: Literal["strongly_positive", "positive", "mixed", "negative"]
    cite_ids: list[str]


class Answer(BaseModel):
    tldr: str = Field(description="2-4 sentence direct answer reflecting the Reddit consensus.")
    recommendations: list[Recommendation] = Field(description="Ranked best-first. Empty if the question isn't a 'which X' question.")
    steps: list[CitedPoint] = Field(description="Ordered steps for how-to questions; otherwise empty.")
    key_insights: list[CitedPoint] = Field(description="Non-obvious tips, gotchas, and hard-won lessons from commenters.")
    dissent: list[CitedPoint] = Field(description="Notable disagreements or minority views worth knowing.")
    confidence: Literal["low", "medium", "high"]
    confidence_reason: str
    follow_up_queries: list[str] = Field(description="Searches that would fill real gaps in coverage; empty if coverage is good.")


# --------------------------------------------------------------------------- Results


class SourceRef(BaseModel):
    cite_id: str
    kind: Literal["post", "comment"]
    permalink: str
    author: str
    score: int
    subreddit: str
    thread_title: str
    created_utc: float = 0.0
    thread_url: str = ""  # the thread's permalink, for grouping sources by thread
    thread_created_utc: float = 0.0


class ResearchResult(BaseModel):
    question: str
    depth: str
    answer: Answer
    sources: dict[str, SourceRef] = Field(default_factory=dict)
    recency_matters: bool = False
    threads_read: int = 0
    candidates_considered: int = 0
    notes: list[str] = Field(default_factory=list)
