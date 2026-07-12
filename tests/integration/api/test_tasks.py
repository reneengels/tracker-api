"""
File: test_tasks.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from collections.abc import AsyncGenerator, Generator

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.db import Base, async_session_factory, engine, get_db_session
from app.main import app
from app.models import (
    Actor,
    ActorRole,
    ActorType,
    StatusTransition,
    Task,
    TaskStatus,
)


@pytest.fixture
async def real_db_session() -> AsyncGenerator[AsyncSession]:
    """
    A session bound to the real Postgres configured via `DATABASE_URL`.

    Skips (rather than fails) when no Postgres instance is reachable,
    matching the pattern in `tests/integration/database/test_connection.py`
    and `tests/integration/api/test_auth.py`.
    """
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    except (OperationalError, OSError) as exc:
        pytest.skip(f"Postgres not reachable, skipping: {exc}")

    async with async_session_factory() as session:
        yield session
        await session.rollback()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest.fixture
async def client(
    real_db_session: AsyncSession,
) -> AsyncGenerator[AsyncClient]:
    """`AsyncClient` wired to the app with the real Postgres session."""

    def _override() -> Generator[AsyncSession]:
        yield real_db_session

    app.dependency_overrides[get_db_session] = _override
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test"
    ) as async_client:
        yield async_client
    app.dependency_overrides.pop(get_db_session, None)


async def _seed_actor_and_token(db: AsyncSession) -> str:
    actor = Actor(
        type=ActorType.HUMAN,
        name="Test Dev",
        email="dev@factory.dev",
        role=ActorRole.DEV,
        active=True,
    )
    db.add(actor)
    await db.commit()
    await db.refresh(actor)
    return create_access_token(str(actor.id), actor.role.value)


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.integration
class TestCreateTask:
    """`POST /tasks` against a real Postgres-backed schema."""

    async def test_creates_task_with_sequential_task_key(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Two tasks created in a row get strictly increasing `FAC-` keys."""
        token = await _seed_actor_and_token(real_db_session)

        first = await client.post(
            "/tasks",
            json={"title": "Primeira tarefa"},
            headers=_auth_headers(token),
        )
        second = await client.post(
            "/tasks",
            json={"title": "Segunda tarefa"},
            headers=_auth_headers(token),
        )

        assert first.status_code == 201
        assert second.status_code == 201
        first_key = first.json()["data"]["task_key"]
        second_key = second.json()["data"]["task_key"]
        assert first_key.startswith("FAC-")
        assert second_key.startswith("FAC-")
        assert (
            int(second_key.removeprefix("FAC-"))
            == int(first_key.removeprefix("FAC-")) + 1
        )

    async def test_created_task_starts_in_triagem(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A freshly created task always starts in `TRIAGEM`."""
        token = await _seed_actor_and_token(real_db_session)

        response = await client.post(
            "/tasks",
            json={
                "title": "Nova demanda",
                "description": "Detalhes em markdown",
            },
            headers=_auth_headers(token),
        )

        assert response.status_code == 201
        data = response.json()["data"]
        assert data["status"] == "TRIAGEM"
        assert data["description"] == "Detalhes em markdown"
        assert data["return_count"] == 0

    async def test_requires_authentication(self, client: AsyncClient) -> None:
        """No bearer token at all is rejected with 401."""
        response = await client.post("/tasks", json={"title": "Sem login"})
        assert response.status_code == 401


@pytest.mark.integration
class TestListTasks:
    """`GET /tasks` against a real Postgres-backed schema."""

    async def test_lists_created_tasks(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Every created task shows up in the list."""
        token = await _seed_actor_and_token(real_db_session)
        await client.post(
            "/tasks", json={"title": "Tarefa A"}, headers=_auth_headers(token)
        )
        await client.post(
            "/tasks", json={"title": "Tarefa B"}, headers=_auth_headers(token)
        )

        response = await client.get("/tasks", headers=_auth_headers(token))

        assert response.status_code == 200
        titles = {task["title"] for task in response.json()["data"]}
        assert titles == {"Tarefa A", "Tarefa B"}


@pytest.mark.integration
class TestTransitionTask:
    """`POST /tasks/{id}/transitions` — the sole write-port for status."""

    async def test_valid_transition_writes_a_status_transition_row(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A legal move updates the task and records the transition."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Mover para Backlog"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]

        response = await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "BACKLOG", "reason": "Specs fechadas"},
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        assert response.json()["data"]["status"] == "BACKLOG"

        result = await real_db_session.execute(
            text(
                "SELECT from_status, to_status, reason FROM status_transition "
                "WHERE task_id = :task_id"
            ),
            {"task_id": task_id},
        )
        row = result.one()
        assert row.from_status == "TRIAGEM"
        assert row.to_status == "BACKLOG"
        assert row.reason == "Specs fechadas"

    async def test_invalid_transition_is_rejected(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Skipping the chain (Triagem -> Pronto) is rejected with PT-BR."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Não pode pular etapas"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]

        response = await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "PRONTO"},
            headers=_auth_headers(token),
        )

        assert response.status_code == 409
        assert "Triagem" in response.json()["message"]
        assert "Pronto" in response.json()["message"]

    async def test_transitioning_an_unknown_task_returns_404(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A well-formed but non-existent task id returns 404, not 500."""
        token = await _seed_actor_and_token(real_db_session)

        response = await client.post(
            "/tasks/00000000-0000-0000-0000-000000000000/transitions",
            json={"to_status": "BACKLOG"},
            headers=_auth_headers(token),
        )

        assert response.status_code == 404


@pytest.mark.integration
class TestStatusTransitionAppendOnly:
    """The append-only guarantee on `status_transition`, enforced by the app
    contract (no UPDATE/DELETE code path) and, in real Postgres, a trigger.
    """

    async def test_direct_sql_update_is_rejected_by_the_database(
        self, real_db_session: AsyncSession
    ) -> None:
        """Even a raw SQL UPDATE against the table is rejected by Postgres."""
        actor = Actor(
            type=ActorType.HUMAN,
            name="Test Dev",
            email="dev2@factory.dev",
            role=ActorRole.DEV,
            active=True,
        )
        real_db_session.add(actor)
        await real_db_session.commit()
        await real_db_session.refresh(actor)

        task = Task(task_key="FAC-append-only", title="Para testar append-only")
        real_db_session.add(task)
        await real_db_session.commit()
        await real_db_session.refresh(task)

        transition = StatusTransition(
            task_id=task.id,
            from_status=TaskStatus.TRIAGEM,
            to_status=TaskStatus.BACKLOG,
            actor_id=actor.id,
        )
        real_db_session.add(transition)
        await real_db_session.commit()

        update_stmt = text(
            "UPDATE status_transition SET reason = 'hacked' "
            "WHERE task_id = :task_id"
        )
        with pytest.raises(DBAPIError, match="append-only"):
            await real_db_session.execute(update_stmt, {"task_id": task.id})
        await real_db_session.rollback()

    async def test_direct_sql_delete_is_rejected_by_the_database(
        self, real_db_session: AsyncSession
    ) -> None:
        """A raw SQL DELETE against the table is rejected by Postgres."""
        actor = Actor(
            type=ActorType.HUMAN,
            name="Test Dev",
            email="dev3@factory.dev",
            role=ActorRole.DEV,
            active=True,
        )
        real_db_session.add(actor)
        await real_db_session.commit()
        await real_db_session.refresh(actor)

        task = Task(task_key="FAC-append-only-2", title="Para testar delete")
        real_db_session.add(task)
        await real_db_session.commit()
        await real_db_session.refresh(task)

        transition = StatusTransition(
            task_id=task.id,
            from_status=TaskStatus.TRIAGEM,
            to_status=TaskStatus.BACKLOG,
            actor_id=actor.id,
        )
        real_db_session.add(transition)
        await real_db_session.commit()

        delete_stmt = text(
            "DELETE FROM status_transition WHERE task_id = :task_id"
        )
        with pytest.raises(DBAPIError, match="append-only"):
            await real_db_session.execute(delete_stmt, {"task_id": task.id})
        await real_db_session.rollback()
