"""Provider-neutral handoff of adopted schedules to real automation rows."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from neura.automations import KIND_REGISTRY
from neura.config import Settings

ScheduleHandoffStatus = Literal[
    "configured",
    "already_configured",
    "not_enabled",
    "not_configured",
    "not_found",
    "not_authorized",
    "target_not_found",
    "ambiguous",
    "unavailable",
]

_ADOPTION_KIND = "managed_schedule_adoption"


@dataclass(frozen=True)
class ScheduleHandoffRequest:
    """One authorized request to hand off an adopted schedule."""

    schedule_key: str
    actor_user_id: str
    actor_role: str | None = None


@dataclass(frozen=True)
class ScheduleHandoffResult:
    """Safe result envelope for schedule handoff controls."""

    status: ScheduleHandoffStatus
    control_key: str
    configured: bool = False


async def execute_schedule_handoff(
    *,
    settings: Settings,
    context: Any,
    request: ScheduleHandoffRequest,
) -> ScheduleHandoffResult:
    """Mark one adopted schedule ready after validating its real target row."""

    control_key = _schedule_control_key(request.schedule_key)
    if not settings.NEURA_SCHEDULE_HANDOFF_ENABLED:
        return _result("not_enabled", control_key)
    if str(request.actor_role or "").lower() != "admin":
        return _result("not_authorized", control_key)

    repo = _ctx_value(context, "automation_repo")
    if repo is None:
        return _result("not_configured", control_key)

    try:
        rows = await repo.list(scope="org", owner_user_id=None, paused=None)
    except Exception:
        return _result("unavailable", control_key)

    markers = tuple(row for row in rows if _is_marker_for_key(row, control_key))
    if not markers:
        return _result("not_found", control_key)
    if len(markers) > 1:
        return _result("ambiguous", control_key)

    marker = markers[0]
    targets = tuple(row for row in rows if _is_target_for_marker(row, marker, control_key))
    if not targets:
        return _result("target_not_found", control_key)
    if len(targets) > 1:
        return _result("ambiguous", control_key)

    marker_inputs = marker.get("inputs") if isinstance(marker.get("inputs"), dict) else {}
    adoption = (
        marker_inputs.get("adoption") if isinstance(marker_inputs.get("adoption"), dict) else {}
    )
    target = targets[0]
    target_id = _string_or_none(target.get("id")) or ""
    marker_id = _string_or_none(marker.get("id")) or ""
    if not target_id or not marker_id:
        return _result("unavailable", control_key)
    if (
        str(adoption.get("execution_handoff") or "").lower() == "ready"
        and str(adoption.get("handoff_target_automation_id") or "") == target_id
    ):
        return ScheduleHandoffResult(
            status="already_configured",
            control_key=control_key,
            configured=True,
        )

    updated = _handoff_inputs(
        marker_inputs,
        target_id=target_id,
        actor_user_id=request.actor_user_id,
        now=datetime.now(UTC),
    )
    try:
        row = await repo.update(
            marker_id,
            inputs=updated,
        )
    except Exception:
        return _result("unavailable", control_key)
    if not row:
        return _result("unavailable", control_key)
    return ScheduleHandoffResult(
        status="configured",
        control_key=control_key,
        configured=True,
    )


def _handoff_inputs(
    inputs: dict[str, Any],
    *,
    target_id: str,
    actor_user_id: str,
    now: datetime,
) -> dict[str, Any]:
    adoption = inputs.get("adoption") if isinstance(inputs.get("adoption"), dict) else {}
    return {
        **inputs,
        "adoption": {
            **adoption,
            "status": "adopted",
            "execution_handoff": "ready",
            "handoff_target_automation_id": target_id,
            "handoff_configured_at": now.isoformat().replace("+00:00", "Z"),
            "handoff_configured_by_user_id": actor_user_id,
            "handoff_policy": "single_target_same_schedule_key",
        },
    }


def _is_marker_for_key(row: dict[str, Any], control_key: str) -> bool:
    if str(row.get("kind") or "") != _ADOPTION_KIND:
        return False
    inputs = row.get("inputs") if isinstance(row.get("inputs"), dict) else {}
    adoption = inputs.get("adoption") if isinstance(inputs.get("adoption"), dict) else {}
    if str(adoption.get("status") or "").lower() != "adopted":
        return False
    return control_key in _managed_keys(inputs)


def _is_target_for_marker(
    row: dict[str, Any],
    marker: dict[str, Any],
    control_key: str,
) -> bool:
    if str(row.get("kind") or "") == _ADOPTION_KIND:
        return False
    inputs = row.get("inputs") if isinstance(row.get("inputs"), dict) else {}
    if _schedule_control_key(inputs.get("managed_schedule_key")) != control_key:
        return False
    if not _registered_kind(row):
        return False
    if _safe_schedule(row.get("schedule_cron")) != _safe_schedule(marker.get("schedule_cron")):
        return False
    marker_inputs = marker.get("inputs") if isinstance(marker.get("inputs"), dict) else {}
    marker_sources = set(_source_keys(marker_inputs))
    return not marker_sources or marker_sources.issubset(set(_source_keys(inputs)))


def _managed_keys(inputs: dict[str, Any]) -> tuple[str, ...]:
    keys: list[str] = []
    for field in (
        "managed_schedule_key",
        "schedule_key",
        "external_schedule_key",
        "source_schedule_key",
    ):
        key = _schedule_control_key(inputs.get(field))
        if key:
            keys.append(key)
    return tuple(dict.fromkeys(keys))


def _source_keys(inputs: dict[str, Any]) -> tuple[str, ...]:
    keys: list[str] = []
    for field in ("source_key", "source", "connector"):
        _append_source_key(keys, inputs.get(field))
    for field in ("source_keys", "sources", "connectors"):
        values = inputs.get(field)
        if isinstance(values, list | tuple | set):
            for value in values:
                _append_source_key(keys, value)
    return tuple(dict.fromkeys(keys))


def _append_source_key(keys: list[str], value: Any) -> None:
    rendered = _schedule_control_key(value)
    if rendered:
        keys.append(rendered)


def _registered_kind(row: dict[str, Any]) -> bool:
    kind = _string_or_none(row.get("kind"))
    if kind is None:
        return False
    try:
        version = int(row.get("kind_version") or 1)
    except (TypeError, ValueError):
        return False
    kind_cls = KIND_REGISTRY.get((kind, version))
    if kind_cls is None:
        return False
    inputs = row.get("inputs") if isinstance(row.get("inputs"), dict) else {}
    try:
        kind_cls.inputs_schema.model_validate(inputs)
    except Exception:
        return False
    return True


def _safe_schedule(value: Any) -> str:
    return " ".join(str(value or "").strip().split())


def _schedule_control_key(value: object) -> str:
    return str(value or "").strip().lower()


def _ctx_value(context: Any, name: str) -> Any | None:
    if isinstance(context, dict):
        return context.get(name)
    return getattr(context, name, None)


def _string_or_none(value: Any) -> str | None:
    if value is None:
        return None
    rendered = str(value).strip()
    return rendered or None


def _result(status: ScheduleHandoffStatus, control_key: str) -> ScheduleHandoffResult:
    return ScheduleHandoffResult(status=status, control_key=control_key)


__all__ = [
    "ScheduleHandoffRequest",
    "ScheduleHandoffResult",
    "ScheduleHandoffStatus",
    "execute_schedule_handoff",
]
