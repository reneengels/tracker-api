"""
File: security.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import UTC, datetime, timedelta
from enum import StrEnum
import hashlib
import secrets
from typing import Any

import bcrypt
import jwt

from app.config import settings


class TokenType(StrEnum):
    """Distinguishes an access token from a refresh token in the JWT payload."""

    ACCESS = "access"
    REFRESH = "refresh"


class InvalidTokenError(Exception):
    """Raised when a JWT is malformed, expired, or has an unexpected type."""


def hash_password(password: str) -> str:
    """
    Hash a plaintext password for storage.

    Args:
        password: Plaintext password.

    Returns:
        str: bcrypt hash, safe to persist.
    """
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode(
        "utf-8"
    )


def verify_password(password: str, password_hash: str) -> bool:
    """
    Check a plaintext password against a stored bcrypt hash.

    Args:
        password: Plaintext password to check.
        password_hash: Previously stored bcrypt hash.

    Returns:
        bool: True if the password matches the hash.
    """
    return bcrypt.checkpw(
        password.encode("utf-8"), password_hash.encode("utf-8")
    )


def generate_agent_token() -> str:
    """
    Generate a new opaque, high-entropy agent service token.

    Returns:
        str: A URL-safe random token, shown to the caller once (only the
        hash is persisted — see `hash_agent_token`).
    """
    return secrets.token_urlsafe(32)


def hash_agent_token(token: str) -> str:
    """
    Hash an opaque agent token for storage/lookup.

    Uses SHA-256, not bcrypt: this is a lookup-by-hash credential (like an
    API key) verified by an indexed equality query on `AgentToken.token_hash`,
    not a slow per-attempt password comparison — the token itself already
    carries enough entropy (`generate_agent_token`) that a fast hash is
    appropriate and lets the server look it up directly instead of
    comparing against every stored hash.

    Args:
        token: The plaintext opaque token presented by the agent.

    Returns:
        str: Hex-encoded SHA-256 digest.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _create_token(
    subject: str, role: str, token_type: TokenType, expires_delta: timedelta
) -> str:
    """Encode a JWT with `sub`, `role`, `type` and `exp` claims."""
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "type": token_type.value,
        "iat": now,
        "exp": now + expires_delta,
    }
    return jwt.encode(
        payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM
    )


def create_access_token(actor_id: str, role: str) -> str:
    """
    Create a short-lived session JWT for a logged-in actor.

    Args:
        actor_id: Actor UUID (stringified) to embed as the `sub` claim.
        role: Actor's role, embedded as the `role` claim for RBAC.

    Returns:
        str: Encoded access token.
    """
    return _create_token(
        actor_id,
        role,
        TokenType.ACCESS,
        timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    )


def create_refresh_token(actor_id: str, role: str) -> str:
    """
    Create a longer-lived refresh token for a logged-in actor.

    Args:
        actor_id: Actor UUID (stringified) to embed as the `sub` claim.
        role: Actor's role, embedded as the `role` claim.

    Returns:
        str: Encoded refresh token.
    """
    return _create_token(
        actor_id,
        role,
        TokenType.REFRESH,
        timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    )


def decode_token(token: str, expected_type: TokenType) -> dict[str, Any]:
    """
    Decode and validate a JWT, enforcing the expected token type.

    Args:
        token: Encoded JWT string.
        expected_type: Whether an access or refresh token is expected.

    Returns:
        dict[str, Any]: Decoded claims (`sub`, `role`, `type`, `iat`, `exp`).

    Raises:
        InvalidTokenError: If the token is expired, malformed, or of the
            wrong type.
    """
    try:
        payload = jwt.decode(
            token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
        )
    except jwt.PyJWTError as exc:
        raise InvalidTokenError(f"Invalid token: {exc!s}") from exc

    if payload.get("type") != expected_type.value:
        raise InvalidTokenError(
            f"Expected a {expected_type.value!s} token, got "
            f"{payload.get('type')!s}"
        )

    return payload
