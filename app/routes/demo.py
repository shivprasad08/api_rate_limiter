"""Demo endpoints to showcase multi-dimensional rate limiting."""

from fastapi import APIRouter, Request

router = APIRouter(prefix="/api", tags=["demo"])


@router.get("/search")
async def search(request: Request, q: str = ""):
    """A standard endpoint, subject to IP and Global limits."""
    return {"endpoint": "/api/search", "query": q, "status": "success"}


@router.get("/data")
async def data(request: Request):
    """Another endpoint, maybe heavier, subject to stricter limits."""
    return {"endpoint": "/api/data", "data": [1, 2, 3], "status": "success"}


@router.post("/admin/action")
async def admin_action(request: Request):
    """An admin endpoint that might require an API key and has its own limits."""
    # The rate limit middleware will automatically pick up the API key from headers
    # and apply the `api_key` scope limits if configured.
    return {"endpoint": "/api/admin/action", "status": "action_completed"}

import prometheus_client

@router.get("/stats")
async def stats(request: Request):
    """Return a simple JSON snapshot of total allowed vs denied requests.
    Used by the live dashboard to calculate requests/sec.
    """
    allowed = 0
    denied = 0
    active_clients = 0
    
    for metric in prometheus_client.REGISTRY.collect():
        if metric.name in ('rate_limit_requests', 'rate_limit_requests_total'):
            for sample in metric.samples:
                if sample.name.endswith('_total'):
                    if sample.labels.get('result') == 'allowed':
                        allowed += sample.value
                    elif sample.labels.get('result') == 'denied':
                        denied += sample.value
        elif metric.name == 'rate_limit_active_clients':
            for sample in metric.samples:
                active_clients += sample.value
                
    from app.middleware.rate_limit_middleware import RECENT_LOGS
                
    return {
        "allowed": allowed,
        "denied": denied,
        "active_clients": active_clients,
        "logs": list(RECENT_LOGS)
    }
