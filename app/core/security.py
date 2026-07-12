"""
File: security.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import UTC, datetime, timedelta
from enum import StrEnum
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
