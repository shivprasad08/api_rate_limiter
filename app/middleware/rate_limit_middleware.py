"""Rate-limiting middleware for multi-dimensional rules.

Intercepts every incoming HTTP request, extracts the client identity,
and evaluates all applicable rate-limit rules (e.g. IP limits + Global limits).

If ANY rule is breached, it short-circuits and returns a 429 Too Many Requests
response, using the most restrictive (longest) retry_after value.

It also attaches standard ``X-RateLimit-*`` and ``Retry-After`` headers
to both allowed and denied responses, mimicking real-world APIs like GitHub.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any
from collections import deque

RECENT_LOGS = deque(maxlen=50)

import redis.asyncio as aioredis
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.config import RateLimitRule
from app.dependencies import build_composite_key, get_client_identity
from app.limiter.base import RateLimitResult
from app.limiter.factory import get_limiter
from app.observability.metrics import (
    CHECK_DURATION,
    record_request,
    record_error,
    track_active_client,
)

logger = logging.getLogger(__name__)

class RateLimitMiddleware(BaseHTTPMiddleware):
    """Starlette middleware that enforces multi-dimensional rate limits."""

    def __init__(
        self,
        app: Any,
        rules: list[RateLimitRule],
        redis_client: aioredis.Redis,
        fail_open: bool = True,
        excluded_paths: set[str] | None = None,
    ) -> None:
        super().__init__(app)
        self._rules = rules
        self._redis_client = redis_client
        self._fail_open = fail_open
        self._excluded_paths = excluded_paths or set()

        # Instantiate limiters for each rule once
        self._limiters = []
        for rule in self._rules:
            # Prepare kwargs for the factory
            kwargs: dict[str, Any] = {}
            if "redis" in rule.algorithm.value:
                kwargs["redis_client"] = self._redis_client

            if "token_bucket" in rule.algorithm.value:
                kwargs["capacity"] = rule.capacity or rule.limit
                kwargs["refill_rate"] = rule.refill_rate or (rule.limit / rule.window_seconds)
            elif "leaky_bucket" in rule.algorithm.value:
                kwargs["capacity"] = rule.capacity or rule.limit
                kwargs["leak_rate"] = rule.leak_rate or (rule.limit / rule.window_seconds)
            else:
                kwargs["max_requests"] = rule.limit
                kwargs["window_seconds"] = rule.window_seconds

            limiter = get_limiter(rule.algorithm.value, **kwargs)
            self._limiters.append((rule, limiter))

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Skip excluded paths (strip trailing slash to handle /dashboard and /dashboard/ equally)
        path = request.url.path.rstrip("/") if request.url.path != "/" else "/"
        if path in self._excluded_paths:
            return await call_next(request)

        identity = get_client_identity(request)
        endpoint = request.url.path

        # Gather all applicable limit checks
        tasks = []
        try:
            for rule, limiter in self._limiters:
                key = build_composite_key(rule.scope.value, identity, endpoint)
                if key is not None:  # Might be None if scope is api_key but client has none
                    track_active_client(rule.scope.value, key)
                    tasks.append(limiter.is_allowed(key))

            if not tasks:
                # No rules apply (e.g. only API key rules but client has no key)
                return await call_next(request)

            # Execute all checks concurrently
            start = time.perf_counter()
            results: list[RateLimitResult] = await asyncio.gather(*tasks)
            elapsed = time.perf_counter() - start
        except Exception:
            # Fallback behavior when Redis goes down
            logger.exception("Rate-limit check failed")
            if self._fail_open:
                logger.warning("Redis unavailable — failing OPEN (allowing request).")
                return await call_next(request)
            else:
                logger.warning("Redis unavailable — failing CLOSED (blocking request).")
                return JSONResponse(
                    status_code=503,
                    content={"detail": "Rate limiter unavailable"},
                )

        # Find if any rule denied the request
        denied_results = [r for r in results if not r.allowed]
        
        # We also need to report headers. Usually, we report the *most restrictive* remaining
        # budget to the client so they know how close they are to being blocked.
        min_remaining = min(r.remaining for r in results)
        min_limit = min(r.limit for r in results)
        
        # Record metrics for each rule
        for i, (rule, _) in enumerate(self._limiters):
            if i < len(results):
                res = results[i]
                record_request(rule.scope.value, "allowed" if res.allowed else "denied")

        if denied_results:
            # Denied: return 429
            # Find the longest retry_after among the denied rules
            retry_after = max(r.retry_after_seconds or 1.0 for r in denied_results)
            headers = {
                "Retry-After": str(int(retry_after)),
                "X-RateLimit-Limit": str(min_limit),
                "X-RateLimit-Remaining": "0",
            }
            response = JSONResponse(
                status_code=429,
                content={
                    "error": "rate_limit_exceeded",
                    "retry_after": retry_after,
                },
                headers=headers,
            )
        else:
            # Allowed: attach headers and continue
            response = await call_next(request)
            response.headers["X-RateLimit-Limit"] = str(min_limit)
            response.headers["X-RateLimit-Remaining"] = str(min_remaining)

        from datetime import datetime, timezone
        import uuid
        
        log_entry = {
            "id": str(uuid.uuid4()),
            "timestamp": datetime.now(timezone.utc).isoformat()[:19] + "Z",
            "level": "error" if denied_results else "info",
            "service": endpoint,
            "message": "Rate limit exceeded" if denied_results else "Request allowed",
            "duration": f"{elapsed * 1000:.0f}ms",
            "status": str(response.status_code),
            "tags": [identity, "denied" if denied_results else "allowed"]
        }
        RECENT_LOGS.appendleft(log_entry)

        return response
