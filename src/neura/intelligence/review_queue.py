"""Metadata-only Review Queue snapshots for Neura control surfaces."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

ReviewQueueStatus = Literal["ready", "not_configured", "unavailable"]


@dataclass(frozen=True)
class ReviewQueueSnapshot:
    """Owner-scoped review metadata safe for Slack/control-plane display."""

    generated_at: datetime
    status: ReviewQueueStatus
    open_count: int = 0
    suggested_count: int = 0
    active_count: int = 0
    snoozed_count: int = 0
    other_count: int = 0
    overdue_count: int = 0
    due_soon_count: int = 0
    latest_item_at: str | None = None
    unavailable: tuple[str, ...] = ()


async def build_review_queue_snapshot(
    *,
    context: Any | None,
    owner_user_id: str,
    now: datetime | None = None,
) -> ReviewQueueSnapshot:
    """Summarize owned non-terminal review items without rendering item content."""

    generated_at = _aware(now) if now is not None else datetime.now(UTC)
    repo = _ctx_value(context, "todo_repo")
    method = getattr(repo, "list_todos", None)
    if method is None:
        return ReviewQueueSnapshot(
            generated_at=generated_at,
            status="not_configured",
            unavailable=("review_items",),
        )
    try:
        rows = await method(owner_user_id=owner_user_id, include_terminal=False)
    except Exception:
        return ReviewQueueSnapshot(
            generated_at=generated_at,
            status="unavailable",
            unavailable=("review_items",),
        )
    return _snapshot_from_rows(rows, generated_at=generated_at)


def _snapshot_from_rows(
    rows: list[dict[str, Any]],
    *,
    generated_at: datetime,
) -> ReviewQueueSnapshot:
    suggested = 0
    active = 0
    snoozed = 0
    other = 0
    overdue = 0
    due_soon = 0
    latest_item_at: datetime | None = None

    for row in rows:
        status = _safe_status(row.get("status"))
        if status in {"done", "dismissed"}:
            continue
        if status == "suggested":
            suggested += 1
        elif status == "active":
            active += 1
        elif status == "snoozed":
            snoozed += 1
        else:
            other += 1

        due_at = _datetime_or_none(row.get("due_at"))
        if due_at is not None:
            if due_at < generated_at:
                overdue += 1
            elif due_at <= generated_at + timedelta(days=7):
                due_soon += 1

        item_at = _first_datetime(row, "updated_at", "created_at")
        if item_at is not None and (latest_item_at is None or item_at > latest_item_at):
            latest_item_at = item_at

    return ReviewQueueSnapshot(
        generated_at=generated_at,
        status="ready",
        open_count=suggested + active + snoozed + other,
        suggested_count=suggested,
        active_count=active,
        snoozed_count=snoozed,
        other_count=other,
        overdue_count=overdue,
        due_soon_count=due_soon,
        latest_item_at=_iso_timestamp(latest_item_at),
    )


def _ctx_value(context: Any | None, name: str) -> Any | None:
    if context is None:
        return None
    if isinstance(context, dict):
        return context.get(name)
    return getattr(context, name, None)


def _safe_status(value: Any) -> str:
    if value is None:
        return "unknown"
    status = str(value).strip().lower()
    return status or "unknown"


def _first_datetime(row: dict[str, Any], *keys: str) -> datetime | None:
    for key in keys:
        value = _datetime_or_none(row.get(key))
        if value is not None:
            return value
    return None


def _datetime_or_none(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _aware(value)
    rendered = str(value).strip()
    if not rendered or len(rendered) > 64:
        return None
    try:
        parsed = datetime.fromisoformat(rendered.replace("Z", "+00:00"))
    except ValueError:
        return None
    return _aware(parsed)


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _iso_timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _aware(value).isoformat()
