"""
File: test_rate_limit.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from app.mcp.rate_limit import TokenBucketRateLimiter


class TestTokenBucketRateLimiter:
    """Ticket 07: in-memory per-token rate limiting for the MCP adapter."""

    def test_allows_calls_up_to_capacity(self) -> None:
        """Every call within the bucket's capacity is allowed."""
        limiter = TokenBucketRateLimiter(capacity=3, refill_per_second=0.0)
        assert limiter.allow("agent-1") is True
        assert limiter.allow("agent-1") is True
        assert limiter.allow("agent-1") is True

    def test_rejects_once_capacity_is_exhausted(self) -> None:
        """A call beyond capacity (with no refill) is rejected."""
        limiter = TokenBucketRateLimiter(capacity=2, refill_per_second=0.0)
        assert limiter.allow("agent-1") is True
        assert limiter.allow("agent-1") is True
        assert limiter.allow("agent-1") is False

    def test_buckets_are_independent_per_key(self) -> None:
        """One agent's exhausted bucket doesn't affect another's."""
        limiter = TokenBucketRateLimiter(capacity=1, refill_per_second=0.0)
        assert limiter.allow("agent-1") is True
        assert limiter.allow("agent-1") is False
        # A different agent's token is unaffected by agent-1 exhausting theirs.
        assert limiter.allow("agent-2") is True
