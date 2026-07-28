"""FastAPI application entrypoint.

Wires together Redis, the rate limiter, middleware, and routes
using the lifespan context manager pattern.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import get_settings
from app.middleware.rate_limit_middleware import RateLimitMiddleware
from app.redis.client import close_redis_client, get_redis_client
from app.routes import demo, metrics

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown lifecycle.

    1. Connect to Redis.
    2. Yield (app serves requests).
    3. Tear everything down on shutdown.
    """
    settings = get_settings()

    # Configure logging
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s │ %(levelname)-8s │ %(name)s │ %(message)s",
    )

    # Redis
    redis_client = await get_redis_client()
    app.state.redis_client = redis_client
    
    logger.info(f"Rate limiter ready with {len(settings.rate_limit_rules)} rules: {settings.rate_limit_rules}")
    logger.info("IP normalization active")

    yield  # ─── app is serving ───

    # Shutdown
    await close_redis_client()
    logger.info("Graceful shutdown complete")


def create_app() -> FastAPI:
    """Application factory."""
    settings = get_settings()

    app = FastAPI(
        title="API Rate Limiter",
        description=(
            "A distributed API rate limiter supporting multi-dimensional rules."
        ),
        version="1.0.0",
        lifespan=lifespan,
    )

    # We need a redis client for the middleware setup
    # Middleware is synchronous in setup, so we can't await get_redis_client() here.
    # However, get_redis_client() returns the aioredis client immediately (it doesn't actually connect until ping).
    # Wait, get_redis_client() is an async function in redis/client.py. Let's fix that.
    # Actually, we can just instantiate it or use the pool.
    
    # Let's import aioredis directly for the middleware init, it will share the pool anyway,
    # or we can refactor get_redis_client to be synchronous and lazy.
    import redis.asyncio as aioredis
    redis_client = aioredis.from_url(settings.redis_url, decode_responses=True)

    # Middleware (must be added before routes)
    app.add_middleware(
        RateLimitMiddleware,
        rules=settings.rate_limit_rules,
        redis_client=redis_client,
        fail_open=settings.fail_open,
        excluded_paths=settings.excluded_paths,
    )

    # Routes
    from fastapi.staticfiles import StaticFiles
    
    app.include_router(demo.router)
    app.include_router(metrics.router)
    
    # Mount dashboard at /dashboard
    import os
    public_dir = os.path.join(os.path.dirname(__file__), "..", "public")
    if os.path.exists(public_dir):
        app.mount("/dashboard", StaticFiles(directory=public_dir, html=True), name="dashboard")

    @app.get("/", tags=["root"])
    async def root():
        return {
            "service": "API Rate Limiter",
            "rules": len(settings.rate_limit_rules),
            "docs": "/docs",
        }

    return app


app = create_app()
