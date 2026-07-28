"""Abstract base class for all rate limiting algorithms (Strategy Pattern).

Every limiter returns a ``RateLimitResult`` that carries enough information
to populate standard HTTP rate-limit headers:

    X-RateLimit-Limit     ← result.limit
    X-RateLimit-Remaining ← result.remaining
    Retry-After           ← result.retry_after_seconds
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    """Outcome of a single rate-limit check.

    This is the contract between the limiter and the middleware layer.
    Returning a rich result (not just a bool) lets the middleware set
    ``X-RateLimit-Remaining`` and ``Retry-After`` headers without
    knowing which algorithm produced the decision.

    Attributes
    ----------
    allowed:
        ``True`` if the request should be processed.
    remaining:
        How many requests the client can still make before hitting the limit.
    retry_after_seconds:
        Seconds the client should wait before retrying.
        ``None`` when the request is allowed.
    limit:
        The configured maximum requests per window / bucket capacity.
    """

    allowed: bool
    remaining: int
    retry_after_seconds: float | None
    limit: int


class RateLimiter(ABC):
    """Interface that every rate-limiting algorithm must implement.

    Concrete subclasses must be **thread-safe** — see the per-class
    notes on locking strategy.
    """

    @abstractmethod
    async def is_allowed(self, key: str) -> RateLimitResult:
        """Check whether a request identified by *key* should be allowed.

        Parameters
        ----------
        key:
            Unique identifier for the client (IP address, API key, etc.).

        Returns
        -------
        RateLimitResult
            A rich result carrying ``allowed``, ``remaining``,
            ``retry_after_seconds``, and ``limit``.
        """
