"""Unified normalized event model for all webhook sources."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field


class NormalizedEvent(BaseModel):
    """Unified event model that all source adapters produce.

    Replaces the old dataclass-based NormalizedEvent from flows/base.py
    and server/adapters/github.py.
    """

    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    source: str  # "github", "slack", "linear"
    event_type: str  # "pull_request", "app_mention", "issue"
    action: str  # "opened", "created", "closed"
    repo_owner: str = ""
    repo_name: str = ""
    pr_number: int | None = None
    issue_id: str | None = None
    sender: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
