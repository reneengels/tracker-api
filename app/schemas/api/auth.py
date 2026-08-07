"""
File: auth.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from pydantic import BaseModel, EmailStr

from app.models import ActorRole


class LoginRequest(BaseModel):
    """Human login credentials."""

    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    """Session tokens issued on successful login."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    role: ActorRole
    expires_in: int


class ActorResponse(BaseModel):
    """Public-facing view of the currently authenticated actor."""

    id: str
    name: str
    email: str | None
    role: ActorRole
