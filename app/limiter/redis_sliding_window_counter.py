"""Redis-backed Sliding Window Counter rate limiter.

Same weighted-two-window approximation as the in-memory version, but
state lives in Redis and the check-increment is atomic via Lua.
"""

from __future__ import annotations

import time
from pathlib import Path

import redis.asyncio as aioredis

from app.limiter.base import RateLimiter, RateLimitResult

_SCRIPT_PATH = Path(__file__).parent.parent / "redis" / "scripts" / "sliding_window_counter.lua"


class RedisSlidingWindowCounterLimiter(RateLimiter):
    """Sliding Window Counter backed by Redis + Lua."""

    def __init__(
        self,
        redis_client: aioredis.Redis,
        max_requests: int,
        window_seconds: int,
    ) -> None:
        self._redis = redis_client
        self._max_requests = max_requests
        self._window_ms = window_seconds * 1000
        script_body = _SCRIPT_PATH.read_text(encoding="utf-8")
        self._script = self._redis.register_script(script_body)

    async def is_allowed(self, key: str) -> RateLimitResult:
        now_ms = int(time.time() * 1000)
        redis_key = f"rl:swc:{key}"

        result = await self._script(
            keys=[redis_key],
            args=[now_ms, self._window_ms, self._max_requests],
        )

        allowed = int(result[0]) == 1
        estimated = int(result[1])
        curr_count = int(result[2])
        prev_count = int(result[3])
        weight = float(result[4])
        
        print(f"[DEBUG] Check key='{redis_key}' | curr={curr_count} | prev={prev_count} | weight={weight:.3f} | est={estimated} | allowed={allowed}", flush=True)
        remaining = max(self._max_requests - estimated, 0)
        retry_after = None if allowed else self._window_ms / 1000.0

        return RateLimitResult(
            allowed=allowed,
            remaining=remaining,
            retry_after_seconds=retry_after,
            limit=self._max_requests,
        )
