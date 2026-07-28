"""Integration test: distributed correctness under concurrency.

This is the test that actually proves atomicity works.

It fires 50 concurrent ``is_allowed()`` calls against a limit of 10
and asserts that **exactly** 10 are allowed — not 9, not 11.

The test suite includes:
  1. A deliberately BROKEN naive (non-atomic) implementation that
     performs separate GET-then-SET calls.  Under concurrency this
     consistently over-admits due to the TOCTOU race.
  2. The real Lua-backed implementations, which pass reliably.

The before/after comparison is the clearest proof that Lua atomicity
is not optional — it's a correctness requirement.

Requirements:
    - A running Redis instance on localhost:6379 (``docker-compose up -d redis``)

Run with:
    pytest tests/integration/test_distributed_correctness.py -v
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest
import redis.asyncio as aioredis

from app.limiter.base import RateLimiter, RateLimitResult
from app.limiter.redis_sliding_window_log import RedisSlidingWindowLogLimiter
from app.limiter.redis_sliding_window_counter import RedisSlidingWindowCounterLimiter
from app.limiter.redis_token_bucket import RedisTokenBucketLimiter

LIMIT = 10
CONCURRENT = 50
REDIS_URL = "redis://localhost:6379/1"  # DB 1 for test isolation


# ────────────────────────────────────────────────────────────────────
#  Deliberately BROKEN limiter: proves why Lua is necessary
# ────────────────────────────────────────────────────────────────────


class NaiveNonAtomicLimiter(RateLimiter):
    """A sliding-window-log limiter that does NOT use Lua.

    It performs ZREMRANGEBYSCORE, ZCARD, and ZADD as separate Redis
    calls.  This is intentionally broken under concurrency — the
    TOCTOU race means multiple requests can all read the same count
    before any of them write, causing over-admission.

    This class exists ONLY to demonstrate the bug.  Never use it
    in production.
    """

    def __init__(self, redis_client: aioredis.Redis, max_requests: int, window_seconds: int):
        self._redis = redis_client
        self._max_requests = max_requests
        self._window_ms = window_seconds * 1000

    async def is_allowed(self, key: str) -> RateLimitResult:
        now_ms = int(time.time() * 1000)
        redis_key = f"rl:naive:{key}"
        window_start = now_ms - self._window_ms
        request_id = f"{now_ms}:{uuid.uuid4().hex[:8]}"

        # ── THE BUG ──────────────────────────────────────────────
        # These three calls are NOT atomic.  Between ZCARD and ZADD,
        # another coroutine can run its own ZCARD (reading the same
        # count) and both will conclude "I'm under the limit".
        #
        # With 50 concurrent tasks and a limit of 10, you'll typically
        # see 15-30+ admitted instead of exactly 10.
        # ─────────────────────────────────────────────────────────

        await self._redis.zremrangebyscore(redis_key, "-inf", window_start)

        # ← context switch can happen here (await yields to event loop)

        count = await self._redis.zcard(redis_key)

        # ← and here — another task reads the same count

        if count < self._max_requests:
            await self._redis.zadd(redis_key, {request_id: now_ms})
            await self._redis.pexpire(redis_key, self._window_ms)
            return RateLimitResult(
                allowed=True,
                remaining=self._max_requests - count - 1,
                retry_after_seconds=None,
                limit=self._max_requests,
            )

        return RateLimitResult(
            allowed=False,
            remaining=0,
            retry_after_seconds=1.0,
            limit=self._max_requests,
        )


# ────────────────────────────────────────────────────────────────────
#  Fixtures
# ────────────────────────────────────────────────────────────────────


import pytest_asyncio


@pytest_asyncio.fixture
async def redis_client():
    """Provide a real Redis connection for integration tests."""
    client = aioredis.from_url(REDIS_URL, decode_responses=True)
    import redis.exceptions
    try:
        await client.ping()
    except (ConnectionError, OSError, redis.exceptions.ConnectionError):
        pytest.skip("Redis not available — run `docker-compose up -d redis`")
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


# ────────────────────────────────────────────────────────────────────
#  Helper
# ────────────────────────────────────────────────────────────────────


async def _fire_concurrent(limiter: RateLimiter, key: str, n: int) -> tuple[int, int]:
    """Fire *n* concurrent is_allowed() calls and return (allowed, denied)."""
    tasks = [limiter.is_allowed(key) for _ in range(n)]
    results = await asyncio.gather(*tasks)
    allowed = sum(1 for r in results if r.allowed)
    denied = sum(1 for r in results if not r.allowed)
    return allowed, denied


# ────────────────────────────────────────────────────────────────────
#  Tests
# ────────────────────────────────────────────────────────────────────


class TestNaiveImplementationFails:
    """Show that the non-atomic implementation OVER-ADMITS under concurrency.

    This test is expected to demonstrate the bug — the naive limiter
    will allow significantly more than ``LIMIT`` requests.
    """

    @pytest.mark.asyncio
    async def test_naive_limiter_over_admits(self, redis_client):
        limiter = NaiveNonAtomicLimiter(
            redis_client=redis_client,
            max_requests=LIMIT,
            window_seconds=60,
        )
        key = "test:naive:over_admit"

        allowed, denied = await _fire_concurrent(limiter, key, CONCURRENT)

        # The naive implementation will almost always allow MORE than
        # LIMIT due to the TOCTOU race.  We assert this to prove the
        # bug exists.  (In rare cases, if the event loop happens to
        # serialize everything, it might pass — run multiple times
        # or increase CONCURRENT to make the race more likely.)
        print(
            f"\n  Naive limiter: {allowed} allowed / {denied} denied "
            f"(limit was {LIMIT}, fired {CONCURRENT})"
        )
        assert allowed > LIMIT, (
            f"Expected naive limiter to over-admit (got {allowed}). "
            f"The TOCTOU race may not have manifested — try increasing "
            f"CONCURRENT or running again."
        )


class TestLuaImplementationsAreCorrect:
    """Show that Lua-backed implementations allow EXACTLY ``LIMIT``."""

    @pytest.mark.asyncio
    async def test_redis_sliding_window_log_exact(self, redis_client):
        limiter = RedisSlidingWindowLogLimiter(
            redis_client=redis_client,
            max_requests=LIMIT,
            window_seconds=60,
        )
        key = "test:lua:swl"

        allowed, denied = await _fire_concurrent(limiter, key, CONCURRENT)

        print(f"\n  Lua SWL: {allowed} allowed / {denied} denied")
        assert allowed == LIMIT, (
            f"Expected exactly {LIMIT} allowed, got {allowed}"
        )
        assert denied == CONCURRENT - LIMIT

    @pytest.mark.asyncio
    async def test_redis_sliding_window_counter_at_most_limit(self, redis_client):
        limiter = RedisSlidingWindowCounterLimiter(
            redis_client=redis_client,
            max_requests=LIMIT,
            window_seconds=60,
        )
        key = "test:lua:swc"

        allowed, denied = await _fire_concurrent(limiter, key, CONCURRENT)

        print(f"\n  Lua SWC: {allowed} allowed / {denied} denied")
        # SWC uses an approximation, so we check <= LIMIT (it should
        # never over-admit, but may slightly under-admit due to
        # rounding of the weighted estimate).
        assert allowed <= LIMIT, (
            f"Expected at most {LIMIT} allowed, got {allowed}"
        )
        assert allowed + denied == CONCURRENT

    @pytest.mark.asyncio
    async def test_redis_token_bucket_exact(self, redis_client):
        limiter = RedisTokenBucketLimiter(
            redis_client=redis_client,
            capacity=LIMIT,
            refill_rate=0.001,  # near-zero refill so no tokens regenerate during test
        )
        key = "test:lua:tb"

        allowed, denied = await _fire_concurrent(limiter, key, CONCURRENT)

        print(f"\n  Lua TB: {allowed} allowed / {denied} denied")
        assert allowed == LIMIT, (
            f"Expected exactly {LIMIT} allowed, got {allowed}"
        )
        assert denied == CONCURRENT - LIMIT


class TestAllRequestsAccountedFor:
    """Every request must produce a result — no lost or phantom responses."""

    @pytest.mark.asyncio
    async def test_total_results_equal_total_requests(self, redis_client):
        limiter = RedisSlidingWindowLogLimiter(
            redis_client=redis_client,
            max_requests=LIMIT,
            window_seconds=60,
        )
        key = "test:lua:accounting"

        tasks = [limiter.is_allowed(key) for _ in range(CONCURRENT)]
        results = await asyncio.gather(*tasks)

        assert len(results) == CONCURRENT
        allowed = sum(1 for r in results if r.allowed)
        denied = sum(1 for r in results if not r.allowed)
        assert allowed + denied == CONCURRENT
