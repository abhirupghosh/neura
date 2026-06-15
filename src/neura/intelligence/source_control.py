"""Provider-neutral Neura source refresh control helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

SourceRefreshKey = Literal["github", "linear", "notion", "slack"]
SourceRefreshStatus = Literal[
    "queued",
    "not_configured",
    "not_found",
    "not_authorized",
    "ambiguous",
    "unavailable",
]

SOURCE_REFRESH_KEYS: tuple[SourceRefreshKey, ...] = ("github", "linear", "notion", "slack")

_SOURCE_TERMS: dict[SourceRefreshKey, tuple[str, ...]] = {
    "github": ("github", "pull request", "pr comment"),
    "linear": ("linear",),
    "notion": ("notion",),
    "slack": ("slack",),
}
_REFRESH_TERMS = (
    "refresh",
    "sync",
    "ingest",
    "import",
    "materialize",
    "backfill",
)
_REFRESH_INPUT_KEYS = (
    "action",
    "intent",
    "job",
    "mode",
    "operation",
    "purpose",
    "task",
)
_REFRESH_BOOLEAN_KEYS = (
    "refresh_source",
    "refresh_sources",
    "source_refresh",
    "source_refresh_enabled",
    "source_sync",
)


@dataclass(frozen=True)
class SourceRefreshRequest:
    """One authorized request to refresh an organization source area."""

    source_key: SourceRefreshKey
    actor_user_id: str
    actor_role: str | None = None


@dataclass(frozen=True)
class SourceRefreshResult:
    """Safe result envelope for source refresh control surfaces."""

    status: SourceRefreshStatus
    source_key: SourceRefreshKey
    automation_id: str | None = None
    run_id: str | None = None
    enqueued: bool | None = None


async def execute_source_refresh(
    *,
    context: Any,
    request: SourceRefreshRequest,
) -> SourceRefreshResult:
    """Queue one matching Neura source refresh automation, if configured."""

    if str(request.actor_role or "").lower() != "admin":
        return _result("not_authorized", request)

    automation_repo = _ctx_value(context, "automation_repo")
    run_repo = _ctx_value(context, "automation_run_repo")
    queue_manager = _ctx_value(context, "queue_manager")
    if automation_repo is None or run_repo is None or queue_manager is None:
        return _result("not_configured", request)

    try:
        rows = await automation_repo.list(scope="org", paused=False)
    except Exception:
        return _result("unavailable", request)

    matches = [
        row
        for row in rows
        if isinstance(row, dict) and _matches_source_refresh(row, request.source_key)
    ]
    if not matches:
        return _result("not_found", request)
    if len(matches) > 1:
        return _result("ambiguous", request)

    automation = matches[0]
    automation_id = str(automation.get("id") or "")
    if not automation_id:
        return _result("unavailable", request)

    try:
        run = await run_repo.create(
            automation_id=automation_id,
            scheduled_for=datetime.now(UTC),
            inputs_resolved=automation.get("inputs") or {},
        )
    except Exception:
        return _result("unavailable", request)
    if not run:
        return _result("unavailable", request, automation_id=automation_id)

    run_id = str(run.get("id") or "")
    if not run_id:
        return _result("unavailable", request, automation_id=automation_id)

    enqueued = False
    try:
        await queue_manager.enqueue_automation_run(run_id)
        enqueued = True
    except Exception:
        enqueued = False
    return SourceRefreshResult(
        status="queued",
        source_key=request.source_key,
        automation_id=automation_id,
        run_id=run_id,
        enqueued=enqueued,
    )


def _matches_source_refresh(row: dict[str, Any], source_key: SourceRefreshKey) -> bool:
    inputs = row.get("inputs")
    haystack = _row_haystack(row)
    source_matches = _explicit_source_match(inputs, source_key) or any(
        term in haystack for term in _SOURCE_TERMS[source_key]
    )
    refresh_matches = _explicit_refresh_match(inputs) or _contains_refresh_term(haystack)
    return source_matches and refresh_matches


def _explicit_source_match(value: Any, source_key: SourceRefreshKey) -> bool:
    if not isinstance(value, dict):
        return False
    candidates: list[Any] = [
        value.get("source"),
        value.get("source_key"),
        value.get("source_type"),
        value.get("connector"),
    ]
    for collection_key in ("sources", "source_keys", "connectors"):
        collection = value.get(collection_key)
        if isinstance(collection, list | tuple | set):
            candidates.extend(collection)
    return source_key in {
        str(candidate).strip().lower() for candidate in candidates if candidate is not None
    }


def _explicit_refresh_match(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    for key in _REFRESH_BOOLEAN_KEYS:
        if value.get(key) is True:
            return True
    for key in _REFRESH_INPUT_KEYS:
        candidate = value.get(key)
        if isinstance(candidate, str) and _contains_refresh_term(candidate):
            return True
    return False


def _contains_refresh_term(value: str) -> bool:
    haystack = value.strip().lower()
    return any(
        re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", haystack) is not None
        for term in _REFRESH_TERMS
    )


def _row_haystack(row: dict[str, Any]) -> str:
    parts = (
        row.get("kind"),
        row.get("name"),
        row.get("description"),
    )
    return " ".join(str(part) for part in parts if part).lower()


def _ctx_value(context: Any, name: str) -> Any | None:
    if isinstance(context, dict):
        return context.get(name)
    return getattr(context, name, None)


def _result(
    status: SourceRefreshStatus,
    request: SourceRefreshRequest,
    *,
    automation_id: str | None = None,
) -> SourceRefreshResult:
    return SourceRefreshResult(
        status=status,
        source_key=request.source_key,
        automation_id=automation_id,
    )


__all__ = [
    "SOURCE_REFRESH_KEYS",
    "SourceRefreshKey",
    "SourceRefreshRequest",
    "SourceRefreshResult",
    "SourceRefreshStatus",
    "execute_source_refresh",
]
