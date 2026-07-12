"""
File: health.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from fastapi import APIRouter
from sqlalchemy import text

from app.db import DbSessionDep
from app.schemas.api import HealthResponse, SuccessResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=SuccessResponse[HealthResponse])
async def health(db: DbSessionDep) -> SuccessResponse[HealthResponse]:
    """
    Health check endpoint. Proves real connectivity to Postgres.

    Args:
        db: Request-scoped async database session.

    Returns:
        SuccessResponse[HealthResponse]: Standardized health status response,
            including the database connectivity status.
    """
    await db.execute(text("SELECT 1"))
    return SuccessResponse(
        message="Service is healthy",
        data=HealthResponse(status="ok", database="ok"),
    )
