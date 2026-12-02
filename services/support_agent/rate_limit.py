"""In-process limit for the endpoint that calls the model."""

from __future__ import annotations

import os
import threading
import time


class QueryLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, list[float]] = {}

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def allow(self, key: str) -> bool:
        limit = int(os.environ.get("AGENT_QUERY_RATE_LIMIT", "30"))
        window = float(os.environ.get("AGENT_QUERY_RATE_WINDOW_SECONDS", "60"))
        now = time.monotonic()
        with self._lock:
            recent = [stamp for stamp in self._hits.get(key, []) if now - stamp < window]
            if len(recent) >= limit:
                self._hits[key] = recent
                return False
            recent.append(now)
            self._hits[key] = recent
            return True


query_limiter = QueryLimiter()
