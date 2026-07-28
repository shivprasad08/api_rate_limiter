import asyncio
import httpx
import pytest
import pytest_asyncio
import redis.asyncio as aioredis
from fastapi import FastAPI

from app.config import RateLimitRule, ScopeType, AlgorithmType
from app.main import create_app
from app.middleware.rate_limit_middleware import RateLimitMiddleware
from app.redis.client import close_redis_client

@pytest_asyncio.fixture
async def redis_client():
    """Ensure Redis is available and clean before tests."""
    client = aioredis.from_url("redis://localhost:6379/1", decode_responses=True)
    import redis.exceptions
    try:
        await client.ping()
    except (ConnectionError, OSError, redis.exceptions.ConnectionError):
        pytest.skip("Redis not available")
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()
    await close_redis_client()

def get_test_app(rules: list[RateLimitRule]) -> FastAPI:
    """Create a FastAPI app with specific middleware rules for testing."""
    app = create_app()
    app.user_middleware.clear()
    app.middleware_stack = None
    
    redis_client = aioredis.from_url("redis://localhost:6379/1", decode_responses=True)
    app.add_middleware(
        RateLimitMiddleware,
        rules=rules,
        redis_client=redis_client,
        fail_open=True,
    )
    return app

@pytest.mark.asyncio
async def test_dual_stack_localhost_normalization(redis_client):
    """
    Regression test to ensure 127.0.0.1 and ::1 are tracked as the same client,
    preventing dual-stack double-dipping.
    """
    # Strict limit of 4 requests
    rules = [
        RateLimitRule(
            scope=ScopeType.IP,
            limit=4,
            window_seconds=60,
            algorithm=AlgorithmType.REDIS_SLIDING_WINDOW_COUNTER,
        )
    ]
    app = get_test_app(rules)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # Request 1 via IPv4
        res1 = await client.get("/api/search", headers={"X-Forwarded-For": "127.0.0.1"})
        assert res1.status_code == 200
        assert res1.headers["X-RateLimit-Remaining"] == "3"

        # Request 2 via IPv6 loopback
        res2 = await client.get("/api/search", headers={"X-Forwarded-For": "::1"})
        assert res2.status_code == 200
        # It should recognize it's the SAME client and decrement the same bucket
        assert res2.headers["X-RateLimit-Remaining"] == "2"

        # Request 3 via IPv6-mapped IPv4
        res3 = await client.get("/api/search", headers={"X-Forwarded-For": "::ffff:127.0.0.1"})
        assert res3.status_code == 200
        assert res3.headers["X-RateLimit-Remaining"] == "1"
        
        # Request 4 via IPv4
        res4 = await client.get("/api/search", headers={"X-Forwarded-For": "127.0.0.1"})
        assert res4.status_code == 200
        assert res4.headers["X-RateLimit-Remaining"] == "0"
        
        # Request 5 should be blocked, regardless of which loopback alias we use
        res5 = await client.get("/api/search", headers={"X-Forwarded-For": "::1"})
        assert res5.status_code == 429
