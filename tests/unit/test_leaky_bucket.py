"""Unit tests for the Leaky Bucket rate limiter."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.limiter.leaky_bucket import LeakyBucketLimiter


def _make_limiter(capacity: int = 5, leak_rate: float = 1.0) -> LeakyBucketLimiter:
    return LeakyBucketLimiter(capacity=capacity, leak_rate=leak_rate)


class TestLeakyBucketAllowsUnderLimit:
    @pytest.mark.asyncio
    async def test_first_request_is_allowed(self):
        limiter = _make_limiter(capacity=5)
        result = await limiter.is_allowed("user:1")
        assert result.allowed is True
        assert result.remaining == 4
        assert result.retry_after_seconds is None

    @pytest.mark.asyncio
    async def test_requests_up_to_capacity_are_allowed(self):
        limiter = _make_limiter(capacity=5)
        for i in range(5):
            result = await limiter.is_allowed("user:1")
            assert result.allowed is True

    @pytest.mark.asyncio
    async def test_result_limit_field_matches_capacity(self):
        limiter = _make_limiter(capacity=42)
        result = await limiter.is_allowed("user:1")
        assert result.limit == 42


class TestLeakyBucketDeniesOverLimit:
    @pytest.mark.asyncio
    async def test_request_at_capacity_plus_one_is_denied(self):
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


class TestLeakyBucketDrainOverTime:
    @pytest.mark.asyncio
    @patch("app.limiter.leaky_bucket.time")
    async def test_bucket_drains_and_allows_new_requests(self, mock_time):
        mock_time.time.return_value = 100.0
        limiter = _make_limiter(capacity=3, leak_rate=1.0)
        for _ in range(3):
            await limiter.is_allowed("user:1")
        assert (await limiter.is_allowed("user:1")).allowed is False

        mock_time.time.return_value = 102.0
        result = await limiter.is_allowed("user:1")
        assert result.allowed is True

    @pytest.mark.asyncio
    @patch("app.limiter.leaky_bucket.time")
    async def test_bucket_fully_drains_after_enough_time(self, mock_time):
        mock_time.time.return_value = 100.0
        limiter = _make_limiter(capacity=3, leak_rate=1.0)
        for _ in range(3):
            await limiter.is_allowed("user:1")

        mock_time.time.return_value = 110.0
        for i in range(3):
            result = await limiter.is_allowed("user:1")
            assert result.allowed is True


class TestLeakyBucketBoundary:
    @pytest.mark.asyncio
    @patch("app.limiter.leaky_bucket.time")
    async def test_partial_drain_allows_one_more(self, mock_time):
        mock_time.time.return_value = 100.0
        limiter = _make_limiter(capacity=2, leak_rate=1.0)
        await limiter.is_allowed("user:1")
        await limiter.is_allowed("user:1")
        assert (await limiter.is_allowed("user:1")).allowed is False

        mock_time.time.return_value = 100.5
        result = await limiter.is_allowed("user:1")
        assert result.allowed is True

    @pytest.mark.asyncio
    @patch("app.limiter.leaky_bucket.time")
    async def test_no_time_elapsed_still_denied(self, mock_time):
        mock_time.time.return_value = 100.0
        limiter = _make_limiter(capacity=2, leak_rate=1.0)
        await limiter.is_allowed("user:1")
        await limiter.is_allowed("user:1")

        result = await limiter.is_allowed("user:1")
        assert result.allowed is False
        assert result.retry_after_seconds == 1.0
