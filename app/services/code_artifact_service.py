"""
File: code_artifact_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import UTC, datetime
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CodeArtifact, CodeArtifactKind, Task
from app.services.event_bus import EventBus, InMemoryEventBus

# See transition_service.py for why this default exists: a shared,
# unsubscribed instance for callers that don't care about fan-out.
_DEFAULT_EVENT_BUS = InMemoryEventBus()


async def create_code_artifact(
    db: AsyncSession,
    task: Task,
    kind: CodeArtifactKind,
    url: str,
    label: str,
    created_by: uuid.UUID,
    event_bus: EventBus = _DEFAULT_EVENT_BUS,
) -> CodeArtifact:
    """
    Attach a PR/branch/commit reference to a task (ticket 08 — the write
    path; ticket 05 only defined the schema and read path).

    A task may have any number of these — a 1:N collection, never a
    single link (docs/04-arquitetura-tecnica.md §4).

    Args:
        db: Request-scoped async database session.
        task: The task the artifact is attached to.
        kind: `PR`, `BRANCH`, or `COMMIT`.
        url: The reference's URL.
        label: A short human-readable label for the reference.
        created_by: The authenticated actor (agent or human) attaching it.
        event_bus: Real-time fan-out sink (ticket 06); publishes a
            `code_artifact_created` event. Defaults to a shared,
            unsubscribed instance for callers that don't care.

    Returns:
        CodeArtifact: The created artifact, with `created_by` eagerly
        loaded (a fresh `SELECT` rather than `db.refresh`, so the
        `lazy="selectin"` relationship is populated for immediate
        serialization — same rationale as `comment_service.create_comment`).
    """
    artifact_id = uuid.uuid4()
    artifact = CodeArtifact(
        id=artifact_id,
        task_id=task.id,
        kind=kind,
        url=url,
        label=label,
        created_by_id=created_by,
    )
    db.add(artifact)

    await event_bus.publish(
        db,
        {
            "event": "code_artifact_created",
            "task_id": str(task.id),
            "artifact_id": str(artifact_id),
            "created_by": str(created_by),
            "created_at": datetime.now(UTC).isoformat(),
        },
    )

    await db.commit()

    result = await db.execute(
        select(CodeArtifact).where(CodeArtifact.id == artifact_id)
    )
    return result.scalar_one()
