"""
File: test_security.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.config import settings
from app.core.security import (
    InvalidTokenError,
    TokenType,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)


@pytest.mark.unit
class TestPasswordHashing:
    """Password hashing never stores or compares plaintext."""

    def test_hash_is_not_the_plaintext_password(self) -> None:
        """The stored hash must never equal the original password."""
        assert hash_password("correct horse battery staple") != (
            "correct horse battery staple"
        )

    def test_verify_password_accepts_the_matching_password(self) -> None:
        """The original password verifies against its own hash."""
        hashed = hash_password("s3cr3t")
        assert verify_password("s3cr3t", hashed) is True

    def test_verify_password_rejects_a_wrong_password(self) -> None:
        """A different password must not verify against the hash."""
        hashed = hash_password("s3cr3t")
        assert verify_password("wrong", hashed) is False


@pytest.mark.unit
class TestTokens:
    """Access/refresh token issuance and validation."""

    def test_access_token_roundtrips_subject_and_role(self) -> None:
        """An access token decodes back to its original subject/role."""
        token = create_access_token("actor-123", "PO")
        payload = decode_token(token, TokenType.ACCESS)

        assert payload["sub"] == "actor-123"
        assert payload["role"] == "PO"
        assert payload["type"] == "access"

    def test_refresh_token_roundtrips_subject_and_role(self) -> None:
        """A refresh token decodes back to its original subject/role."""
        token = create_refresh_token("actor-123", "Dev")
        payload = decode_token(token, TokenType.REFRESH)

        assert payload["sub"] == "actor-123"
        assert payload["role"] == "Dev"
        assert payload["type"] == "refresh"

    def test_decoding_an_access_token_as_a_refresh_token_is_rejected(
        self,
    ) -> None:
        """An access token must not work where a refresh token is expected."""
        token = create_access_token("actor-123", "PO")
        with pytest.raises(InvalidTokenError):
            decode_token(token, TokenType.REFRESH)

    def test_expired_token_is_rejected(self) -> None:
        """A token past its `exp` claim is rejected as invalid."""
        expired_payload = {
            "sub": "actor-123",
            "role": "PO",
            "type": "access",
            "iat": datetime.now(UTC) - timedelta(hours=2),
            "exp": datetime.now(UTC) - timedelta(hours=1),
        }
        expired_token = jwt.encode(
            expired_payload,
            settings.SECRET_KEY,
            algorithm=settings.JWT_ALGORITHM,
        )

        with pytest.raises(InvalidTokenError):
            decode_token(expired_token, TokenType.ACCESS)

    def test_token_signed_with_a_different_key_is_rejected(self) -> None:
        """A token signed with a foreign key must fail signature validation."""
        forged = jwt.encode(
            {
                "sub": "actor-123",
                "role": "Admin",
                "type": "access",
                "iat": datetime.now(UTC),
                "exp": datetime.now(UTC) + timedelta(minutes=30),
            },
            "a-different-secret",
            algorithm=settings.JWT_ALGORITHM,
        )

        with pytest.raises(InvalidTokenError):
            decode_token(forged, TokenType.ACCESS)
