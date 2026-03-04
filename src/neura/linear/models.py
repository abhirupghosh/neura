"""Pydantic models for Linear GraphQL API responses."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class LinearUser(BaseModel):
    """A Linear user."""

    id: str
    name: str = ""
    email: str = ""
    display_name: str = Field(default="", alias="displayName")
    avatar_url: str = Field(default="", alias="avatarUrl")

    model_config = {"populate_by_name": True}


class LinearLabel(BaseModel):
    """A Linear issue label."""

    id: str
    name: str = ""
    color: str = ""


class LinearWorkflowState(BaseModel):
    """A workflow state in a Linear team."""

    id: str
    name: str = ""
    type: str = "unstarted"  # backlog, unstarted, started, completed, cancelled
    position: float = 0
    color: str = ""
    team_id: str = Field(default="", alias="teamId")

    model_config = {"populate_by_name": True}


class LinearTeam(BaseModel):
    """A Linear team."""

    id: str
    name: str = ""
    key: str = ""


class LinearProject(BaseModel):
    """A Linear project."""

    id: str
    name: str = ""
    description: str = ""
    state: str = ""
    url: str = ""


class LinearIssue(BaseModel):
    """A Linear issue."""

    id: str
    identifier: str = ""
    title: str = ""
    description: str | None = None
    priority: int = 0
    sort_order: float = Field(default=0, alias="sortOrder")
    url: str = ""
    created_at: datetime | None = Field(default=None, alias="createdAt")
    updated_at: datetime | None = Field(default=None, alias="updatedAt")

    # Related objects (populated when queried with fragments)
    state: LinearWorkflowState | None = None
    assignee: LinearUser | None = None
    team: LinearTeam | None = None
    labels: list[LinearLabel] = Field(default_factory=list)
    project: LinearProject | None = None

    model_config = {"populate_by_name": True}
