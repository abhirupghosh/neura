"""Shared Pydantic request/response models for the REST API.

The models live outside ``neura.server.api`` so the route module stays
focused on dependency wiring while sibling modules (``api_projects``,
the Linear sync layer, the future task CRUD routes) can import a
canonical model definition without round-tripping through the legacy
in-memory endpoint module.
"""

from __future__ import annotations

from neura.server.models.tasks import (
    TaskCreateRequest,
    TaskCreateResponse,
    TaskListResponse,
    TaskResponse,
    TaskUpdateRequest,
)

__all__ = [
    "TaskCreateRequest",
    "TaskCreateResponse",
    "TaskListResponse",
    "TaskResponse",
    "TaskUpdateRequest",
]
