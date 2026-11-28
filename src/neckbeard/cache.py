"""Tiny SQLite key/value cache with per-entry TTL."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any


class Cache:
    def __init__(self, path: Path | None, enabled: bool = True):
        self.enabled = enabled and path is not None
        self._db: sqlite3.Connection | None = None
        if self.enabled:
            assert path is not None
            path.parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(path, check_same_thread=False)
            self._db.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL, expires REAL NOT NULL)")
            self._db.commit()

    def get(self, key: str) -> Any | None:
        if not self._db:
            return None
        row = self._db.execute("SELECT v, expires FROM kv WHERE k = ?", (key,)).fetchone()
        if not row:
            return None
        if row[1] < time.time():
            self._db.execute("DELETE FROM kv WHERE k = ?", (key,))
            self._db.commit()
            return None
        return json.loads(row[0])

    def set(self, key: str, value: Any, ttl_seconds: float) -> None:
        if not self._db:
            return
        self._db.execute(
            "INSERT OR REPLACE INTO kv (k, v, expires) VALUES (?, ?, ?)",
            (key, json.dumps(value), time.time() + ttl_seconds),
        )
        self._db.commit()

    def close(self) -> None:
        if self._db:
            self._db.close()
            self._db = None
