"""
File: label.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import uuid

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Label(Base):
    """
    A tag with persistent scope (docs/04-arquitetura-tecnica.md §4):
    "Projeto/Epico", "Time", "Area", etc. — `dimension` is a free-form
    string, not an enum, since the set of dimensions is admin-managed
    (ticket 12), not fixed at the schema level.

    Ticket 10 scope only: the table and the ability to filter tasks by
    label id. No CRUD endpoints for labels themselves exist yet — that's
    ticket 12's job.
    """

    __tablename__ = "label"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String, nullable=False)
    dimension: Mapped[str] = mapped_column(String, nullable=False)
    color: Mapped[str] = mapped_column(String, nullable=False)
