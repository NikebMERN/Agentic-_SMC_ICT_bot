"""Simple per-user in-memory rate limiter."""
from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from threading import Lock


class RateLimiter:
    def __init__(self, max_per_hour: int = 20):
        self.max_per_hour = max_per_hour
        self._hits: dict[int, deque[datetime]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, telegram_id: int, now: datetime | None = None) -> tuple[bool, str | None]:
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        cutoff = now - timedelta(hours=1)
        with self._lock:
            q = self._hits[telegram_id]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_per_hour:
                return False, f"Rate limit: max {self.max_per_hour} requests per hour. Try later."
            q.append(now)
            return True, None


_limiter: RateLimiter | None = None


def get_rate_limiter(max_per_hour: int | None = None) -> RateLimiter:
    global _limiter
    if _limiter is None:
        from bot.config import get_settings

        _limiter = RateLimiter(max_per_hour or get_settings().rate_limit_per_hour)
    return _limiter
