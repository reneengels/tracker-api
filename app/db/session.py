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

# Ticket 14: PgBouncer runs in transaction pooling mode in front of `db` —
# a client's underlying physical connection can change between
# transactions, which breaks asyncpg's server-side prepared-statement
# cache (a statement prepared on one physical connection may not exist on
# the next one handed out for the same logical session). Disabling it via
# `statement_cache_size=0` is the standard, documented fix for asyncpg +
# PgBouncer transaction-mode pooling — it only removes a wire-protocol
# optimization, it does not change query results. Only applies to the
# asyncpg driver; unit tests use their own separate SQLite engine and
# never see this arg.
_connect_args = (
    {"statement_cache_size": 0}
    if settings.DATABASE_URL.startswith("postgresql+asyncpg")
    else {}
)

engine = create_async_engine(
    settings.DATABASE_URL, pool_pre_ping=True, connect_args=_connect_args
)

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
