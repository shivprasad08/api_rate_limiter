"""Leaky Bucket rate limiter.

Models a queue with a fixed processing ("leak") rate.  A request is
allowed if the queue isn't full; the queue drains at a constant rate
over time.

Internally this is an *inverted* token bucket: instead of adding tokens
we track a ``water_level`` that increases with each request and decreases
(leaks) at ``leak_rate`` units per second.  When the level reaches
``capacity`` the bucket is full and new requests are rejected.

**Trade-off**: produces a perfectly smooth output rate — unlike the
Token Bucket, it does **not** allow bursts.  Ideal for downstream
services that cannot tolerate traffic spikes.
"""

from __future__ import annotations

import threading
import time

from app.limiter.base import RateLimiter, RateLimitResult


class LeakyBucketLimiter(RateLimiter):
    """Rate limiter using the Leaky Bucket algorithm.

    Thread-safety
    -------------
    A single ``threading.Lock`` protects all state.  Same contention
    tradeoff as the other in-memory limiters — will be replaced by
    Redis atomicity in Module 2.
    """

    def __init__(self, capacity: int, leak_rate: float) -> None:
        """
        Parameters
        ----------
        capacity:
            Maximum queue depth (burst limit before any draining).
        leak_rate:
            Requests drained (processed) per second.
        """
        self._capacity = capacity
        self._leak_rate = leak_rate
        # key → (water_level, last_leak_timestamp)
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    async def is_allowed(self, key: str) -> RateLimitResult:
        now = time.time()

        with self._lock:
            entry = self._buckets.get(key)

            if entry is None:
                # First request — bucket is empty, add one unit of water
                self._buckets[key] = (1.0, now)
                return RateLimitResult(
                    allowed=True,
                    remaining=self._capacity - 1,
                    retry_after_seconds=None,
                    limit=self._capacity,
                )

            water, last_leak = entry

            # Drain water based on elapsed time
            elapsed = now - last_leak
            leaked = elapsed * self._leak_rate
            water = max(0.0, water - leaked)

            if water < self._capacity:
                water += 1.0
                self._buckets[key] = (water, now)
                remaining = max(0, int(self._capacity - water))
                return RateLimitResult(
                    allowed=True,
                    remaining=remaining,
                    retry_after_seconds=None,
                    limit=self._capacity,
                )

            # Denied — compute how long until one unit drains
            self._buckets[key] = (water, now)
            retry_after = 1.0 / self._leak_rate
            return RateLimitResult(
                allowed=False,
                remaining=0,
                retry_after_seconds=round(retry_after, 3),
                limit=self._capacity,
            )
