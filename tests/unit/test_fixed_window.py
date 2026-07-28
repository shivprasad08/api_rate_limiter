"""Unit tests for the Fixed Window rate limiter."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.limiter.fixed_window import FixedWindowLimiter


def _make_limiter(max_requests: int = 5, window_seconds: int = 10) -> FixedWindowLimiter:
    return FixedWindowLimiter(max_requests=max_requests, window_seconds=window_seconds)


class TestFixedWindowAllowsUnderLimit:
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
            assert result.allowed is True, f"Request {i+1} should be allowed"
            assert result.remaining == 4 - i

    @pytest.mark.asyncio
    async def test_result_limit_field_matches_config(self):
        limiter = _make_limiter(max_requests=42)
        result = await limiter.is_allowed("user:1")
        assert result.limit == 42


class TestFixedWindowDeniesOverLimit:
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


class TestFixedWindowResetAfterWindow:
    """(c) The limit resets after the window period passes."""

    @pytest.mark.asyncio
    @patch("app.limiter.fixed_window.time")
    async def test_counter_resets_in_new_window(self, mock_time):
        mock_time.time.return_value = 5.0
        limiter = _make_limiter(max_requests=3, window_seconds=10)

        for _ in range(3):
            await limiter.is_allowed("user:1")

        assert (await limiter.is_allowed("user:1")).allowed is False

        mock_time.time.return_value = 15.0
        result = await limiter.is_allowed("user:1")
        assert result.allowed is True
        assert result.remaining == 2


class TestFixedWindowBoundaryBurst:
    """(d) Fixed window *incorrectly* allows a boundary burst.

    This test documents the problem — the complementary test in
    ``test_sliding_window_log.py`` shows that the log-based limiter
    correctly rejects this burst.
    """

    @pytest.mark.asyncio
    @patch("app.limiter.fixed_window.time")
    async def test_allows_double_burst_at_window_boundary(self, mock_time):
        mock_time.time.return_value = 9.5
        limiter = _make_limiter(max_requests=5, window_seconds=10)

        for _ in range(5):
            result = await limiter.is_allowed("user:1")
            assert result.allowed is True

        mock_time.time.return_value = 10.5
        for _ in range(5):
            result = await limiter.is_allowed("user:1")
            assert result.allowed is True  # Fixed window resets — all pass!
