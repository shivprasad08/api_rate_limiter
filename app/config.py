"""Application configuration loaded from environment variables."""

import json
from enum import Enum
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings


class AlgorithmType(str, Enum):
    """Supported rate limiting algorithms."""

    FIXED_WINDOW = "fixed_window"
    SLIDING_WINDOW_LOG = "sliding_window_log"
    SLIDING_WINDOW_COUNTER = "sliding_window_counter"
    TOKEN_BUCKET = "token_bucket"
    LEAKY_BUCKET = "leaky_bucket"
    REDIS_SLIDING_WINDOW_LOG = "redis_sliding_window_log"
    REDIS_SLIDING_WINDOW_COUNTER = "redis_sliding_window_counter"
    REDIS_TOKEN_BUCKET = "redis_token_bucket"


class ScopeType(str, Enum):
    """Scope of the rate limit rule."""

    IP = "ip"
    API_KEY = "api_key"
    ENDPOINT = "endpoint"
    GLOBAL = "global"


class RateLimitRule(BaseModel):
    """A single rate limiting rule.

    A client can be subject to multiple rules simultaneously.
    If ANY rule is breached, the request is denied.
    """

    scope: ScopeType = Field(..., description="The scope of this rule (e.g., ip, api_key, endpoint, global)")
    limit: int = Field(..., description="Maximum number of requests allowed")
    window_seconds: int = Field(..., description="Window size in seconds")
    algorithm: AlgorithmType = Field(..., description="The algorithm to use for this rule")

    # Extra parameters depending on the algorithm (e.g. for token bucket)
    refill_rate: float | None = None
    capacity: int | None = None
    leak_rate: float | None = None

    @model_validator(mode="before")
    @classmethod
    def set_algorithm_defaults(cls, data: dict[str, Any]) -> dict[str, Any]:
        """Set default capacity and refill_rate for token/leaky buckets if missing."""
        algo = data.get("algorithm", "")
        limit = data.get("limit")

        if "token_bucket" in algo:
            if "capacity" not in data:
                data["capacity"] = limit
            if "refill_rate" not in data:
                data["refill_rate"] = limit / float(data.get("window_seconds", 60))
        elif "leaky_bucket" in algo:
            if "capacity" not in data:
                data["capacity"] = limit
            if "leak_rate" not in data:
                data["leak_rate"] = limit / float(data.get("window_seconds", 60))
        return data


class Settings(BaseSettings):
    """Rate limiter configuration.

    Values are read from environment variables or a .env file.
    """

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Behavior
    # If fail_open is True, we prioritize AVAILABILITY: if Redis goes down,
    # we allow all traffic rather than blocking it. Good for public, read-heavy APIs.
    # If fail_open is False, we prioritize SAFETY: if Redis goes down,
    # we block traffic. Essential for payment endpoints, expensive LLM calls, etc.
    # The actual engineering judgment here: we default to True for generic APIs,
    # but for high-risk endpoints, it should be overridable to False.
    fail_open: bool = True

    # Logging
    log_level: str = "INFO"

    # Rules - a JSON list of RateLimitRule objects
    # Default is a fallback rule if nothing is provided
    rate_limit_rules_json: str = '[{"scope": "ip", "limit": 100, "window_seconds": 60, "algorithm": "sliding_window_counter"}]'
    
    # Excluded paths - a JSON list of paths that bypass rate limiting
    excluded_paths_json: str = '["/health", "/metrics", "/api/stats", "/favicon.ico", "/dashboard", "/docs", "/openapi.json", "/redoc"]'

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}

    @property
    def rate_limit_rules(self) -> list[RateLimitRule]:
        """Parse the JSON string into a list of RateLimitRule objects."""
        rules_dict = json.loads(self.rate_limit_rules_json)
        return [RateLimitRule(**r) for r in rules_dict]

    @property
    def excluded_paths(self) -> set[str]:
        """Parse the JSON string into a set of excluded paths."""
        paths_list = json.loads(self.excluded_paths_json)
        return set(paths_list)


@lru_cache
def get_settings() -> Settings:
    """Return cached settings singleton."""
    return Settings()
