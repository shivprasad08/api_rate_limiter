"""Prometheus metrics for the rate limiter."""

from prometheus_client import Counter, Histogram, Gauge

# -- Counters -----------------------------------------------------------------

REQUEST_COUNTER = Counter(
    "rate_limit_requests_total",
    "Total requests processed by the rate limiter",
    labelnames=["scope", "result"],
)

ERROR_COUNTER = Counter(
    "rate_limit_errors_total",
    "Errors encountered during rate limit checks",
    labelnames=["error_type"],
)

# -- Histograms ---------------------------------------------------------------

CHECK_DURATION = Histogram(
    "rate_limit_check_duration_seconds",
    "Time spent executing a rate-limit check",
    labelnames=["algorithm"],
    buckets=(0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1),
)

# -- Gauges -------------------------------------------------------------------

ACTIVE_CLIENTS = Gauge(
    "rate_limit_active_clients",
    "Approximate count of distinct keys currently tracked",
    labelnames=["scope"],
)


# -- Helpers ------------------------------------------------------------------

def record_request(scope: str, result: str) -> None:
    """Increment the request counter for a specific scope and result (allowed/denied)."""
    REQUEST_COUNTER.labels(scope=scope, result=result).inc()


def record_error(error_type: str) -> None:
    """Increment the error counter."""
    ERROR_COUNTER.labels(error_type=error_type).inc()


import time
import asyncio

# Simple TTL cache to track active keys for the Gauge
_active_clients: dict[str, float] = {}
_sweep_task_started = False

def track_active_client(scope: str, key: str) -> None:
    """Track a distinct client key, updating the Gauge.
    
    Keys expire after 60 seconds of inactivity.
    """
    global _sweep_task_started
    now = time.monotonic()
    
    if key not in _active_clients:
        ACTIVE_CLIENTS.labels(scope=scope).inc()
        _active_clients[key] = now + 60.0
    else:
        _active_clients[key] = now + 60.0
        
    if not _sweep_task_started:
        _sweep_task_started = True
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(_sweep_expired_clients(scope))
        except RuntimeError:
            pass  # No running event loop


async def _sweep_expired_clients(scope: str) -> None:
    """Background task to decrement the Gauge for inactive clients."""
    while True:
        await asyncio.sleep(10)
        now = time.monotonic()
        expired = [k for k, v in _active_clients.items() if v < now]
        for k in expired:
            del _active_clients[k]
            ACTIVE_CLIENTS.labels(scope=scope).dec()
