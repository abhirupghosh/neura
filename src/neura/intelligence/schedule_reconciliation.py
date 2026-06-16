"""Read-only schedule ownership reconciliation for Neura intelligence."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from neura.config import Settings
from neura.intelligence.status import ManagedAutomation, build_intelligence_status

ScheduleReconciliationStatus = Literal["ready", "disabled", "not_configured", "unavailable"]
ScheduleOwnershipStatus = Literal["matched", "visible_only", "neura_only", "ambiguous"]
ScheduleAuthorityStatus = Literal[
    "neura_controlled",
    "observed_only",
    "adoption_candidate",
    "needs_review",
]
ScheduleNextReview = Literal[
    "none",
    "adoption_candidates",
    "ambiguous_matches",
    "configure_schedule_controls",
    "metadata_unavailable",
    "controls_disabled",
]
ScheduleControlStatus = Literal[
    "controllable",
    "visible_only",
    "not_enabled",
    "not_configured",
    "unavailable",
    "ambiguous",
]


@dataclass(frozen=True)
class ScheduleOwnershipItem:
    """A metadata-only ownership row for one visible or Neura-owned schedule."""

    key: str
    name: str
    scope: Literal["organization", "user", "workspace"]
    source_keys: tuple[str, ...]
    source_labels: tuple[str, ...]
    schedule: str
    enabled: bool
    ownership_status: ScheduleOwnershipStatus
    authority_status: ScheduleAuthorityStatus
    control_status: ScheduleControlStatus
    neura_automation_ids: tuple[str, ...]
    detail: str


@dataclass(frozen=True)
class ScheduleReconciliationSummary:
    """Metadata-only rollup for schedule authority review."""

    total: int
    neura_controlled: int
    adoption_candidates: int
    needs_review: int
    observed_only: int
    controllable: int
    not_controllable: int
    next_review: ScheduleNextReview


@dataclass(frozen=True)
class ScheduleReconciliationSnapshot:
    """Read-only schedule reconciliation snapshot."""

    enabled: bool
    generated_at: datetime
    status: ScheduleReconciliationStatus
    summary: ScheduleReconciliationSummary
    items: tuple[ScheduleOwnershipItem, ...]
    unavailable: tuple[str, ...]


@dataclass(frozen=True)
class _AutomationRowInfo:
    id: str
    key: str
    name: str
    scope: Literal["organization", "user", "workspace"]
    source_keys: tuple[str, ...]
    source_labels: tuple[str, ...]
    category: str
    schedule: str
    enabled: bool
    control_ready: bool
    managed_keys: tuple[str, ...]
    identity_keys: tuple[str, ...]


async def build_schedule_reconciliation(
    *,
    settings: Settings,
    context: Any | None = None,
) -> ScheduleReconciliationSnapshot:
    """Compare visible managed schedules with Neura-owned automation rows.

    This function never imports external job code or reads raw source contents.
    It only compares sanitized manifest metadata with Neura automation metadata.
    """

    if not settings.NEURA_SCHEDULE_RECONCILIATION_ENABLED:
        return ScheduleReconciliationSnapshot(
            enabled=False,
            generated_at=datetime.now(UTC),
            status="disabled",
            summary=_summary_for_items(status="disabled", items=()),
            items=(),
            unavailable=(),
        )

    status = build_intelligence_status(settings=settings, context=context)
    repo = _context_value(context, "automation_repo")
    unavailable: tuple[str, ...] = ()
    rows: tuple[_AutomationRowInfo, ...] = ()
    controls_enabled = (
        settings.AUTOMATIONS_ENABLED and settings.NEURA_SLACK_AUTOMATION_CONTROL_ENABLED
    )

    if repo is None:
        reconciliation_status: ScheduleReconciliationStatus = "not_configured"
        unavailable = ("automation_registry",)
    else:
        try:
            raw_rows = await repo.list(scope="org", owner_user_id=None, paused=None)
            rows = tuple(_row_info(row) for row in raw_rows)
            reconciliation_status = "ready"
        except Exception:
            reconciliation_status = "unavailable"
            unavailable = ("automation_registry",)

    matched_row_ids: set[str] = set()
    items: list[ScheduleOwnershipItem] = []
    for automation in status.managed_automations:
        matches = tuple(row for row in rows if _matches_schedule(automation, row))
        for row in matches:
            matched_row_ids.add(row.id)
        items.append(
            _item_for_managed_schedule(
                automation,
                matches=matches,
                reconciliation_status=reconciliation_status,
                controls_enabled=controls_enabled,
            )
        )

    for row in rows:
        if row.id not in matched_row_ids and _row_should_surface(row):
            items.append(
                ScheduleOwnershipItem(
                    key=_public_neura_owned_key(row.id),
                    name=row.name,
                    scope=row.scope,
                    source_keys=row.source_keys,
                    source_labels=row.source_labels,
                    schedule=row.schedule,
                    enabled=row.enabled,
                    ownership_status="neura_only",
                    authority_status="neura_controlled",
                    control_status=(
                        "controllable" if controls_enabled and row.control_ready else "not_enabled"
                    ),
                    neura_automation_ids=(row.id,),
                    detail=_detail("neura_only", controls_enabled, control_ready=row.control_ready),
                )
            )

    items.sort(key=lambda item: (item.ownership_status, item.name))
    return ScheduleReconciliationSnapshot(
        enabled=True,
        generated_at=datetime.now(UTC),
        status=reconciliation_status,
        summary=_summary_for_items(status=reconciliation_status, items=tuple(items)),
        items=tuple(items),
        unavailable=unavailable,
    )


def _item_for_managed_schedule(
    automation: ManagedAutomation,
    *,
    matches: tuple[_AutomationRowInfo, ...],
    reconciliation_status: ScheduleReconciliationStatus,
    controls_enabled: bool,
) -> ScheduleOwnershipItem:
    ownership: ScheduleOwnershipStatus
    control: ScheduleControlStatus
    if len(matches) == 1:
        ownership = "matched"
        control = "controllable" if controls_enabled and matches[0].control_ready else "not_enabled"
    elif len(matches) > 1:
        ownership = "ambiguous"
        control = "ambiguous"
    else:
        ownership = "visible_only"
        if reconciliation_status == "not_configured":
            control = "not_configured"
        elif reconciliation_status == "unavailable":
            control = "unavailable"
        else:
            control = "visible_only"

    return ScheduleOwnershipItem(
        key=automation.key,
        name=automation.name,
        scope="organization",
        source_keys=automation.source_keys,
        source_labels=automation.source_labels,
        schedule=automation.schedule,
        enabled=automation.enabled,
        ownership_status=ownership,
        authority_status=_authority_status(ownership, control),
        control_status=control,
        neura_automation_ids=tuple(row.id for row in matches),
        detail=_detail(
            ownership,
            controls_enabled,
            control_ready=matches[0].control_ready if len(matches) == 1 else True,
        ),
    )


def _authority_status(
    ownership: ScheduleOwnershipStatus,
    control: ScheduleControlStatus,
) -> ScheduleAuthorityStatus:
    if ownership in {"matched", "neura_only"}:
        return "neura_controlled"
    if ownership == "ambiguous":
        return "needs_review"
    if control == "visible_only":
        return "adoption_candidate"
    return "observed_only"


def _summary_for_items(
    *,
    status: ScheduleReconciliationStatus,
    items: tuple[ScheduleOwnershipItem, ...],
) -> ScheduleReconciliationSummary:
    neura_controlled = sum(1 for item in items if item.authority_status == "neura_controlled")
    adoption_candidates = sum(1 for item in items if item.authority_status == "adoption_candidate")
    needs_review = sum(1 for item in items if item.authority_status == "needs_review")
    observed_only = sum(1 for item in items if item.authority_status == "observed_only")
    controllable = sum(1 for item in items if item.control_status == "controllable")
    next_review: ScheduleNextReview
    if status == "not_configured":
        next_review = "configure_schedule_controls"
    elif status == "unavailable":
        next_review = "metadata_unavailable"
    elif needs_review:
        next_review = "ambiguous_matches"
    elif adoption_candidates:
        next_review = "adoption_candidates"
    elif any(item.control_status == "not_enabled" for item in items):
        next_review = "controls_disabled"
    else:
        next_review = "none"
    return ScheduleReconciliationSummary(
        total=len(items),
        neura_controlled=neura_controlled,
        adoption_candidates=adoption_candidates,
        needs_review=needs_review,
        observed_only=observed_only,
        controllable=controllable,
        not_controllable=len(items) - controllable,
        next_review=next_review,
    )


def _matches_schedule(automation: ManagedAutomation, row: _AutomationRowInfo) -> bool:
    if automation.key in row.managed_keys:
        return True
    return bool(automation.key and automation.key in row.identity_keys)


def _row_info(row: dict[str, Any]) -> _AutomationRowInfo:
    kind = _string_or_none(row.get("kind")) or ""
    raw_name = _string_or_none(row.get("name")) or ""
    name = _safe_name(raw_name, fallback_kind=kind)
    description = _string_or_none(row.get("description")) or ""
    inputs = row.get("inputs") if isinstance(row.get("inputs"), dict) else {}
    searchable_text = " ".join(
        part
        for part in (
            kind,
            _string_or_none(row.get("name")) or "",
            description,
            " ".join(str(value) for value in inputs.values() if _plain_value(value)),
        )
        if part
    )
    source_keys = _source_keys(searchable_text, inputs)
    row_id = _safe_identifier(row.get("id")) or "automation"
    schedule = _safe_schedule(row.get("schedule_cron"))
    category = _category(searchable_text)
    return _AutomationRowInfo(
        id=row_id,
        key=_slug(name) or row_id,
        name=name,
        scope=_scope(row.get("scope")),
        source_keys=source_keys,
        source_labels=tuple(_SOURCE_KEY_LABELS[key] for key in source_keys),
        category=category,
        schedule=schedule,
        enabled=not bool(row.get("paused", False)),
        control_ready=not _is_pending_adoption(inputs),
        managed_keys=_managed_keys(inputs),
        identity_keys=_identity_keys(kind, raw_name, description, name),
    )


def _row_should_surface(row: _AutomationRowInfo) -> bool:
    return bool(row.source_keys or row.category != "automation")


def _detail(
    status: ScheduleOwnershipStatus,
    controls_enabled: bool,
    *,
    control_ready: bool = True,
) -> str:
    if status == "matched":
        if not control_ready:
            return "Adopted into Neura; execution handoff is pending."
        if controls_enabled:
            return "Matched to one Neura automation; schedule control can target this row."
        return "Matched to one Neura automation; controls are currently off."
    if status == "ambiguous":
        return "Multiple Neura automations matched; choose a specific automation before control."
    if status == "neura_only":
        if not control_ready:
            return "Neura-owned schedule record is adopted; execution handoff is pending."
        if controls_enabled:
            return "Neura-owned automation without a visible managed schedule."
        return "Neura-owned automation is visible; controls are currently off."
    return "Visible in schedule inventory; no Neura-owned automation matched."


def _is_pending_adoption(inputs: dict[str, Any]) -> bool:
    adoption = inputs.get("adoption")
    if not isinstance(adoption, dict):
        return False
    return (
        str(adoption.get("status") or "").lower() == "adopted"
        and str(adoption.get("execution_handoff") or "").lower() == "pending"
    )


def _public_neura_owned_key(row_id: str) -> str:
    digest = hashlib.sha256(row_id.encode("utf-8")).hexdigest()[:12]
    return f"neura-owned-{digest}"


def _category(text: str) -> str:
    haystack = text.lower()
    if any(term in haystack for term in ("approval", "review gate")):
        return "approval"
    if any(
        term in haystack
        for term in ("source", "sync", "refresh", "ingest", "import", "poll", "backfill")
    ):
        return "source_ingestion"
    if any(term in haystack for term in ("knowledge", "brain", "dream")):
        return "knowledge_refresh"
    if any(term in haystack for term in ("brief", "digest", "report", "progress")):
        return "brief"
    if any(term in haystack for term in ("alert", "monitor", "order")):
        return "workflow_monitoring"
    return "automation"


def _source_keys(text: str, inputs: dict[str, Any]) -> tuple[str, ...]:
    keys: list[str] = []
    for field in ("source_key", "source", "connector"):
        _append_source_key(keys, inputs.get(field))
    for field in ("source_keys", "sources", "connectors"):
        values = inputs.get(field)
        if isinstance(values, list | tuple | set):
            for value in values:
                _append_source_key(keys, value)
    haystack = text.lower()
    for key, terms in _SOURCE_KEY_TERMS:
        if any(term in haystack for term in terms):
            keys.append(key)
    return tuple(dict.fromkeys(keys))


def _append_source_key(keys: list[str], value: Any) -> None:
    rendered = _string_or_none(value)
    if rendered is None:
        return
    normalized = rendered.lower()
    if normalized in _SOURCE_KEY_LABELS:
        keys.append(normalized)


def _managed_keys(inputs: dict[str, Any]) -> tuple[str, ...]:
    keys: list[str] = []
    for field in (
        "managed_schedule_key",
        "schedule_key",
        "external_schedule_key",
        "source_schedule_key",
    ):
        key = _slug(_string_or_none(inputs.get(field)) or "")
        if key:
            keys.append(key)
    return tuple(dict.fromkeys(keys))


def _identity_keys(*values: str) -> tuple[str, ...]:
    keys = [_slug(value) for value in values if value]
    return tuple(key for key in dict.fromkeys(keys) if key)


def _context_value(context: Any | None, name: str) -> Any | None:
    if context is None:
        return None
    if isinstance(context, dict):
        return context.get(name)
    return getattr(context, name, None)


def _safe_name(value: Any, *, fallback_kind: str) -> str:
    rendered = _string_or_none(value)
    if rendered:
        label = _safe_display_text(rendered)
        if label:
            return label
    kind_label = _safe_display_text(fallback_kind)
    if kind_label:
        return kind_label
    source_keys = _source_keys(fallback_kind, {})
    if source_keys:
        return f"Neura {_SOURCE_KEY_LABELS[source_keys[0]]} schedule"
    return "Neura schedule"


def _safe_display_text(value: str) -> str | None:
    cleaned = _strip_provider_terms(value)
    cleaned = " ".join(word for word in re.split(r"[-_\s]+", cleaned) if word)
    if not cleaned:
        return None
    if _UNSAFE_TEXT_RE.search(cleaned):
        return None
    if not _SAFE_DISPLAY_TEXT_RE.fullmatch(cleaned):
        return None
    if any(ord(char) < 32 for char in cleaned):
        return None
    return " ".join(word.capitalize() for word in cleaned.split())


def _safe_schedule(value: Any) -> str:
    rendered = _string_or_none(value)
    if rendered is None or _UNSAFE_TEXT_RE.search(rendered):
        return ""
    fields = rendered.split()
    if 5 <= len(fields) <= 6 and all(_CRON_FIELD_RE.fullmatch(field) for field in fields):
        return " ".join(fields)
    return ""


def _safe_identifier(value: Any) -> str | None:
    rendered = _string_or_none(value)
    if rendered is None or not _SAFE_ID_RE.fullmatch(rendered):
        return None
    return rendered


def _scope(value: Any) -> Literal["organization", "user", "workspace"]:
    normalized = (_string_or_none(value) or "").lower()
    if normalized == "user":
        return "user"
    if normalized == "workspace":
        return "workspace"
    return "organization"


def _plain_value(value: Any) -> bool:
    return isinstance(value, str | int | float | bool)


def _strip_provider_terms(value: str) -> str:
    redacted = _PROVIDER_COPY_RE.sub("", value)
    return " ".join(word for word in re.split(r"[-_\s]+", redacted) if word)


def _string_or_none(value: Any) -> str | None:
    if value is None:
        return None
    rendered = str(value).strip()
    return rendered or None


def _slug(value: str) -> str:
    return _SLUG_RE.sub("-", value.strip().lower()).strip("-")


_SOURCE_KEY_LABELS: dict[str, str] = {
    "slack": "Slack",
    "notion": "Notion",
    "linear": "Linear",
    "github": "GitHub",
    "circleback": "Circleback",
    "calendar": "Calendar",
    "knowledge": "Knowledge",
    "briefs": "Briefs",
    "operations": "Operations",
}
_SOURCE_KEY_TERMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("slack", ("slack",)),
    ("notion", ("notion",)),
    ("linear", ("linear",)),
    ("github", ("github", "pr comment", "pull request")),
    ("circleback", ("circleback",)),
    ("calendar", ("calendar", "outlook calendar")),
    ("briefs", ("brief", "digest", "report", "progress")),
    ("operations", ("order", "alert", "monitor")),
    ("knowledge", ("knowledge", "brain", "dream", "daily sync", "source refresh")),
)
_PROVIDER_COPY_RE = re.compile(r"(?i)\b(?:hermes|gbrain|company[-_ ]brain|mcp)\b")
_UNSAFE_TEXT_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:hermes|gbrain|company[-_ ]brain|mcp|token|secret|password|passwd|"
    r"api[-_ ]?key|bearer|authorization|webhook|slack[-_ ]?bot)\b"
    r"|https?://|/[A-Za-z0-9._-]+|[A-Za-z]:\\)"
)
_SAFE_DISPLAY_TEXT_RE = re.compile(r"^[A-Za-z0-9 .,&()+:#-]+$")
_CRON_FIELD_RE = re.compile(r"^[\d*/,\-?]+$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9:_-]{1,128}$")
_SLUG_RE = re.compile(r"[^a-z0-9]+")
