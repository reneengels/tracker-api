"""
File: conftest.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from collections.abc import Generator

from fastapi.testclient import TestClient
import pytest

from app.db import get_db_session
from app.main import app


@pytest.fixture
def client() -> TestClient:
    """
    Fixture que retorna um TestClient para testar a API.

    Returns:
        TestClient: Cliente de teste do FastAPI.
    """
    return TestClient(app)


class _FakeResult:
    """Fake SQLAlchemy result for a `SELECT 1` health check."""

    def scalar(self) -> int:
        """Return the literal `1`, mimicking a real `SELECT 1` result."""
        return 1


class _FakeSession:
    """Fake async DB session that never touches a real Postgres instance."""

    async def execute(self, *args: object, **kwargs: object) -> _FakeResult:
        """Pretend to execute a statement and return a fake result."""
        return _FakeResult()


@pytest.fixture
def client_with_fake_db() -> Generator[TestClient]:
    """
    TestClient with the DB session dependency overridden.

    Isolates HTTP-contract tests that hit `/health` from needing a real
    Postgres connection (live connectivity is covered separately by
    `tests/integration/database/test_connection.py`, which skips itself
    when no database is reachable).

    Yields:
        TestClient: Client with `get_db_session` overridden to a fake.
    """

    def _override() -> Generator[_FakeSession]:
        yield _FakeSession()

    app.dependency_overrides[get_db_session] = _override
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db_session, None)
