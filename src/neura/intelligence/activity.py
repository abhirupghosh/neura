"""Metadata-only Neura activity snapshots for API and Slack surfaces."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from neura.config import Settings
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.intelligence.status import ManagedAutomation, build_intelligence_status

ActivityKind = Literal[
    "source_event",
    "automation_run",
    "control_event",
    "managed_schedule",
    "managed_output",
]
ActivityScope = Literal["organization", "user", "workspace"]


@dataclass(frozen=True)
class ActivityItem:
    """One sanitized Neura activity item."""

    key: str
    kind: ActivityKind
    label: str
    scope: ActivityScope
    status: str
    occurred_at: str | None
    detail: str


@dataclass(frozen=True)
class ActivitySnapshot:
    """Recent activity visible through Neura's control plane."""

    generated_at: datetime
    items: tuple[ActivityItem, ...]
    unavailable: tuple[str, ...] = ()


async def build_activity_snapshot(
    *,
    context: Any | None,
    settings: Settings | None = None,
    tenant_id: str = DEFAULT_TENANT_ID,
    owner_user_id: str | None = None,
    limit: int = 10,
) -> ActivitySnapshot:
    """Build a recent activity snapshot without reading raw source content."""

    bounded_limit = max(1, min(int(limit), 20))
    items: list[ActivityItem] = []
    unavailable: list[str] = []

    source_items, source_unavailable = await _source_event_items(
        context=context,
        tenant_id=tenant_id,
        limit=bounded_limit,
    )
    items.extend(source_items)
    if source_unavailable:
        unavailable.append(source_unavailable)

    automation_items, automation_unavailable = await _automation_run_items(
        context=context,
        owner_user_id=owner_user_id,
        limit=bounded_limit,
    )
    items.extend(automation_items)
    if automation_unavailable:
        unavailable.append(automation_unavailable)

    control_items, control_unavailable = await _control_event_items(
        context=context,
        owner_user_id=owner_user_id,
        limit=bounded_limit,
    )
    items.extend(control_items)
    if control_unavailable:
        unavailable.append(control_unavailable)

    managed_automations = _managed_automations(
        settings=settings,
        context=context,
    )
    items.extend(
        _managed_schedule_items(
            managed_automations=managed_automations,
            limit=bounded_limit,
        )
    )
    items.extend(
        _managed_output_items(
            managed_automations=managed_automations,
            limit=bounded_limit,
        )
    )

    items.sort(key=_sort_key, reverse=True)
    return ActivitySnapshot(
        generated_at=datetime.now(UTC),
        items=tuple(items[:bounded_limit]),
        unavailable=tuple(unavailable),
    )


async def _source_event_items(
    *,
    context: Any | None,
    tenant_id: str,
    limit: int,
) -> tuple[list[ActivityItem], str | None]:
    repo = _ctx_value(context, "ingest_event_repo")
    method = getattr(repo, "list_recent_activity", None)
    if method is None:
        return [], "source_events"
    try:
        rows = await method(tenant_id=tenant_id, limit=limit)
    except Exception:
        return [], "source_events"
    return [_source_event_item(row) for row in rows[:limit]], None


async def _automation_run_items(
    *,
    context: Any | None,
    owner_user_id: str | None,
    limit: int,
) -> tuple[list[ActivityItem], str | None]:
    repo = _ctx_value(context, "automation_run_repo")
    method = getattr(repo, "list_recent_activity", None)
    if method is None:
        return [], "automation_runs"
    try:
        rows = await method(owner_user_id=owner_user_id, limit=limit)
    except Exception:
        return [], "automation_runs"
    return [_automation_run_item(row) for row in rows[:limit]], None


async def _control_event_items(
    *,
    context: Any | None,
    owner_user_id: str | None,
    limit: int,
) -> tuple[list[ActivityItem], str | None]:
    repo = _ctx_value(context, "slack_control_event_repo")
    method = getattr(repo, "list_recent_activity", None)
    if method is None:
        return [], "control_events"
    try:
        rows = await method(owner_user_id=owner_user_id, limit=limit)
    except Exception:
        return [], "control_events"
    return [_control_event_item(row) for row in rows[:limit]], None


def _managed_automations(
    *,
    settings: Settings | None,
    context: Any | None,
) -> tuple[ManagedAutomation, ...]:
    if settings is None:
        return ()
    try:
        status = build_intelligence_status(settings=settings, context=context)
    except Exception:
        return ()
    return status.managed_automations


def _managed_schedule_items(
    *,
    managed_automations: tuple[ManagedAutomation, ...],
    limit: int,
) -> list[ActivityItem]:
    if limit <= 0:
        return []
    return [
        _managed_schedule_item(automation)
        for automation in managed_automations
        if automation.last_run_at
    ][:limit]


def _managed_output_items(
    *,
    managed_automations: tuple[ManagedAutomation, ...],
    limit: int,
) -> list[ActivityItem]:
    if limit <= 0:
        return []
    return [
        _managed_output_item(automation)
        for automation in managed_automations
        if automation.output_artifact_count > 0 and automation.last_output_at
    ][:limit]


def _source_event_item(row: dict[str, Any]) -> ActivityItem:
    source_label = _source_label(row.get("source"))
    event_label = _event_type_label(row.get("event_type"))
    status = _safe_status(row.get("status"), _SOURCE_STATUSES)
    occurred_at = _first_timestamp(row, "processed_at", "updated_at", "created_at")
    return ActivityItem(
        key=_activity_key("source", row.get("id")),
        kind="source_event",
        label=f"{source_label} {event_label}",
        scope="organization",
        status=status,
        occurred_at=occurred_at,
        detail=f"{source_label} source event is {_status_phrase(status)}.",
    )


def _automation_run_item(row: dict[str, Any]) -> ActivityItem:
    status = _safe_status(row.get("status"), _AUTOMATION_STATUSES)
    name = _automation_label(row.get("automation_name"), row.get("kind"))
    scope = "user" if row.get("scope") == "user" else "organization"
    occurred_at = _first_timestamp(
        row,
        "finished_at",
        "started_at",
        "scheduled_for",
        "created_at",
    )
    return ActivityItem(
        key=_activity_key("automation", row.get("id")),
        kind="automation_run",
        label=f"{name} run",
        scope=scope,
        status=status,
        occurred_at=occurred_at,
        detail=f"Scheduled automation run is {_status_phrase(status)}.",
    )


def _control_event_item(row: dict[str, Any]) -> ActivityItem:
    status = _safe_status(row.get("status"), _CONTROL_STATUSES)
    return ActivityItem(
        key=_activity_key("control", row.get("id")),
        kind="control_event",
        label=_control_event_label(
            row.get("intent"),
            action=row.get("action"),
            target_kind=row.get("target_kind"),
        ),
        scope="user",
        status=status,
        occurred_at=_first_timestamp(row, "created_at"),
        detail=(
            f"{_control_event_surface_label(row.get('surface'))} control command "
            f"was {_status_phrase(status)}."
        ),
    )


def _managed_schedule_item(automation: ManagedAutomation) -> ActivityItem:
    status = _safe_status(automation.last_status, _MANAGED_SCHEDULE_STATUSES)
    category_label = _managed_schedule_category_label(automation.category)
    return ActivityItem(
        key=_activity_key("schedule", f"{automation.key}:{automation.last_run_at}"),
        kind="managed_schedule",
        label=f"{_automation_label(automation.name, automation.category)} schedule",
        scope="organization",
        status=status,
        occurred_at=automation.last_run_at,
        detail=f"{category_label} last reported {_status_phrase(status)}.",
    )


def _managed_output_item(automation: ManagedAutomation) -> ActivityItem:
    artifact_label = "artifact" if automation.output_artifact_count == 1 else "artifacts"
    return ActivityItem(
        key=_activity_key("output", f"{automation.key}:{automation.last_output_at}"),
        kind="managed_output",
        label=f"{_automation_label(automation.name, automation.category)} output",
        scope="organization",
        status="recorded",
        occurred_at=automation.last_output_at,
        detail=(
            f"Scheduled intelligence has {automation.output_artifact_count} "
            f"metadata-only output {artifact_label} recorded."
        ),
    )


def _ctx_value(context: Any | None, name: str) -> Any | None:
    if context is None:
        return None
    if isinstance(context, dict):
        return context.get(name)
    return getattr(context, name, None)


def _first_timestamp(row: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        rendered = _iso_timestamp(row.get(key))
        if rendered is not None:
            return rendered
    return None


def _sort_key(item: ActivityItem) -> datetime:
    if item.occurred_at is None:
        return datetime.min.replace(tzinfo=UTC)
    parseable = item.occurred_at.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(parseable)
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _iso_timestamp(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return parsed.isoformat()
    rendered = str(value).strip()
    if not rendered or len(rendered) > 64 or _UNSAFE_COPY_RE.search(rendered):
        return None
    parseable = rendered.replace("Z", "+00:00")
    try:
        datetime.fromisoformat(parseable)
    except ValueError:
        return None
    return rendered


def _activity_key(prefix: str, value: Any) -> str:
    digest = hashlib.sha256(str(value or "unknown").encode("utf-8")).hexdigest()[:12]
    return f"{prefix}:{digest}"


def _source_label(value: Any) -> str:
    raw = _safe_words(value)
    if raw is None:
        return "Source"
    return _SOURCE_LABELS.get(raw.lower(), _title(raw))


def _event_type_label(value: Any) -> str:
    raw = _safe_words(value)
    if raw is None:
        return "source event"
    return _title(raw)


def _automation_label(name: Any, kind: Any) -> str:
    raw_name = _safe_display_text(name)
    if raw_name is not None:
        return raw_name
    raw_kind = _safe_words(kind)
    if raw_kind is not None:
        return _title(raw_kind)
    return "Scheduled automation"


def _control_event_label(intent: Any, *, action: Any, target_kind: Any) -> str:
    intent_token = (_safe_words(intent) or "").lower().replace(" ", "_")
    action_token = (_safe_words(action) or "").lower().replace(" ", "_")
    target_token = (_safe_words(target_kind) or "").lower().replace(" ", "_")
    if intent_token in {"source_refresh", "source_refresh_all"}:
        return "Source refresh control"
    if intent_token == "automation_action":
        if action_token == "pause":
            return "Automation pause control"
        if action_token == "resume":
            return "Automation resume control"
        return "Automation run control"
    if intent_token == "schedule_action":
        if action_token == "pause":
            return "Schedule pause control"
        if action_token == "resume":
            return "Schedule resume control"
        return "Schedule run control"
    if intent_token == "review_action":
        if action_token == "complete":
            return "Review completion control"
        if action_token == "dismiss":
            return "Review dismissal control"
        return "Review control"
    if intent_token == "memory_credentials":
        return "Memory credential control"
    if intent_token == "memory_query":
        return "Memory answer request"
    if intent_token == "admin_controls":
        return "Admin controls request"
    if target_token:
        return f"{_title(target_token.replace('_', ' '))} control"
    return "Slack control command"


def _control_event_surface_label(surface: Any) -> str:
    token = (_safe_words(surface) or "").lower().replace(" ", "_")
    return "Web" if token == "web" else "Slack"


def _managed_schedule_category_label(category: Any) -> str:
    token = (_safe_words(category) or "").lower().replace(" ", "_")
    if token == "source_ingestion":
        return "Managed source schedule"
    if token == "knowledge_refresh":
        return "Managed knowledge refresh"
    if token == "brief":
        return "Managed brief schedule"
    if token == "approval":
        return "Managed review schedule"
    if token == "workflow_monitoring":
        return "Managed operations schedule"
    return "Managed schedule"


def _safe_words(value: Any) -> str | None:
    rendered = _string_or_none(value)
    if rendered is None or _UNSAFE_COPY_RE.search(rendered):
        return None
    normalized = re.sub(r"[^A-Za-z0-9]+", " ", rendered).strip()
    if not normalized:
        return None
    return normalized[:80]


def _safe_display_text(value: Any) -> str | None:
    rendered = _string_or_none(value)
    if rendered is None or _UNSAFE_COPY_RE.search(rendered):
        return None
    if not _SAFE_DISPLAY_RE.fullmatch(rendered):
        return None
    return rendered[:80]


def _safe_status(value: Any, allowed: frozenset[str]) -> str:
    rendered = _string_or_none(value)
    if rendered is None:
        return "unknown"
    normalized = rendered.lower()
    return normalized if normalized in allowed else "unknown"


def _status_phrase(status: str) -> str:
    return status.replace("_", " ")


def _title(value: str) -> str:
    return " ".join(word.capitalize() for word in value.split())


def _string_or_none(value: Any) -> str | None:
    if value is None:
        return None
    rendered = str(value).strip()
    return rendered or None


_SOURCE_LABELS: dict[str, str] = {
    "slack": "Slack",
    "notion": "Notion",
    "linear": "Linear",
    "github": "GitHub",
    "figma": "Figma",
    "teams": "Teams",
    "outlook": "Outlook",
    "outlook calendar": "Outlook Calendar",
    "outlook mailbox": "Outlook Mailbox",
    "railway": "Railway",
}
_SOURCE_STATUSES = frozenset({"pending", "retry", "processing", "processed", "failed", "dead"})
_AUTOMATION_STATUSES = frozenset(
    {
        "queued",
        "running",
        "succeeded",
        "failed",
        "succeeded_with_truncation",
        "succeeded_with_fallback",
        "skipped",
    }
)
_CONTROL_STATUSES = frozenset({"responded", "denied", "failed", "unavailable"})
_MANAGED_SCHEDULE_STATUSES = frozenset({"ok", "failed", "warning", "skipped", "unknown"})
_UNSAFE_COPY_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:hermes|gbrain|company[-_ ]brain|brain|mcp|openai|anthropic|claude|"
    r"codex|langfuse|modal|cursor|devin|token|secret|password|passwd|"
    r"api[-_ ]?key|bearer|authorization|webhook|https?)\b|"
    r"xox[baprs]-|gh[pousr]_|sk-proj-|/home/"
    r")"
)
_SAFE_DISPLAY_RE = re.compile(r"^[A-Za-z0-9 .,&()+:#-]+$")
