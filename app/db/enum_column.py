"""
File: enum_column.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from collections.abc import Iterable
from enum import Enum as PyEnum
from typing import Any

from sqlalchemy import Enum as SAEnum


def pg_enum(enum_cls: type[PyEnum], *, name: str, **kwargs: Any) -> SAEnum:
    """
    Build a native Postgres `Enum` column type that serializes by member
    *value*, not member *name*.

    SQLAlchemy's `Enum` type defaults to sending a Python enum member's
    `.name` for storage/comparison, not its `.value` — this only stayed
    invisible for most columns in this codebase because their members
    happen to have `name == value` (e.g. `TRIAGEM = "TRIAGEM"`). It broke
    outright for `ActorType`/`ActorRole` (e.g. `HUMAN = "human"`,
    `AI_AGENT = "AI_Agent"`), which never surfaced under the test suite's
    `Base.metadata.create_all()` fixtures (self-consistent: it derives the
    native Postgres enum's own accepted values from that same
    name-based default) — only a real Alembic-migrated database (which
    hand-declares the accepted values, matching the documented schema in
    docs/04-arquitetura-tecnica.md §4, e.g. `postgresql.ENUM("human",
    "ai_agent", ...)`) exposes the mismatch, since production always runs
    real migrations, never `create_all()`.

    Args:
        enum_cls: The Python `StrEnum` (or `Enum`) class.
        name: The native Postgres enum type name (matches the migration).
        **kwargs: Forwarded to `sqlalchemy.Enum` (e.g. `native_enum=True`).

    Returns:
        SAEnum: An `Enum` type configured to serialize/compare by
        `.value`, matching what the migrations actually declare.
    """

    def _values(_enum_cls: Iterable[PyEnum]) -> list[str]:
        return [member.value for member in _enum_cls]

    return SAEnum(enum_cls, name=name, values_callable=_values, **kwargs)
