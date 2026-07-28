"""Factory function for rate limiters.

Switching algorithms is a one-line config change::

    # In-memory (Module 1)
    limiter = get_limiter("token_bucket", capacity=100, refill_rate=10)

    # Redis-backed (Module 2)
    limiter = get_limiter("redis_sliding_window_log",
                          redis_client=redis, max_requests=100, window_seconds=60)

No other code needs to know which algorithm is in use — the returned
object always satisfies the ``RateLimiter`` interface.
"""

from __future__ import annotations

from app.limiter.base import RateLimiter
from app.limiter.fixed_window import FixedWindowLimiter
from app.limiter.leaky_bucket import LeakyBucketLimiter
from app.limiter.sliding_window_counter import SlidingWindowCounterLimiter
from app.limiter.sliding_window_log import SlidingWindowLogLimiter
from app.limiter.token_bucket import TokenBucketLimiter

# Redis-backed variants (Module 2)
from app.limiter.redis_sliding_window_log import RedisSlidingWindowLogLimiter
from app.limiter.redis_sliding_window_counter import RedisSlidingWindowCounterLimiter
from app.limiter.redis_token_bucket import RedisTokenBucketLimiter

_REGISTRY: dict[str, type[RateLimiter]] = {
    # In-memory (Module 1)
    "fixed_window": FixedWindowLimiter,
    "sliding_window_log": SlidingWindowLogLimiter,
    "sliding_window_counter": SlidingWindowCounterLimiter,
    "token_bucket": TokenBucketLimiter,
    "leaky_bucket": LeakyBucketLimiter,
    # Redis-backed (Module 2)
    "redis_sliding_window_log": RedisSlidingWindowLogLimiter,
    "redis_sliding_window_counter": RedisSlidingWindowCounterLimiter,
    "redis_token_bucket": RedisTokenBucketLimiter,
}


def get_limiter(algorithm: str, **params) -> RateLimiter:
    """Create a rate limiter by algorithm name.

    Parameters
    ----------
    algorithm:
        One of the keys in the registry.  In-memory variants accept
        ``max_requests``/``window_seconds`` or ``capacity``/``refill_rate``.
        Redis variants additionally require a ``redis_client`` argument.
    **params:
        Keyword arguments forwarded to the limiter constructor.

    Returns
    -------
    RateLimiter

    Raises
    ------
    ValueError
        If *algorithm* is not recognised.
    """
    cls = _REGISTRY.get(algorithm)
    if cls is None:
        available = ", ".join(sorted(_REGISTRY.keys()))
        raise ValueError(
            f"Unknown algorithm {algorithm!r}. Available: {available}"
        )
    return cls(**params)
