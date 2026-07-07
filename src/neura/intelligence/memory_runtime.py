"""Provider-neutral Neura memory runtime readiness metadata."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

MemoryRuntimeCapabilityStatus = Literal["ready", "available", "disabled", "not_configured"]
MemoryRuntimeReason = Literal[
    "disabled",
    "runtime_ready",
    "runtime_available",
    "not_configured",
    "stored_credential_ready",
    "stored_credential_not_ready",
    "credential_store_unavailable",
    "credential_not_configured",
    "credential_resolution_failed",
    "credential_incomplete",
]


@dataclass(frozen=True)
class MemoryRuntimeStatus:
    """Secrets-free readiness status for Neura memory answers."""

    reason: MemoryRuntimeReason
    capability_status: MemoryRuntimeCapabilityStatus
    detail: str


_STATUS_BY_REASON: dict[str, MemoryRuntimeStatus] = {
    "disabled": MemoryRuntimeStatus(
        reason="disabled",
        capability_status="disabled",
        detail="Memory answers are disabled.",
    ),
    "runtime_ready": MemoryRuntimeStatus(
        reason="runtime_ready",
        capability_status="ready",
        detail="Memory answers are ready through configured Neura runtime.",
    ),
    "runtime_available": MemoryRuntimeStatus(
        reason="runtime_available",
        capability_status="available",
        detail="Memory tools are available but memory answers are not ready.",
    ),
    "not_configured": MemoryRuntimeStatus(
        reason="not_configured",
        capability_status="not_configured",
        detail="Memory answers are not configured.",
    ),
    "stored_credential_ready": MemoryRuntimeStatus(
        reason="stored_credential_ready",
        capability_status="ready",
        detail="Memory answers are ready through stored Neura credentials.",
    ),
    "stored_credential_not_ready": MemoryRuntimeStatus(
        reason="stored_credential_not_ready",
        capability_status="not_configured",
        detail="Stored memory credentials loaded, but memory answers are not ready.",
    ),
    "credential_store_unavailable": MemoryRuntimeStatus(
        reason="credential_store_unavailable",
        capability_status="not_configured",
        detail="Memory credential store is unavailable.",
    ),
    "credential_not_configured": MemoryRuntimeStatus(
        reason="credential_not_configured",
        capability_status="not_configured",
        detail="Memory credentials are not configured.",
    ),
    "credential_resolution_failed": MemoryRuntimeStatus(
        reason="credential_resolution_failed",
        capability_status="not_configured",
        detail="Memory credentials could not be used.",
    ),
    "credential_incomplete": MemoryRuntimeStatus(
        reason="credential_incomplete",
        capability_status="not_configured",
        detail="Memory credential setup is incomplete.",
    ),
}


def memory_runtime_status(reason: str) -> MemoryRuntimeStatus:
    """Return a whitelisted memory runtime status for a reason key."""

    return _STATUS_BY_REASON.get(reason, _STATUS_BY_REASON["not_configured"])


def normalize_memory_runtime_status(value: Any) -> MemoryRuntimeStatus | None:
    """Normalize trusted or loose runtime status values without rendering raw text."""

    if value is None:
        return None
    if isinstance(value, MemoryRuntimeStatus):
        return memory_runtime_status(value.reason)
    if isinstance(value, str):
        return memory_runtime_status(value)
    if isinstance(value, dict):
        return memory_runtime_status(str(value.get("reason") or ""))
    reason = getattr(value, "reason", None)
    if isinstance(reason, str):
        return memory_runtime_status(reason)
    return None
