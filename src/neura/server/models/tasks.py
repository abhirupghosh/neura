"""Pydantic models for the project-scoped task API.

These models replace the slim placeholder definitions that lived inline
in :mod:`neura.server.api` for the legacy global ``/api/tasks`` endpoint.
They are the canonical request/response shape for PR 2's project-scoped
CRUD and PR 4's Linear sync.

Design notes:

- ``labels`` lives on the response as a real ``list[str]`` even though
  the database column is ``labels_json`` (a JSON-encoded string). The
  ``model_validator`` below normalises both the raw JSON-string form
  (what the DB returns) and the already-parsed-list form (what callers
  might pass when constructing models in tests).
- ``priority`` is bounded to ``0..4`` to match Linear's 0..4 priority
  scale (0 = no priority, 4 = low). The Pydantic constraint mirrors
  what Linear accepts on ``issueCreate`` so the sync layer can pass the
  value through unchanged.
- ``TaskUpdateRequest`` carries the sync-driven Linear workflow state
  fields. They are not user-editable from the UI but the sync module
  uses the same update path when mirroring a webhook back into the
  table, so the model needs to accept them.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

TaskStatus = Literal["pending", "in_progress", "completed"]
SyncStatus = Literal["local", "synced", "syncing", "sync_error"]


class TaskCreateRequest(BaseModel):
    """Request body for creating a new task under a project.

    The ``project_id`` is taken from the route path rather than the
    body so that an explicit body field cannot point the row at a
    project the caller does not have permission to write into.
    """

    title: str = Field(..., min_length=1, max_length=500)
    description: str | None = None
    assignee_email: str | None = Field(default=None, max_length=255)
    assignee: str | None = Field(default=None, max_length=100)
    priority: int | None = Field(default=None, ge=0, le=4)
    labels: list[str] = Field(default_factory=list)
    status: TaskStatus = "pending"


class TaskUpdateRequest(BaseModel):
    """Partial-update body. All fields optional.

    The Linear workflow-state fields are accepted so the sync module can
    reuse the same update path when mirroring a Linear webhook back into
    the local row; UI callers must not pass these.
    """

    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = None
    assignee_email: str | None = Field(default=None, max_length=255)
    assignee: str | None = Field(default=None, max_length=100)
    priority: int | None = Field(default=None, ge=0, le=4)
    labels: list[str] | None = None
    status: TaskStatus | None = None
    linear_workflow_state_id: str | None = Field(default=None, max_length=36)
    linear_workflow_state_type: str | None = Field(default=None, max_length=20)
    status_detail: str | None = Field(default=None, max_length=40)


class TaskResponse(BaseModel):
    """A task row as the API exposes it to clients.

    The ``model_validator(mode='before')`` does two things at once:

    1. Translates the raw ``labels_json`` column (JSON-encoded text) into
       a real Python ``labels: list[str]`` field.
    2. Coerces unexpected JSON shapes (None, malformed strings, single
       strings) into ``[]`` so a corrupt row does not crash the API.
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str | None = None
    title: str
    description: str | None = None
    status: str = "pending"
    status_detail: str | None = None
    assignee: str | None = None
    assignee_email: str | None = None
    assignee_linear_user_id: str | None = None
    priority: int | None = None
    labels: list[str] = Field(default_factory=list)

    linear_issue_id: str | None = None
    linear_issue_identifier: str | None = None
    linear_url: str | None = None
    linear_workflow_state_id: str | None = None
    linear_workflow_state_type: str | None = None
    sync_status: SyncStatus = "local"
    sync_error_message: str | None = None
    linear_synced_at: datetime | None = None

    created_at: datetime | None = None
    updated_at: datetime | None = None
    source: str | None = None
    source_id: str | None = None
    repo_owner: str | None = None
    repo_name: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _normalise_labels(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        # If callers already passed ``labels`` (e.g. tests constructing
        # the model directly), trust their value and ignore the raw JSON
        # column. Otherwise, parse ``labels_json``.
        if "labels" in data and data.get("labels") is not None:
            return data
        raw = data.get("labels_json")
        data["labels"] = _coerce_labels(raw)
        return data


def _coerce_labels(raw: Any) -> list[str]:
    """Return a clean ``list[str]`` regardless of the input shape.

    The DB column is text-typed JSON, but older rows may hold ``None``
    or a non-JSON literal. We deliberately swallow ``JSONDecodeError``
    here rather than 500-ing the response — a malformed legacy row
    should still render in the kanban with an empty label list.
    """
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(item) for item in raw if item is not None]
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return []
        try:
            parsed = json.loads(stripped)
        except (ValueError, TypeError):
            return []
        if isinstance(parsed, list):
            return [str(item) for item in parsed if item is not None]
        return []
    return []


class TaskCreateResponse(BaseModel):
    """Response after creating a task. Kept lightweight intentionally —
    callers fetch the full row via ``GET`` if they need more."""

    id: str
    status: str = "created"


class TaskListResponse(BaseModel):
    """Paginated list of tasks under one project."""

    items: list[TaskResponse]
    total: int
    page: int = 1
    per_page: int = 50
    cursor: str | None = None
    next_cursor: str | None = None
