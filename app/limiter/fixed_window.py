"""Fixed Window rate limiter.

Divides time into fixed-size windows (e.g. per-minute) and counts
requests in each window.  The counter resets at every window boundary.

**Trade-off**: simple and O(1) memory per client, but vulnerable to
the "boundary burst" problem — a client can make ``2 × limit`` requests
in a short period by clustering them at the end of one window and the
start of the next.  The ``SlidingWindowLogLimiter`` exists specifically
to close this gap (see its docstring for the comparison).
"""

from __future__ import annotations

import threading
import time

from app.limiter.base import RateLimiter, RateLimitResult


class FixedWindowLimiter(RateLimiter):
    """Rate limiter using the Fixed Window algorithm.

    State is stored in an in-memory dict keyed by client id, mapping to
    ``(window_start_timestamp, count)``.

    Thread-safety
    -------------
    A single ``threading.Lock`` protects all state.  This is simple but
    creates contention under high concurrency — every key blocks every
    other key.  A per-key lock would reduce contention at the cost of
    more memory and complexity.  In Module 2 this will be replaced by
    Redis atomicity (Lua scripts), eliminating Python-side locks entirely.
    """

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        # key → (window_start, count)
        self._buckets: dict[str, tuple[float, int]] = {}
        self._lock = threading.Lock()

    async def is_allowed(self, key: str) -> RateLimitResult:
        now = time.time()
        window_start = now - (now % self._window_seconds)
        window_end = window_start + self._window_seconds

        with self._lock:
            entry = self._buckets.get(key)

            if entry is None or entry[0] != window_start:
                # First request in this window (or previous window expired)
                self._buckets[key] = (window_start, 1)
                return RateLimitResult(
                    allowed=True,
                    remaining=self._max_requests - 1,
                    retry_after_seconds=None,
                    limit=self._max_requests,
                )

            current_count = entry[1]

            if current_count < self._max_requests:
                self._buckets[key] = (window_start, current_count + 1)
                return RateLimitResult(
                    allowed=True,
                    remaining=self._max_requests - current_count - 1,
                    retry_after_seconds=None,
                    limit=self._max_requests,
                )

            # Denied — tell the client how long to wait
            retry_after = window_end - now
            return RateLimitResult(
                allowed=False,
                remaining=0,
                retry_after_seconds=round(retry_after, 3),
                limit=self._max_requests,
            )
