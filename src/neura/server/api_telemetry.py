"""FastAPI routes for laptop-telemetry ingestion (NEURA-644).

The ``code-telemetry`` daemon (github.com/abhirupghosh/code-telemetry)
runs on each employee laptop, tails Claude Code + Codex JSONL,
parses events, and POSTs them here keyed by the authenticated
``users.id``. See migration ``052_telemetry_ingestion`` and the NEURA-644
description for binding context.

Routes (all under bearer-auth via ``api_auth_dependency`` —
per-user ``users.api_token`` minted via ``/api/me/api-token``):

* ``POST /api/telemetry/devices/register`` — UPSERT a (user, hostname)
  device binding. Idempotent: subsequent calls refresh ``last_seen_at``
  and the optional ``os`` / ``daemon_version`` fields.
* ``POST /api/telemetry/events`` — Batch upload (≤ ``MAX_BATCH_SIZE``
  events) of parsed Claude/Codex events. Server upserts the parent
  session row per (user, tool, external_session_id) on the fly so the
  daemon doesn't need a separate ``session_register`` call. Returns
  ``{accepted, deduped, sessions: {external→internal}}``.
* ``GET /api/telemetry/sessions`` — Paginated list of the authenticated
  user's sessions, newest activity first.
* ``GET /api/telemetry/sessions/{session_id}/events`` — Paginated event
  stream for one session in ``seq ASC`` order.

Auth model: per-user token only. Shared-token (``API_AUTH_TOKEN``)
requests without a proxy-signed ``X-User-Id`` header are rejected with
401 — telemetry is intrinsically per-user and there is no notion of
"shared org telemetry" to fall back on.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from neura.db.repositories.telemetry_repo import EventInput
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

log = structlog.get_logger(__name__)

# Daemon-side batches are ≤500 (per spec). Server caps at 1000 as a
# defensive backstop against pathological clients.
MAX_BATCH_SIZE = 1000

# Sessions list cap matches the cli-sessions UI poll cadence
# (≤50 visible rows; SWR refreshes every 5s).
MAX_SESSIONS_LIMIT = 200
MAX_EVENTS_LIMIT = 500

telemetry_router = APIRouter(
    prefix="/api/telemetry",
    tags=["telemetry"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class DeviceRegister(BaseModel):
    hostname: str = Field(..., min_length=1, max_length=255)
    os: str | None = Field(default=None, max_length=64)
    daemon_version: str | None = Field(default=None, max_length=64)


class DeviceResponse(BaseModel):
    device_id: str
    hostname: str
    os: str | None
    daemon_version: str | None
    first_seen_at: datetime
    last_seen_at: datetime


class EventUpload(BaseModel):
    external_session_id: str = Field(..., min_length=1, max_length=255)
    tool: str  # validated against telemetry_sessions CHECK at insert time
    type: str  # validated against telemetry_events CHECK at insert time
    occurred_at: datetime
    idempotency_key: str = Field(..., min_length=32, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)


class EventBatchUpload(BaseModel):
    device_id: str | None = None
    events: list[EventUpload] = Field(..., min_length=1, max_length=MAX_BATCH_SIZE)


class BatchUploadResponse(BaseModel):
    accepted: int
    deduped: int
    # Maps the daemon's external session UUIDs to the server's internal
    # session UUIDs so the daemon can cache the mapping and short-circuit
    # the session UPSERT on future batches.
    sessions: dict[str, str]


class SessionRow(BaseModel):
    id: str
    user_id: str
    device_id: str | None
    tool: str
    external_session_id: str
    started_at: datetime | None
    last_event_at: datetime | None
    cwd: str | None
    repo_owner: str | None
    repo_name: str | None
    branch: str | None
    base_commit: str | None
    created_at: datetime


class SessionListResponse(BaseModel):
    sessions: list[SessionRow]
    next_cursor: str | None


class EventRow(BaseModel):
    id: str
    session_id: str
    seq: int
    type: str
    payload: dict[str, Any]
    occurred_at: datetime
    ingested_at: datetime


class EventListResponse(BaseModel):
    events: list[EventRow]
    next_after_seq: int | None


class RepoSummary(BaseModel):
    """One repo's rollup as returned by ``GET /api/telemetry/repos`` (NEURA-656)."""

    repo_key: str
    session_count: int
    last_event_at: datetime | None
    tools: list[str]


class RepoListResponse(BaseModel):
    repos: list[RepoSummary]


# Sentinel ``repo_key`` value clients pass to ``GET /api/telemetry/sessions``
# to request the "no recoverable repo" bucket (rows with ``repo_name IS NULL``).
# Chosen to be a string that can never collide with a real repo name — repos
# under ``~/code/`` are unix-filename-safe so no real key starts with ``__``.
REPO_KEY_NONE_SENTINEL = "__none__"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ctx(request: Request) -> Any:
    return getattr(request.app.state, "ctx", None)


def _devices_repo(request: Request) -> Any:
    repo = getattr(_ctx(request), "telemetry_device_repo", None)
    if repo is None:
        raise HTTPException(503, "Telemetry devices repo not available")
    return repo


def _sessions_repo(request: Request) -> Any:
    repo = getattr(_ctx(request), "telemetry_session_repo", None)
    if repo is None:
        raise HTTPException(503, "Telemetry sessions repo not available")
    return repo


def _events_repo(request: Request) -> Any:
    repo = getattr(_ctx(request), "telemetry_event_repo", None)
    if repo is None:
        raise HTTPException(503, "Telemetry events repo not available")
    return repo


def _user_id(request: Request) -> str:
    """Return the authenticated Neura user_id, or 401.

    Telemetry is intrinsically per-user. We accept either path the
    bearer-auth dependency supports:

    1. Per-user token directly — ``request.state.user`` is the matched
       ``User`` row (its ``id`` is the user_id).
    2. Shared token + proxy-signed ``X-User-Id`` header — ``request.state.user``
       is the proxy-populated user row / dict.

    A bare shared-token call (no proxy header) has no user identity to
    attribute the data to — reject it with 401.
    """
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(
            401, "Telemetry requires a per-user identity (use a per-user API token)"
        )
    user_id = user.get("id") if isinstance(user, dict) else getattr(user, "id", None)
    if not isinstance(user_id, str) or not user_id:
        raise HTTPException(401, "Authenticated user has no id")
    return user_id


def _encode_cursor(*, last_event_at: datetime | None, row_id: str) -> str:
    payload = {
        "lea": last_event_at.isoformat() if last_event_at else None,
        "id": row_id,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime | None, str]:
    pad = "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(cursor + pad)
        payload = json.loads(raw)
        lea_raw = payload.get("lea")
        last_event_at = datetime.fromisoformat(lea_raw) if lea_raw else None
        row_id = payload["id"]
    except (ValueError, KeyError, json.JSONDecodeError) as e:
        raise HTTPException(400, f"Invalid cursor: {e}") from None
    return last_event_at, row_id


def _row_to_session(row: dict[str, Any]) -> SessionRow:
    return SessionRow(
        id=str(row["id"]),
        user_id=row["user_id"],
        device_id=str(row["device_id"]) if row.get("device_id") else None,
        tool=row["tool"],
        external_session_id=row["external_session_id"],
        started_at=row.get("started_at"),
        last_event_at=row.get("last_event_at"),
        cwd=row.get("cwd"),
        repo_owner=row.get("repo_owner"),
        repo_name=row.get("repo_name"),
        branch=row.get("branch"),
        base_commit=row.get("base_commit"),
        created_at=row["created_at"],
    )


def _row_to_event(row: dict[str, Any]) -> EventRow:
    return EventRow(
        id=str(row["id"]),
        session_id=str(row["session_id"]),
        seq=int(row["seq"]),
        type=row["type"],
        payload=row.get("payload") or {},
        occurred_at=row["occurred_at"],
        ingested_at=row["ingested_at"],
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@telemetry_router.post(
    "/devices/register",
    response_model=DeviceResponse,
    status_code=200,
    summary="Register or refresh a (user, hostname) device binding.",
)
async def register_device(
    body: DeviceRegister,
    request: Request,
) -> DeviceResponse:
    user_id = _user_id(request)
    repo = _devices_repo(request)
    row = await repo.register(
        user_id=user_id,
        hostname=body.hostname,
        os=body.os,
        daemon_version=body.daemon_version,
    )
    return DeviceResponse(
        device_id=str(row["id"]),
        hostname=row["hostname"],
        os=row.get("os"),
        daemon_version=row.get("daemon_version"),
        first_seen_at=row["first_seen_at"],
        last_seen_at=row["last_seen_at"],
    )


@telemetry_router.post(
    "/events",
    response_model=BatchUploadResponse,
    status_code=200,
    summary="Batch-upload parsed telemetry events.",
)
async def upload_events(
    body: EventBatchUpload,
    request: Request,
) -> BatchUploadResponse:
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)
    events_repo = _events_repo(request)

    # Validate device_id (if supplied) belongs to this user — otherwise
    # treat as None and proceed. We don't 403 because a stale daemon
    # cache after a device row was garbage-collected is harmless;
    # better to keep ingesting than to bounce the batch.
    device_id: str | None = None
    if body.device_id:
        devices_repo = _devices_repo(request)
        device_row = await devices_repo.get(body.device_id)
        if device_row and device_row["user_id"] == user_id:
            device_id = body.device_id

    # 1. UPSERT one session row per distinct (tool, external_session_id) in the batch.
    #    Collect the external→internal mapping so we can stamp it onto every event
    #    and return it in the response.
    session_mapping: dict[tuple[str, str], dict[str, Any]] = {}
    for ev in body.events:
        key = (ev.tool, ev.external_session_id)
        if key in session_mapping:
            continue
        # last_event_at for the upsert: max occurred_at across events for this session.
        latest = max(
            (e.occurred_at for e in body.events if (e.tool, e.external_session_id) == key),
            default=None,
        )
        started = min(
            (e.occurred_at for e in body.events if (e.tool, e.external_session_id) == key),
            default=None,
        )
        session_row = await sessions_repo.upsert(
            user_id=user_id,
            tool=ev.tool,
            external_session_id=ev.external_session_id,
            device_id=device_id,
            started_at=started,
            last_event_at=latest,
        )
        session_mapping[key] = session_row

    # 2. Build EventInput list with internal session_id stamped in.
    event_inputs: list[EventInput] = []
    for ev in body.events:
        session_row = session_mapping[(ev.tool, ev.external_session_id)]
        event_inputs.append(
            EventInput(
                session_id=str(session_row["id"]),
                type=ev.type,
                payload=ev.payload,
                occurred_at=ev.occurred_at,
                idempotency_key=ev.idempotency_key,
            )
        )

    # 3. Insert.
    result = await events_repo.insert_batch(event_inputs)

    log.info(
        "telemetry.events.batch",
        user_id=user_id,
        device_id=device_id,
        sessions=len(session_mapping),
        accepted=result.accepted,
        deduped=result.deduped,
    )

    return BatchUploadResponse(
        accepted=result.accepted,
        deduped=result.deduped,
        sessions={
            ext_id: str(session_row["id"])
            for (_tool, ext_id), session_row in session_mapping.items()
        },
    )


@telemetry_router.get(
    "/sessions",
    response_model=SessionListResponse,
    summary="List the authenticated user's telemetry sessions, newest activity first.",
)
async def list_sessions(
    request: Request,
    tool: str | None = Query(default=None),
    repo_key: str | None = Query(
        default=None,
        description=(
            "Filter sessions to a single repo (matches ``telemetry_sessions.repo_name``). "
            f"Pass ``{REPO_KEY_NONE_SENTINEL}`` to fetch only sessions whose cwd-derived "
            "repo is unknown (NULL)."
        ),
    ),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=MAX_SESSIONS_LIMIT),
) -> SessionListResponse:
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)

    before_lea: datetime | None = None
    before_id: str | None = None
    if cursor:
        before_lea, before_id = _decode_cursor(cursor)

    # ``repo_key=__none__`` is the documented sentinel for the "no
    # recoverable repo" bucket. Any other non-empty value is matched
    # literally against the ``repo_name`` column.
    repo_name_filter: str | None = None
    repo_name_is_null = False
    if repo_key == REPO_KEY_NONE_SENTINEL:
        repo_name_is_null = True
    elif repo_key:
        repo_name_filter = repo_key

    rows = await sessions_repo.list_for_user(
        user_id=user_id,
        tool=tool,
        repo_name=repo_name_filter,
        repo_name_is_null=repo_name_is_null,
        before_last_event_at=before_lea,
        before_id=before_id,
        # Over-fetch one to know whether there's a next page.
        limit=limit + 1,
    )

    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor: str | None = None
    if has_more and page:
        last = page[-1]
        next_cursor = _encode_cursor(
            last_event_at=last.get("last_event_at"),
            row_id=str(last["id"]),
        )

    return SessionListResponse(
        sessions=[_row_to_session(r) for r in page],
        next_cursor=next_cursor,
    )


@telemetry_router.get(
    "/repos",
    response_model=RepoListResponse,
    summary="List repos the authenticated user has telemetry sessions in (NEURA-656).",
)
async def list_repos(request: Request) -> RepoListResponse:
    """Per-repo rollup of the authenticated user's sessions.

    Backs the ``/transcripts`` UI's "group by repo" view. Each row is a
    distinct ``repo_name`` value derived server-side from the daemon's
    per-event ``cwd`` (see :mod:`neura.telemetry.repo_derivation`),
    annotated with the session count, the most recent activity
    timestamp, and the distinct set of tools observed in that repo.

    Sessions whose repo couldn't be derived (``repo_name IS NULL``) are
    excluded from this rollup — they remain reachable from the
    ``/sessions?repo_key=__none__`` filter on the list endpoint.
    """
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)
    rows = await sessions_repo.list_repos_for_user(user_id=user_id)
    return RepoListResponse(
        repos=[
            RepoSummary(
                repo_key=row["repo_key"],
                session_count=int(row["session_count"]),
                last_event_at=row.get("last_event_at"),
                tools=list(row.get("tools") or []),
            )
            for row in rows
        ]
    )


@telemetry_router.get(
    "/sessions/{session_id}/events",
    response_model=EventListResponse,
    summary="Paginated event stream for one session (seq ASC).",
)
async def list_session_events(
    request: Request,
    session_id: str,
    after_seq: int = Query(default=-1, ge=-1),
    limit: int = Query(default=200, ge=1, le=MAX_EVENTS_LIMIT),
) -> EventListResponse:
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)
    events_repo = _events_repo(request)

    # 404-if-not-owned: don't leak existence of other users' sessions.
    session_row = await sessions_repo.get_for_user(session_id=session_id, user_id=user_id)
    if not session_row:
        raise HTTPException(404, "Session not found")

    rows = await events_repo.list_for_session(
        session_id=session_id,
        after_seq=after_seq,
        # Over-fetch one to detect more.
        limit=limit + 1,
    )

    has_more = len(rows) > limit
    page = rows[:limit]
    next_after_seq: int | None = None
    if has_more and page:
        next_after_seq = int(page[-1]["seq"])

    return EventListResponse(
        events=[_row_to_event(r) for r in page],
        next_after_seq=next_after_seq,
    )
