"""Metadata-only brief activity snapshots for Neura surfaces."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.intelligence.status import CapabilityScope

BriefActivityKind = Literal["meeting_delivery", "automation_run"]
BRIEF_ACTIVITY_LIMIT = 10


@dataclass(frozen=True)
class BriefActivityItem:
    """One owner-visible brief metadata row without brief contents."""

    key: str
    kind: BriefActivityKind
    label: str
    scope: CapabilityScope
    status: str
    occurred_at: str | None
    detail: str


@dataclass(frozen=True)
class BriefActivitySnapshot:
    """Recent brief metadata visible through Neura."""

    generated_at: datetime
    items: tuple[BriefActivityItem, ...]
    unavailable: tuple[str, ...] = ()


async def build_brief_activity_snapshot(
    *,
    context: Any | None,
    owner_user_id: str,
    tenant_id: str = DEFAULT_TENANT_ID,
    limit: int = BRIEF_ACTIVITY_LIMIT,
) -> BriefActivitySnapshot:
    """Build owner-scoped and org-visible brief metadata only."""

    generated_at = datetime.now(UTC)
    bounded_limit = max(1, min(int(limit), 20))
    unavailable: list[str] = []
    items: list[BriefActivityItem] = []

    delivery_repo = _ctx_value(context, "meeting_preferences_repo") or _ctx_value(
        context,
        "meeting_preferences_repository",
    )
    delivery_method = getattr(delivery_repo, "list_recent_brief_deliveries_for_user", None)
    if delivery_method is None:
        unavailable.append("brief_deliveries")
    else:
        try:
            delivery_rows = await delivery_method(
                tenant_id=tenant_id,
                user_id=owner_user_id,
                limit=bounded_limit,
            )
        except Exception:
            unavailable.append("brief_deliveries")
        else:
            items.extend(_delivery_item(row) for row in delivery_rows[:bounded_limit])

    run_repo = _ctx_value(context, "automation_run_repo")
    run_method = getattr(run_repo, "list_recent_activity", None)
    if run_method is None:
        unavailable.append("brief_runs")
    else:
        try:
            run_rows = await run_method(owner_user_id=owner_user_id, limit=bounded_limit * 3)
        except Exception:
            unavailable.append("brief_runs")
        else:
            items.extend(item for item in (_run_item(row) for row in run_rows) if item is not None)

    items.sort(key=lambda item: _sort_key(item.occurred_at), reverse=True)
    return BriefActivitySnapshot(
        generated_at=generated_at,
        items=tuple(items[:bounded_limit]),
        unavailable=tuple(dict.fromkeys(unavailable)),
    )


def _delivery_item(row: dict[str, Any]) -> BriefActivityItem:
    delivered_at = _safe_timestamp(row.get("delivered_at"))
    return BriefActivityItem(
        key=_activity_key(
            "meeting_delivery",
            row.get("meeting_id"),
            row.get("starts_at"),
            delivered_at,
        ),
        kind="meeting_delivery",
        label="Meeting brief",
        scope="user",
        status="delivered" if delivered_at else "recorded",
        occurred_at=delivered_at,
        detail="A meeting brief was delivered to your Neura workspace.",
    )


def _run_item(row: dict[str, Any]) -> BriefActivityItem | None:
    kind = str(row.get("kind") or "").strip().lower()
    label = _BRIEF_KIND_LABELS.get(kind)
    if label is None:
        return None
    occurred_at = _first_timestamp(
        row.get("finished_at"),
        row.get("started_at"),
        row.get("scheduled_for"),
        row.get("created_at"),
    )
    return BriefActivityItem(
        key=_activity_key("brief_run", row.get("id")),
        kind="automation_run",
        label=label,
        scope=_safe_scope(row.get("scope")),
        status=_safe_status(row.get("status")),
        occurred_at=occurred_at,
        detail="Brief automation metadata is visible without the brief body.",
    )


def _ctx_value(context: Any | None, name: str) -> Any | None:
    if context is None:
        return None
    if isinstance(context, dict):
        return context.get(name)
    return getattr(context, name, None)


def _activity_key(*parts: Any) -> str:
    rendered = ":".join(str(part or "unknown") for part in parts)
    digest = hashlib.sha256(rendered.encode("utf-8")).hexdigest()[:12]
    return f"brief:{digest}"


def _safe_scope(value: Any) -> CapabilityScope:
    return "user" if str(value or "").lower() == "user" else "organization"


def _safe_status(value: Any) -> str:
    rendered = str(value or "").strip().lower()
    return rendered if rendered in _ALLOWED_STATUSES else "unknown"


def _first_timestamp(*values: Any) -> str | None:
    for value in values:
        parsed = _safe_timestamp(value)
        if parsed is not None:
            return parsed
    return None


def _safe_timestamp(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return parsed.isoformat()
    rendered = str(value).strip()
    if not rendered or len(rendered) > 64:
        return None
    try:
        datetime.fromisoformat(rendered.replace("Z", "+00:00"))
    except ValueError:
        return None
    return rendered


def _sort_key(value: str | None) -> datetime:
    if value is None:
        return datetime.min.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


_BRIEF_KIND_LABELS: dict[str, str] = {
    "meeting_brief": "Meeting brief",
    "todo_daily_brief": "Daily to-do brief",
    "github_ship_brief": "Shipping brief",
    "notion_daily_digest": "Knowledge digest",
}
_ALLOWED_STATUSES = frozenset(
    {
        "queued",
        "running",
        "succeeded",
        "failed",
        "cancelled",
        "succeeded_with_truncation",
        "succeeded_with_fallback",
        "delivered",
        "recorded",
        "unknown",
    }
)
