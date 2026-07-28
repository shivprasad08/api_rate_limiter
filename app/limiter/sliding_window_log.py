"""Sliding Window Log rate limiter.

Stores the *exact timestamp* of every request in a per-client deque and
evicts entries older than the window on each check.  The current count
is simply ``len(deque)``.

**Trade-off — memory vs. accuracy**:
This is the most accurate algorithm — it never allows more than ``limit``
requests in any rolling window of ``window_seconds``, even across window
boundaries.  But the cost is O(n) memory *per client*, where n is the
number of requests within the window.  For a limit of 1 000 req/min
across 100 000 clients, that's up to 100 M timestamps in memory.

For the same guarantee at O(1) memory, see ``SlidingWindowCounterLimiter``
(which trades a small accuracy loss for constant space), or use the
``FixedWindowLimiter`` if boundary bursts are acceptable.
"""

from __future__ import annotations

import threading
import time
from collections import deque

from app.limiter.base import RateLimiter, RateLimitResult


class SlidingWindowLogLimiter(RateLimiter):
    """Rate limiter using the Sliding Window Log algorithm.

    Thread-safety
    -------------
    A single ``threading.Lock`` protects the entire ``_logs`` dict.
    Same contention note as FixedWindowLimiter — a per-key lock would
    reduce contention but add complexity.  Will be replaced by Redis
    Sorted Sets + Lua in Module 2.
    """

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        # key → deque of timestamps
        self._logs: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    async def is_allowed(self, key: str) -> RateLimitResult:
        now = time.time()
        cutoff = now - self._window_seconds

        with self._lock:
            log = self._logs.get(key)
            if log is None:
                log = deque()
                self._logs[key] = log

            # Evict expired timestamps from the front of the deque
            while log and log[0] <= cutoff:
                log.popleft()

            current_count = len(log)

            if current_count < self._max_requests:
                log.append(now)
                return RateLimitResult(
                    allowed=True,
                    remaining=self._max_requests - current_count - 1,
                    retry_after_seconds=None,
                    limit=self._max_requests,
                )

            # Denied — the earliest entry tells us when a slot opens
            retry_after = log[0] + self._window_seconds - now
            return RateLimitResult(
                allowed=False,
                remaining=0,
                retry_after_seconds=round(max(retry_after, 0.0), 3),
                limit=self._max_requests,
            )
