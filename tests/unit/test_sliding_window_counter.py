"""Unit tests for the Sliding Window Counter rate limiter."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.limiter.sliding_window_counter import SlidingWindowCounterLimiter


def _make_limiter(max_requests: int = 5, window_seconds: int = 10) -> SlidingWindowCounterLimiter:
    return SlidingWindowCounterLimiter(max_requests=max_requests, window_seconds=window_seconds)


class TestSlidingWindowCounterAllowsUnderLimit:
    @pytest.mark.asyncio
    async def test_first_request_is_allowed(self):
        limiter = _make_limiter()
        result = await limiter.is_allowed("user:1")
        assert result.allowed is True
        assert result.retry_after_seconds is None

    @pytest.mark.asyncio
    async def test_all_requests_up_to_limit_are_allowed(self):
        limiter = _make_limiter(max_requests=5)
        for i in range(5):
            result = await limiter.is_allowed("user:1")
            assert result.allowed is True

    @pytest.mark.asyncio
    async def test_result_limit_field_matches_config(self):
        limiter = _make_limiter(max_requests=42)
        result = await limiter.is_allowed("user:1")
        assert result.limit == 42


class TestSlidingWindowCounterDeniesOverLimit:
    @pytest.mark.asyncio
    async def test_request_at_limit_plus_one_is_denied(self):
        limiter = _make_limiter(max_requests=3)
        for _ in range(3):
            await limiter.is_allowed("user:1")

        result = await limiter.is_allowed("user:1")
        assert result.allowed is False
        assert result.remaining == 0
        assert result.retry_after_seconds is not None

    @pytest.mark.asyncio
    async def test_separate_keys_are_independent(self):
        limiter = _make_limiter(max_requests=2)
        await limiter.is_allowed("user:1")
        await limiter.is_allowed("user:1")

        assert (await limiter.is_allowed("user:1")).allowed is False
        assert (await limiter.is_allowed("user:2")).allowed is True


class TestSlidingWindowCounterResetAfterWindow:
    @pytest.mark.asyncio
    @patch("app.limiter.sliding_window_counter.time")
    async def test_previous_window_weight_decays(self, mock_time):
        mock_time.time.return_value = 5.0
        limiter = _make_limiter(max_requests=3, window_seconds=10)

        for _ in range(3):
            await limiter.is_allowed("user:1")
        assert (await limiter.is_allowed("user:1")).allowed is False

        mock_time.time.return_value = 15.0
        result = await limiter.is_allowed("user:1")
        assert result.allowed is True

    @pytest.mark.asyncio
    @patch("app.limiter.sliding_window_counter.time")
    async def test_fully_expired_window_allows_full_budget(self, mock_time):
        mock_time.time.return_value = 5.0
        limiter = _make_limiter(max_requests=3, window_seconds=10)
        for _ in range(3):
            await limiter.is_allowed("user:1")

        mock_time.time.return_value = 25.0
        for i in range(3):
            result = await limiter.is_allowed("user:1")
            assert result.allowed is True


class TestSlidingWindowCounterBoundary:
    @pytest.mark.asyncio
    @patch("app.limiter.sliding_window_counter.time")
    async def test_partially_rejects_boundary_burst(self, mock_time):
        mock_time.time.return_value = 9.5
        limiter = _make_limiter(max_requests=5, window_seconds=10)
        for _ in range(5):
            await limiter.is_allowed("user:1")

        mock_time.time.return_value = 10.5
        r1 = await limiter.is_allowed("user:1")
        assert r1.allowed is True

        r2 = await limiter.is_allowed("user:1")
        assert r2.allowed is False
