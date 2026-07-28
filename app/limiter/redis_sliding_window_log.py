"""Redis-backed Sliding Window Log rate limiter.

Implements the same ``RateLimiter`` interface as the in-memory version
but delegates all state to Redis via the ``sliding_window_log.lua``
script.  This is the payoff of the strategy pattern — the middleware
calls ``await limiter.is_allowed(key)`` identically regardless of
whether the limiter is in-memory or Redis-backed.
"""

from __future__ import annotations

import time
import uuid
from pathlib import Path

import redis.asyncio as aioredis

from app.limiter.base import RateLimiter, RateLimitResult

_SCRIPT_PATH = Path(__file__).parent.parent / "redis" / "scripts" / "sliding_window_log.lua"


class RedisSlidingWindowLogLimiter(RateLimiter):
    """Sliding Window Log backed by Redis + Lua for distributed correctness.

    Uses ``redis.register_script()`` which handles EVALSHA/EVAL
    fallback automatically — the script body is sent once, then
    called by SHA on subsequent invocations.
    """

    def __init__(
        self,
        redis_client: aioredis.Redis,
        max_requests: int,
        window_seconds: int,
    ) -> None:
        self._redis = redis_client
        self._max_requests = max_requests
        self._window_ms = window_seconds * 1000
        # register_script returns a Script object that handles
        # EVALSHA with automatic EVAL fallback
        script_body = _SCRIPT_PATH.read_text(encoding="utf-8")
        self._script = self._redis.register_script(script_body)

    async def is_allowed(self, key: str) -> RateLimitResult:
        now_ms = int(time.time() * 1000)
        request_id = f"{now_ms}:{uuid.uuid4().hex[:8]}"
        redis_key = f"rl:swl:{key}"

        result = await self._script(
            keys=[redis_key],
            args=[now_ms, self._window_ms, self._max_requests, request_id],
        )

        allowed = int(result[0]) == 1
        current_count = int(result[1])
        remaining = max(self._max_requests - current_count, 0)
        retry_after = None if allowed else self._window_ms / 1000.0

        return RateLimitResult(
            allowed=allowed,
            remaining=remaining,
            retry_after_seconds=retry_after,
            limit=self._max_requests,
        )
