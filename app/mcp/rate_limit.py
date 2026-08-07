"""
File: rate_limit.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import time


class TokenBucketRateLimiter:
    """
    Simple in-memory per-key token-bucket rate limiter.

    No Redis in the MVP (docs/04-arquitetura-tecnica.md discards it —
    Postgres already covers the event bus, and Processo B runs as a
    single instance) — an in-process bucket per agent token is
    sufficient to stop a misconfigured agent from saturating the MCP
    adapter (docs/04-arquitetura-tecnica.md §7).
    """

    def __init__(self, capacity: int = 20, refill_per_second: float = 2.0):
        """
        Args:
            capacity: Maximum burst size (tokens a key can spend at once).
            refill_per_second: Steady-state allowed rate.
        """
        self._capacity = capacity
        self._refill_per_second = refill_per_second
        self._buckets: dict[str, tuple[float, float]] = {}

    def allow(self, key: str) -> bool:
        """
        Check and consume one token for `key`.

        Args:
            key: Rate-limit bucket key — the agent token's id.

        Returns:
            bool: True if the call is allowed (a token was consumed),
            False if the key is currently rate-limited.
        """
        now = time.monotonic()
        tokens, last_refill = self._buckets.get(key, (self._capacity, now))
        tokens = min(
            self._capacity,
            tokens + (now - last_refill) * self._refill_per_second,
        )
        if tokens < 1:
            self._buckets[key] = (tokens, now)
            return False
        self._buckets[key] = (tokens - 1, now)
        return True
