"""
File: test_connection.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.db import engine


@pytest.mark.integration
async def test_can_connect_to_real_database() -> None:
    """
    Prove real connectivity to Postgres via the configured async engine.

    Skipped when no Postgres instance is reachable at `DATABASE_URL` (e.g.
    when the `db` service from `docker-compose.yml` isn't running), so this
    suite stays green in environments without Docker while still exercising
    the real connection whenever a database is available.
    """
    try:
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT 1"))
            assert result.scalar() == 1
    except (OperationalError, OSError) as exc:
        pytest.skip(f"Postgres not reachable, skipping: {exc}")
