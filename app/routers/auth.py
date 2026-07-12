"""
File: auth.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from fastapi import APIRouter

from app.config import settings
from app.core import UnauthorizedException
from app.db import DbSessionDep
from app.dependecies import CurrentActorDep
from app.schemas.api import (
    ActorResponse,
    LoginRequest,
    SuccessResponse,
    TokenResponse,
)
from app.services.auth_service import authenticate_actor, issue_tokens

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=SuccessResponse[TokenResponse])
async def login(
    credentials: LoginRequest, db: DbSessionDep
) -> SuccessResponse[TokenResponse]:
    """
    Authenticate a human actor by email/password and issue session tokens.

    Args:
        credentials: Email and password submitted by the client.
        db: Request-scoped async database session.

    Returns:
        SuccessResponse[TokenResponse]: Access + refresh tokens and the
            actor's role, on success.

    Raises:
        UnauthorizedException: If the credentials are invalid.
    """
    actor = await authenticate_actor(
        db, credentials.email, credentials.password
    )
    if actor is None:
        raise UnauthorizedException("Invalid email or password")

    access_token, refresh_token = issue_tokens(actor)
    return SuccessResponse(
        message="Login successful",
        data=TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            role=actor.role,
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        ),
    )


@router.get("/me", response_model=SuccessResponse[ActorResponse])
async def me(actor: CurrentActorDep) -> SuccessResponse[ActorResponse]:
    """
    Return the actor bound to the current session, proving session
    validation is enforced at the service layer.

    Args:
        actor: Actor resolved from a valid bearer token.

    Returns:
        SuccessResponse[ActorResponse]: The current actor's public fields.
    """
    return SuccessResponse(
        data=ActorResponse(
            id=str(actor.id),
            name=actor.name,
            email=actor.email,
            role=actor.role,
        )
    )
