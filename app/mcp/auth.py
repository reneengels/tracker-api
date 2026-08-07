"""
File: auth.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from starlette.middleware.base import (
    BaseHTTPMiddleware,
    RequestResponseEndpoint,
)
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.db import async_session_factory
from app.mcp.rate_limit import TokenBucketRateLimiter
from app.services.agent_token_service import resolve_agent_token

# Deliberately not the SDK's `token_verifier`/`AuthSettings` mechanism: that
# machinery is built around OAuth 2.1 protected-resource semantics (it
# requires `issuer_url`/`resource_server_url` and would expose OAuth
# discovery metadata endpoints), which doesn't match this ticket's simpler
# model — a single opaque, individually-minted, out-of-band token per agent
# (docs/04-arquitetura-tecnica.md §8), not an OAuth-issued credential. A
# small ASGI middleware doing our own bearer-token lookup is simpler and
# more honest about what's actually being verified.
_rate_limiter = TokenBucketRateLimiter()


class AgentTokenAuthMiddleware(BaseHTTPMiddleware):
    """
    Authenticates every MCP HTTP request via `Authorization: Bearer <token>`.

    Resolves the token to its `AgentToken` (and the `Actor` it belongs to)
    and stores both on `request.state.agent_token` / `request.state.actor`
    for tool functions to read via `Context.request_context.request.state`.
    Also enforces a per-token rate limit (docs/04-arquitetura-tecnica.md §7)
    before any MCP protocol handling occurs.
    """

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        """
        Args:
            request: The incoming HTTP request.
            call_next: Continues to the wrapped MCP ASGI app.

        Returns:
            Response: A 401/429 JSON response if auth/rate-limiting
            rejects the request, otherwise the wrapped app's response.
        """
        auth_header = request.headers.get("authorization", "")
        if not auth_header.lower().startswith("bearer "):
            return JSONResponse(
                {"error": "Missing or malformed Authorization header"},
                status_code=401,
            )
        raw_token = auth_header[len("bearer ") :].strip()

        async with async_session_factory() as db:
            agent_token = await resolve_agent_token(db, raw_token)
            if agent_token is None:
                return JSONResponse(
                    {"error": "Invalid or revoked agent token"},
                    status_code=401,
                )

            if not _rate_limiter.allow(str(agent_token.id)):
                return JSONResponse(
                    {"error": "Rate limit exceeded for this agent token"},
                    status_code=429,
                )

            request.state.agent_token = agent_token
            request.state.actor_id = agent_token.actor_id

        return await call_next(request)
