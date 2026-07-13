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
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.db import Base, async_session_factory, engine, get_db_session
from app.dependecies import get_notification_sender
from app.main import app
from app.models import (
    Actor,
    ActorRole,
    ActorType,
    NotificationConfig,
    StatusTransition,
    Task,
    TaskStatus,
    WorkflowConfig,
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

    # `create_all` builds schema only — it doesn't run the data migration
    # that seeds `workflow_config` in real deployments, so this fixture
    # mirrors that seed (10 rows, one per status, wip_limit=NULL) to keep
    # the WIP-gate tests below meaningful.
    async with async_session_factory() as seed_session:
        seed_session.add_all(
            WorkflowConfig(status=status) for status in TaskStatus
        )
        await seed_session.commit()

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


async def _force_task_status(
    db: AsyncSession, task_id: str, status: TaskStatus
) -> None:
    """Set a task's status directly, bypassing `TransitionService`.

    Test-setup-only shortcut to reach a precondition status (e.g. Review
    Humano/QA) without walking every legal edge in the graph.
    """
    await db.execute(
        text("UPDATE task SET status = :status WHERE id = :task_id"),
        {"status": status.value, "task_id": task_id},
    )
    await db.commit()


@pytest.mark.integration
class TestReworkAutomations:
    """Ticket 03: Review Humano/QA → Rework side-effects."""

    @pytest.mark.parametrize(
        "origin_status", [TaskStatus.REVIEW_HUMANO, TaskStatus.QA]
    )
    async def test_rework_return_sets_automation_fields(
        self,
        client: AsyncClient,
        real_db_session: AsyncSession,
        origin_status: TaskStatus,
    ) -> None:
        """Rejecting from Review Humano or QA derives the rework fields."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Reprovado no gargalo"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]
        await _force_task_status(real_db_session, task_id, origin_status)

        response = await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "REWORK", "reason": "Faltou tratar erro X"},
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        data = response.json()["data"]
        assert data["status"] == "REWORK"
        assert data["rework_origin_stage"] == origin_status.value
        assert data["return_count"] == 1
        assert data["type"] == "REWORK"
        assert data["priority"] == "HIGH"  # escalated one step from NORMAL
        assert data["last_return_reason"] == "Faltou tratar erro X"

    async def test_rework_reason_is_also_written_as_a_comment(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """The optional reason is a single input, written to two places."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Comentário automático"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]
        await _force_task_status(
            real_db_session, task_id, TaskStatus.REVIEW_HUMANO
        )

        response = await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "REWORK", "reason": "Quebrou o teste E2E"},
            headers=_auth_headers(token),
        )
        assert response.status_code == 200

        result = await real_db_session.execute(
            text(
                "SELECT body, transition_id FROM comment "
                "WHERE task_id = :task_id"
            ),
            {"task_id": task_id},
        )
        row = result.one()
        assert row.body == "Quebrou o teste E2E"
        # The comment's transition_id must point at this same Rework move.
        transition_result = await real_db_session.execute(
            text(
                "SELECT id FROM status_transition WHERE task_id = :task_id "
                "ORDER BY created_at DESC LIMIT 1"
            ),
            {"task_id": task_id},
        )
        latest_transition_id = str(transition_result.scalar_one())
        assert str(row.transition_id) == latest_transition_id

    async def test_rework_without_reason_leaves_no_comment(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """The comment is opt-in — no reason means no comment row."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Sem motivo"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]
        await _force_task_status(real_db_session, task_id, TaskStatus.QA)

        await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "REWORK"},
            headers=_auth_headers(token),
        )

        result = await real_db_session.execute(
            text("SELECT id FROM comment WHERE task_id = :task_id"),
            {"task_id": task_id},
        )
        assert result.first() is None

    async def test_agentic_review_bounce_does_not_increment_return_count(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Review Agêntico → Em Progresso is a cheap loop, not formal rework."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Reprovado no review de agente"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]
        await _force_task_status(
            real_db_session, task_id, TaskStatus.REVIEW_AGENTICO
        )

        response = await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "EM_PROGRESSO"},
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        data = response.json()["data"]
        assert data["return_count"] == 0
        assert data["rework_origin_stage"] is None
        assert data["priority"] == "NORMAL"

    async def test_rework_in_progress_can_only_reenter_via_review_agentico(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A corrected rework task never returns direct to its origin stage."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Rework em andamento"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]
        await _force_task_status(
            real_db_session, task_id, TaskStatus.REVIEW_HUMANO
        )
        await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "REWORK"},
            headers=_auth_headers(token),
        )
        await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "EM_PROGRESSO"},
            headers=_auth_headers(token),
        )

        # The only legal edge out of Em Progresso is Review Agêntico —
        # never straight back to Review Humano, the origin stage.
        blocked = await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "REVIEW_HUMANO"},
            headers=_auth_headers(token),
        )
        allowed = await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "REVIEW_AGENTICO"},
            headers=_auth_headers(token),
        )

        assert blocked.status_code == 409
        assert allowed.status_code == 200
        data = allowed.json()["data"]
        assert data["status"] == "REVIEW_AGENTICO"
        # rework_origin_stage is sticky metadata — still set for metrics.
        assert data["rework_origin_stage"] == "REVIEW_HUMANO"


@pytest.mark.integration
class TestWipLimitGate:
    """Ticket 03: Backlog → Fila blocked when Review Humano/QA are full."""

    async def _release_to_backlog(
        self, client: AsyncClient, token: str, title: str
    ) -> str:
        create_response = await client.post(
            "/tasks", json={"title": title}, headers=_auth_headers(token)
        )
        task_id = create_response.json()["data"]["id"]
        await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "BACKLOG"},
            headers=_auth_headers(token),
        )
        return task_id

    async def test_blocks_release_when_gated_status_at_limit(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Review Humano at its configured limit blocks Backlog → Fila."""
        token = await _seed_actor_and_token(real_db_session)
        await real_db_session.execute(
            text(
                "UPDATE workflow_config SET wip_limit = 1 "
                "WHERE status = 'REVIEW_HUMANO'"
            )
        )
        await real_db_session.commit()
        occupying_task_id = await self._release_to_backlog(
            client, token, "Ocupando o gargalo"
        )
        await _force_task_status(
            real_db_session, occupying_task_id, TaskStatus.REVIEW_HUMANO
        )
        blocked_task_id = await self._release_to_backlog(
            client, token, "Deveria ser bloqueada"
        )

        response = await client.post(
            f"/tasks/{blocked_task_id}/transitions",
            json={"to_status": "FILA"},
            headers=_auth_headers(token),
        )

        assert response.status_code == 409
        assert "Review Humano" in response.json()["message"]
        assert "1/1" in response.json()["message"]

    async def test_releases_normally_when_under_limit(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Below the configured limit, the release proceeds normally."""
        token = await _seed_actor_and_token(real_db_session)
        await real_db_session.execute(
            text("UPDATE workflow_config SET wip_limit = 5 WHERE status = 'QA'")
        )
        await real_db_session.commit()
        task_id = await self._release_to_backlog(
            client, token, "Deveria liberar normalmente"
        )

        response = await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "FILA"},
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        assert response.json()["data"]["status"] == "FILA"

    async def test_releases_normally_when_no_limit_configured(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """`workflow_config` seeded with NULL limits never gates by default."""
        token = await _seed_actor_and_token(real_db_session)
        task_id = await self._release_to_backlog(
            client, token, "Sem limite configurado"
        )

        response = await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "FILA"},
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        assert response.json()["data"]["status"] == "FILA"

    async def test_workflow_config_is_seeded_for_every_status(
        self, real_db_session: AsyncSession
    ) -> None:
        """The migration seeds one row per status, all unconfigured."""
        result = await real_db_session.execute(select(WorkflowConfig))
        rows = {row.status: row.wip_limit for row in result.scalars().all()}
        assert set(rows.keys()) == set(TaskStatus)
        assert all(limit is None for limit in rows.values())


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


async def _seed_second_actor_and_token(db: AsyncSession) -> str:
    actor = Actor(
        type=ActorType.HUMAN,
        name="Second Dev",
        email="second-dev@factory.dev",
        role=ActorRole.DEV,
        active=True,
    )
    db.add(actor)
    await db.commit()
    await db.refresh(actor)
    return create_access_token(str(actor.id), actor.role.value)


@pytest.mark.integration
class TestCollaborators:
    """`POST`/`DELETE /tasks/{id}/collaborators` — human join/leave.

    Contract #2 from docs/04-arquitetura-tecnica.md §5: a pure set
    operation, independent of `version`, never touches `status`.
    """

    async def test_join_adds_the_authenticated_actor_as_a_collaborator(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Joining adds the caller to the task's collaborator list."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Pegar esta tarefa"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]

        response = await client.post(
            f"/tasks/{task_id}/collaborators", headers=_auth_headers(token)
        )

        assert response.status_code == 200
        collaborators = response.json()["data"]["collaborators"]
        assert len(collaborators) == 1
        assert collaborators[0]["type"] == "human"

    async def test_join_is_idempotent(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Joining twice leaves a single collaborator entry."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Join duas vezes"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]

        await client.post(
            f"/tasks/{task_id}/collaborators", headers=_auth_headers(token)
        )
        response = await client.post(
            f"/tasks/{task_id}/collaborators", headers=_auth_headers(token)
        )

        assert response.status_code == 200
        assert len(response.json()["data"]["collaborators"]) == 1

    async def test_join_does_not_change_status_or_require_version(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Joining leaves `status` and `version` exactly as they were."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Status intacto"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]
        original_status = create_response.json()["data"]["status"]
        original_version = create_response.json()["data"]["version"]

        response = await client.post(
            f"/tasks/{task_id}/collaborators", headers=_auth_headers(token)
        )

        data = response.json()["data"]
        assert data["status"] == original_status
        assert data["version"] == original_version

    async def test_multiple_actors_can_collaborate_simultaneously(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Two different actors can both join the same task."""
        first_token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Vários colaboradores"},
            headers=_auth_headers(first_token),
        )
        task_id = create_response.json()["data"]["id"]
        second_token = await _seed_second_actor_and_token(real_db_session)

        await client.post(
            f"/tasks/{task_id}/collaborators",
            headers=_auth_headers(first_token),
        )
        response = await client.post(
            f"/tasks/{task_id}/collaborators",
            headers=_auth_headers(second_token),
        )

        assert response.status_code == 200
        assert len(response.json()["data"]["collaborators"]) == 2

    async def test_leave_removes_only_the_authenticated_actor(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Leaving removes only the caller, not other collaborators."""
        first_token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Sair da tarefa"},
            headers=_auth_headers(first_token),
        )
        task_id = create_response.json()["data"]["id"]
        second_token = await _seed_second_actor_and_token(real_db_session)
        await client.post(
            f"/tasks/{task_id}/collaborators",
            headers=_auth_headers(first_token),
        )
        await client.post(
            f"/tasks/{task_id}/collaborators",
            headers=_auth_headers(second_token),
        )

        response = await client.request(
            "DELETE",
            f"/tasks/{task_id}/collaborators",
            headers=_auth_headers(first_token),
        )

        assert response.status_code == 200
        remaining = response.json()["data"]["collaborators"]
        assert len(remaining) == 1
        assert remaining[0]["name"] == "Second Dev"

    async def test_leave_is_idempotent_when_not_a_collaborator(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Leaving when never a collaborator is a no-op, not an error."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Nunca entrou"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]

        response = await client.request(
            "DELETE",
            f"/tasks/{task_id}/collaborators",
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        assert response.json()["data"]["collaborators"] == []


@pytest.mark.integration
class TestDependencies:
    """`POST`/`DELETE /tasks/{id}/dependencies` — "blocked by" references.

    Contract #3 from docs/04-arquitetura-tecnica.md §5: purely
    informational, independent of `version`, never touches `status`.
    """

    async def test_add_dependency_lists_the_blocker(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Adding a blocker surfaces it in `blocked_by`."""
        token = await _seed_actor_and_token(real_db_session)
        blocked = await client.post(
            "/tasks", json={"title": "Bloqueada"}, headers=_auth_headers(token)
        )
        blocker = await client.post(
            "/tasks",
            json={"title": "Bloqueadora"},
            headers=_auth_headers(token),
        )
        blocked_id = blocked.json()["data"]["id"]
        blocker_id = blocker.json()["data"]["id"]

        response = await client.post(
            f"/tasks/{blocked_id}/dependencies",
            json={"depends_on_task_id": blocker_id},
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        blocked_by = response.json()["data"]["blocked_by"]
        assert len(blocked_by) == 1
        assert blocked_by[0]["id"] == blocker_id

    async def test_add_dependency_is_idempotent(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Adding the same blocker twice leaves a single entry."""
        token = await _seed_actor_and_token(real_db_session)
        blocked = await client.post(
            "/tasks", json={"title": "Bloqueada"}, headers=_auth_headers(token)
        )
        blocker = await client.post(
            "/tasks",
            json={"title": "Bloqueadora"},
            headers=_auth_headers(token),
        )
        blocked_id = blocked.json()["data"]["id"]
        blocker_id = blocker.json()["data"]["id"]

        await client.post(
            f"/tasks/{blocked_id}/dependencies",
            json={"depends_on_task_id": blocker_id},
            headers=_auth_headers(token),
        )
        response = await client.post(
            f"/tasks/{blocked_id}/dependencies",
            json={"depends_on_task_id": blocker_id},
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        assert len(response.json()["data"]["blocked_by"]) == 1

    async def test_add_dependency_does_not_change_status_or_version(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Adding a blocker leaves `status` and `version` untouched."""
        token = await _seed_actor_and_token(real_db_session)
        blocked = await client.post(
            "/tasks", json={"title": "Bloqueada"}, headers=_auth_headers(token)
        )
        blocker = await client.post(
            "/tasks",
            json={"title": "Bloqueadora"},
            headers=_auth_headers(token),
        )
        blocked_id = blocked.json()["data"]["id"]
        original_status = blocked.json()["data"]["status"]
        original_version = blocked.json()["data"]["version"]

        response = await client.post(
            f"/tasks/{blocked_id}/dependencies",
            json={"depends_on_task_id": blocker.json()["data"]["id"]},
            headers=_auth_headers(token),
        )

        data = response.json()["data"]
        assert data["status"] == original_status
        assert data["version"] == original_version

    async def test_add_dependency_rejects_self_reference(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A task cannot be registered as its own blocker."""
        token = await _seed_actor_and_token(real_db_session)
        created = await client.post(
            "/tasks", json={"title": "Sozinha"}, headers=_auth_headers(token)
        )
        task_id = created.json()["data"]["id"]

        response = await client.post(
            f"/tasks/{task_id}/dependencies",
            json={"depends_on_task_id": task_id},
            headers=_auth_headers(token),
        )

        assert response.status_code == 422

    async def test_add_dependency_rejects_a_nonexistent_blocker(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Referencing a blocker id that doesn't exist returns 404."""
        token = await _seed_actor_and_token(real_db_session)
        created = await client.post(
            "/tasks", json={"title": "Alvo"}, headers=_auth_headers(token)
        )
        task_id = created.json()["data"]["id"]

        response = await client.post(
            f"/tasks/{task_id}/dependencies",
            json={"depends_on_task_id": "00000000-0000-0000-0000-000000000000"},
            headers=_auth_headers(token),
        )

        assert response.status_code == 404

    async def test_task_can_have_multiple_blockers(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A task can be blocked by more than one other task."""
        token = await _seed_actor_and_token(real_db_session)
        blocked = await client.post(
            "/tasks", json={"title": "Bloqueada"}, headers=_auth_headers(token)
        )
        first_blocker = await client.post(
            "/tasks",
            json={"title": "Bloqueadora 1"},
            headers=_auth_headers(token),
        )
        second_blocker = await client.post(
            "/tasks",
            json={"title": "Bloqueadora 2"},
            headers=_auth_headers(token),
        )
        blocked_id = blocked.json()["data"]["id"]

        await client.post(
            f"/tasks/{blocked_id}/dependencies",
            json={"depends_on_task_id": first_blocker.json()["data"]["id"]},
            headers=_auth_headers(token),
        )
        response = await client.post(
            f"/tasks/{blocked_id}/dependencies",
            json={"depends_on_task_id": second_blocker.json()["data"]["id"]},
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        assert len(response.json()["data"]["blocked_by"]) == 2

    async def test_remove_dependency_removes_only_that_blocker(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Removing one blocker leaves the others in place."""
        token = await _seed_actor_and_token(real_db_session)
        blocked = await client.post(
            "/tasks", json={"title": "Bloqueada"}, headers=_auth_headers(token)
        )
        first_blocker = await client.post(
            "/tasks",
            json={"title": "Bloqueadora 1"},
            headers=_auth_headers(token),
        )
        second_blocker = await client.post(
            "/tasks",
            json={"title": "Bloqueadora 2"},
            headers=_auth_headers(token),
        )
        blocked_id = blocked.json()["data"]["id"]
        first_id = first_blocker.json()["data"]["id"]
        second_id = second_blocker.json()["data"]["id"]
        await client.post(
            f"/tasks/{blocked_id}/dependencies",
            json={"depends_on_task_id": first_id},
            headers=_auth_headers(token),
        )
        await client.post(
            f"/tasks/{blocked_id}/dependencies",
            json={"depends_on_task_id": second_id},
            headers=_auth_headers(token),
        )

        response = await client.delete(
            f"/tasks/{blocked_id}/dependencies/{first_id}",
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        remaining = response.json()["data"]["blocked_by"]
        assert len(remaining) == 1
        assert remaining[0]["id"] == second_id

    async def test_remove_dependency_is_idempotent_when_not_a_blocker(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Removing a blocker that was never set is a no-op, not an error."""
        token = await _seed_actor_and_token(real_db_session)
        blocked = await client.post(
            "/tasks", json={"title": "Bloqueada"}, headers=_auth_headers(token)
        )
        blocker = await client.post(
            "/tasks",
            json={"title": "Bloqueadora"},
            headers=_auth_headers(token),
        )
        blocked_id = blocked.json()["data"]["id"]
        blocker_id = blocker.json()["data"]["id"]

        response = await client.delete(
            f"/tasks/{blocked_id}/dependencies/{blocker_id}",
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        assert response.json()["data"]["blocked_by"] == []


@pytest.mark.integration
class TestGetTaskDetail:
    """`GET /tasks/{id}` — ticket 05's Detalhe da Tarefa payload."""

    async def test_returns_fields_comments_transitions_and_empty_artifacts(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """The detail payload embeds the comment thread, transition
        history (actor/author inlined, no follow-up lookup needed), and
        an empty `code_artifacts` list (ticket 08 adds writes).
        """
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Ver detalhe"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]
        await client.post(
            f"/tasks/{task_id}/transitions",
            json={"to_status": "BACKLOG", "reason": "Specs prontas"},
            headers=_auth_headers(token),
        )
        await client.post(
            f"/tasks/{task_id}/comments",
            json={"body": "Comentário avulso"},
            headers=_auth_headers(token),
        )

        response = await client.get(
            f"/tasks/{task_id}", headers=_auth_headers(token)
        )

        assert response.status_code == 200
        data = response.json()["data"]
        assert data["status"] == "BACKLOG"
        assert data["code_artifacts"] == []
        assert len(data["transitions"]) == 1
        assert data["transitions"][0]["from_status"] == "TRIAGEM"
        assert data["transitions"][0]["to_status"] == "BACKLOG"
        assert data["transitions"][0]["actor"]["id"] is not None
        comment_bodies = {c["body"] for c in data["comments"]}
        assert comment_bodies == {"Specs prontas", "Comentário avulso"}
        for comment in data["comments"]:
            assert comment["author"]["name"]

    async def test_unknown_task_returns_404(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A well-formed but non-existent task id returns 404."""
        token = await _seed_actor_and_token(real_db_session)

        response = await client.get(
            "/tasks/00000000-0000-0000-0000-000000000000",
            headers=_auth_headers(token),
        )

        assert response.status_code == 404


@pytest.mark.integration
class TestUpdateTask:
    """`PATCH /tasks/{id}` — scalar field edits guarded by `version`."""

    async def test_updates_fields_with_the_current_version(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A matching `version` applies the edit and increments it."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks", json={"title": "Original"}, headers=_auth_headers(token)
        )
        task = create_response.json()["data"]

        response = await client.patch(
            f"/tasks/{task['id']}",
            json={
                "version": task["version"],
                "title": "Título revisado",
                "priority": "HIGH",
            },
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        data = response.json()["data"]
        assert data["title"] == "Título revisado"
        assert data["priority"] == "HIGH"
        assert data["version"] == task["version"] + 1

    async def test_stale_version_is_rejected_with_409(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Editing with an outdated `version` conflicts, doesn't silently
        overwrite a concurrent change.
        """
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks", json={"title": "Original"}, headers=_auth_headers(token)
        )
        task = create_response.json()["data"]
        await client.patch(
            f"/tasks/{task['id']}",
            json={"version": task["version"], "title": "Primeira edição"},
            headers=_auth_headers(token),
        )

        response = await client.patch(
            f"/tasks/{task['id']}",
            json={
                "version": task["version"],  # stale — already bumped above
                "title": "Segunda edição, versão desatualizada",
            },
            headers=_auth_headers(token),
        )

        assert response.status_code == 409
        assert "message" in response.json()

    async def test_status_is_not_an_accepted_field(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """`status` isn't part of the PATCH contract at all — sending it
        is rejected by request validation, not silently ignored or
        applied (status changes must go through `/transitions`).
        """
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Sem status aqui"},
            headers=_auth_headers(token),
        )
        task = create_response.json()["data"]

        response = await client.patch(
            f"/tasks/{task['id']}",
            json={"version": task["version"], "status": "PRONTO"},
            headers=_auth_headers(token),
        )

        assert response.status_code == 422


@pytest.mark.integration
class TestNextStatus:
    """`GET /tasks/{id}/next-status` — derived from the real flow graph."""

    async def test_reflects_the_real_graph_for_the_current_status(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A freshly created task (Triagem) suggests Backlog and allows
        both the forward and the discard path.
        """
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Qual o próximo status"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]

        response = await client.get(
            f"/tasks/{task_id}/next-status", headers=_auth_headers(token)
        )

        assert response.status_code == 200
        data = response.json()["data"]
        assert data["suggested"] == "BACKLOG"
        assert set(data["valid_transitions"]) == {
            "BACKLOG",
            "REJEITADO_CANCELADO",
        }

    async def test_terminal_status_suggests_nothing(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """`PRONTO` has no suggestion and no valid transitions at all."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Já concluída"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]
        await _force_task_status(real_db_session, task_id, TaskStatus.PRONTO)

        response = await client.get(
            f"/tasks/{task_id}/next-status", headers=_auth_headers(token)
        )

        assert response.status_code == 200
        data = response.json()["data"]
        assert data["suggested"] is None
        assert data["valid_transitions"] == []


@pytest.mark.integration
class TestCreateComment:
    """`POST /tasks/{id}/comments` — freestanding comments."""

    async def test_creates_a_freestanding_comment(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A comment created here has no `transition_id`, author embedded."""
        token = await _seed_actor_and_token(real_db_session)
        create_response = await client.post(
            "/tasks",
            json={"title": "Para comentar"},
            headers=_auth_headers(token),
        )
        task_id = create_response.json()["data"]["id"]

        response = await client.post(
            f"/tasks/{task_id}/comments",
            json={"body": "Contexto para quem pegar em seguida"},
            headers=_auth_headers(token),
        )

        assert response.status_code == 201
        data = response.json()["data"]
        assert data["body"] == "Contexto para quem pegar em seguida"
        assert data["transition_id"] is None
        assert data["author"]["name"]

    async def test_unknown_task_returns_404(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Commenting on a nonexistent task returns 404."""
        token = await _seed_actor_and_token(real_db_session)

        response = await client.post(
            "/tasks/00000000-0000-0000-0000-000000000000/comments",
            json={"body": "Ninguém vai ler isso"},
            headers=_auth_headers(token),
        )

        assert response.status_code == 404


class _FakeNotificationSender:
    """Records every attempted delivery instead of hitting real network."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def send(self, url: str, payload: dict) -> None:
        self.calls.append((url, payload))


class TestCreateTaskNotifiesTriagemArrival:
    """Ticket 13: task creation always lands in Triagem, which is itself
    an "arrived for evaluation" event — verified end-to-end through the
    real `POST /tasks` endpoint, not just the service layer directly."""

    async def test_creating_a_task_notifies(
        self, real_db_session: AsyncSession
    ) -> None:
        """POST /tasks triggers the Triagem-arrival notification for real."""
        real_db_session.add(
            NotificationConfig(
                id=1,
                webhook_url="https://hooks.example.com/webhook",
                webhook_enabled=True,
                queue_low_threshold=None,
                network_egress_enabled=True,
            )
        )
        await real_db_session.commit()
        token = await _seed_actor_and_token(real_db_session)
        sender = _FakeNotificationSender()

        def _db_override() -> Generator[AsyncSession]:
            yield real_db_session

        app.dependency_overrides[get_db_session] = _db_override
        app.dependency_overrides[get_notification_sender] = lambda: sender
        try:
            transport = ASGITransport(app=app)
            async with AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                response = await client.post(
                    "/tasks",
                    json={"title": "Nova demanda"},
                    headers=_auth_headers(token),
                )
        finally:
            app.dependency_overrides.pop(get_db_session, None)
            app.dependency_overrides.pop(get_notification_sender, None)

        assert response.status_code == 201
        assert len(sender.calls) == 1
        assert "Triagem" in sender.calls[0][1]["text"]
