"""Metadata-only source health snapshots for Neura control surfaces."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from neura.db.tenant_context import DEFAULT_TENANT_ID

SourceFreshnessStatus = Literal["active", "no_activity", "unavailable"]
SOURCE_ACTIVITY_WINDOW_DAYS = 30


@dataclass(frozen=True)
class SourceHealthItem:
    """One source's aggregate ingest metadata."""

    key: str
    label: str
    total_events: int
    processed_events: int
    open_events: int
    failed_events: int
    last_event_at: str | None
    last_processed_at: str | None


@dataclass(frozen=True)
class SourceHealthSnapshot:
    """Recent source-health metadata visible through Neura."""

    generated_at: datetime
    activity_window_days: int
    items: tuple[SourceHealthItem, ...]
    unavailable: tuple[str, ...] = ()


async def build_source_health_snapshot(
    *,
    context: Any | None,
    tenant_id: str = DEFAULT_TENANT_ID,
    activity_window_days: int = SOURCE_ACTIVITY_WINDOW_DAYS,
) -> SourceHealthSnapshot:
    """Build source ingest-health metadata without reading source payloads."""

    repo = _ctx_value(context, "ingest_event_repo")
    method = getattr(repo, "source_activity_summary", None)
    generated_at = datetime.now(UTC)
    recent_after = (generated_at - timedelta(days=activity_window_days)).replace(tzinfo=None)
    if method is None:
        return SourceHealthSnapshot(
            generated_at=generated_at,
            activity_window_days=activity_window_days,
            items=(),
            unavailable=("source_events",),
        )
    try:
        rows = await method(tenant_id=tenant_id, recent_after=recent_after)
    except Exception:
        return SourceHealthSnapshot(
            generated_at=generated_at,
            activity_window_days=activity_window_days,
            items=(),
            unavailable=("source_events",),
        )
    return SourceHealthSnapshot(
        generated_at=generated_at,
        activity_window_days=activity_window_days,
        items=tuple(_item_from_row(row) for row in rows if _visible_source_key(row.get("source"))),
    )


def source_health_by_key(snapshot: SourceHealthSnapshot) -> dict[str, SourceHealthItem]:
    """Return source-health items keyed by source key."""

    return {item.key: item for item in snapshot.items}


def source_freshness_status(
    *,
    snapshot: SourceHealthSnapshot,
    item: SourceHealthItem | None,
) -> SourceFreshnessStatus:
    if snapshot.unavailable:
        return "unavailable"
    return "active" if item is not None else "no_activity"


def _item_from_row(row: dict[str, Any]) -> SourceHealthItem:
    key = _visible_source_key(row.get("source")) or "source"
    return SourceHealthItem(
        key=key,
        label=_SOURCE_LABELS.get(key, "Source"),
        total_events=_safe_int(row.get("total_events")),
        processed_events=_safe_int(row.get("processed_events")),
        open_events=_safe_int(row.get("open_events")),
        failed_events=_safe_int(row.get("failed_events")),
        last_event_at=_safe_timestamp(row.get("last_activity_at")),
        last_processed_at=_safe_timestamp(row.get("last_processed_at")),
    )


def _ctx_value(context: Any | None, name: str) -> Any | None:
    if context is None:
        return None
    if isinstance(context, dict):
        return context.get(name)
    return getattr(context, name, None)


def _visible_source_key(value: Any) -> str | None:
    rendered = str(value or "").strip().lower()
    return rendered if rendered in _SOURCE_LABELS else None


def _safe_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 0
    return max(parsed, 0)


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


_SOURCE_LABELS: dict[str, str] = {
    "slack": "Slack conversations",
    "notion": "Notion pages",
    "linear": "Linear issues",
    "github": "GitHub pull requests",
    "circleback": "Circleback",
    "calendar": "Calendar events",
    "knowledge": "Knowledge refreshes",
    "briefs": "Briefs",
    "operations": "Operations",
    "teams": "Teams conversations",
    "outlook_calendar": "Outlook calendar",
    "outlook_mailbox": "Outlook mailbox",
    "figma": "Figma files",
    "railway": "Railway deployments",
}
