"""
File: task.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models import (
    DemandSource,
    EstimateUnit,
    ReworkOriginStage,
    TaskPriority,
    TaskStatus,
    TaskType,
)


class TaskCreateRequest(BaseModel):
    """Minimal human-supplied fields to create a task."""

    title: str
    description: str | None = None


class TaskTransitionRequest(BaseModel):
    """Requested status move for a task."""

    to_status: TaskStatus
    reason: str | None = None


class TaskResponse(BaseModel):
    """Full task representation returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_key: str
    title: str
    description: str | None
    status: TaskStatus
    priority: TaskPriority
    due_date: date | None
    estimate_value: float | None
    estimate_unit: EstimateUnit | None
    type: TaskType
    rework_origin_stage: ReworkOriginStage | None
    last_return_reason: str | None
    return_count: int
    tags: list[str] | None
    demand_source: DemandSource
    parent_task_id: UUID | None
    version: int
    created_at: datetime
    updated_at: datetime
