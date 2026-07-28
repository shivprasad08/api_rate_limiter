"""Token Bucket rate limiter.

Each client has a bucket with a maximum ``capacity`` (the burst limit)
and a ``refill_rate`` (tokens added per second).  Tokens accumulate
continuously based on elapsed time since the last check, capped at
``capacity``.  Each allowed request consumes one token.

**Trade-off**: allows controlled bursts (up to ``capacity`` at once)
while enforcing an average rate of ``refill_rate`` req/s.  Good for
APIs where occasional spikes are acceptable but a sustained average
must be maintained.
"""

from __future__ import annotations

import threading
import time

from app.limiter.base import RateLimiter, RateLimitResult


class TokenBucketLimiter(RateLimiter):
    """Rate limiter using the Token Bucket algorithm.

    Thread-safety
    -------------
    A single ``threading.Lock`` protects all state.  Per-key locking
    would reduce contention but is more complex; in Module 2 this will
    be replaced by a Redis Hash + Lua script for atomic check-and-update.
    """

    def __init__(self, capacity: int, refill_rate: float) -> None:
        """
        Parameters
        ----------
        capacity:
            Maximum tokens the bucket can hold (burst limit).
        refill_rate:
            Tokens added per second (sustained rate).
        """
        self._capacity = capacity
        self._refill_rate = refill_rate
        # key → (tokens, last_refill_timestamp)
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    async def is_allowed(self, key: str) -> RateLimitResult:
        now = time.time()

        with self._lock:
            entry = self._buckets.get(key)

            if entry is None:
                # First request — start with a full bucket
                tokens = self._capacity - 1.0  # consume one immediately
                self._buckets[key] = (tokens, now)
                return RateLimitResult(
                    allowed=True,
                    remaining=int(tokens),
                    retry_after_seconds=None,
                    limit=self._capacity,
                )

            tokens, last_refill = entry

            # Refill based on elapsed time
            elapsed = now - last_refill
            tokens = min(self._capacity, tokens + elapsed * self._refill_rate)

            if tokens >= 1.0:
                tokens -= 1.0
                self._buckets[key] = (tokens, now)
                return RateLimitResult(
                    allowed=True,
                    remaining=int(tokens),
                    retry_after_seconds=None,
                    limit=self._capacity,
                )

            # Denied — compute wait time for one token to accumulate
            self._buckets[key] = (tokens, now)
            deficit = 1.0 - tokens
            retry_after = deficit / self._refill_rate
            return RateLimitResult(
                allowed=False,
                remaining=0,
                retry_after_seconds=round(retry_after, 3),
                limit=self._capacity,
            )
