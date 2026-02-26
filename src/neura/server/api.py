"""REST API endpoints for the Neura platform."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

api_router = APIRouter(prefix="/api", tags=["api"])


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class TaskCreateRequest(BaseModel):
    """Payload for creating a new task."""

    title: str = Field(..., min_length=1, max_length=500)
    description: str = Field(default="", max_length=5000)
    repo_owner: str = Field(default="", max_length=100)
    repo_name: str = Field(default="", max_length=100)
    assignee: str = Field(default="", max_length=100)
    labels: list[str] = Field(default_factory=list)


class TaskCreateResponse(BaseModel):
    """Response returned after task creation."""

    task_id: str
    status: str = "created"


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@api_router.post("/tasks", status_code=201, response_model=TaskCreateResponse)
async def create_task(body: TaskCreateRequest) -> TaskCreateResponse:
    """Create a new task.

    This is a stub endpoint that accepts task creation requests and returns
    a generated ``task_id``.  Full persistence and processing will be wired
    in a later phase.
    """
    task_id = uuid.uuid4().hex
    logger.info(
        "Task created: id=%s title=%s repo=%s/%s",
        task_id,
        body.title,
        body.repo_owner,
        body.repo_name,
    )
    return TaskCreateResponse(task_id=task_id)
