"""Unit tests for the Token Bucket rate limiter."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.limiter.token_bucket import TokenBucketLimiter


def _make_limiter(capacity: int = 5, refill_rate: float = 1.0) -> TokenBucketLimiter:
    return TokenBucketLimiter(capacity=capacity, refill_rate=refill_rate)


class TestTokenBucketAllowsUnderLimit:
    @pytest.mark.asyncio
    async def test_first_request_is_allowed(self):
        limiter = _make_limiter(capacity=5)
        result = await limiter.is_allowed("user:1")
        assert result.allowed is True
        assert result.remaining == 4
        assert result.retry_after_seconds is None

    @pytest.mark.asyncio
    async def test_burst_up_to_capacity_is_allowed(self):
        limiter = _make_limiter(capacity=5)
        for i in range(5):
            result = await limiter.is_allowed("user:1")
            assert result.allowed is True

    @pytest.mark.asyncio
    async def test_result_limit_field_matches_capacity(self):
        limiter = _make_limiter(capacity=42)
        result = await limiter.is_allowed("user:1")
        assert result.limit == 42


class TestTokenBucketDeniesOverLimit:
    @pytest.mark.asyncio
    async def test_request_after_capacity_exhausted_is_denied(self):
        limiter = _make_limiter(capacity=3)
        for _ in range(3):
            await limiter.is_allowed("user:1")

        result = await limiter.is_allowed("user:1")
        assert result.allowed is False
        assert result.remaining == 0
        assert result.retry_after_seconds is not None

    @pytest.mark.asyncio
    async def test_separate_keys_are_independent(self):
        limiter = _make_limiter(capacity=2)
        await limiter.is_allowed("user:1")
        await limiter.is_allowed("user:1")

        assert (await limiter.is_allowed("user:1")).allowed is False
        assert (await limiter.is_allowed("user:2")).allowed is True


class TestTokenBucketRefill:
    @pytest.mark.asyncio
    @patch("app.limiter.token_bucket.time")
    async def test_tokens_refill_after_time_passes(self, mock_time):
        mock_time.time.return_value = 100.0
        limiter = _make_limiter(capacity=3, refill_rate=1.0)
        for _ in range(3):
            await limiter.is_allowed("user:1")
        assert (await limiter.is_allowed("user:1")).allowed is False

        mock_time.time.return_value = 102.0
        result = await limiter.is_allowed("user:1")
        assert result.allowed is True
        assert result.remaining == 1

    @pytest.mark.asyncio
    @patch("app.limiter.token_bucket.time")
    async def test_tokens_cap_at_capacity(self, mock_time):
        mock_time.time.return_value = 100.0
        limiter = _make_limiter(capacity=3, refill_rate=10.0)
        await limiter.is_allowed("user:1")

        mock_time.time.return_value = 200.0
        result = await limiter.is_allowed("user:1")
        assert result.allowed is True
        assert result.remaining == 2


class TestTokenBucketBoundary:
    @pytest.mark.asyncio
    @patch("app.limiter.token_bucket.time")
    async def test_partial_refill_not_enough_for_request(self, mock_time):
        mock_time.time.return_value = 100.0
        limiter = _make_limiter(capacity=2, refill_rate=1.0)
        await limiter.is_allowed("user:1")
        await limiter.is_allowed("user:1")
        assert (await limiter.is_allowed("user:1")).allowed is False

        mock_time.time.return_value = 100.5
        result = await limiter.is_allowed("user:1")
        assert result.allowed is False
        assert result.retry_after_seconds > 0
