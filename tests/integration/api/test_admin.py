"""
File: test_admin.py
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
    NotificationConfig,
    TaskStatus,
    WorkflowConfig,
)


@pytest.fixture
async def real_db_session() -> AsyncGenerator[AsyncSession]:
    """Mirrors the fixture in `test_tasks.py`/`test_task_search.py`."""
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    except (OperationalError, OSError) as exc:
        pytest.skip(f"Postgres not reachable, skipping: {exc}")

    async with async_session_factory() as seed_session:
        seed_session.add_all(
            WorkflowConfig(status=status) for status in TaskStatus
        )
        # `create_all()` is schema-only — it doesn't run the migration's
        # data seed, so the notification_config singleton row (normally
        # guaranteed by migration `11f8857895da`) needs seeding here too.
        seed_session.add(NotificationConfig(id=1))
        await seed_session.commit()

    async with async_session_factory() as session:
        yield session
        await session.rollback()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest.fixture
async def client(real_db_session: AsyncSession) -> AsyncGenerator[AsyncClient]:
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


async def _seed_actor_and_token(
    db: AsyncSession, role: ActorRole, *, name: str = "Test Actor"
) -> tuple[uuid.UUID, str]:
    actor = Actor(
        type=ActorType.HUMAN,
        name=name,
        email=f"{uuid.uuid4()}@factory.dev",
        role=role,
        active=True,
    )
    db.add(actor)
    await db.commit()
    await db.refresh(actor)
    return actor.id, create_access_token(str(actor.id), actor.role.value)


async def _seed_agent_actor(
    db: AsyncSession, *, name: str = "Agent Smith"
) -> uuid.UUID:
    actor = Actor(type=ActorType.AI_AGENT, name=name, role=ActorRole.AI_AGENT)
    db.add(actor)
    await db.commit()
    await db.refresh(actor)
    return actor.id


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class TestRbacRejection:
    """Every non-Admin role is rejected by every admin surface."""

    async def test_non_admin_cannot_list_or_create_users(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A Dev role gets 403 on both listing and creating users."""
        _, token = await _seed_actor_and_token(real_db_session, ActorRole.DEV)

        list_response = await client.get(
            "/admin/users", headers=_auth_headers(token)
        )
        create_response = await client.post(
            "/admin/users",
            json={
                "name": "New User",
                "type": "human",
                "role": "Dev",
                "email": "new@factory.dev",
                "password": "hunter2",
            },
            headers=_auth_headers(token),
        )

        assert list_response.status_code == 403
        assert create_response.status_code == 403

    async def test_non_admin_cannot_write_labels(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A QA role gets 403 creating a label."""
        _, token = await _seed_actor_and_token(real_db_session, ActorRole.QA)

        response = await client.post(
            "/admin/labels",
            json={
                "name": "Factory",
                "dimension": "Projeto/Epico",
                "color": "#000",
            },
            headers=_auth_headers(token),
        )

        assert response.status_code == 403

    async def test_non_admin_can_still_read_labels(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """The general GET /labels read is open to any authenticated user."""
        _, token = await _seed_actor_and_token(real_db_session, ActorRole.QA)

        response = await client.get("/labels", headers=_auth_headers(token))

        assert response.status_code == 200

    async def test_non_admin_cannot_change_workflow_config(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A PO role gets 403 reading or writing workflow_config."""
        _, token = await _seed_actor_and_token(real_db_session, ActorRole.PO)

        list_response = await client.get(
            "/admin/workflow-config", headers=_auth_headers(token)
        )
        update_response = await client.patch(
            "/admin/workflow-config/REVIEW_HUMANO",
            json={"wip_limit": 3},
            headers=_auth_headers(token),
        )

        assert list_response.status_code == 403
        assert update_response.status_code == 403

    async def test_non_admin_cannot_manage_agent_tokens(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A Dev role gets 403 listing or minting agent tokens."""
        _, token = await _seed_actor_and_token(real_db_session, ActorRole.DEV)
        agent_actor_id = await _seed_agent_actor(real_db_session)

        list_response = await client.get(
            "/admin/agent-tokens", headers=_auth_headers(token)
        )
        create_response = await client.post(
            "/admin/agent-tokens",
            json={"actor_id": str(agent_actor_id), "scope": ["list_backlog"]},
            headers=_auth_headers(token),
        )

        assert list_response.status_code == 403
        assert create_response.status_code == 403

    async def test_non_admin_cannot_change_notification_config(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A Dev role gets 403 reading or writing notification config."""
        _, token = await _seed_actor_and_token(real_db_session, ActorRole.DEV)

        get_response = await client.get(
            "/admin/notification-config", headers=_auth_headers(token)
        )
        update_response = await client.patch(
            "/admin/notification-config",
            json={"webhook_enabled": True},
            headers=_auth_headers(token),
        )

        assert get_response.status_code == 403
        assert update_response.status_code == 403


class TestAdminUsers:
    """Admin-driven user/role management."""

    async def test_admin_creates_and_edits_a_human_user(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Admin creates a human user, then edits their role/active flag."""
        _, admin_token = await _seed_actor_and_token(
            real_db_session, ActorRole.ADMIN
        )

        create_response = await client.post(
            "/admin/users",
            json={
                "name": "Nova Dev",
                "type": "human",
                "role": "Dev",
                "email": "nova@factory.dev",
                "password": "hunter2",
            },
            headers=_auth_headers(admin_token),
        )
        assert create_response.status_code == 201
        created = create_response.json()["data"]
        assert created["role"] == "Dev"
        assert "password" not in created
        assert "password_hash" not in created

        update_response = await client.patch(
            f"/admin/users/{created['id']}",
            json={"role": "QA", "active": False},
            headers=_auth_headers(admin_token),
        )
        assert update_response.status_code == 200
        updated = update_response.json()["data"]
        assert updated["role"] == "QA"
        assert updated["active"] is False

    async def test_admin_creates_an_ai_agent_user(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Admin creates a passwordless ai_agent Actor, ready for a token."""
        _, admin_token = await _seed_actor_and_token(
            real_db_session, ActorRole.ADMIN
        )

        response = await client.post(
            "/admin/users",
            json={"name": "Agent 007", "type": "ai_agent", "role": "AI_Agent"},
            headers=_auth_headers(admin_token),
        )

        assert response.status_code == 201
        body = response.json()["data"]
        assert body["type"] == "ai_agent"
        assert body["email"] is None


class TestAdminLabels:
    """Admin-driven label CRUD."""

    async def test_admin_creates_and_edits_a_label(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Admin creates a label, then edits it."""
        _, admin_token = await _seed_actor_and_token(
            real_db_session, ActorRole.ADMIN
        )

        create_response = await client.post(
            "/admin/labels",
            json={
                "name": "Factory",
                "dimension": "Projeto/Epico",
                "color": "#0ea5e9",
            },
            headers=_auth_headers(admin_token),
        )
        assert create_response.status_code == 201
        label = create_response.json()["data"]

        update_response = await client.patch(
            f"/admin/labels/{label['id']}",
            json={"color": "#ff0000"},
            headers=_auth_headers(admin_token),
        )
        assert update_response.status_code == 200
        assert update_response.json()["data"]["color"] == "#ff0000"
        assert update_response.json()["data"]["name"] == "Factory"


class TestAdminWorkflowConfig:
    """Admin-driven WIP-limit configuration."""

    async def test_admin_lists_all_ten_and_sets_a_limit(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Admin lists all 10 seeded rows, sets a limit, then unsets it."""
        _, admin_token = await _seed_actor_and_token(
            real_db_session, ActorRole.ADMIN
        )

        list_response = await client.get(
            "/admin/workflow-config", headers=_auth_headers(admin_token)
        )
        assert list_response.status_code == 200
        rows = list_response.json()["data"]
        assert len(rows) == len(TaskStatus)
        assert all(row["wip_limit"] is None for row in rows)

        update_response = await client.patch(
            "/admin/workflow-config/QA",
            json={"wip_limit": 2},
            headers=_auth_headers(admin_token),
        )
        assert update_response.status_code == 200
        assert update_response.json()["data"] == {
            "status": "QA",
            "wip_limit": 2,
        }

        unset_response = await client.patch(
            "/admin/workflow-config/QA",
            json={"wip_limit": None},
            headers=_auth_headers(admin_token),
        )
        assert unset_response.status_code == 200
        assert unset_response.json()["data"]["wip_limit"] is None


class TestAdminNotificationConfig:
    """Admin-driven Slack/Teams notification settings (ticket 13)."""

    async def test_admin_reads_defaults_then_persists_changes(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Defaults come back first, then a partial update persists and
        a second partial update doesn't clobber untouched fields."""
        _, admin_token = await _seed_actor_and_token(
            real_db_session, ActorRole.ADMIN
        )

        get_response = await client.get(
            "/admin/notification-config", headers=_auth_headers(admin_token)
        )
        assert get_response.status_code == 200
        assert get_response.json()["data"] == {
            "webhook_url": None,
            "webhook_enabled": False,
            "queue_low_threshold": None,
            "network_egress_enabled": True,
        }

        update_response = await client.patch(
            "/admin/notification-config",
            json={
                "webhook_url": "https://hooks.example.com/webhook",
                "webhook_enabled": True,
                "queue_low_threshold": 3,
            },
            headers=_auth_headers(admin_token),
        )
        assert update_response.status_code == 200
        assert update_response.json()["data"] == {
            "webhook_url": "https://hooks.example.com/webhook",
            "webhook_enabled": True,
            "queue_low_threshold": 3,
            "network_egress_enabled": True,  # untouched — not in the payload
        }

        # Setting network_egress_enabled=False (air-gapped) while
        # leaving the other fields alone doesn't clear them.
        toggle_response = await client.patch(
            "/admin/notification-config",
            json={"network_egress_enabled": False},
            headers=_auth_headers(admin_token),
        )
        assert toggle_response.status_code == 200
        data = toggle_response.json()["data"]
        assert data["network_egress_enabled"] is False
        assert data["webhook_enabled"] is True
        assert data["webhook_url"] == "https://hooks.example.com/webhook"


class TestAdminAgentTokens:
    """Admin-driven agent token issuance/revocation."""

    async def test_admin_mints_a_token_showing_the_secret_once(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """The mint response includes the raw token; the list never does."""
        _, admin_token = await _seed_actor_and_token(
            real_db_session, ActorRole.ADMIN
        )
        agent_actor_id = await _seed_agent_actor(real_db_session)

        create_response = await client.post(
            "/admin/agent-tokens",
            json={
                "actor_id": str(agent_actor_id),
                "scope": ["list_backlog", "claim_task"],
            },
            headers=_auth_headers(admin_token),
        )
        assert create_response.status_code == 201
        created = create_response.json()["data"]
        assert "token" in created
        assert len(created["token"]) > 10

        list_response = await client.get(
            "/admin/agent-tokens", headers=_auth_headers(admin_token)
        )
        assert list_response.status_code == 200
        listed = list_response.json()["data"]
        assert all("token" not in row for row in listed)
        assert any(row["id"] == created["id"] for row in listed)

    async def test_revoking_one_token_does_not_affect_others(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Revoking token A leaves tokens B (same agent) and C (other) alone."""
        _, admin_token = await _seed_actor_and_token(
            real_db_session, ActorRole.ADMIN
        )
        agent_a = await _seed_agent_actor(real_db_session, name="Agent A")
        agent_b = await _seed_agent_actor(real_db_session, name="Agent B")

        async def _mint(actor_id: uuid.UUID) -> str:
            response = await client.post(
                "/admin/agent-tokens",
                json={"actor_id": str(actor_id), "scope": ["list_backlog"]},
                headers=_auth_headers(admin_token),
            )
            assert response.status_code == 201
            return response.json()["data"]["id"]

        token_a1 = await _mint(agent_a)
        token_a2 = await _mint(agent_a)
        token_b1 = await _mint(agent_b)

        revoke_response = await client.delete(
            f"/admin/agent-tokens/{token_a1}",
            headers=_auth_headers(admin_token),
        )
        assert revoke_response.status_code == 200
        assert revoke_response.json()["data"]["active"] is False

        list_response = await client.get(
            "/admin/agent-tokens", headers=_auth_headers(admin_token)
        )
        by_id = {row["id"]: row for row in list_response.json()["data"]}
        assert by_id[token_a1]["active"] is False
        assert by_id[token_a2]["active"] is True
        assert by_id[token_b1]["active"] is True
