"""Provider-neutral Neura source refresh control helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import ValidationError

from neura.automations.kinds.source_refresh import SourceRefresh, SourceRefreshInputs
from neura.intelligence.source_aliases import normalize_source_key

SourceRefreshKey = Literal[
    "github",
    "linear",
    "notion",
    "slack",
    "calendar",
    "circleback",
    "briefs",
    "knowledge",
    "operations",
]
SourceRefreshStatus = Literal[
    "queued",
    "not_configured",
    "not_found",
    "not_authorized",
    "ambiguous",
    "needs_review",
    "unavailable",
]
SourceRefreshReadinessStatus = Literal[
    "configured",
    "missing",
    "ambiguous",
    "needs_review",
    "not_configured",
    "unavailable",
]

SOURCE_REFRESH_KEYS: tuple[SourceRefreshKey, ...] = (
    "github",
    "linear",
    "notion",
    "slack",
    "calendar",
    "circleback",
    "briefs",
    "knowledge",
    "operations",
)

_SOURCE_TERMS: dict[SourceRefreshKey, tuple[str, ...]] = {
    "github": ("github", "pull request", "pr comment"),
    "linear": ("linear",),
    "notion": ("notion",),
    "slack": ("slack",),
    "calendar": ("calendar", "calendar event", "outlook calendar"),
    "circleback": ("circleback",),
    "briefs": ("brief", "briefs", "digest"),
    "knowledge": ("knowledge", "knowledge refresh"),
    "operations": ("operations", "operational"),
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
class SourceRefreshAllRequest:
    """One authorized request to refresh all organization source areas."""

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


@dataclass(frozen=True)
class SourceRefreshReadiness:
    """Read-only activation metadata for one source-refresh control row set."""

    source_key: SourceRefreshKey
    status: SourceRefreshReadinessStatus
    configured_count: int
    metadata_only_count: int
    manual_request_count: int
    needs_review_count: int
    detail: str


async def build_source_refresh_readiness(context: Any) -> tuple[SourceRefreshReadiness, ...]:
    """Return sanitized source-refresh readiness metadata without exposing row ids."""

    automation_repo = _ctx_value(context, "automation_repo")
    if automation_repo is None:
        return tuple(
            _source_refresh_readiness_unavailable(
                source_key,
                status="not_configured",
                detail="Automation registry is not configured.",
            )
            for source_key in SOURCE_REFRESH_KEYS
        )

    try:
        rows = await automation_repo.list(scope="org", paused=False)
    except Exception:
        return tuple(
            _source_refresh_readiness_unavailable(
                source_key,
                status="unavailable",
                detail="Automation registry is temporarily unavailable.",
            )
            for source_key in SOURCE_REFRESH_KEYS
        )

    active_rows = tuple(row for row in rows if isinstance(row, dict))
    return tuple(
        _source_refresh_readiness_for_source(source_key, active_rows)
        for source_key in SOURCE_REFRESH_KEYS
    )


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
        if _source_refresh_rows_need_review(rows, request.source_key):
            return _result("needs_review", request)
        return _result("not_found", request)
    if len(matches) > 1:
        return _result("ambiguous", request)

    automation = matches[0]
    if not _source_refresh_row_is_runnable(automation, request.source_key):
        return _result("needs_review", request)
    return await _queue_source_refresh_run(context=context, request=request, automation=automation)


async def execute_all_source_refreshes(
    *,
    context: Any,
    request: SourceRefreshAllRequest,
) -> tuple[SourceRefreshResult, ...]:
    """Queue configured source refresh automations once across all source areas."""

    if str(request.actor_role or "").lower() != "admin":
        return tuple(
            _result(
                "not_authorized",
                SourceRefreshRequest(
                    source_key=source_key,
                    actor_user_id=request.actor_user_id,
                    actor_role=request.actor_role,
                ),
            )
            for source_key in SOURCE_REFRESH_KEYS
        )

    automation_repo = _ctx_value(context, "automation_repo")
    run_repo = _ctx_value(context, "automation_run_repo")
    queue_manager = _ctx_value(context, "queue_manager")
    if automation_repo is None or run_repo is None or queue_manager is None:
        return tuple(
            _result(
                "not_configured",
                SourceRefreshRequest(
                    source_key=source_key,
                    actor_user_id=request.actor_user_id,
                    actor_role=request.actor_role,
                ),
            )
            for source_key in SOURCE_REFRESH_KEYS
        )

    try:
        rows = await automation_repo.list(scope="org", paused=False)
    except Exception:
        return tuple(
            _result(
                "unavailable",
                SourceRefreshRequest(
                    source_key=source_key,
                    actor_user_id=request.actor_user_id,
                    actor_role=request.actor_role,
                ),
            )
            for source_key in SOURCE_REFRESH_KEYS
        )

    matches_by_source: dict[SourceRefreshKey, list[dict[str, Any]]] = {}
    blocked_automation_ids: set[str] = set()
    for source_key in SOURCE_REFRESH_KEYS:
        matches_by_source[source_key] = [
            row
            for row in rows
            if isinstance(row, dict) and _matches_source_refresh(row, source_key)
        ]
        if len(matches_by_source[source_key]) > 1:
            blocked_automation_ids.update(
                str(row.get("id") or "") for row in matches_by_source[source_key]
            )
    blocked_automation_ids.discard("")

    selected: dict[SourceRefreshKey, dict[str, Any]] = {}
    results: dict[SourceRefreshKey, SourceRefreshResult] = {}
    for source_key in SOURCE_REFRESH_KEYS:
        source_request = SourceRefreshRequest(
            source_key=source_key,
            actor_user_id=request.actor_user_id,
            actor_role=request.actor_role,
        )
        matches = matches_by_source[source_key]
        if not matches:
            if _source_refresh_rows_need_review(rows, source_key):
                results[source_key] = _result("needs_review", source_request)
            else:
                results[source_key] = _result("not_found", source_request)
        elif len(matches) > 1 or str(matches[0].get("id") or "") in blocked_automation_ids:
            results[source_key] = _result("ambiguous", source_request)
        elif not _source_refresh_row_is_runnable(matches[0], source_key):
            results[source_key] = _result("needs_review", source_request)
        else:
            selected[source_key] = matches[0]

    queued_by_automation_id: dict[str, SourceRefreshResult] = {}
    for source_key in SOURCE_REFRESH_KEYS:
        automation = selected.get(source_key)
        if automation is None:
            continue
        source_request = SourceRefreshRequest(
            source_key=source_key,
            actor_user_id=request.actor_user_id,
            actor_role=request.actor_role,
        )
        automation_id = str(automation.get("id") or "")
        if not automation_id:
            results[source_key] = _result("unavailable", source_request)
            continue
        if automation_id not in queued_by_automation_id:
            queued_by_automation_id[automation_id] = await _queue_source_refresh_run(
                context=context,
                request=source_request,
                automation=automation,
            )
        queued = queued_by_automation_id[automation_id]
        results[source_key] = SourceRefreshResult(
            status=queued.status,
            source_key=source_key,
            automation_id=queued.automation_id,
            run_id=queued.run_id,
            enqueued=queued.enqueued,
        )

    return tuple(results[source_key] for source_key in SOURCE_REFRESH_KEYS)


async def _queue_source_refresh_run(
    *,
    context: Any,
    request: SourceRefreshRequest,
    automation: dict[str, Any],
) -> SourceRefreshResult:
    run_repo = _ctx_value(context, "automation_run_repo")
    queue_manager = _ctx_value(context, "queue_manager")
    automation_id = str(automation.get("id") or "")
    if run_repo is None or queue_manager is None:
        return _result("not_configured", request, automation_id=automation_id or None)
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
    if not _valid_source_refresh_row(row):
        return False
    inputs = row.get("inputs")
    haystack = _row_haystack(row)
    explicit_sources = _explicit_source_candidates(inputs)
    if explicit_sources is None:
        source_matches = any(term in haystack for term in _SOURCE_TERMS[source_key])
    else:
        source_matches = source_key in explicit_sources
    refresh_matches = _explicit_refresh_match(inputs) or _contains_refresh_term(haystack)
    return source_matches and refresh_matches


def _valid_source_refresh_row(row: dict[str, Any]) -> bool:
    if str(row.get("kind") or "") != "source_refresh":
        return False
    kind_version = row.get("kind_version")
    if (
        isinstance(kind_version, bool)
        or not isinstance(kind_version, int)
        or kind_version != SourceRefresh.version
    ):
        return False
    inputs = row.get("inputs")
    if not isinstance(inputs, dict):
        return False
    try:
        SourceRefreshInputs.model_validate(inputs)
    except ValidationError:
        return False
    return True


def _source_refresh_readiness_for_source(
    source_key: SourceRefreshKey,
    rows: tuple[dict[str, Any], ...],
) -> SourceRefreshReadiness:
    valid_matches: list[SourceRefreshInputs] = []
    needs_review = 0
    for row in rows:
        if str(row.get("kind") or "") != "source_refresh":
            continue
        if not _valid_source_refresh_row(row):
            if _invalid_source_refresh_row_mentions(row, source_key):
                needs_review += 1
            continue
        if not _matches_source_refresh(row, source_key):
            continue
        inputs = SourceRefreshInputs.model_validate(row["inputs"])
        if not _manual_request_scope_is_supported(inputs, source_key):
            needs_review += 1
            continue
        valid_matches.append(inputs)

    metadata_only_count = sum(
        1 for inputs in valid_matches if inputs.ingest_mode == "metadata_only"
    )
    manual_request_count = sum(
        1 for inputs in valid_matches if inputs.ingest_mode == "manual_request"
    )
    if needs_review:
        return SourceRefreshReadiness(
            source_key=source_key,
            status="needs_review",
            configured_count=len(valid_matches),
            metadata_only_count=metadata_only_count,
            manual_request_count=manual_request_count,
            needs_review_count=needs_review,
            detail="One or more source refresh rows need bounded configuration review.",
        )
    if not valid_matches:
        return SourceRefreshReadiness(
            source_key=source_key,
            status="missing",
            configured_count=0,
            metadata_only_count=0,
            manual_request_count=0,
            needs_review_count=0,
            detail="No registered source refresh row is ready for this source.",
        )
    if len(valid_matches) > 1:
        return SourceRefreshReadiness(
            source_key=source_key,
            status="ambiguous",
            configured_count=len(valid_matches),
            metadata_only_count=metadata_only_count,
            manual_request_count=manual_request_count,
            needs_review_count=0,
            detail="More than one registered source refresh row matches this source.",
        )
    detail = (
        "One registered manual source refresh row is ready."
        if manual_request_count
        else "One registered metadata-only source refresh row is ready."
    )
    return SourceRefreshReadiness(
        source_key=source_key,
        status="configured",
        configured_count=1,
        metadata_only_count=metadata_only_count,
        manual_request_count=manual_request_count,
        needs_review_count=0,
        detail=detail,
    )


def _source_refresh_readiness_unavailable(
    source_key: SourceRefreshKey,
    *,
    status: Literal["not_configured", "unavailable"],
    detail: str,
) -> SourceRefreshReadiness:
    return SourceRefreshReadiness(
        source_key=source_key,
        status=status,
        configured_count=0,
        metadata_only_count=0,
        manual_request_count=0,
        needs_review_count=0,
        detail=detail,
    )


def _invalid_source_refresh_row_mentions(row: dict[str, Any], source_key: SourceRefreshKey) -> bool:
    inputs = row.get("inputs")
    explicit_sources = _explicit_source_candidates(inputs)
    if explicit_sources is not None:
        return source_key in explicit_sources
    haystack = _row_haystack(row)
    return any(term in haystack for term in _SOURCE_TERMS[source_key])


def _manual_request_scope_is_supported(
    inputs: SourceRefreshInputs,
    source_key: SourceRefreshKey,
) -> bool:
    if source_key == "calendar":
        return bool(inputs.calendar_user_id) and inputs.calendar_user_id.lower() != "me"
    if inputs.ingest_mode != "manual_request":
        return True
    if source_key in {"github", "linear", "notion"}:
        return bool(inputs.project_id)
    return source_key in {"slack", "circleback"}


def _source_refresh_row_is_runnable(
    row: dict[str, Any],
    source_key: SourceRefreshKey,
) -> bool:
    try:
        inputs = SourceRefreshInputs.model_validate(row.get("inputs"))
    except ValidationError:
        return False
    return _manual_request_scope_is_supported(inputs, source_key)


def _source_refresh_rows_need_review(
    rows: list[Any],
    source_key: SourceRefreshKey,
) -> bool:
    return any(
        isinstance(row, dict)
        and str(row.get("kind") or "") == "source_refresh"
        and _invalid_source_refresh_row_mentions(row, source_key)
        for row in rows
    )


def _explicit_source_candidates(value: Any) -> set[str] | None:
    if not isinstance(value, dict):
        return None
    candidates: list[Any] = []
    explicit = False
    for key in ("source", "source_key", "source_type", "connector"):
        if key in value:
            explicit = True
            candidates.append(value.get(key))
    for collection_key in ("sources", "source_keys", "connectors"):
        if collection_key not in value:
            continue
        explicit = True
        collection = value.get(collection_key)
        if isinstance(collection, list | tuple | set):
            candidates.extend(collection)
        elif collection is not None:
            candidates.append(collection)
    if not explicit:
        return None
    return {
        normalized
        for candidate in candidates
        if candidate is not None and (normalized := normalize_source_key(candidate))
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
    "SourceRefreshReadiness",
    "SourceRefreshReadinessStatus",
    "SourceRefreshAllRequest",
    "SourceRefreshKey",
    "SourceRefreshRequest",
    "SourceRefreshResult",
    "SourceRefreshStatus",
    "build_source_refresh_readiness",
    "execute_all_source_refreshes",
    "execute_source_refresh",
]
