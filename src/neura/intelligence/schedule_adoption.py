"""Provider-neutral adoption of visible schedules into Neura automation rows."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from neura.automations.kinds.managed_schedule_adoption import ManagedScheduleAdoption
from neura.automations.scheduler import initial_next_run_at
from neura.config import Settings
from neura.intelligence.schedule_reconciliation import (
    ScheduleOwnershipItem,
    build_schedule_reconciliation,
)

ScheduleAdoptionStatus = Literal[
    "adopted",
    "already_adopted",
    "not_enabled",
    "not_configured",
    "not_found",
    "not_authorized",
    "not_adoption_candidate",
    "ambiguous",
    "unsupported_schedule",
    "unavailable",
]


@dataclass(frozen=True)
class ScheduleAdoptionRequest:
    """One authorized request to adopt a visible schedule."""

    schedule_key: str
    actor_user_id: str
    actor_role: str | None = None


@dataclass(frozen=True)
class ScheduleAdoptionResult:
    """Safe result envelope for adoption controls."""

    status: ScheduleAdoptionStatus
    control_key: str
    adopted: bool = False


async def execute_schedule_adoption(
    *,
    settings: Settings,
    context: Any,
    request: ScheduleAdoptionRequest,
) -> ScheduleAdoptionResult:
    """Create a paused Neura automation row for one adoption candidate."""

    control_key = _schedule_control_key(request.schedule_key)
    if not settings.NEURA_SCHEDULE_ADOPTION_ENABLED:
        return _result("not_enabled", control_key)
    if str(request.actor_role or "").lower() != "admin":
        return _result("not_authorized", control_key)

    repo = _ctx_value(context, "automation_repo")
    if repo is None:
        return _result("not_configured", control_key)

    try:
        snapshot = await build_schedule_reconciliation(settings=settings, context=context)
    except Exception:
        return _result("unavailable", control_key)
    if snapshot.status in {"not_configured", "disabled"}:
        return _result("not_configured", control_key)
    if snapshot.status == "unavailable":
        return _result("unavailable", control_key)

    matches = tuple(
        item for item in snapshot.items if _schedule_control_key(item.key) == control_key
    )
    if not matches:
        return _result("not_found", control_key)
    if len(matches) > 1:
        return _result("ambiguous", control_key)

    item = matches[0]
    if item.authority_status == "neura_controlled":
        return _result("already_adopted", control_key)
    if item.authority_status != "adoption_candidate":
        return _result("not_adoption_candidate", control_key)
    if not _is_supported_cron(item.schedule):
        return _result("unsupported_schedule", control_key)

    now = datetime.now(UTC)
    try:
        next_run_at = initial_next_run_at(item.schedule, "UTC", now=now)
        row = await repo.create(
            kind=ManagedScheduleAdoption.name,
            kind_version=ManagedScheduleAdoption.version,
            scope="org",
            owner_user_id=request.actor_user_id,
            name=item.name,
            description="Adopted Neura schedule control record.",
            schedule_cron=item.schedule,
            schedule_tz="UTC",
            next_run_at=next_run_at,
            paused=True,
            inputs=_adoption_inputs(item, actor_user_id=request.actor_user_id, now=now),
            model_config=ManagedScheduleAdoption.default_model_config.model_dump(mode="json"),
            tool_grants=ManagedScheduleAdoption.default_tool_grants.model_dump(mode="json"),
            fan_out=None,
        )
    except Exception as exc:
        if _is_unique_violation(exc):
            return _result("already_adopted", control_key)
        return _result("unavailable", control_key)
    if not row:
        return _result("unavailable", control_key)
    return ScheduleAdoptionResult(status="adopted", control_key=control_key, adopted=True)


def _adoption_inputs(
    item: ScheduleOwnershipItem,
    *,
    actor_user_id: str,
    now: datetime,
) -> dict[str, Any]:
    return {
        "managed_schedule_key": item.key,
        "schedule_key": item.key,
        "source_keys": list(item.source_keys),
        "source_labels": list(item.source_labels),
        "adoption": {
            "status": "adopted",
            "execution_handoff": "pending",
            "provenance": "managed_schedule_inventory",
            "adopted_at": now.isoformat().replace("+00:00", "Z"),
            "adopted_by_user_id": actor_user_id,
            "original_name": item.name,
            "original_schedule": item.schedule,
        },
    }


def _is_supported_cron(value: str) -> bool:
    fields = value.split()
    return 5 <= len(fields) <= 6


def _schedule_control_key(value: object) -> str:
    return str(value or "").strip().lower()


def _ctx_value(context: Any, name: str) -> Any | None:
    if isinstance(context, dict):
        return context.get(name)
    return getattr(context, name, None)


def _is_unique_violation(exc: Exception) -> bool:
    code = str(getattr(exc, "sqlstate", "") or getattr(exc, "pgcode", ""))
    if code == "23505":
        return True
    exc_name = type(exc).__name__.lower()
    return "unique" in exc_name and "violation" in exc_name


def _result(status: ScheduleAdoptionStatus, control_key: str) -> ScheduleAdoptionResult:
    return ScheduleAdoptionResult(status=status, control_key=control_key)


__all__ = [
    "ScheduleAdoptionRequest",
    "ScheduleAdoptionResult",
    "ScheduleAdoptionStatus",
    "execute_schedule_adoption",
]
