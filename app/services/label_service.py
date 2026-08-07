"""
File: label_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import NotFoundException
from app.models import Label


async def list_labels(db: AsyncSession) -> list[Label]:
    """
    List every label — open to any authenticated user (ticket 10's List
    View filters need this, not just Admin).

    Args:
        db: Request-scoped async database session.

    Returns:
        list[Label]: All labels, ordered by dimension then name.
    """
    result = await db.execute(
        select(Label).order_by(Label.dimension, Label.name)
    )
    return list(result.scalars().all())


async def create_label(
    db: AsyncSession, name: str, dimension: str, color: str
) -> Label:
    """
    Create a label (Admin-only at the router layer).

    Args:
        db: Request-scoped async database session.
        name: Label name.
        dimension: Free-form dimension, e.g. "Projeto/Epico", "Time", "Area".
        color: Display color.

    Returns:
        Label: The newly created, persisted label.
    """
    label = Label(name=name, dimension=dimension, color=color)
    db.add(label)
    await db.commit()
    await db.refresh(label)
    return label


async def update_label(
    db: AsyncSession,
    label_id: uuid.UUID,
    name: str | None,
    dimension: str | None,
    color: str | None,
) -> Label:
    """
    Apply a partial edit to an existing label (Admin-only at the router layer).

    Args:
        db: Request-scoped async database session.
        label_id: The label being edited.
        name: New name, if provided.
        dimension: New dimension, if provided.
        color: New color, if provided.

    Returns:
        Label: The updated label.

    Raises:
        NotFoundException: If no label with `label_id` exists.
    """
    result = await db.execute(select(Label).where(Label.id == label_id))
    label = result.scalar_one_or_none()
    if label is None:
        raise NotFoundException(f"Label {label_id!s} not found")

    if name is not None:
        label.name = name
    if dimension is not None:
        label.dimension = dimension
    if color is not None:
        label.color = color

    await db.commit()
    await db.refresh(label)
    return label
