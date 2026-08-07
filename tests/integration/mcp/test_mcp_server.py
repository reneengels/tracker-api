"""
File: test_mcp_server.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import asyncio
from collections.abc import AsyncGenerator
import json
import uuid

from asgi_lifespan import LifespanManager
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Base, async_session_factory, engine
from app.mcp.server import build_app
from app.models import (
    Actor,
    ActorRole,
    ActorType,
    DemandSource,
    Task,
    TaskActor,
    TaskPriority,
    TaskStatus,
    TaskType,
)
from app.services.agent_token_service import create_agent_token
from app.services.transition_service import TransitionService

# A deliberately broad scope — simulating a misconfigured/maximally
# permissive token — used to prove Barreira 2 (the domain-level check)
# blocks the forbidden gate transitions regardless of what the token's
# scope allows (ticket 09).
_ALL_KNOWN_TOOLS = [
    "list_backlog",
    "claim_task",
    "get_task_detail",
    "add_comment",
    "attach_code_artifact",
    "move_status",
    "create_task_as_po",
    "list_my_tasks",
]


async def _seed_human_actor(
    db: AsyncSession, name: str = "Human Reviewer"
) -> Actor:
    """Create a human Actor for simulating a REST/human-driven transition."""
    actor = Actor(
        id=uuid.uuid4(), type=ActorType.HUMAN, name=name, role=ActorRole.DEV
    )
    db.add(actor)
    await db.commit()
    await db.refresh(actor)
    return actor


# Real Host header required by the SDK's DNS-rebinding protection default
# (`allowed_hosts=["localhost:*", ...]` — a bare "localhost" with no port
# doesn't match the wildcard). This is a plain in-process base URL, not a
# real bound socket — see `_client_factory` below.
_BASE_URL = "http://localhost:8001"

# Built once at import time: `FastMCP`'s `StreamableHTTPSessionManager` can
# only have `.run()` (its ASGI lifespan) entered once per instance — so
# every test in this module shares one app + one lifespan (`mcp_lifespan`
# below), rather than each test building/starting its own.
_app = build_app()


@pytest.fixture(scope="module", autouse=True)
async def mcp_lifespan() -> AsyncGenerator[None]:
    """Start `_app`'s ASGI lifespan once for the whole test module."""
    async with LifespanManager(_app):
        yield


@pytest.fixture
async def real_db_session() -> AsyncGenerator[AsyncSession]:
    """
    A session bound to the real Postgres configured via `DATABASE_URL`.

    Skips (rather than fails) when no Postgres instance is reachable,
    matching the pattern in `tests/integration/api/test_tasks.py`.
    """
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    except OperationalError as exc:
        pytest.skip(f"Postgres not reachable, skipping: {exc}")

    async with async_session_factory() as session:
        yield session
        await session.rollback()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


def _client_factory(headers=None, timeout=None, auth=None) -> httpx.AsyncClient:
    """
    Build the MCP client's HTTP transport against the shared in-process
    ASGI app — no real TCP socket, so this genuinely exercises the
    production request path (auth middleware → MCP protocol → tool →
    Postgres) without needing a bound port.
    """
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app),
        base_url=_BASE_URL,
        headers=headers,
        timeout=timeout or 30,
    )


async def _seed_agent(
    db: AsyncSession, scope: list[str], name: str = "Agent"
) -> tuple[uuid.UUID, str]:
    """Create an AI-agent Actor + AgentToken, returning (actor_id, token)."""
    actor = Actor(
        id=uuid.uuid4(),
        type=ActorType.AI_AGENT,
        name=name,
        role=ActorRole.AI_AGENT,
    )
    db.add(actor)
    await db.commit()
    token, _ = await create_agent_token(db, actor.id, scope)
    return actor.id, token


async def _seed_task(
    db: AsyncSession,
    *,
    status: TaskStatus,
    priority: TaskPriority = TaskPriority.NORMAL,
    key_suffix: str = "",
) -> Task:
    task = Task(
        task_key=f"FAC-{uuid.uuid4().hex[:8]}{key_suffix}",
        title=f"Task {status.value}",
        status=status,
        priority=priority,
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


class TestMcpAuth:
    """Ticket 07: per-agent bearer token, checked before any tool call."""

    async def test_missing_bearer_token_is_rejected(
        self, real_db_session: AsyncSession
    ) -> None:
        """A request with no Authorization header is rejected with 401."""
        async with _client_factory() as client:
            response = await client.post(
                "/mcp",
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            )
        assert response.status_code == 401

    async def test_invalid_bearer_token_is_rejected(
        self, real_db_session: AsyncSession
    ) -> None:
        """An unrecognized bearer token is rejected with 401."""
        async with _client_factory(
            headers={
                "Authorization": "Bearer not-a-real-token",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            }
        ) as client:
            response = await client.post(
                "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}
            )
        assert response.status_code == 401

    async def test_token_outside_its_scope_is_rejected(
        self, real_db_session: AsyncSession
    ) -> None:
        """A token scoped only for `get_task_detail` can't call `claim_task`."""
        _, token = await _seed_agent(real_db_session, scope=["get_task_detail"])
        task = await _seed_task(real_db_session, status=TaskStatus.FILA)

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool(
                "claim_task", {"task_id": str(task.id)}
            )
        assert result.isError is True


class TestListBacklog:
    """Ticket 07: only FILA/REWORK, Rework ranked before Fila."""

    async def test_lists_only_fila_and_rework_rework_first(
        self, real_db_session: AsyncSession
    ) -> None:
        """TRIAGEM is excluded; among FILA/REWORK, REWORK ranks first."""
        _, token = await _seed_agent(real_db_session, scope=["list_backlog"])
        await _seed_task(
            real_db_session, status=TaskStatus.TRIAGEM, key_suffix="-triagem"
        )
        fila_task = await _seed_task(
            real_db_session, status=TaskStatus.FILA, key_suffix="-fila"
        )
        rework_task = await _seed_task(
            real_db_session, status=TaskStatus.REWORK, key_suffix="-rework"
        )

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool("list_backlog", {})

        assert result.isError is not True
        items = [json.loads(block.text) for block in result.content]
        ids = [item["id"] for item in items]
        assert str(fila_task.id) in ids
        assert str(rework_task.id) in ids
        assert len(items) == 2  # TRIAGEM excluded
        assert ids.index(str(rework_task.id)) < ids.index(str(fila_task.id))


class TestClaimTask:
    """Ticket 07: atomic claim — race-safe under concurrent agents."""

    async def test_claim_moves_status_and_adds_collaborator(
        self, real_db_session: AsyncSession
    ) -> None:
        """Claiming a FILA task moves it to EM_PROGRESSO + collaborator."""
        actor_id, token = await _seed_agent(
            real_db_session, scope=["claim_task"]
        )
        task = await _seed_task(real_db_session, status=TaskStatus.FILA)

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool(
                "claim_task", {"task_id": str(task.id)}
            )

        assert result.isError is not True
        await real_db_session.refresh(task)
        assert task.status == TaskStatus.EM_PROGRESSO
        collaborator_row = await real_db_session.execute(
            select(TaskActor).where(
                TaskActor.task_id == task.id, TaskActor.actor_id == actor_id
            )
        )
        assert collaborator_row.scalar_one_or_none() is not None

    async def test_two_concurrent_claims_exactly_one_wins(
        self, real_db_session: AsyncSession
    ) -> None:
        """
        The centerpiece test (ticket 07): two agents racing for the same
        FILA item via real MCP tool-calls against real Postgres — exactly
        one succeeds, the other gets a clear conflict, and exactly one
        `task_actor` row is inserted.
        """
        _, token_a = await _seed_agent(
            real_db_session, scope=["claim_task"], name="Agent A"
        )
        _, token_b = await _seed_agent(
            real_db_session, scope=["claim_task"], name="Agent B"
        )
        task = await _seed_task(real_db_session, status=TaskStatus.FILA)
        task_id = str(task.id)

        async def _claim(token: str):
            async with (
                streamablehttp_client(
                    f"{_BASE_URL}/mcp",
                    headers={"Authorization": f"Bearer {token}"},
                    httpx_client_factory=_client_factory,
                ) as (read, write, _),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                return await session.call_tool(
                    "claim_task", {"task_id": task_id}
                )

        result_a, result_b = await asyncio.gather(
            _claim(token_a), _claim(token_b)
        )

        outcomes = [result_a.isError, result_b.isError]
        assert sorted(bool(o) for o in outcomes) == [False, True]

        collaborator_rows = await real_db_session.execute(
            select(TaskActor).where(TaskActor.task_id == task.id)
        )
        assert len(collaborator_rows.scalars().all()) == 1

        await real_db_session.refresh(task)
        assert task.status == TaskStatus.EM_PROGRESSO

    async def test_claiming_an_already_taken_task_conflicts(
        self, real_db_session: AsyncSession
    ) -> None:
        """Claiming an already-taken task conflicts, not a silent no-op."""
        _, token = await _seed_agent(real_db_session, scope=["claim_task"])
        task = await _seed_task(real_db_session, status=TaskStatus.EM_PROGRESSO)

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool(
                "claim_task", {"task_id": str(task.id)}
            )

        assert result.isError is True


class TestGetTaskDetail:
    """Ticket 07: full task detail via MCP, same shape as GET /tasks/{id}."""

    async def test_returns_full_detail(
        self, real_db_session: AsyncSession
    ) -> None:
        """The detail payload matches GET /tasks/{id}'s shape (ticket 05)."""
        _, token = await _seed_agent(real_db_session, scope=["get_task_detail"])
        task = await _seed_task(real_db_session, status=TaskStatus.FILA)

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool(
                "get_task_detail", {"task_id": str(task.id)}
            )

        assert result.isError is not True
        payload = json.loads(result.content[0].text)
        assert payload["id"] == str(task.id)
        assert payload["comments"] == []
        assert payload["transitions"] == []
        assert payload["code_artifacts"] == []


class TestAddComment:
    """Ticket 08: comment tool, attributed to the calling agent."""

    async def test_comment_is_attributed_to_the_calling_agent(
        self, real_db_session: AsyncSession
    ) -> None:
        """The comment persists and shows up in the task's detail thread."""
        actor_id, token = await _seed_agent(
            real_db_session, scope=["add_comment", "get_task_detail"]
        )
        task = await _seed_task(real_db_session, status=TaskStatus.EM_PROGRESSO)

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool(
                "add_comment",
                {"task_id": str(task.id), "body": "Progresso: specs lidas."},
            )
            assert result.isError is not True

            detail = await session.call_tool(
                "get_task_detail", {"task_id": str(task.id)}
            )

        payload = json.loads(detail.content[0].text)
        assert len(payload["comments"]) == 1
        assert payload["comments"][0]["body"] == "Progresso: specs lidas."
        assert payload["comments"][0]["author"]["id"] == str(actor_id)


class TestAttachCodeArtifact:
    """Ticket 08: code artifacts persist as a real 1:N collection."""

    async def test_multiple_artifacts_persist_and_appear_in_detail(
        self, real_db_session: AsyncSession
    ) -> None:
        """Attaching several artifacts keeps all of them, not just the last."""
        _, token = await _seed_agent(
            real_db_session,
            scope=["attach_code_artifact", "get_task_detail"],
        )
        task = await _seed_task(real_db_session, status=TaskStatus.EM_PROGRESSO)

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            for kind, url, label in (
                ("BRANCH", "https://example.com/branch/fac-1", "fac-1"),
                ("PR", "https://example.com/pr/42", "PR #42"),
                ("COMMIT", "https://example.com/commit/abc123", "abc123"),
            ):
                result = await session.call_tool(
                    "attach_code_artifact",
                    {
                        "task_id": str(task.id),
                        "kind": kind,
                        "url": url,
                        "label": label,
                    },
                )
                assert result.isError is not True

            detail = await session.call_tool(
                "get_task_detail", {"task_id": str(task.id)}
            )

        payload = json.loads(detail.content[0].text)
        artifacts = payload["code_artifacts"]
        assert len(artifacts) == 3
        assert {artifact["kind"] for artifact in artifacts} == {
            "PR",
            "BRANCH",
            "COMMIT",
        }


class TestMoveStatus:
    """Ticket 08: Review Agêntico approve/reject via the general tool."""

    async def test_review_agentico_rejection_does_not_increment_return_count(
        self, real_db_session: AsyncSession
    ) -> None:
        """REVIEW_AGENTICO -> EM_PROGRESSO is a cheap bounce, not Rework."""
        _, token = await _seed_agent(real_db_session, scope=["move_status"])
        task = await _seed_task(
            real_db_session, status=TaskStatus.REVIEW_AGENTICO
        )
        assert task.return_count == 0

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool(
                "move_status",
                {"task_id": str(task.id), "to_status": "EM_PROGRESSO"},
            )

        assert result.isError is not True
        await real_db_session.refresh(task)
        assert task.status == TaskStatus.EM_PROGRESSO
        assert task.return_count == 0
        assert task.type != TaskType.REWORK

    async def test_review_agentico_approval_advances_to_review_humano(
        self, real_db_session: AsyncSession
    ) -> None:
        """REVIEW_AGENTICO -> REVIEW_HUMANO is the approve path."""
        _, token = await _seed_agent(real_db_session, scope=["move_status"])
        task = await _seed_task(
            real_db_session, status=TaskStatus.REVIEW_AGENTICO
        )

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool(
                "move_status",
                {"task_id": str(task.id), "to_status": "REVIEW_HUMANO"},
            )

        assert result.isError is not True
        await real_db_session.refresh(task)
        assert task.status == TaskStatus.REVIEW_HUMANO

    async def test_move_to_review_agentico_when_development_is_done(
        self, real_db_session: AsyncSession
    ) -> None:
        """EM_PROGRESSO -> REVIEW_AGENTICO, the "done developing" move."""
        _, token = await _seed_agent(real_db_session, scope=["move_status"])
        task = await _seed_task(real_db_session, status=TaskStatus.EM_PROGRESSO)

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool(
                "move_status",
                {"task_id": str(task.id), "to_status": "REVIEW_AGENTICO"},
            )

        assert result.isError is not True
        await real_db_session.refresh(task)
        assert task.status == TaskStatus.REVIEW_AGENTICO


class TestBarreiraDupla:
    """Ticket 09: an ai_agent can never act as the human evaluator at
    Review Humano/QA, even with a maximally permissive token scope."""

    async def test_agent_cannot_advance_review_humano_to_qa(
        self, real_db_session: AsyncSession
    ) -> None:
        """REVIEW_HUMANO -> QA (the approve path) is rejected for an agent."""
        _, token = await _seed_agent(real_db_session, scope=_ALL_KNOWN_TOOLS)
        task = await _seed_task(
            real_db_session, status=TaskStatus.REVIEW_HUMANO
        )

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool(
                "move_status",
                {"task_id": str(task.id), "to_status": "QA"},
            )

        assert result.isError is True
        await real_db_session.refresh(task)
        assert task.status == TaskStatus.REVIEW_HUMANO

    async def test_agent_cannot_reject_review_humano_to_rework(
        self, real_db_session: AsyncSession
    ) -> None:
        """REVIEW_HUMANO -> REWORK (the reject path) is also blocked — the
        barrier covers both directions, not just approval."""
        _, token = await _seed_agent(real_db_session, scope=_ALL_KNOWN_TOOLS)
        task = await _seed_task(
            real_db_session, status=TaskStatus.REVIEW_HUMANO
        )

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool(
                "move_status",
                {"task_id": str(task.id), "to_status": "REWORK"},
            )

        assert result.isError is True
        await real_db_session.refresh(task)
        assert task.status == TaskStatus.REVIEW_HUMANO

    async def test_agent_cannot_advance_qa_to_pronto(
        self, real_db_session: AsyncSession
    ) -> None:
        """QA -> PRONTO is rejected even with a maximally permissive token."""
        _, token = await _seed_agent(real_db_session, scope=_ALL_KNOWN_TOOLS)
        task = await _seed_task(real_db_session, status=TaskStatus.QA)

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool(
                "move_status",
                {"task_id": str(task.id), "to_status": "PRONTO"},
            )

        assert result.isError is True
        await real_db_session.refresh(task)
        assert task.status == TaskStatus.QA

    async def test_human_actor_is_unaffected_by_the_barrier(
        self, real_db_session: AsyncSession
    ) -> None:
        """Regression guard: a human actor still passes REVIEW_HUMANO -> QA
        via the same `TransitionService.transition` the barrier lives in."""
        human = await _seed_human_actor(real_db_session)
        task = await _seed_task(
            real_db_session, status=TaskStatus.REVIEW_HUMANO
        )

        updated = await TransitionService.transition(
            real_db_session, task, TaskStatus.QA, human.id
        )

        assert updated.status == TaskStatus.QA


class TestCreateTaskAsPo:
    """Ticket 09: the Agente PO persona creates tasks like a human would."""

    async def test_creates_in_triagem_with_agente_po_demand_source(
        self, real_db_session: AsyncSession
    ) -> None:
        """Lands in TRIAGEM, never skipping to Backlog; demand_source
        is AGENTE_PO."""
        _, token = await _seed_agent(
            real_db_session, scope=["create_task_as_po"]
        )

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool(
                "create_task_as_po",
                {"title": "Bug report from monitoring", "description": "..."},
            )

        assert result.isError is not True
        payload = json.loads(result.content[0].text)
        assert payload["status"] == "TRIAGEM"
        assert payload["demand_source"] == "AGENTE_PO"

        created = await real_db_session.execute(
            select(Task).where(Task.id == uuid.UUID(payload["id"]))
        )
        task = created.scalar_one()
        assert task.status == TaskStatus.TRIAGEM
        assert task.demand_source == DemandSource.AGENTE_PO


class TestListMyTasks:
    """Ticket 09: an agent detects a human's approve/reprove on next poll."""

    async def test_reflects_a_recent_reprovacao_with_reason(
        self, real_db_session: AsyncSession
    ) -> None:
        """A task the agent collaborates on, sent back to Rework by a
        human, shows up as REWORK with `last_return_reason` populated."""
        actor_id, token = await _seed_agent(
            real_db_session, scope=["list_my_tasks"]
        )
        human = await _seed_human_actor(real_db_session)
        task = await _seed_task(
            real_db_session, status=TaskStatus.REVIEW_HUMANO
        )
        real_db_session.add(TaskActor(task_id=task.id, actor_id=actor_id))
        await real_db_session.commit()

        await TransitionService.transition(
            real_db_session,
            task,
            TaskStatus.REWORK,
            human.id,
            reason="Faltou tratar o caso de borda X",
        )

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool("list_my_tasks", {})

        assert result.isError is not True
        items = [json.loads(block.text) for block in result.content]
        mine = next(item for item in items if item["id"] == str(task.id))
        assert mine["status"] == "REWORK"
        assert mine["last_return_reason"] == "Faltou tratar o caso de borda X"
        assert mine["return_count"] == 1

    async def test_reflects_a_recent_aprovacao(
        self, real_db_session: AsyncSession
    ) -> None:
        """A task the agent collaborates on, approved past QA by a human,
        shows up as PRONTO."""
        actor_id, token = await _seed_agent(
            real_db_session, scope=["list_my_tasks"]
        )
        human = await _seed_human_actor(real_db_session)
        task = await _seed_task(real_db_session, status=TaskStatus.QA)
        real_db_session.add(TaskActor(task_id=task.id, actor_id=actor_id))
        await real_db_session.commit()

        await TransitionService.transition(
            real_db_session, task, TaskStatus.PRONTO, human.id
        )

        async with (
            streamablehttp_client(
                f"{_BASE_URL}/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=_client_factory,
            ) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            result = await session.call_tool("list_my_tasks", {})

        assert result.isError is not True
        items = [json.loads(block.text) for block in result.content]
        mine = next(item for item in items if item["id"] == str(task.id))
        assert mine["status"] == "PRONTO"
