"""Provider-neutral Neura automation control helpers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

AutomationAction = Literal["run", "pause", "resume"]
AutomationControlStatus = Literal[
    "queued",
    "updated",
    "not_configured",
    "not_found",
    "not_authorized",
    "unavailable",
]


@dataclass(frozen=True)
class AutomationControlRequest:
    """One authorized request to act on a Neura-owned automation."""

    action: AutomationAction
    automation_id: str
    actor_user_id: str
    actor_role: str | None = None


@dataclass(frozen=True)
class AutomationControlResult:
    """Safe result envelope for API-independent control surfaces."""

    status: AutomationControlStatus
    action: AutomationAction
    automation_id: str
    run_id: str | None = None
    enqueued: bool | None = None


async def execute_automation_control(
    *,
    context: Any,
    request: AutomationControlRequest,
) -> AutomationControlResult:
    """Run, pause, or resume a visible automation without exposing internals."""

    automation_repo = _ctx_value(context, "automation_repo")
    if automation_repo is None:
        return _result("not_configured", request)
    try:
        automation = await automation_repo.get(request.automation_id)
    except Exception:
        return _result("unavailable", request)
    if automation is None:
        return _result("not_found", request)
    if not _can_edit(request, automation):
        return _result("not_authorized", request)
    if request.action == "run":
        return await _run_now(context=context, request=request, automation=automation)
    return await _set_paused(
        automation_repo=automation_repo,
        request=request,
        paused=request.action == "pause",
        current=automation,
    )


async def _run_now(
    *,
    context: Any,
    request: AutomationControlRequest,
    automation: dict[str, Any],
) -> AutomationControlResult:
    run_repo = _ctx_value(context, "automation_run_repo")
    queue_manager = _ctx_value(context, "queue_manager")
    if run_repo is None or queue_manager is None:
        return _result("not_configured", request)
    try:
        run = await run_repo.create(
            automation_id=request.automation_id,
            scheduled_for=datetime.now(UTC),
            inputs_resolved=automation.get("inputs") or {},
        )
    except Exception:
        return _result("unavailable", request)
    if not run:
        return _result("unavailable", request)
    run_id = str(run.get("id") or "")
    if not run_id:
        return _result("unavailable", request)
    enqueued = False
    try:
        await queue_manager.enqueue_automation_run(run_id)
        enqueued = True
    except Exception:
        enqueued = False
    return AutomationControlResult(
        status="queued",
        action=request.action,
        automation_id=request.automation_id,
        run_id=run_id,
        enqueued=enqueued,
    )


async def _set_paused(
    *,
    automation_repo: Any,
    request: AutomationControlRequest,
    paused: bool,
    current: dict[str, Any],
) -> AutomationControlResult:
    if bool(current.get("paused")) == paused:
        return _result("updated", request)
    try:
        updated = await automation_repo.update(request.automation_id, paused=paused)
    except Exception:
        return _result("unavailable", request)
    if updated is None:
        return _result("not_found", request)
    return _result("updated", request)


def _can_edit(request: AutomationControlRequest, row: dict[str, Any]) -> bool:
    actor_id = str(request.actor_user_id or "")
    owner_id = str(row.get("owner_user_id") or "")
    is_admin = str(request.actor_role or "").lower() == "admin"
    is_owner = owner_id == actor_id
    if row.get("scope") == "org":
        return is_admin or is_owner
    if row.get("scope") == "user":
        return is_owner
    return False


def _ctx_value(context: Any, name: str) -> Any | None:
    if isinstance(context, dict):
        return context.get(name)
    return getattr(context, name, None)


def _result(
    status: AutomationControlStatus,
    request: AutomationControlRequest,
) -> AutomationControlResult:
    return AutomationControlResult(
        status=status,
        action=request.action,
        automation_id=request.automation_id,
    )


__all__ = [
    "AutomationAction",
    "AutomationControlRequest",
    "AutomationControlResult",
    "AutomationControlStatus",
    "execute_automation_control",
]
