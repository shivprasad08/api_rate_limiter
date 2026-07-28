"""Unit tests for the Sliding Window Log rate limiter.

The key test here is ``test_rejects_boundary_burst_that_fixed_window_allows``.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.limiter.sliding_window_log import SlidingWindowLogLimiter


def _make_limiter(max_requests: int = 5, window_seconds: int = 10) -> SlidingWindowLogLimiter:
    return SlidingWindowLogLimiter(max_requests=max_requests, window_seconds=window_seconds)


class TestSlidingWindowLogAllowsUnderLimit:
    """(a) Requests under the limit are allowed."""

    @pytest.mark.asyncio
    async def test_first_request_is_allowed(self):
        limiter = _make_limiter()
        result = await limiter.is_allowed("user:1")
        assert result.allowed is True
        assert result.remaining == 4
        assert result.retry_after_seconds is None

    @pytest.mark.asyncio
    async def test_all_requests_up_to_limit_are_allowed(self):
        limiter = _make_limiter(max_requests=5)
        for i in range(5):
            result = await limiter.is_allowed("user:1")
            assert result.allowed is True
            assert result.remaining == 4 - i

    @pytest.mark.asyncio
    async def test_result_limit_field_matches_config(self):
        limiter = _make_limiter(max_requests=42)
        result = await limiter.is_allowed("user:1")
        assert result.limit == 42


class TestSlidingWindowLogDeniesOverLimit:
    """(b) Requests over the limit are denied."""

    @pytest.mark.asyncio
    async def test_request_at_limit_plus_one_is_denied(self):
        limiter = _make_limiter(max_requests=3)
        for _ in range(3):
            await limiter.is_allowed("user:1")

        result = await limiter.is_allowed("user:1")
        assert result.allowed is False
        assert result.remaining == 0
        assert result.retry_after_seconds is not None
        assert result.retry_after_seconds > 0

    @pytest.mark.asyncio
    async def test_separate_keys_are_independent(self):
        limiter = _make_limiter(max_requests=2)
        await limiter.is_allowed("user:1")
        await limiter.is_allowed("user:1")

        assert (await limiter.is_allowed("user:1")).allowed is False
        assert (await limiter.is_allowed("user:2")).allowed is True


class TestSlidingWindowLogResetAfterWindow:
    """(c) Old timestamps expire and the limit resets."""

    @pytest.mark.asyncio
    @patch("app.limiter.sliding_window_log.time")
    async def test_expired_entries_are_evicted(self, mock_time):
        mock_time.time.return_value = 100.0
        limiter = _make_limiter(max_requests=3, window_seconds=10)

        for _ in range(3):
            await limiter.is_allowed("user:1")

        assert (await limiter.is_allowed("user:1")).allowed is False

        mock_time.time.return_value = 111.0
        result = await limiter.is_allowed("user:1")
        assert result.allowed is True
        assert result.remaining == 2


class TestSlidingWindowLogBoundaryBurst:
    """(d) Sliding window log *correctly rejects* the boundary burst
    that fixed window would allow.
    """

    @pytest.mark.asyncio
    @patch("app.limiter.sliding_window_log.time")
    async def test_rejects_boundary_burst_that_fixed_window_allows(self, mock_time):
        mock_time.time.return_value = 9.5
        limiter = _make_limiter(max_requests=5, window_seconds=10)

        for _ in range(5):
            result = await limiter.is_allowed("user:1")
            assert result.allowed is True

        # 1 second later — a fixed window would reset, but sliding window
        # looks back 10s from now (10.5 → 0.5) and sees all 5 timestamps.
        mock_time.time.return_value = 10.5

        result = await limiter.is_allowed("user:1")
        assert result.allowed is False, (
            "Sliding window log should reject this request — the 5 requests "
            "from t=9.5 are still within the 10s window ending at t=10.5.  "
            "A fixed window would incorrectly allow it."
        )
        assert result.remaining == 0

    @pytest.mark.asyncio
    @patch("app.limiter.sliding_window_log.time")
    async def test_allows_after_burst_entries_expire(self, mock_time):
        mock_time.time.return_value = 9.5
        limiter = _make_limiter(max_requests=5, window_seconds=10)

        for _ in range(5):
            await limiter.is_allowed("user:1")

        mock_time.time.return_value = 10.5
        assert (await limiter.is_allowed("user:1")).allowed is False

        mock_time.time.return_value = 20.0
        result = await limiter.is_allowed("user:1")
        assert result.allowed is True
        assert result.remaining == 4
