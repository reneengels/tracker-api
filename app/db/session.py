"""
File: session.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)

async_session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    """Base declarative class for ORM models."""


async def get_db_session() -> AsyncGenerator[AsyncSession]:
    """
    Yield a request-scoped async database session.

    Yields:
        AsyncSession: SQLAlchemy async session bound to the app engine.
    """
    async with async_session_factory() as session:
        yield session


DbSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
