"""Small in-process sliding-window rate limiter for authentication endpoints.

Per-process only. A multi-instance deployment must replace this with a shared store
(e.g. Redis); the interface is kept deliberately small for that reason.
"""
import time
from collections import defaultdict, deque
from threading import Lock

from app.core.errors import TooManyRequests


class RateLimiter:
    def __init__(self, limit: int, window_seconds: int):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def hit(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                raise TooManyRequests("Too many attempts; try again shortly")
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


login_limiter = RateLimiter(limit=10, window_seconds=60)
register_limiter = RateLimiter(limit=5, window_seconds=300)
pin_limiter = RateLimiter(limit=20, window_seconds=60)
invite_lookup_limiter = RateLimiter(limit=30, window_seconds=60)
feedback_limiter = RateLimiter(limit=10, window_seconds=600)
