"""Integration tests for the rate-limiting middleware.

Verifies multi-dimensional rules, HTTP headers, and fail-open/closed behavior.
"""

import asyncio
from unittest.mock import patch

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
        pytest.skip("Redis not available — run `docker-compose up -d redis`")
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()
    await close_redis_client()


def get_test_app(rules: list[RateLimitRule], fail_open: bool = True) -> FastAPI:
    """Create a FastAPI app with specific middleware rules for testing."""
    app = create_app()
    # Remove the default rate limit middleware and add our custom one
    app.user_middleware.clear()
    app.middleware_stack = None
    
    redis_client = aioredis.from_url("redis://localhost:6379/1", decode_responses=True)
    app.add_middleware(
        RateLimitMiddleware,
        rules=rules,
        redis_client=redis_client,
        fail_open=fail_open,
    )
    return app


@pytest.mark.asyncio
async def test_middleware_allows_and_denies(redis_client):
    """Test standard allow/deny behavior and headers."""
    # 2 requests per 10 seconds
    rules = [
        RateLimitRule(
            scope=ScopeType.IP,
            limit=2,
            window_seconds=10,
            algorithm=AlgorithmType.REDIS_SLIDING_WINDOW_COUNTER,
        )
    ]
    app = get_test_app(rules)
    
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # Request 1
        resp1 = await client.get("/api/search", headers={"X-Forwarded-For": "192.168.1.1"})
        assert resp1.status_code == 200
        assert resp1.headers["X-RateLimit-Limit"] == "2"
        assert resp1.headers["X-RateLimit-Remaining"] == "1"

        # Request 2
        resp2 = await client.get("/api/search", headers={"X-Forwarded-For": "192.168.1.1"})
        assert resp2.status_code == 200
        assert resp2.headers["X-RateLimit-Remaining"] == "0"

        # Request 3 -> Denied
        resp3 = await client.get("/api/search", headers={"X-Forwarded-For": "192.168.1.1"})
        assert resp3.status_code == 429
        assert resp3.json()["error"] == "rate_limit_exceeded"
        assert "Retry-After" in resp3.headers
        assert resp3.headers["X-RateLimit-Remaining"] == "0"

        # Separate IP is unaffected
        resp4 = await client.get("/api/search", headers={"X-Forwarded-For": "10.0.0.1"})
        assert resp4.status_code == 200
        assert resp4.headers["X-RateLimit-Remaining"] == "1"


@pytest.mark.asyncio
async def test_multi_dimensional_rules(redis_client):
    """Test that a client hitting multiple rules is bound by the strictest one."""
    rules = [
        # Rule 1: IP limit of 10
        RateLimitRule(
            scope=ScopeType.IP,
            limit=10,
            window_seconds=60,
            algorithm=AlgorithmType.REDIS_SLIDING_WINDOW_COUNTER,
        ),
        # Rule 2: Global limit of 3
        RateLimitRule(
            scope=ScopeType.GLOBAL,
            limit=3,
            window_seconds=60,
            algorithm=AlgorithmType.REDIS_SLIDING_WINDOW_COUNTER,
        )
    ]
    app = get_test_app(rules)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # IP is allowed 10, but global is 3. We should hit the global limit first.
        # R1 (global=2, ip=9)
        resp1 = await client.get("/api/search", headers={"X-Forwarded-For": "1.1.1.1"})
        assert resp1.status_code == 200
        assert resp1.headers["X-RateLimit-Limit"] == "3"  # most restrictive limit
        
        await client.get("/api/search", headers={"X-Forwarded-For": "2.2.2.2"})
        await client.get("/api/search", headers={"X-Forwarded-For": "3.3.3.3"})

        # R4 (global=0) -> Should fail for ANY IP
        resp4 = await client.get("/api/search", headers={"X-Forwarded-For": "4.4.4.4"})
        assert resp4.status_code == 429


@pytest.mark.asyncio
async def test_fail_open_behavior():
    """Test that requests pass through when Redis is down and fail_open=True."""
    # We point to a non-existent Redis to simulate failure
    rules = [
        RateLimitRule(
            scope=ScopeType.IP,
            limit=1,
            window_seconds=10,
            algorithm=AlgorithmType.REDIS_SLIDING_WINDOW_COUNTER,
        )
    ]
    
    app = create_app()
    app.user_middleware.clear()
    app.middleware_stack = None
    
    # Broken redis client
    bad_redis = aioredis.from_url("redis://localhost:9999/1", decode_responses=True)
    app.add_middleware(
        RateLimitMiddleware,
        rules=rules,
        redis_client=bad_redis,
        fail_open=True,
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # Without fail-open, this would 503 or 500. With fail-open, it should 200.
        # We might need to wait for the connection error, so it could take a moment.
        # Actually, redis-py async might retry or fail immediately.
        # To avoid hanging tests, we can patch the limiter's is_allowed to throw an exception
        with patch("app.middleware.rate_limit_middleware.get_limiter") as mock_get:
            mock_limiter = mock_get.return_value
            mock_limiter.is_allowed.side_effect = Exception("Redis connection failed")
            
            resp = await client.get("/api/search")
            assert resp.status_code == 200  # Allowed!


@pytest.mark.asyncio
async def test_fail_closed_behavior():
    """Test that requests are blocked when Redis is down and fail_open=False."""
    rules = [
        RateLimitRule(
            scope=ScopeType.IP,
            limit=1,
            window_seconds=10,
            algorithm=AlgorithmType.REDIS_SLIDING_WINDOW_COUNTER,
        )
    ]
    
    app = create_app()
    app.user_middleware.clear()
    app.middleware_stack = None
    
    bad_redis = aioredis.from_url("redis://localhost:9999/1", decode_responses=True)
    app.add_middleware(
        RateLimitMiddleware,
        rules=rules,
        redis_client=bad_redis,
        fail_open=False,  # FAIL CLOSED
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        with patch("app.middleware.rate_limit_middleware.get_limiter") as mock_get:
            mock_limiter = mock_get.return_value
            mock_limiter.is_allowed.side_effect = Exception("Redis connection failed")
            
            resp = await client.get("/api/search")
            assert resp.status_code == 503
            assert resp.json()["detail"] == "Rate limiter unavailable"
