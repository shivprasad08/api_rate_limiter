import asyncio
import httpx
import pytest
import pytest_asyncio
import redis.asyncio as aioredis
from fastapi import FastAPI

from app.config import RateLimitRule, ScopeType, AlgorithmType
from app.main import create_app
from app.middleware.rate_limit_middleware import RateLimitMiddleware
from app.config import get_settings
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

def get_test_app(rules: list[RateLimitRule], excluded_paths: set[str]) -> FastAPI:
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
        excluded_paths=excluded_paths,
    )
    return app

@pytest.mark.asyncio
async def test_dashboard_stats_polling_bypasses_rate_limit(redis_client):
    """
    Regression test to ensure /api/stats is excluded from rate limiting.
    Even when the client IP is completely rate-limited on /api/search,
    the dashboard should still be able to poll /api/stats to get the latest metrics.
    """
    # Create test app with strict limit of 10 requests, and exclusion for /api/stats
    rules = [
        RateLimitRule(
            scope=ScopeType.IP,
            limit=10,
            window_seconds=60,
            algorithm=AlgorithmType.REDIS_SLIDING_WINDOW_COUNTER,
        )
    ]
    excluded_paths = {"/api/stats"}
    app = get_test_app(rules, excluded_paths)

    # Use a custom header to ensure we test an isolated IP address
    headers = {"X-Forwarded-For": "192.168.1.100"}
    
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # 1. Fire 15 requests to /api/search (limit is 10)
        search_tasks = [
            client.get("/api/search", headers=headers) 
            for _ in range(15)
        ]
        
        # Execute them concurrently
        search_responses = await asyncio.gather(*search_tasks)
        
        # Verify we triggered the rate limit
        status_codes = [res.status_code for res in search_responses]
        assert 200 in status_codes
        assert 429 in status_codes, "Rate limit should have been triggered"
        
        # 2. Now that the IP is saturated, test the excluded endpoint
        stats_res = await client.get("/api/stats", headers=headers)
        
        # 3. Assert it returns 200, NOT 429
        assert stats_res.status_code == 200, f"Expected 200 OK for excluded path, got {stats_res.status_code}"

