"""Async Redis client with connection pooling.

Provides a singleton ``get_redis_client()`` for use across the app.
Configuration (host, port, db) is pulled from ``app.config``.
"""

from __future__ import annotations

import redis.asyncio as aioredis

from app.config import get_settings

# Module-level singleton — created on first call to get_redis_client()
_client: aioredis.Redis | None = None


async def get_redis_client() -> aioredis.Redis:
    """Return a shared async Redis client backed by a connection pool.

    The client is created lazily on first call and reused for the
    lifetime of the process.  The pool is configured from the
    ``REDIS_URL`` setting (e.g. ``redis://localhost:6379/0``).
    """
    global _client
    if _client is None:
        settings = get_settings()
        _client = aioredis.from_url(
            settings.redis_url,
            decode_responses=True,
            max_connections=50,
        )
    return _client


async def close_redis_client() -> None:
    """Gracefully close the connection pool (call on app shutdown)."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
