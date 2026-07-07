"""Metadata-only reasoning activity snapshots for Neura surfaces."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from neura.intelligence.status import CapabilityScope

ReasoningActivityStatus = Literal["recorded", "no_activity"]
REASONING_ACTIVITY_LIMIT = 10


@dataclass(frozen=True)
class ReasoningActivityItem:
    """One owner-scoped inference metadata row without prompt or provider data."""

    key: str
    label: str
    scope: CapabilityScope
    status: ReasoningActivityStatus
    total_tokens: int
    reasoning_tokens: int
    occurred_at: str | None
    detail: str


@dataclass(frozen=True)
class ReasoningActivitySnapshot:
    """Recent reasoning metadata visible through Neura."""

    generated_at: datetime
    items: tuple[ReasoningActivityItem, ...]
    unavailable: tuple[str, ...] = ()


async def build_reasoning_activity_snapshot(
    *,
    context: Any | None,
    owner_user_id: str,
    limit: int = REASONING_ACTIVITY_LIMIT,
) -> ReasoningActivitySnapshot:
    """Build owner-scoped reasoning metadata without model/provider internals."""

    generated_at = datetime.now(UTC)
    repo = _ctx_value(context, "llm_usage_repo")
    method = getattr(repo, "list_recent_for_user", None)
    if method is None:
        return ReasoningActivitySnapshot(
            generated_at=generated_at,
            items=(),
            unavailable=("reasoning_activity",),
        )

    bounded_limit = max(1, min(int(limit), 20))
    try:
        rows = await method(owner_user_id, limit=bounded_limit)
    except Exception:
        return ReasoningActivitySnapshot(
            generated_at=generated_at,
            items=(),
            unavailable=("reasoning_activity",),
        )

    return ReasoningActivitySnapshot(
        generated_at=generated_at,
        items=tuple(_item_from_row(row) for row in rows[:bounded_limit]),
    )


def _item_from_row(row: dict[str, Any]) -> ReasoningActivityItem:
    occurred_at = _safe_timestamp(row.get("created_at"))
    source_label = _source_label(row.get("source"))
    return ReasoningActivityItem(
        key=_activity_key(row.get("id")),
        label=f"{source_label} reasoning",
        scope="user",
        status="recorded" if occurred_at else "no_activity",
        total_tokens=_safe_int(row.get("total_tokens")),
        reasoning_tokens=_safe_int(row.get("reasoning_tokens")),
        occurred_at=occurred_at,
        detail="Reasoning metadata is visible for your Neura user.",
    )


def _ctx_value(context: Any | None, name: str) -> Any | None:
    if context is None:
        return None
    if isinstance(context, dict):
        return context.get(name)
    return getattr(context, name, None)


def _activity_key(value: Any) -> str:
    digest = hashlib.sha256(str(value or "unknown").encode("utf-8")).hexdigest()[:12]
    return f"reasoning:{digest}"


def _source_label(value: Any) -> str:
    raw = _safe_words(value)
    if raw is None:
        return "Neura"
    return _SOURCE_LABELS.get(raw.lower(), "Neura")


def _safe_words(value: Any) -> str | None:
    if value is None:
        return None
    rendered = str(value).strip()
    if not rendered or len(rendered) > 80 or _UNSAFE_COPY_RE.search(rendered):
        return None
    normalized = re.sub(r"[^A-Za-z0-9]+", " ", rendered).strip()
    return normalized or None


def _safe_int(value: Any) -> int:
    if value is None or isinstance(value, bool):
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
    if not rendered or len(rendered) > 64 or _UNSAFE_COPY_RE.search(rendered):
        return None
    try:
        datetime.fromisoformat(rendered.replace("Z", "+00:00"))
    except ValueError:
        return None
    return rendered


_SOURCE_LABELS: dict[str, str] = {
    "chat": "Chat",
    "slack": "Slack",
    "slack chat": "Slack",
    "slack reply": "Slack",
    "automation": "Automation",
    "automations": "Automation",
    "brief": "Brief",
    "briefs": "Brief",
    "memory": "Memory",
}
_UNSAFE_COPY_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:hermes|gbrain|company[-_ ]brain|openrouter|anthropic|openai|model|"
    r"token|secret|password|passwd|api[-_ ]?key|bearer|authorization|"
    r"webhook|https?|trace|langfuse)\b|"
    r"xox[baprs]-|gh[pousr]_|sk-proj-|/home/"
    r")"
)
