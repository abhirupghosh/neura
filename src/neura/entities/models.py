"""Typed records for org-brain entity reads."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class EntityReadRecord:
    """Workspace-public org-brain entity row for profile and companion surfaces."""

    id: str
    tenant_id: str
    entity_type: str
    slug: str
    display_name: str
    aliases: tuple[str, ...] = ()
    properties: dict[str, Any] = field(default_factory=dict)
    compiled_truth_dirty: bool = False
    last_refresh_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
