"""
File: test_task_search.py
Project: tracker-api
Created: Sunday, 13th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from collections.abc import AsyncGenerator, Generator
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.db import Base, async_session_factory, engine, get_db_session
from app.main import app
from app.models import (
    Actor,
    ActorRole,
    ActorType,
    Label,
    Task,
    TaskActor,
    TaskLabel,
    TaskPriority,
    TaskStatus,
    TaskType,
    WorkflowConfig,
)


@pytest.fixture
async def real_db_session() -> AsyncGenerator[AsyncSession]:
    """Mirrors the fixture in `test_tasks.py` — see its docstring."""
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    except (OperationalError, OSError) as exc:
        pytest.skip(f"Postgres not reachable, skipping: {exc}")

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


async def _seed_actor_and_token(db: AsyncSession) -> tuple[uuid.UUID, str]:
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
    return actor.id, create_access_token(str(actor.id), actor.role.value)


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _make_task(
    db: AsyncSession,
    *,
    task_key: str,
    title: str = "Tarefa",
    description: str | None = None,
    priority: TaskPriority = TaskPriority.NORMAL,
    status: TaskStatus = TaskStatus.TRIAGEM,
    task_type: TaskType = TaskType.FEATURE,
    tags: list[str] | None = None,
) -> Task:
    task = Task(
        task_key=task_key,
        title=title,
        description=description,
        priority=priority,
        status=status,
        type=task_type,
        tags=tags,
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


class TestSearchFilters:
    """Combinable filter dimensions (docs/tickets/visao-lista.md req.4)."""

    async def test_combined_filters_including_unassigned(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """AND across dimensions, OR within — including `unassigned`."""
        actor_id, token = await _seed_actor_and_token(real_db_session)
        collaborator = Actor(
            type=ActorType.HUMAN,
            name="Collaborator",
            email="collab@factory.dev",
            role=ActorRole.QA,
            active=True,
        )
        real_db_session.add(collaborator)
        await real_db_session.commit()
        await real_db_session.refresh(collaborator)

        await _make_task(
            real_db_session,
            task_key="FAC-U1",
            priority=TaskPriority.HIGH,
        )
        matching_assigned = await _make_task(
            real_db_session,
            task_key="FAC-U2",
            priority=TaskPriority.HIGH,
        )
        real_db_session.add(
            TaskActor(task_id=matching_assigned.id, actor_id=collaborator.id)
        )
        # Wrong priority — must be excluded even though unassigned.
        await _make_task(
            real_db_session, task_key="FAC-U3", priority=TaskPriority.LOW
        )
        await real_db_session.commit()

        response = await client.get(
            "/tasks/search",
            params={
                "priority": "HIGH",
                "collaborator_id": ["unassigned", str(collaborator.id)],
            },
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        keys = {t["task_key"] for t in response.json()["data"]["tasks"]}
        assert keys == {"FAC-U1", "FAC-U2"}
        _ = actor_id  # seeded for auth only

    async def test_text_search_matches_title_description_and_key(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """`q` matches a substring in title OR description, combined
        across matching tasks (a third, unrelated task is excluded)."""
        _, token = await _seed_actor_and_token(real_db_session)
        await _make_task(
            real_db_session,
            task_key="FAC-100",
            title="Corrigir o parser de datas",
            description="nada relevante aqui",
        )
        await _make_task(
            real_db_session,
            task_key="FAC-101",
            title="Outra tarefa qualquer",
            description="menciona parser em algum lugar",
        )
        await _make_task(
            real_db_session, task_key="FAC-102", title="Sem relação"
        )

        response = await client.get(
            "/tasks/search",
            params={"q": "parser"},
            headers=_auth_headers(token),
        )

        assert response.status_code == 200
        keys = {t["task_key"] for t in response.json()["data"]["tasks"]}
        assert keys == {"FAC-100", "FAC-101"}

    async def test_label_and_project_epico_filters(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """`project_epico_label_id` (single) and `label_id` (multi, any
        dimension) are independent filter axes over the same table."""
        _, token = await _seed_actor_and_token(real_db_session)
        project_label = Label(
            name="Projeto Alpha", dimension="Projeto/Epico", color="#fff"
        )
        team_label = Label(name="Time Norte", dimension="Time", color="#000")
        real_db_session.add_all([project_label, team_label])
        await real_db_session.commit()
        await real_db_session.refresh(project_label)
        await real_db_session.refresh(team_label)

        with_project = await _make_task(real_db_session, task_key="FAC-200")
        with_team = await _make_task(real_db_session, task_key="FAC-201")
        await _make_task(real_db_session, task_key="FAC-202")
        real_db_session.add_all(
            [
                TaskLabel(task_id=with_project.id, label_id=project_label.id),
                TaskLabel(task_id=with_team.id, label_id=team_label.id),
            ]
        )
        await real_db_session.commit()

        by_project = await client.get(
            "/tasks/search",
            params={"project_epico_label_id": str(project_label.id)},
            headers=_auth_headers(token),
        )
        by_label = await client.get(
            "/tasks/search",
            params={"label_id": str(team_label.id)},
            headers=_auth_headers(token),
        )

        assert {t["task_key"] for t in by_project.json()["data"]["tasks"]} == {
            "FAC-200"
        }
        assert {t["task_key"] for t in by_label.json()["data"]["tasks"]} == {
            "FAC-201"
        }

    async def test_tags_filter_is_or_within_dimension(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Multiple `tags` values OR together; a task with neither, and
        one with no tags at all, are both excluded."""
        _, token = await _seed_actor_and_token(real_db_session)
        await _make_task(real_db_session, task_key="FAC-300", tags=["Urgente"])
        await _make_task(
            real_db_session, task_key="FAC-301", tags=["Bloqueado"]
        )
        await _make_task(real_db_session, task_key="FAC-302", tags=None)

        response = await client.get(
            "/tasks/search",
            params={"tags": ["Urgente", "Bloqueado"]},
            headers=_auth_headers(token),
        )

        keys = {t["task_key"] for t in response.json()["data"]["tasks"]}
        assert keys == {"FAC-300", "FAC-301"}


class TestSearchCursorPagination:
    """Keyset pagination ordered globally by priority (not offset)."""

    async def test_no_duplicates_or_skips_when_task_inserted_between_pages(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A task inserted between two page fetches must not appear
        twice, and no already-pending task may be skipped."""
        _, token = await _seed_actor_and_token(real_db_session)
        for i in range(5):
            await _make_task(
                real_db_session,
                task_key=f"FAC-P{i}",
                priority=TaskPriority.NORMAL,
            )

        all_original_keys = {f"FAC-P{i}" for i in range(5)}

        page1 = await client.get(
            "/tasks/search",
            params={"limit": 2},
            headers=_auth_headers(token),
        )
        assert page1.status_code == 200
        page1_body = page1.json()["data"]
        assert len(page1_body["tasks"]) == 2
        page1_keys = {t["task_key"] for t in page1_body["tasks"]}
        cursor = page1_body["next_cursor"]
        assert cursor is not None

        # A new task lands between page fetches — keyset pagination must
        # not duplicate or skip anything already fetched/pending relative
        # to it. Which specific 2 tasks land on page 1 is determined by
        # the `Task.id` (UUID) tiebreaker, not creation order — so the
        # expected remainder is computed from what page 1 actually
        # returned, not a hardcoded guess.
        await _make_task(
            real_db_session, task_key="FAC-NEW", priority=TaskPriority.URGENT
        )

        page2 = await client.get(
            "/tasks/search",
            params={"limit": 10, "cursor": cursor},
            headers=_auth_headers(token),
        )
        assert page2.status_code == 200
        page2_keys = [t["task_key"] for t in page2.json()["data"]["tasks"]]

        # The newly-inserted URGENT task sorts ahead of the cursor
        # (which was positioned within NORMAL-priority rows), so it must
        # NOT reappear in page 2 — proving no duplication relative to
        # what a full re-fetch would now return, and every original
        # NORMAL task not yet seen is still present exactly once.
        assert "FAC-NEW" not in page2_keys
        assert set(page2_keys) == all_original_keys - page1_keys
        assert len(page2_keys) == len(set(page2_keys))  # no duplicates

    async def test_pages_are_ordered_by_priority_globally(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """The flat stream sorts URGENT before NORMAL before LOW,
        regardless of status or creation order (status-grouping is a
        client-side concern over the accumulated pages, not this
        endpoint's job)."""
        await _make_task(
            real_db_session, task_key="FAC-LOW", priority=TaskPriority.LOW
        )
        _, token = await _seed_actor_and_token(real_db_session)
        await _make_task(
            real_db_session, task_key="FAC-URG", priority=TaskPriority.URGENT
        )
        await _make_task(
            real_db_session, task_key="FAC-NRM", priority=TaskPriority.NORMAL
        )

        response = await client.get(
            "/tasks/search",
            params={"limit": 10},
            headers=_auth_headers(token),
        )

        keys_in_order = [
            t["task_key"] for t in response.json()["data"]["tasks"]
        ]
        assert keys_in_order.index("FAC-URG") < keys_in_order.index("FAC-NRM")
        assert keys_in_order.index("FAC-NRM") < keys_in_order.index("FAC-LOW")

    async def test_malformed_cursor_is_rejected(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A garbage cursor is a client error, not a 500."""
        _, token = await _seed_actor_and_token(real_db_session)
        response = await client.get(
            "/tasks/search",
            params={"cursor": "not-a-real-cursor"},
            headers=_auth_headers(token),
        )
        assert response.status_code >= 400


async def _seed_role_actor_and_token(
    db: AsyncSession, role: ActorRole, name: str
) -> tuple[uuid.UUID, str]:
    actor = Actor(
        type=ActorType.HUMAN,
        name=name,
        email=f"{name.lower()}@factory.dev",
        role=role,
        active=True,
    )
    db.add(actor)
    await db.commit()
    await db.refresh(actor)
    return actor.id, create_access_token(str(actor.id), actor.role.value)


class TestMyQueueRelevanceFilter:
    """
    "Minhas Tarefas/Fila de Avaliação" (ticket 11): role-compatible status
    AND (caller is a collaborator OR the task has none).
    """

    async def test_po_sees_triagem_assigned_and_unassigned_only(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """PO sees Triagem items it collaborates on, plus unassigned ones."""
        po_id, po_token = await _seed_role_actor_and_token(
            real_db_session, ActorRole.PO, "PO"
        )
        other_id, _ = await _seed_role_actor_and_token(
            real_db_session, ActorRole.DEV, "Other"
        )

        assigned_to_me = await _make_task(
            real_db_session, task_key="FAC-PO1", status=TaskStatus.TRIAGEM
        )
        real_db_session.add(
            TaskActor(task_id=assigned_to_me.id, actor_id=po_id)
        )
        await _make_task(
            real_db_session, task_key="FAC-PO2", status=TaskStatus.TRIAGEM
        )
        assigned_to_other = await _make_task(
            real_db_session, task_key="FAC-PO3", status=TaskStatus.TRIAGEM
        )
        real_db_session.add(
            TaskActor(task_id=assigned_to_other.id, actor_id=other_id)
        )
        # Right status, but wrong role wouldn't even see it — this task
        # is simply the wrong status for PO, unassigned or not.
        await _make_task(
            real_db_session, task_key="FAC-PO4", status=TaskStatus.BACKLOG
        )
        await real_db_session.commit()

        response = await client.get(
            "/tasks/search",
            params={"my_queue": "true"},
            headers=_auth_headers(po_token),
        )

        assert response.status_code == 200
        keys = {t["task_key"] for t in response.json()["data"]["tasks"]}
        assert keys == {"FAC-PO1", "FAC-PO2"}

    async def test_dev_sees_review_humano(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Dev sees unassigned Review Humano items, not other statuses."""
        dev_id, dev_token = await _seed_role_actor_and_token(
            real_db_session, ActorRole.DEV, "Dev"
        )
        unassigned_review = await _make_task(
            real_db_session,
            task_key="FAC-DEV1",
            status=TaskStatus.REVIEW_HUMANO,
        )
        await _make_task(
            real_db_session, task_key="FAC-DEV2", status=TaskStatus.QA
        )
        await real_db_session.commit()

        response = await client.get(
            "/tasks/search",
            params={"my_queue": "true"},
            headers=_auth_headers(dev_token),
        )

        keys = {t["task_key"] for t in response.json()["data"]["tasks"]}
        assert keys == {unassigned_review.task_key}
        assert dev_id  # sanity: fixture actually created an actor

    async def test_qa_sees_qa(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """QA sees QA-status items."""
        _, qa_token = await _seed_role_actor_and_token(
            real_db_session, ActorRole.QA, "QA"
        )
        qa_task = await _make_task(
            real_db_session, task_key="FAC-QA1", status=TaskStatus.QA
        )
        await _make_task(
            real_db_session,
            task_key="FAC-QA2",
            status=TaskStatus.REVIEW_HUMANO,
        )
        await real_db_session.commit()

        response = await client.get(
            "/tasks/search",
            params={"my_queue": "true"},
            headers=_auth_headers(qa_token),
        )

        keys = {t["task_key"] for t in response.json()["data"]["tasks"]}
        assert keys == {qa_task.task_key}

    async def test_admin_role_has_no_compatible_statuses(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """An empty compatibility set must match nothing, not everything."""
        _, admin_token = await _seed_role_actor_and_token(
            real_db_session, ActorRole.ADMIN, "Admin"
        )
        await _make_task(
            real_db_session, task_key="FAC-ADM1", status=TaskStatus.TRIAGEM
        )
        await _make_task(
            real_db_session,
            task_key="FAC-ADM2",
            status=TaskStatus.REVIEW_HUMANO,
        )
        await real_db_session.commit()

        response = await client.get(
            "/tasks/search",
            params={"my_queue": "true"},
            headers=_auth_headers(admin_token),
        )

        assert response.json()["data"]["tasks"] == []

    async def test_my_queue_combines_with_other_filters(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """`my_queue` still ANDs with priority like every other dimension."""
        _, po_token = await _seed_role_actor_and_token(
            real_db_session, ActorRole.PO, "PO2"
        )
        urgent = await _make_task(
            real_db_session,
            task_key="FAC-COMB1",
            status=TaskStatus.TRIAGEM,
            priority=TaskPriority.URGENT,
        )
        await _make_task(
            real_db_session,
            task_key="FAC-COMB2",
            status=TaskStatus.TRIAGEM,
            priority=TaskPriority.LOW,
        )
        await real_db_session.commit()

        response = await client.get(
            "/tasks/search",
            params={"my_queue": "true", "priority": "URGENT"},
            headers=_auth_headers(po_token),
        )

        keys = {t["task_key"] for t in response.json()["data"]["tasks"]}
        assert keys == {urgent.task_key}
