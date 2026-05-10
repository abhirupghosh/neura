"""Models for the org-brain ingest queue."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from neura.db.tenant_context import DEFAULT_TENANT_ID


def stable_event_id(source: str, *parts: object) -> str:
    """Build a deterministic source event id from provider-specific fields."""
    stable_parts = [source, *(str(part) for part in parts if part not in (None, ""))]
    if len(stable_parts) == 1:
        stable_parts.append("unknown")
    return ":".join(stable_parts)


def payload_fingerprint(source: str, payload: dict[str, Any]) -> str:
    """Fallback id for events that do not expose a source delivery id."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    return f"{source}:payload:{digest}"


@dataclass(frozen=True)
class IngestEventDraft:
    """Normalized row to be written to ``ingest_events``."""

    source: str
    source_event_id: str
    event_type: str
    payload: dict[str, Any]
    provenance: dict[str, Any]
    tenant_id: str = DEFAULT_TENANT_ID
    source_ref: str | None = None
    status: str = "pending"

    @property
    def idempotency_key(self) -> str:
        return self.source_event_id


@dataclass(frozen=True)
class IngestEventRecord:
    """A leased or persisted ``ingest_events`` row."""

    id: int
    tenant_id: str
    source: str
    source_event_id: str
    source_ref: str | None
    event_type: str
    idempotency_key: str
    payload: dict[str, Any]
    provenance: dict[str, Any]
    status: str
    attempts: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None
    next_attempt_at: datetime | None = None
    error_message: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
