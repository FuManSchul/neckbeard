"""Routes reads to the official Reddit API when it's configured, and to the Arctic Shift archive otherwise."""

from __future__ import annotations

import logging
from typing import Any

from .archive import ArcticShiftClient
from .models import Post, Thread
from .reddit import RedditClient, RedditError, RedditNotConfigured, ThreadNotAllowed, TimeFilter

log = logging.getLogger(__name__)


class RedditReader:
    """Same read interface as RedditClient, backed by the official API and/or the Arctic Shift archive.

    - Official API configured: it is used for everything; if a thread fetch fails, the archive is tried next.
    - Not configured: the archive serves searches (one subreddit at a time), metadata lookups and threads.
    """

    def __init__(self, official: RedditClient | None, archive: ArcticShiftClient | None):
        self.official = official if official and official.configured else None
        self.archive = archive
        self._owned = [c for c in (official, archive) if c is not None]

    @property
    def configured(self) -> bool:
        return bool(self.official or self.archive)

    @property
    def backend(self) -> str:
        if self.official:
            return "reddit+arctic" if self.archive else "reddit"
        return "arctic" if self.archive else "none"

    def _require(self) -> RedditClient | ArcticShiftClient:
        src = self.official or self.archive
        if src is None:
            raise RedditNotConfigured("No Reddit data source: configure Reddit API credentials or enable the "
                                      "Arctic Shift archive (NECKBEARD_ARCHIVE=true).")
        return src

    async def search(self, query: str, *, subreddit: str | None = None, time_filter: TimeFilter = "all",
                     limit: int = 25, allow_nsfw: bool = False, **kw: Any) -> list[Post]:
        return await self._require().search(query, subreddit=subreddit, time_filter=time_filter, limit=limit,
                                            allow_nsfw=allow_nsfw, **kw)

    async def info(self, post_ids: list[str]) -> list[Post]:
        return await self._require().info(post_ids)

    async def get_thread(self, url_or_id: str, *, char_budget: int = 24_000, comment_limit: int = 200,
                         allow_nsfw: bool = False) -> Thread:
        kwargs = {"char_budget": char_budget, "comment_limit": comment_limit, "allow_nsfw": allow_nsfw}
        if self.official:
            try:
                return await self.official.get_thread(url_or_id, **kwargs)
            except ThreadNotAllowed:
                raise
            except RedditError as e:
                if not self.archive:
                    raise
                log.info("Reddit API thread fetch failed (%s); trying the Arctic Shift archive", e)
        return await self._require_archive_or_raise().get_thread(url_or_id, **kwargs)

    def _require_archive_or_raise(self) -> ArcticShiftClient:
        if self.archive is None:
            raise RedditNotConfigured("Reddit API credentials are not configured and the Arctic Shift archive is "
                                      "disabled (NECKBEARD_ARCHIVE=false).")
        return self.archive

    async def aclose(self) -> None:
        for src in self._owned:
            await src.aclose()

    async def __aenter__(self) -> RedditReader:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()
