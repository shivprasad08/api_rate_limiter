"""Redis-backed Token Bucket rate limiter.

Hash-based bucket state in Redis, atomic refill-and-consume via Lua.
"""

from __future__ import annotations

import time
from pathlib import Path

import redis.asyncio as aioredis

from app.limiter.base import RateLimiter, RateLimitResult

_SCRIPT_PATH = Path(__file__).parent.parent / "redis" / "scripts" / "token_bucket.lua"


class RedisTokenBucketLimiter(RateLimiter):
    """Token Bucket backed by Redis + Lua."""

    def __init__(
        self,
        redis_client: aioredis.Redis,
        capacity: int,
        refill_rate: float,
    ) -> None:
        self._redis = redis_client
        self._capacity = capacity
        self._refill_rate = refill_rate
        script_body = _SCRIPT_PATH.read_text(encoding="utf-8")
        self._script = self._redis.register_script(script_body)

    async def is_allowed(self, key: str) -> RateLimitResult:
        now_ms = int(time.time() * 1000)
        redis_key = f"rl:tb:{key}"

        result = await self._script(
            keys=[redis_key],
            args=[now_ms, self._capacity, self._refill_rate],
        )

        allowed = int(result[0]) == 1
        remaining = int(result[1])

        if allowed:
            retry_after = None
        else:
            # Time until one token accumulates
            retry_after = round(1.0 / self._refill_rate, 3)

        return RateLimitResult(
            allowed=allowed,
            remaining=remaining,
            retry_after_seconds=retry_after,
            limit=self._capacity,
        )
