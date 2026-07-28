"""Sliding Window Counter rate limiter.

Uses the *weighted-average-of-two-windows* approximation to simulate
a sliding window without storing individual timestamps.

For each client, two fixed windows are tracked — the *current* window
and the *previous* window — each holding only a single integer counter.
The effective count is:

    estimated = prev_count × (1 − elapsed_ratio) + curr_count

where ``elapsed_ratio = (now − current_window_start) / window_size``.

**Why O(1) memory**: regardless of how many requests a client sends,
we store exactly two integers per client (plus the window timestamps).
Compare this to ``SlidingWindowLogLimiter`` which stores O(n) timestamps
per client, where n = number of requests in the window.

**Accuracy**: the weighted approximation is slightly less precise than
the log-based approach — it can over- or under-count by a small margin
near window boundaries.  In practice this is negligible for most APIs.
"""

from __future__ import annotations

import threading
import time

from app.limiter.base import RateLimiter, RateLimitResult


class SlidingWindowCounterLimiter(RateLimiter):
    """Rate limiter using the Sliding Window Counter algorithm.

    Thread-safety
    -------------
    A single ``threading.Lock`` protects all state.  Same tradeoff as
    the other in-memory limiters — will be replaced by Redis atomicity
    in Module 2.
    """

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        # key → {window_start: count, ...}  (at most 2 entries per key)
        self._windows: dict[str, dict[float, int]] = {}
        self._lock = threading.Lock()

    def _get_window_start(self, now: float) -> float:
        """Return the start timestamp of the fixed window containing *now*."""
        return now - (now % self._window_seconds)

    async def is_allowed(self, key: str) -> RateLimitResult:
        now = time.time()
        curr_window = self._get_window_start(now)
        prev_window = curr_window - self._window_seconds

        elapsed_in_window = now - curr_window
        weight = 1.0 - (elapsed_in_window / self._window_seconds)

        with self._lock:
            windows = self._windows.get(key)
            if windows is None:
                windows = {}
                self._windows[key] = windows

            prev_count = windows.get(prev_window, 0)
            curr_count = windows.get(curr_window, 0)

            # Weighted estimate of requests in the sliding window
            estimated = prev_count * weight + curr_count

            if estimated < self._max_requests:
                windows[curr_window] = curr_count + 1
                # Prune stale windows (keep only current and previous)
                stale = [w for w in windows if w < prev_window]
                for w in stale:
                    del windows[w]

                remaining = self._max_requests - int(estimated) - 1
                return RateLimitResult(
                    allowed=True,
                    remaining=max(remaining, 0),
                    retry_after_seconds=None,
                    limit=self._max_requests,
                )

            # Denied
            retry_after = (curr_window + self._window_seconds) - now
            return RateLimitResult(
                allowed=False,
                remaining=0,
                retry_after_seconds=round(retry_after, 3),
                limit=self._max_requests,
            )
