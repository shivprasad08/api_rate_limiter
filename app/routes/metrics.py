"""Prometheus metrics endpoint."""

from __future__ import annotations

from fastapi import APIRouter
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from starlette.responses import Response

router = APIRouter(tags=["observability"])


@router.get("/metrics")
async def prometheus_metrics():
    """Expose Prometheus metrics for scraping.

    This endpoint is excluded from rate limiting by the middleware.
    """
    body = generate_latest()
    return Response(content=body, media_type=CONTENT_TYPE_LATEST)
