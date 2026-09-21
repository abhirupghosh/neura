"""FastAPI routes for laptop-telemetry ingestion (NEURA-644).

The ``code-telemetry`` daemon (github.com/abhirupghosh/code-telemetry)
runs on each employee laptop, tails Claude Code + Codex JSONL,
parses events, and POSTs them here keyed by the authenticated
``users.id``. See migration ``052_telemetry_ingestion`` and the NEURA-644
description for binding context.

Routes (all under bearer-auth via ``api_auth_dependency`` —
per-user token minted at ``/api/me/api-tokens``; the bearer *is* the identity):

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
* ``GET /api/telemetry/sessions/search`` — Substring search over
  user/assistant message text across the caller's sessions.
* ``GET /api/telemetry/sessions/{session_id}`` — One session row.
* ``GET /api/telemetry/sessions/{session_id}/tree`` — Ancestor chain plus
  one-level children (subagents and workflow runs).
* ``GET /api/telemetry/sessions/{session_id}/files`` — Ranked file-access
  hotspots for the session.
* ``GET /api/telemetry/sessions/{session_id}/memory`` — Harness memory
  files on this agent's path (loaded index, available topics, reads).
* ``GET /api/telemetry/memory`` — Latest snapshot of each memory file
  for audit.
* ``GET /api/telemetry/sessions/{session_id}/space`` — Burst-weighted
  code + memory trees for the 3D reconstruction.
* ``GET /api/telemetry/repos/{repo_key}/space`` — Same trees rolled up
  across sessions in a repo.
* ``GET /api/telemetry/sessions/{session_id}/events`` — Paginated event
  stream for one session in ``seq ASC`` order.
* ``GET /api/telemetry/sessions/{session_id}/search`` — Server-side
  substring search over one session's untruncated event payloads.

Auth model: per-user token only. Shared-token (``API_AUTH_TOKEN``)
requests without a proxy-signed ``X-User-Id`` header are rejected with
401 — telemetry is intrinsically per-user and there is no notion of
"shared org telemetry" to fall back on.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections import OrderedDict
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from time import monotonic, perf_counter
from typing import Annotated, Any, Literal, get_args

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, ValidationError

from neura.db.repositories.telemetry_repo import EventInput
from neura.redis_keys import repos_installation_list
from neura.server.api_auth import (
    api_auth_dependency,
    rate_limit_dependency,
    read_rate_limit_dependency,
)
from neura.server.schemas.telemetry_agg import (
    AggBucketRow,
    AggResponse,
    BatchAggError,
    BatchAggQuery,
    BatchAggRequest,
    BatchAggResponse,
    BatchAggResponseItem,
    BucketGrain,
    GroupByKey,
    ReadScope,
    TelemetryCapabilities,
)
from neura.telemetry.attention import build_space, touches_from_rows
from neura.telemetry.branching import BranchClassification, classify_branches
from neura.telemetry.chat_network import (
    atomic_id_from_payload,
    edges_from_payload,
    session_identity_from_payloads,
)
from neura.telemetry.repo_derivation import REPO_KEY_NONE_SENTINEL
from neura.telemetry.repo_matcher import RegistryIndex, build_registry_index, match
from neura.telemetry.resume import infer_session_resume

log = structlog.get_logger(__name__)

# Daemon-side batches are ≤500 (per spec). Server caps at 1000 as a
# defensive backstop against pathological clients.
MAX_BATCH_SIZE = 1000

# Sessions list cap matches the cli-sessions UI poll cadence
# (≤50 visible rows; SWR refreshes every 5s).
MAX_SESSIONS_LIMIT = 200
MAX_EVENTS_LIMIT = 500
MAX_SUMMARY_TEXT_CHARS = 500
# Lineage identifiers are UUIDs — 36 characters in every legitimate
# case. ``EventUpload.payload`` is an unvalidated ``dict[str, Any]``, so
# without a bound of their own the two lineage keys would be the only
# raw caller-supplied strings a ``payload_mode=summary`` response
# carries, and a daemon shipping a 1 MB ``uuid`` would defeat the whole
# point of the bounded projection. Generous enough to survive a
# prefixed or namespaced id, far short of a payload.
MAX_SUMMARY_LINEAGE_CHARS = 128

# Rewind classification cache (Project 031).
#
# ``list_lineage_for_session`` reads the WHOLE session and detoasts each
# row's JSONB payload to project ``uuid``/``parentUuid``. The reader
# pages 200 events at a time and every page needs the classification (it
# stamps ``branch``/``fork_id`` on each event), so without a cache a full
# read of an n-event session is O(n²/200) in detoasted bytes — 100 "Load
# more" clicks on a 20k-event session re-scan the same payload bytes
# every time.
#
# The classification is a pure function of the session's rows, so
# caching it is safe. Cross-user leakage is not a concern: the route's
# 404-if-not-owned check runs before the cache is consulted, so a cache
# hit never substitutes for authorization.
#
# Staleness: a rewind that lands within the TTL on a *live* session is
# missed until the entry expires, and pages the browser has already
# accumulated keep the ``branch`` they were stamped with. That direction
# of error shows a little phantom work rather than hiding real work,
# which is the cheap one (see ``neura.telemetry.branching``) — and it no
# longer needs a full reload to clear: ``GET /sessions/{id}/branches``
# answers for the WHOLE session, and the reader re-stamps its retained
# pages from it. Note what that does and does not buy. This TTL still
# bounds how fresh any single answer can be, and the reader only learns
# there is a newer one by asking: it polls that route while the session
# looks live, and asks immediately when an event page reports a
# ``branch_version`` it has not applied. A reader that fetches neither
# keeps the stamps it has.
_BRANCH_CACHE_TTL_SECONDS = 30.0
_BRANCH_CACHE_MAX_ENTRIES = 256
# ...and a second bound, because entry COUNT is a poor proxy for size
# here: each entry holds two per-seq dicts whose length is the session's
# abandoned-event count, up to MAX_ABANDONED_FRACTION * LINEAGE_MAX_ROWS
# = 12,500 each. 256 entries at that ceiling measured 558 MB resident
# (tracemalloc), and entries expire only when the same session_id is
# requested again — so a crawler walking 256 large sessions pins the
# ceiling indefinitely. Bounding mapped seqs caps the cache at ~35 MB
# regardless of how the sessions are shaped.
_BRANCH_CACHE_MAX_MAPPED_SEQS = 200_000
_branch_cache: OrderedDict[str, tuple[float, BranchClassification]] = OrderedDict()

# Belt-and-braces bound on the whole-session map served by
# ``GET /sessions/{id}/branches``. The classifier's honesty guard
# already caps abandoned seqs at MAX_ABANDONED_FRACTION (0.5) *
# LINEAGE_MAX_ROWS (25,000) = 12,500, so this never fires today; it is
# here so a future change to either constant cannot silently turn one
# response into an unbounded array.
_MAX_BRANCH_MAP_SEQS = 20_000


def _branch_cache_mapped_seqs() -> int:
    """Total per-seq entries held across the cache — its real size axis."""
    return sum(
        len(entry[1].branch_by_seq) + len(entry[1].fork_id_by_seq)
        for entry in _branch_cache.values()
    )


def reset_branch_cache() -> None:
    """Drop every cached classification. Test seam; also safe at runtime."""
    _branch_cache.clear()


async def _cached_branch_classification(
    events_repo: Any,
    session_id: str,
) -> BranchClassification:
    """Classify ``session_id``'s branches, reusing a recent result.

    Raises whatever the repository raises — the caller owns the
    degrade-to-``unavailable`` contract (ADR-0023 Decision 3), and a
    failed classification is deliberately NOT cached.
    """
    now = monotonic()
    cached = _branch_cache.get(session_id)
    if cached is not None:
        expires_at, classification = cached
        if expires_at > now:
            _branch_cache.move_to_end(session_id)
            return classification
        del _branch_cache[session_id]

    classification = classify_branches(
        await events_repo.list_lineage_for_session(session_id=session_id)
    )
    _branch_cache[session_id] = (now + _BRANCH_CACHE_TTL_SECONDS, classification)
    _branch_cache.move_to_end(session_id)
    # Sweep anything already expired before evicting live entries — the
    # lazy per-session expiry above only fires on a repeat request.
    for stale in [key for key, (expires, _c) in _branch_cache.items() if expires <= now]:
        del _branch_cache[stale]
    while len(_branch_cache) > _BRANCH_CACHE_MAX_ENTRIES or (
        len(_branch_cache) > 1 and _branch_cache_mapped_seqs() > _BRANCH_CACHE_MAX_MAPPED_SEQS
    ):
        _branch_cache.popitem(last=False)
    return classification


TelemetryToolClass = Literal[
    "shell",
    "file_read",
    "file_edit",
    "file_write",
    "search",
    "subagent",
    "plan",
    "mcp",
    "browser",
    "network",
    "other",
]
SessionListView = Literal["full", "summary"]
TelemetrySpeaker = Literal[
    "human",
    "parent_agent",
    "teammate",
    "injected",
    "system",
    "tool_result",
    "unknown",
]
_SessionViewParam = Annotated[SessionListView, Query()]
_ToolClassParam = Annotated[TelemetryToolClass | None, Query()]
_SpeakerParam = Annotated[TelemetrySpeaker | None, Query()]

# Write surface (POST /events, POST /devices/register) — strict 100/60s
# limiter. The daemon batches ≤500 events per call so this is more than
# generous for laptop ingestion.
telemetry_router = APIRouter(
    prefix="/api/telemetry",
    tags=["telemetry"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

# Read surface (GET /sessions, /events list, /agg/*, /parallelism,
# /transitions*, /repos, /health) — relaxed 500/60s limiter (NEURA-654).
# Interactive dashboards mount 3-7 SWR hooks per preset; clicking between
# presets bursts 20-30 requests in a few seconds. The relaxed bucket
# keeps the UI responsive while still capping abuse.
telemetry_read_router = APIRouter(
    prefix="/api/telemetry",
    tags=["telemetry"],
    dependencies=[Depends(read_rate_limit_dependency), Depends(api_auth_dependency)],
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
    external_session_id: str | None = Field(default=None, max_length=255)
    tool: str  # validated against telemetry_sessions CHECK at insert time
    type: str  # known values insert directly; unknown values normalize to event_msg
    occurred_at: datetime
    idempotency_key: str = Field(..., min_length=32, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)


class SessionEdgeUpload(BaseModel):
    src_external_id: str = Field(..., min_length=1, max_length=255)
    dst_external_id: str = Field(..., min_length=1, max_length=255)
    rel: str = Field(..., min_length=1, max_length=64)
    tool: str | None = Field(default=None, max_length=32)
    via: str | None = Field(default=None, max_length=128)
    label: str | None = Field(default=None, max_length=255)
    occurred_at: datetime | None = None


class EventBatchUpload(BaseModel):
    device_id: str | None = None
    events: list[EventUpload] = Field(..., min_length=1, max_length=MAX_BATCH_SIZE)
    edges: list[SessionEdgeUpload] = Field(default_factory=list)


class BatchUploadResponse(BaseModel):
    accepted: int
    deduped: int
    # Maps the daemon's external session UUIDs to the server's internal
    # session UUIDs so the daemon can cache the mapping and short-circuit
    # the session UPSERT on future batches.
    sessions: dict[str, str]
    # Tool-qualified mapping for collision-safe clients. The legacy
    # ``sessions`` map is keyed only by external_session_id; if Claude
    # and Codex ever emit the same external id in one user account, the
    # old response shape cannot represent both rows.
    session_keys: dict[str, str] = Field(default_factory=dict)


class ResumeSourceRow(BaseModel):
    tailnet: str
    is_session_host: bool
    command: str


class SessionResumeRow(BaseModel):
    available: bool
    reason: str | None = None
    tool: str | None = None
    resume_id: str | None = None
    hostname: str | None = None
    tailnet: str | None = None
    command: str | None = None
    sources: list[ResumeSourceRow] = Field(default_factory=list)


class SessionRow(BaseModel):
    id: str
    user_id: str
    device_id: str | None
    hostname: str | None = None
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
    kind: str | None = None
    family_id: str | None = None
    parent_external_id: str | None = None
    workflow_id: str | None = None
    nick: str | None = None
    originator: str | None = None
    github_issue: str | None = None
    first_speaker: str | None = None
    first_prompt_preview: str | None = None
    # Read-time canonical-repo enrichment (transcripts-repo-tying). Derived
    # from the cwd-based ``repo_name`` matched against the GitHub App's
    # accessible-repo registry. Additive + nullable: existing consumers
    # that ignore these keys are unaffected. ``repo_full_name`` /
    # ``repo_owner`` are populated only on an unambiguous single-owner
    # match; otherwise they stay ``None`` and ``matched`` is False.
    repo_full_name: str | None = None
    repo_owner_canonical: str | None = None
    repo_matched: bool = False
    resume: SessionResumeRow | None = None


class SessionSummaryRow(BaseModel):
    id: str
    tool: str
    external_session_id: str
    started_at: datetime | None
    last_event_at: datetime | None
    cwd: str | None
    repo_owner: str | None
    repo_name: str | None
    branch: str | None
    kind: str | None = None
    nick: str | None = None
    parent_external_id: str | None = None
    first_prompt_preview: str | None = None


class SessionListResponse(BaseModel):
    sessions: list[SessionRow | SessionSummaryRow]
    next_cursor: str | None


class SessionMessageSearchHit(BaseModel):
    session: SessionSummaryRow
    event_id: str | None = None
    seq: int
    event_type: str
    occurred_at: datetime | None = None
    snippet: str
    match_count: int = 1
    hostname: str | None = None


class SessionMessageSearchResponse(BaseModel):
    hits: list[SessionMessageSearchHit]
    next_cursor: str | None
    body_scan: str = "complete"


class EventRow(BaseModel):
    id: str
    session_id: str
    seq: int
    type: str
    payload: dict[str, Any]
    payload_mode: Literal["summary", "full"] = "full"
    occurred_at: datetime
    ingested_at: datetime
    speaker: TelemetrySpeaker | None = None
    # Rewind classification (Project 031). Defaults keep every event
    # active, so clients that predate this field — and every non-Claude
    # tool, which carries no lineage — behave exactly as before.
    branch: Literal["active", "abandoned"] = "active"
    fork_id: str | None = None


class ForkSummary(BaseModel):
    """One abandoned branch — mirrors :class:`neura.telemetry.branching.Fork`."""

    fork_id: str
    start_seq: int
    end_seq: int
    event_count: int
    rejoin_seq: int


class EventListResponse(BaseModel):
    events: list[EventRow]
    next_after_seq: int | None
    # Whole-session fork inventory, NOT just this page, so the reader
    # can label a fork whose events it has not paged in yet.
    forks: list[ForkSummary] = Field(default_factory=list)
    branching: str = "unavailable"
    # Digest of the classification these events were stamped from. When
    # it moves, pages the reader is still holding are stale and can be
    # re-stamped from ``GET /sessions/{id}/branches``. Empty string for
    # non-Claude tools and for the degrade path.
    branch_version: str = ""
    # Epoch seconds at which that classification was computed — the only
    # thing that ORDERS it against the one the branch map carries.
    # ``branch_version`` says whether they differ, never which is newer.
    # 0.0 for non-Claude tools and for the degrade path.
    branch_classified_at: float = 0.0


class AbandonedSeq(BaseModel):
    seq: int
    fork_id: str | None = None


class SessionBranchMapResponse(BaseModel):
    """Whole-session seq → classification map for one session.

    ``abandoned`` is SPARSE and ``seq`` ASC: every seq NOT listed is
    active, mirroring the sparse contract of
    :class:`neura.telemetry.branching.BranchClassification`.

    The one exception is ``truncated=True``: the list was clipped at
    ``_MAX_BRANCH_MAP_SEQS``, so absence from it no longer implies
    active. A client that re-stamps from a truncated map must treat the
    seqs past the clip as unknown rather than as active.

    ``branching`` is load-bearing for the client, not decoration:
    ``"unavailable"`` / ``"degraded"`` here mean *this walk produced no
    knowledge*, which is NOT the same statement as an empty ``abandoned``
    list under ``"computed"``. The two are otherwise identical on the
    wire, so a client that re-stamps without reading ``branching`` turns
    "we could not tell" into "nothing is abandoned" and erases
    classification the events route got right.
    """

    branching: str = "unavailable"
    branch_version: str = ""
    # Pairs with ``EventListResponse.branch_classified_at``; see there.
    branch_classified_at: float = 0.0
    forks: list[ForkSummary] = Field(default_factory=list)
    abandoned: list[AbandonedSeq] = Field(default_factory=list)
    truncated: bool = False


class SessionEventSearchHit(BaseModel):
    """One in-session payload match — enough to jump the reader to it."""

    event_id: str
    seq: int
    type: str
    occurred_at: datetime | None = None
    snippet: str
    # Where the match sits in ``snippet``, and how long it runs, both in
    # UTF-16 CODE UNITS — the unit JavaScript's ``String.slice`` indexes
    # by, so the client can highlight without re-deriving either. ``-1``
    # means the SQL clip straddled the match; the client renders the
    # snippet unhighlighted. ``match_length`` is the whitespace-collapsed
    # needle's length, which is what the snippet was searched for, not
    # the raw query's.
    snippet_offset: int
    match_length: int = 0


class SessionEventSearchResponse(BaseModel):
    hits: list[SessionEventSearchHit]
    next_after_seq: int | None
    scan: str = "skipped"


class SessionTreeNode(BaseModel):
    session: SessionRow
    rel: str | None = None
    via: str | None = None


class SessionTreeResponse(BaseModel):
    session: SessionRow
    ancestors: list[SessionTreeNode]
    children: list[SessionTreeNode]


class FileHotspotRow(BaseModel):
    path_rel: str
    access: str
    n: int
    last_at: datetime | None = None
    lines_added: int = 0
    lines_removed: int = 0


class FileHotspotResponse(BaseModel):
    files: list[FileHotspotRow]


class MemoryFileRow(BaseModel):
    locator: str
    role: str | None = None
    scope: str | None = None
    project_key: str | None = None
    action: str | None = None
    via: str | None = None
    on_path: str | None = None
    bytes: int | None = None
    lines: int | None = None
    sha256: str | None = None
    content: str | None = None
    occurred_at: datetime | None = None
    path_abs: str | None = None
    provider: str | None = None


class MemoryFileListResponse(BaseModel):
    files: list[MemoryFileRow]


class SpaceNodeRow(BaseModel):
    name: str
    path: str
    kind: str
    weight: float
    bursts: int
    sessions: int
    reads: int
    edits: int
    injects: int
    writes: int
    children: list[SpaceNodeRow] = Field(default_factory=list)


class SpaceResponse(BaseModel):
    burst_gap_seconds: float
    files: int
    memory_files: int
    code: SpaceNodeRow
    memory: SpaceNodeRow


class RepoSummary(BaseModel):
    """One repo's rollup as returned by ``GET /api/telemetry/repos`` (NEURA-656)."""

    repo_key: str
    session_count: int
    last_event_at: datetime | None
    tools: list[str]
    # Read-time canonical-repo enrichment (transcripts-repo-tying). The
    # cwd-derived ``repo_key`` matched against the GitHub App's
    # accessible-repo registry. Additive + nullable. ``repo_full_name`` /
    # ``repo_owner`` are populated only on an unambiguous single-owner
    # match; ``ambiguous`` flags a same-name-multiple-owners collision
    # (then both stay ``None`` and ``matched`` is False — never a guess).
    repo_full_name: str | None = None
    repo_owner: str | None = None
    matched: bool = False
    ambiguous: bool = False
    # True when this key is some session's own ``repo_name``; False when
    # it only ever appeared as an ``extra`` path-prefix repo. Only
    # primary keys land in ``telemetry_fact_events.repo_name``, so only
    # primary keys can match an ``/agg/*`` ``repo_name`` filter — the
    # analytics Repo dropdown filters on this rather than offering a
    # choice that always renders an empty chart. Defaults True so a
    # caller that predates the column (or the no-extras-table fallback)
    # keeps every key.
    is_primary: bool = True


class RepoListResponse(BaseModel):
    repos: list[RepoSummary]


TelemetryEventType = Literal[
    "user_message",
    "assistant_message",
    "system_message",
    "tool_call",
    "tool_result",
    "subagent_spawn",
    "permission_mode_change",
    "plan_update",
    "interruption",
    "agent_question",
    "hook_event",
    "tool_denial",
    "session_meta",
    "turn_context",
    "mcp_call",
    "attachment",
    "response_item",
    "event_msg",
    "exec_command_begin",
    "exec_command_end",
    "patch_apply",
    "reasoning",
    "token_usage",
    "raw_event",
    "workflow_started",
    "phase_changed",
    "permission_requested",
    "permission_resolved",
]
_KNOWN_TELEMETRY_EVENT_TYPES = frozenset(get_args(TelemetryEventType))
_MISSING_EXTERNAL_SESSION_ID_VALUES = {
    "",
    "none",
    "null",
    "undefined",
    "unknown",
    "__none__",
    "__unknown__",
    "missing",
    "no-session",
    "no_session",
}


# Phase 5 (NEURA-651) — parallelism + transitions response shapes. Kept in
# this module rather than ``schemas/`` because they only surface here;
# the Phase 4 ``AggResponse`` lives in a shared schemas/ file because it
# fans out across five endpoints.


class ParallelismRow(BaseModel):
    """One row of ``telemetry_fact_parallelism``."""

    user_id: str
    day: date
    peak_concurrent_sessions: int
    total_overlap_minutes: int
    longest_overlap_minutes: int
    sessions_with_overlap: int
    sessions_total: int
    computed_at: datetime


class ParallelismListResponse(BaseModel):
    rows: list[ParallelismRow]
    truncated: bool = False
    """True when the row cap dropped days older than ``rows[-1].day``.

    Same contract and the same reason as :attr:`AggResponse.truncated`.
    Org-wide cardinality here is days × users, so a 90-day window over
    a dozen engineers passes the default 1000 on its own. Without this
    flag the "top parallel days" panel ranks whatever survived the cut
    and presents it as the whole window — a day from the dropped tail
    that actually held the highest peak is simply absent, and nothing
    on the screen says so.

    Ordering is ``day DESC``, so what falls off is the oldest days.
    The repo also drops a day whose rows were cut in half, so every
    returned day carries every user that was active on it.

    Defaults to ``False`` so a client reading this field against an
    older deployment that doesn't send it sees "complete", matching
    what that deployment believed it was returning.
    """


class TransitionRow(BaseModel):
    """One row of ``telemetry_fact_transitions``."""

    session_id: str
    from_event_id: str
    to_event_id: str
    from_node_type: Literal["tool", "skill", "event_type"]
    from_node: str
    to_node_type: Literal["tool", "skill", "event_type"]
    to_node: str
    gap_seconds: int
    is_identical_repeat: bool
    occurred_at: datetime


class TransitionListResponse(BaseModel):
    rows: list[TransitionRow]


class AggregatedTransitionRow(BaseModel):
    """One row of the ``/transitions/aggregated`` rollup."""

    from_node: str
    to_node: str
    count: int
    mean_gap_seconds: float
    identical_repeat_count: int


class AggregatedTransitionListResponse(BaseModel):
    rows: list[AggregatedTransitionRow]


# ---------------------------------------------------------------------------
# Health response models (NEURA-653)
# ---------------------------------------------------------------------------
#
# ``GET /api/telemetry/health`` returns a flat snapshot of the analytics
# substrate's freshness. The per-CAGG section is keyed by CAGG name (not
# by an enum) so a future CAGG addition lands in the JSON without
# touching the schema. ``lag_minutes`` and ``derivation_lag_seconds``
# are nullable for the cold-start case where no rows have been derived
# yet.


class TelemetryCaggHealth(BaseModel):
    """Per-CAGG freshness snapshot."""

    latest_bucket: datetime | None
    lag_minutes: float | None


class TelemetryHealthResponse(BaseModel):
    """Output of ``GET /api/telemetry/health``."""

    events_count: int
    fact_events_count: int
    fact_sessions_count: int
    fact_parallelism_count: int
    fact_transitions_count: int
    derivation_lag_seconds: float | None
    derivation_gap_count: int
    last_fact_ingested_at: datetime | None
    caggs: dict[str, TelemetryCaggHealth]


# ``REPO_KEY_NONE_SENTINEL`` (``"__none__"``) is re-exported from
# :mod:`neura.telemetry.repo_derivation` — its canonical home in the
# telemetry domain layer, shared with the matcher. Kept importable from
# this module for the existing callers / tests that reference it here.


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ctx(request: Request) -> Any:
    return getattr(request.app.state, "ctx", None)


async def _build_repo_registry_index(request: Request) -> RegistryIndex:
    """Fetch + index the App-accessible repo registry for read-time enrichment.

    Built ONCE per request and reused across every row. Resilient by
    construction: :func:`build_registry_index` never raises (an absent
    GitHub App / Redis outage / GitHub error all collapse to an empty
    index → every row resolves ``matched=False``), so we don't wrap this
    in a try/except — degraded enrichment must never fail the read.

    Passes the ctx-level Redis handle when present so enrichment shares
    the same cross-process cache the ``/api/repos`` route uses; ``None``
    falls back to the enumerator's in-process LRU.
    """
    ctx = _ctx(request)
    redis = getattr(ctx, "redis", None)
    return await build_registry_index(
        redis=redis,
        cache_key=repos_installation_list(),
    )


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


async def _materialize_database_view_telemetry_links(
    request: Request,
    *,
    session_ids: list[str],
) -> None:
    repo = getattr(_ctx(request), "database_view_repo", None)
    if repo is None or not session_ids:
        return
    try:
        await repo.materialize_telemetry_session_project_links(session_ids=session_ids)
    except Exception:
        log.warning(
            "telemetry.database_view_project_link_materialization_failed",
            session_count=len(session_ids),
            exc_info=True,
        )


def _parallelism_repo(request: Request) -> Any:
    """Return the parallelism / transitions repo, or 503 if not wired.

    Same lazy-init pattern as the other ``_*_repo`` helpers. NEURA-651
    repos land on AppContext only when ``TELEMETRY_DATABASE_URL`` is
    set; absent that, the routes 503 cleanly instead of crashing.
    """
    repo = getattr(_ctx(request), "telemetry_parallelism_repo", None)
    if repo is None:
        raise HTTPException(503, "Telemetry parallelism repo not available")
    return repo


def _agg_repo(request: Request) -> Any:
    """Return the continuous-aggregate repo, or 503 if not wired.

    Mirrors ``_events_repo`` / ``_sessions_repo`` — when
    ``TELEMETRY_DATABASE_URL`` is unset the bootstrap leaves the slot
    ``None`` and the route 503s cleanly instead of crashing on a
    missing attribute.
    """
    repo = getattr(_ctx(request), "telemetry_agg_repo", None)
    if repo is None:
        raise HTTPException(503, "Telemetry aggregate repo not available")
    return repo


def _user_id(request: Request) -> str:
    """Return the authenticated Neura user_id, or 401.

    Telemetry is intrinsically per-user. We accept either path the
    bearer-auth dependency supports:

    1. Per-user token directly — ``request.state.user`` is the matched
       ``User`` row (its ``id`` is the user_id).
    2. Shared token + proxy-signed ``X-User-Id`` header — ``request.state.user``
       is the proxy-populated user row / dict.

    A bare shared-token call (no proxy header) has no user identity —
    reject it with 401. The bearer is the identity: a personal token
    minted at ``/api/me/api-tokens`` maps to ``users.id``. The laptop
    daemon must use that same token so ingest and queries see one user.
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


def _require_admin(request: Request) -> None:
    user = getattr(request.state, "user", None)
    role = user.get("role") if isinstance(user, dict) else getattr(user, "role", None)
    if role != "admin":
        raise HTTPException(403, "admin role required")


async def _is_org_admin(request: Request) -> bool:
    """Resolve "is this caller an org admin?" from the database.

    Deliberately NOT :func:`_require_admin`. That helper reads
    ``request.state.user.role``, and on the dashboard/proxy auth path
    ``api_auth._populate_user_from_proxy`` overwrites the DB row's role
    from the **unsigned** ``X-User-Role`` header — only ``X-User-Id``
    carries an HMAC. Trusting ``request.state.user.role`` for a
    cross-user data read would therefore let a caller grant themselves
    admin by setting a header. So we re-read ``users.role`` from the
    main app DB keyed by the *signed* user id.

    That guarantee only holds because the row's role is never written
    from the header either: ``_populate_user_from_proxy`` provisions a
    first-login row with a hard-coded ``role="viewer"``. Before that
    fix, a caller holding the shared ``API_AUTH_TOKEN`` could sign an
    unseen user id and send ``X-User-Role: admin`` — request one
    minted an admin row, request two read it straight back here. If
    that INSERT ever starts trusting the header again, this function
    stops being a defence.

    Fails closed: no ``user_repo`` on the app context, no row, an
    inactive row, or a DB error all return False. A telemetry read
    should degrade to 403, never to a 500 or to somebody else's rows.

    Memoised on ``request.state`` — the answer cannot change inside a
    single request, and ``post_telemetry_agg_batch`` resolves the
    scope once per sub-query (up to ``MAX_BATCH_QUERIES``), which
    would otherwise be ten identical ``users`` lookups per POST on the
    OLTP pool.

    The memo only helps if something writes it before the sub-queries
    run. ``post_telemetry_agg_batch`` dispatches them through
    ``asyncio.gather``, so all ten coroutines reach the ``get_by_id``
    await before any of them returns to fill the cache — a cold memo
    every time. It therefore primes this function once, ahead of the
    gather, and every slot then reads the cached answer.
    """
    cached = getattr(request.state, "_telemetry_is_org_admin", None)
    if cached is not None:
        return cached

    repo = getattr(_ctx(request), "user_repo", None)
    if repo is None:
        # Not cached: an unwired context is a property of the app, not
        # of the request, and re-deriving it costs nothing.
        return False
    try:
        row = await repo.get_by_id(_user_id(request))
    except Exception as e:
        log.warning(
            "telemetry.scope.admin_lookup_failed",
            exc_type=type(e).__name__,
            exc_message=str(e),
        )
        # Deliberately not cached either — a transient pool blip on
        # slot 0 of a batch should not pin every later slot to False.
        return False
    is_admin = (
        row is not None and getattr(row, "is_active", True) is not False and row.role == "admin"
    )
    request.state._telemetry_is_org_admin = is_admin
    return is_admin


async def _resolve_read_scope(
    request: Request,
    *,
    scope: str,
    user_id_filter: str | None,
) -> str | None:
    """Turn (scope, user_id) + the caller's identity into a repo filter.

    Returns the ``user_id`` the repo should filter on, or ``None`` for
    an org-wide read (no user predicate). Raises the 4xx directly:

    * ``self`` — the caller's own id. A ``user_id`` naming somebody
      else is 403. It is *never* downgraded to the caller's own rows
      under the other user's label.
    * ``user`` — requires ``user_id`` (400 if missing). The caller's
      own id needs no role; anybody else's needs org-admin, 403
      otherwise.
    * ``org`` — ``user_id`` must be absent (400 if given). Requires
      org-admin, 403 otherwise. Returns ``None``.

    Anything else raises ``ValueError`` — FastAPI's ``Literal`` binding
    already 422s on the GET path, and the batch path maps ValueError
    onto the ``invalid_params`` per-item error.
    """
    auth_user_id = _user_id(request)

    if scope == "self":
        if user_id_filter is not None and user_id_filter != auth_user_id:
            raise HTTPException(
                403,
                "Cross-user telemetry reads require scope=user and an admin role",
            )
        return auth_user_id

    if scope == "user":
        if not user_id_filter:
            raise HTTPException(400, "scope=user requires a user_id")
        if user_id_filter == auth_user_id:
            return auth_user_id
        if not await _is_org_admin(request):
            raise HTTPException(
                403,
                "Cross-user telemetry reads require scope=user and an admin role",
            )
        return user_id_filter

    if scope == "org":
        if user_id_filter is not None:
            raise HTTPException(400, "scope=org does not accept a user_id")
        if not await _is_org_admin(request):
            raise HTTPException(403, "Org-wide telemetry reads require an admin role")
        return None

    raise ValueError(f"Invalid scope={scope!r}")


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


def _set_route_metrics_headers(
    http_response: Response,
    body: (
        SessionListResponse
        | EventListResponse
        | SessionBranchMapResponse
        | SessionMessageSearchResponse
        | SessionEventSearchResponse
    ),
    *,
    started_at: float,
    row_count: int,
    projection_mode: str,
    cursor_present: bool,
) -> None:
    elapsed_ms = round((perf_counter() - started_at) * 1000, 3)
    serialized_bytes = len(body.model_dump_json().encode("utf-8"))
    http_response.headers["X-Neura-Row-Count"] = str(row_count)
    http_response.headers["X-Neura-Serialized-Bytes"] = str(serialized_bytes)
    http_response.headers["X-Neura-Elapsed-Ms"] = str(elapsed_ms)
    http_response.headers["X-Neura-Projection-Mode"] = projection_mode
    http_response.headers["X-Neura-Cursor-Present"] = "true" if cursor_present else "false"
    log.info(
        "telemetry.route_metrics",
        row_count=row_count,
        serialized_bytes=serialized_bytes,
        elapsed_ms=elapsed_ms,
        projection_mode=projection_mode,
        cursor_present=cursor_present,
    )


def _row_to_session(
    row: dict[str, Any],
    index: RegistryIndex | None = None,
    *,
    include_resume: bool = False,
) -> SessionRow:
    """Project a session row → :class:`SessionRow`, optionally enriched.

    When ``index`` is provided, the row's cwd-derived ``repo_name`` is
    matched against the registry to fill ``repo_full_name`` /
    ``repo_owner_canonical`` / ``repo_matched``. ``index=None`` (or an
    empty index) leaves those at their unmatched defaults. The match keys
    off the *derived* ``repo_name`` so the existing ``repo_name`` filter
    semantics are untouched.
    """
    repo_full_name: str | None = None
    repo_owner_canonical: str | None = None
    repo_matched = False
    if index is not None:
        m = match(row.get("repo_name"), index)
        repo_full_name = m.repo_full_name
        repo_owner_canonical = m.repo_owner
        repo_matched = m.matched
    hostname = row.get("hostname")
    resume: SessionResumeRow | None = None
    if include_resume:
        try:
            resume = SessionResumeRow.model_validate(
                infer_session_resume(
                    tool=row["tool"],
                    external_session_id=row["external_session_id"],
                    cwd=row.get("cwd"),
                    parent_external_id=row.get("parent_external_id"),
                    hostname=hostname,
                ).as_dict()
            )
        except Exception:
            log.exception("telemetry.resume_infer_failed", session_id=row.get("id"))
            resume = SessionResumeRow(
                available=False,
                reason="resume command unavailable",
                hostname=hostname,
            )
    return SessionRow(
        id=str(row["id"]),
        user_id=row["user_id"],
        device_id=str(row["device_id"]) if row.get("device_id") else None,
        hostname=hostname,
        tool=row["tool"],
        external_session_id=row["external_session_id"],
        resume=resume,
        started_at=row.get("started_at"),
        last_event_at=row.get("last_event_at"),
        cwd=row.get("cwd"),
        repo_owner=row.get("repo_owner"),
        repo_name=row.get("repo_name"),
        branch=row.get("branch"),
        base_commit=row.get("base_commit"),
        created_at=row["created_at"],
        kind=row.get("kind"),
        family_id=row.get("family_id"),
        parent_external_id=row.get("parent_external_id"),
        workflow_id=row.get("workflow_id"),
        nick=row.get("nick"),
        originator=row.get("originator"),
        github_issue=row.get("github_issue"),
        first_speaker=row.get("first_speaker"),
        first_prompt_preview=row.get("first_prompt_preview"),
        repo_full_name=repo_full_name,
        repo_owner_canonical=repo_owner_canonical,
        repo_matched=repo_matched,
    )


def _row_to_message_search_hit(row: dict[str, Any]) -> SessionMessageSearchHit:
    return SessionMessageSearchHit(
        session=_row_to_session_summary(row),
        event_id=str(row["event_id"]) if row.get("event_id") else None,
        seq=int(row["seq"]),
        event_type=str(row.get("event_type") or "user_message"),
        occurred_at=row.get("occurred_at"),
        snippet=str(row.get("snippet") or ""),
        match_count=int(row.get("match_count") or 1),
        hostname=row.get("hostname"),
    )


def _row_to_session_summary(row: dict[str, Any]) -> SessionSummaryRow:
    return SessionSummaryRow(
        id=str(row["id"]),
        tool=row["tool"],
        external_session_id=row["external_session_id"],
        started_at=row.get("started_at"),
        last_event_at=row.get("last_event_at"),
        cwd=row.get("cwd"),
        repo_owner=row.get("repo_owner"),
        repo_name=row.get("repo_name"),
        branch=row.get("branch"),
        kind=row.get("kind"),
        nick=row.get("nick"),
        parent_external_id=row.get("parent_external_id"),
        first_prompt_preview=row.get("first_prompt_preview"),
    )


def _row_to_event(
    row: dict[str, Any],
    *,
    payload_mode: Literal["summary", "full"] = "full",
    branch: Literal["active", "abandoned"] = "active",
    fork_id: str | None = None,
) -> EventRow:
    payload = row.get("payload") or {}
    if payload_mode == "summary":
        payload = _summarize_event_payload(row["type"], payload)
    speaker = row.get("speaker")
    if speaker not in {
        "human",
        "parent_agent",
        "teammate",
        "injected",
        "system",
        "tool_result",
        "unknown",
    }:
        speaker = None
    return EventRow(
        id=str(row["id"]),
        session_id=str(row["session_id"]),
        seq=int(row["seq"]),
        type=row["type"],
        payload=payload,
        payload_mode=payload_mode,
        occurred_at=row["occurred_at"],
        ingested_at=row["ingested_at"],
        speaker=speaker,
        branch=branch,
        fork_id=fork_id,
    )


def _truncate_summary_text(value: str, max_chars: int = MAX_SUMMARY_TEXT_CHARS) -> str:
    if len(value) <= max_chars:
        return value
    return value[: max_chars - 3] + "..."


def _summary_string(value: Any) -> str | None:
    if isinstance(value, str):
        text = value.strip()
        return _truncate_summary_text(text) if text else None
    if isinstance(value, (int, float, bool)):
        return str(value)
    return None


def _summary_record(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def _first_summary_string(record: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = _summary_string(record.get(key))
        if value:
            return value
    return None


def _summarize_content_blocks(blocks: Any) -> str | None:
    if isinstance(blocks, str):
        return _summary_string(blocks)
    if not isinstance(blocks, list):
        return None
    parts: list[str] = []
    for block in blocks:
        if isinstance(block, str):
            parts.append(block)
            continue
        record = _summary_record(block)
        if not record:
            continue
        if record.get("type") == "text":
            text = _summary_string(record.get("text"))
            if text:
                parts.append(text)
        elif record.get("type") == "tool_use":
            name = _summary_string(record.get("name")) or "tool"
            parts.append(f"[tool_use {name}]")
        elif record.get("type") == "tool_result":
            text = _summary_string(record.get("content"))
            parts.append(f"[tool_result] {text}" if text else "[tool_result]")
    joined = "\n\n".join(p for p in parts if p)
    return _truncate_summary_text(joined) if joined else None


def _summarize_tool_input(value: Any) -> str | None:
    if isinstance(value, str):
        trimmed = value.strip()
        if trimmed.startswith("{") or trimmed.startswith("["):
            try:
                decoded = json.loads(trimmed)
            except json.JSONDecodeError:
                decoded = None
            else:
                if isinstance(decoded, (dict, list)):
                    return _summarize_tool_input(decoded)
        return _summary_string(value)
    if isinstance(value, dict):
        parts: list[str] = []
        for key in (
            "cmd",
            "command",
            "path",
            "file_path",
            "target_file",
            "pattern",
            "query",
            "q",
            "url",
        ):
            text = _summary_string(value.get(key))
            if text:
                parts.append(f"{key}={text}")
        if parts:
            return _truncate_summary_text(" ".join(parts))
        return _truncate_summary_text(json.dumps(value, separators=(",", ":"), default=str))
    if value is None:
        return None
    return _truncate_summary_text(json.dumps(value, separators=(",", ":"), default=str))


def _summarize_event_payload(event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Return a compact, renderer-friendly payload summary.

    The raw payload can contain large tool outputs, command logs, and
    message blocks. Summary mode keeps the fields the transcript UI
    needs for scanning while making full JSON an explicit expansion.
    """
    summary: dict[str, Any] = {"_summary": True}
    message = _summary_record(payload.get("message"))
    if message:
        text = _summarize_content_blocks(message.get("content"))
        if text:
            summary["text"] = text
        role = _summary_string(message.get("role"))
        if role:
            summary["role"] = role

    inner = _summary_record(payload.get("payload"))
    if inner:
        for key in ("text", "message", "content"):
            text = _summary_string(inner.get(key))
            if text:
                summary.setdefault("text", text)
                break
        for key in ("type", "name", "tool", "status"):
            text = _summary_string(inner.get(key))
            if text:
                summary[key] = text

    tool_name = _first_summary_string(payload, "name", "tool", "tool_name")
    tool_input = payload.get("input") or payload.get("params") or payload.get("arguments")
    if message and isinstance(message.get("content"), list):
        for block in message["content"]:
            record = _summary_record(block)
            if record and record.get("type") == "tool_use":
                tool_name = _summary_string(record.get("name")) or tool_name
                tool_input = record.get("input")
                break
    calls = payload.get("tool_calls")
    if isinstance(calls, list):
        for call in calls:
            record = _summary_record(call)
            if not record:
                continue
            tool_name = _summary_string(record.get("name")) or tool_name
            if record.get("arguments") is not None:
                tool_input = record.get("arguments")
            elif record.get("input") is not None:
                tool_input = record.get("input")
            break
    if tool_name:
        summary["name"] = tool_name
    input_summary = _summarize_tool_input(tool_input)
    if input_summary:
        summary["input_summary"] = input_summary

    if event_type == "tool_result":
        output = _first_summary_string(payload, "content", "text", "output", "stdout", "stderr")
        if output:
            summary["text"] = output

    meta = _first_summary_string(payload, "type", "status", "event", "subtype")
    if meta:
        summary.setdefault("type", meta)

    # Lineage identity, carried through summary mode on purpose: the
    # reader's Gantt threads subagent nesting on parentUuid, and a
    # summary payload that drops it silently flattens every row to
    # depth 0. Two UUIDs is ~80 bytes/event, ~16 KB on a 200-event page
    # — but only because MAX_SUMMARY_LINEAGE_CHARS makes that a bound
    # rather than a hope about well-formed input.
    for key in ("uuid", "parentUuid"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            summary[key] = value.strip()[:MAX_SUMMARY_LINEAGE_CHARS]

    # Subagent membership, same deal. It is what tells the Gantt that a
    # row is subagent work: nesting read off the parentUuid chain alone
    # cannot, because Claude's main thread is one linear chain, so a
    # Task spawn would indent every turn that follows it for the rest
    # of the session instead of just its own subtree. Mirrors
    # ``neura.telemetry.branching._flag``: JSONB projects booleans to
    # text, so ``"true"`` counts and anything unrecognised is False.
    sidechain = payload.get("isSidechain")
    if sidechain is True or (isinstance(sidechain, str) and sidechain.strip().lower() == "true"):
        summary["isSidechain"] = True
    return summary


def _normalize_upload_event(ev: EventUpload) -> EventUpload:
    """Map unsupported raw event classes onto a persistable generic event.

    The telemetry daemon tails evolving code-agent JSONL streams. One
    newly-added raw event type should not violate the database CHECK
    constraint and reject an otherwise valid batch, so unknown classes
    land as ``event_msg`` with the original class preserved for later
    extractor or backfill work.
    """
    if ev.type in _KNOWN_TELEMETRY_EVENT_TYPES:
        return ev

    payload = dict(ev.payload)
    payload.setdefault("type", ev.type)
    payload["_neura_original_type"] = ev.type
    return ev.model_copy(update={"type": "event_msg", "payload": payload})


def _clean_external_session_id(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    if normalized.lower() in _MISSING_EXTERNAL_SESSION_ID_VALUES:
        return None
    if len(normalized) > 255:
        return None
    return normalized


def _payload_session_id_candidates(payload: dict[str, Any]) -> list[Any]:
    """Atomic-id first. Codex ``session_id`` is the family, not the chat."""
    nested = payload.get("payload") if isinstance(payload.get("payload"), dict) else {}
    raw_meta = payload.get("session_meta")
    session_meta = raw_meta if isinstance(raw_meta, dict) else {}
    return [
        nested.get("id"),
        payload.get("id"),
        payload.get("agentId"),
        nested.get("agentId"),
        payload.get("sessionId"),
        payload.get("session_id"),
        nested.get("sessionId"),
        nested.get("session_id"),
        session_meta.get("id"),
        session_meta.get("sessionId"),
        session_meta.get("session_id"),
    ]


def _canonicalize_upload_session_id(ev: EventUpload) -> EventUpload:
    submitted = _clean_external_session_id(ev.external_session_id)
    recovered = atomic_id_from_payload(ev.payload, submitted)
    if recovered is not None:
        return ev.model_copy(update={"external_session_id": recovered})

    raise HTTPException(
        status_code=422,
        detail="external_session_id is required unless payload contains an atomic session id",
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
    unknown_event_types = sorted(
        {ev.type for ev in body.events if ev.type not in _KNOWN_TELEMETRY_EVENT_TYPES}
    )
    unknown_event_type_count = sum(
        1 for ev in body.events if ev.type not in _KNOWN_TELEMETRY_EVENT_TYPES
    )
    canonicalized_events = [_canonicalize_upload_session_id(ev) for ev in body.events]
    recovered_session_id_count = sum(
        1
        for original, canonicalized in zip(body.events, canonicalized_events, strict=True)
        if _clean_external_session_id(original.external_session_id) is None
        and canonicalized.external_session_id is not None
    )
    normalized_events = [_normalize_upload_event(ev) for ev in canonicalized_events]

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
    for ev in normalized_events:
        external_session_id = ev.external_session_id
        if external_session_id is None:
            raise HTTPException(422, "external_session_id could not be resolved")
        key = (ev.tool, external_session_id)
        if key in session_mapping:
            continue
        # last_event_at for the upsert: max occurred_at across events for this session.
        latest = max(
            (e.occurred_at for e in normalized_events if (e.tool, e.external_session_id) == key),
            default=None,
        )
        started = min(
            (e.occurred_at for e in normalized_events if (e.tool, e.external_session_id) == key),
            default=None,
        )
        batch_payloads = [
            e.payload
            for e in normalized_events
            if (e.tool, e.external_session_id) == key and isinstance(e.payload, dict)
        ]
        identity = session_identity_from_payloads(batch_payloads, atomic_id=external_session_id)
        session_row = await sessions_repo.upsert(
            user_id=user_id,
            tool=ev.tool,
            external_session_id=external_session_id,
            device_id=device_id,
            started_at=started,
            last_event_at=latest,
            identity=identity,
        )
        session_mapping[key] = session_row

    # 2. Build EventInput list with internal session_id stamped in.
    event_inputs: list[EventInput] = []
    for ev in normalized_events:
        external_session_id = ev.external_session_id
        if external_session_id is None:
            raise HTTPException(422, "external_session_id could not be resolved")
        session_row = session_mapping[(ev.tool, external_session_id)]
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

    # 4. Persist graph edges (payload-derived + daemon-supplied sqlite edges).
    seen_edges: set[tuple[str, str, str, str]] = set()
    for ev in normalized_events:
        if ev.external_session_id is None:
            continue
        for edge in edges_from_payload(
            ev.payload if isinstance(ev.payload, dict) else {},
            atomic_id=ev.external_session_id,
            tool=ev.tool,
        ):
            key = (ev.tool, edge["src_external_id"], edge["dst_external_id"], edge["rel"])
            if key in seen_edges:
                continue
            seen_edges.add(key)
            await sessions_repo.upsert_edge(
                user_id=user_id,
                tool=edge["tool"],
                src_external_id=edge["src_external_id"],
                dst_external_id=edge["dst_external_id"],
                rel=edge["rel"],
                via=edge.get("via"),
                label=edge.get("label") or None,
                occurred_at=ev.occurred_at,
            )
    for edge in body.edges:
        matched = {
            edge.src_external_id,
            edge.dst_external_id,
        }
        tool = edge.tool or next(
            (t for (t, ext) in session_mapping if ext in matched),
            (normalized_events[0].tool if normalized_events else "codex"),
        )
        edge_key = (tool, edge.src_external_id, edge.dst_external_id, edge.rel)
        if edge_key in seen_edges:
            continue
        seen_edges.add(edge_key)
        await sessions_repo.upsert_edge(
            user_id=user_id,
            tool=tool,
            src_external_id=edge.src_external_id,
            dst_external_id=edge.dst_external_id,
            rel=edge.rel,
            via=edge.via,
            label=edge.label,
            occurred_at=edge.occurred_at,
        )

    await _materialize_database_view_telemetry_links(
        request,
        session_ids=[str(session_row["id"]) for session_row in session_mapping.values()],
    )

    log.info(
        "telemetry.events.batch",
        user_id=user_id,
        device_id=device_id,
        sessions=len(session_mapping),
        accepted=result.accepted,
        deduped=result.deduped,
        unknown_event_type_count=unknown_event_type_count,
        unknown_event_types=unknown_event_types,
        recovered_session_id_count=recovered_session_id_count,
    )

    return BatchUploadResponse(
        accepted=result.accepted,
        deduped=result.deduped,
        sessions={
            ext_id: str(session_row["id"])
            for (_tool, ext_id), session_row in session_mapping.items()
        },
        session_keys={
            f"{tool}:{ext_id}": str(session_row["id"])
            for (tool, ext_id), session_row in session_mapping.items()
        },
    )


class TelemetryPurgeRequest(BaseModel):
    confirm: str


@telemetry_router.post(
    "/admin/purge",
    summary="Truncate telemetry events/sessions/facts for a keep-all resync.",
)
async def purge_telemetry_substrate(
    body: TelemetryPurgeRequest,
    request: Request,
) -> dict[str, str]:
    _user_id(request)
    _require_admin(request)
    if body.confirm != "PURGE_TELEMETRY":
        raise HTTPException(400, "confirm must be PURGE_TELEMETRY")
    events_repo = _events_repo(request)
    await events_repo.purge_substrate()
    log.warning("telemetry.substrate.purged", actor=_user_id(request))
    return {"status": "purged"}


@telemetry_read_router.get(
    "/sessions",
    response_model=SessionListResponse,
    summary="List the authenticated user's telemetry sessions, newest activity first.",
)
async def list_sessions(
    request: Request,
    response: Response,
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
    view: _SessionViewParam = "full",
    limit: int = Query(default=50, ge=1, le=MAX_SESSIONS_LIMIT),
) -> SessionListResponse:
    started_at = perf_counter()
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
        view=view,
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

    if view == "summary":
        sessions = [_row_to_session_summary(r) for r in page]
    else:
        # Build the canonical-repo registry index ONCE per request and enrich
        # every full row from it. Summary projection intentionally skips this
        # work to preserve the compact payload path.
        index = await _build_repo_registry_index(request)
        sessions = [_row_to_session(r, index) for r in page]

    body = SessionListResponse(
        sessions=sessions,
        next_cursor=next_cursor,
    )
    _set_route_metrics_headers(
        response,
        body,
        started_at=started_at,
        row_count=len(page),
        projection_mode=f"sessions:{view}",
        cursor_present=next_cursor is not None,
    )
    return body


@telemetry_read_router.get(
    "/sessions/search",
    response_model=SessionMessageSearchResponse,
    summary="Search user/assistant message text across the caller's sessions.",
    description=(
        "Matches first_prompt_preview first (all-time). Later user/assistant "
        "message bodies from the last ``days`` days (default 90) are scanned "
        "only when preview hits do not fill the page. Tool calls are out of "
        "scope. Body scan is statement-timeout-bounded; ``body_scan`` is "
        "``timed_out`` when that scan is aborted."
    ),
)
async def search_session_messages(
    request: Request,
    response: Response,
    q: str = Query(default="", max_length=200),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=MAX_SESSIONS_LIMIT),
    days: int = Query(default=90, ge=1, le=365),
) -> SessionMessageSearchResponse:
    started_at = perf_counter()
    user_id = _user_id(request)
    events_repo = _events_repo(request)

    before_lea: datetime | None = None
    before_id: str | None = None
    if cursor:
        before_lea, before_id = _decode_cursor(cursor)

    from neura.db.repositories.telemetry_repo import (
        MESSAGE_SEARCH_BODY_DAYS_MAX,
        unpack_message_search,
    )

    found = unpack_message_search(
        await events_repo.search_messages_for_user(
            user_id=user_id,
            query=q,
            before_last_event_at=before_lea,
            before_id=before_id,
            since=datetime.now(UTC) - timedelta(days=min(days, MESSAGE_SEARCH_BODY_DAYS_MAX)),
            limit=limit + 1,
        )
    )
    rows = found.rows
    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor: str | None = None
    if has_more and page:
        last = page[-1]
        next_cursor = _encode_cursor(
            last_event_at=last.get("last_event_at"),
            row_id=str(last["id"]),
        )
    body = SessionMessageSearchResponse(
        hits=[_row_to_message_search_hit(r) for r in page],
        next_cursor=next_cursor,
        body_scan=found.body_scan,
    )
    _set_route_metrics_headers(
        response,
        body,
        started_at=started_at,
        row_count=len(page),
        projection_mode="sessions:message_search",
        cursor_present=next_cursor is not None,
    )
    return body


@telemetry_read_router.get(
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
    grouped under the ``__none__`` sentinel so the landing page can link
    users to the same ``/sessions?repo_key=__none__`` filtered view.
    """
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)
    rows = await sessions_repo.list_repos_for_user(user_id=user_id)

    # Build the canonical-repo registry index ONCE, then enrich each
    # rollup entry with the matched ``owner/repo`` (or the ambiguous /
    # unmatched flags). Resilient: an empty index leaves every entry
    # unmatched — the read never 5xxs on a missing GitHub App.
    index = await _build_repo_registry_index(request)

    def _enrich(row: dict[str, Any]) -> RepoSummary:
        m = match(row["repo_key"], index)
        return RepoSummary(
            repo_key=row["repo_key"],
            session_count=int(row["session_count"]),
            last_event_at=row.get("last_event_at"),
            tools=list(row.get("tools") or []),
            repo_full_name=m.repo_full_name,
            repo_owner=m.repo_owner,
            matched=m.matched,
            ambiguous=m.ambiguous,
            # Absent key → True, matching the model default: a row
            # without the column came from a source that only knows
            # about primary repos.
            is_primary=bool(row.get("is_primary", True)),
        )

    return RepoListResponse(repos=[_enrich(row) for row in rows])


@telemetry_read_router.get(
    "/sessions/{session_id}",
    response_model=SessionRow,
    summary="Fetch one authenticated user's telemetry session by id.",
)
async def get_session(
    request: Request,
    session_id: str,
) -> SessionRow:
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)
    session_row = await sessions_repo.get_for_user(session_id=session_id, user_id=user_id)
    if not session_row:
        raise HTTPException(404, "Session not found")
    return _row_to_session(session_row, include_resume=True)


@telemetry_read_router.get(
    "/sessions/{session_id}/tree",
    response_model=SessionTreeResponse,
    summary="Ancestor chain and children for one session.",
)
async def get_session_tree(
    request: Request,
    session_id: str,
) -> SessionTreeResponse:
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)
    session_row = await sessions_repo.get_for_user(session_id=session_id, user_id=user_id)
    if not session_row:
        raise HTTPException(404, "Session not found")

    ancestors: list[SessionTreeNode] = []
    seen: set[str] = {str(session_row["id"])}
    current = session_row
    for _ in range(8):
        parent_ext = current.get("parent_external_id")
        if not parent_ext:
            break
        parent = await sessions_repo.get_by_external(
            user_id=user_id,
            tool=current["tool"],
            external_session_id=parent_ext,
        )
        if not parent or str(parent["id"]) in seen:
            break
        seen.add(str(parent["id"]))
        ancestors.append(SessionTreeNode(session=_row_to_session(parent)))
        current = parent
    ancestors.reverse()

    children_rows = await sessions_repo.list_children(
        user_id=user_id,
        tool=session_row["tool"],
        parent_external_id=session_row["external_session_id"],
    )
    children = [
        SessionTreeNode(
            session=_row_to_session(row),
            rel=row.get("kind"),
        )
        for row in children_rows
        if str(row["id"]) not in seen
    ]
    return SessionTreeResponse(
        session=_row_to_session(session_row),
        ancestors=ancestors,
        children=children,
    )


@telemetry_read_router.get(
    "/sessions/{session_id}/files",
    response_model=FileHotspotResponse,
    summary="Most-touched files in one session.",
)
async def list_session_files(
    request: Request,
    session_id: str,
    limit: int = Query(default=24, ge=1, le=100),
) -> FileHotspotResponse:
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)
    session_row = await sessions_repo.get_for_user(session_id=session_id, user_id=user_id)
    if not session_row:
        raise HTTPException(404, "Session not found")
    rows = await sessions_repo.list_file_hotspots(
        session_id=session_id, user_id=user_id, limit=limit
    )
    return FileHotspotResponse(
        files=[
            FileHotspotRow(
                path_rel=row["path_rel"],
                access=row["access"],
                n=int(row["n"]),
                last_at=row.get("last_at"),
                lines_added=int(row.get("lines_added") or 0),
                lines_removed=int(row.get("lines_removed") or 0),
            )
            for row in rows
        ]
    )


def _memory_row(row: dict[str, Any], *, include_provider: bool = False) -> MemoryFileRow:
    return MemoryFileRow(
        locator=str(row.get("locator") or ""),
        role=row.get("role"),
        scope=row.get("scope"),
        project_key=row.get("project_key"),
        action=row.get("action"),
        via=row.get("via"),
        on_path=row.get("on_path"),
        bytes=int(row["bytes"]) if row.get("bytes") is not None else None,
        lines=int(row["lines"]) if row.get("lines") is not None else None,
        sha256=row.get("sha256"),
        content=row.get("content"),
        occurred_at=row.get("occurred_at"),
        path_abs=row.get("path_abs"),
        provider=row.get("provider") if include_provider else None,
    )


@telemetry_read_router.get(
    "/sessions/{session_id}/memory",
    response_model=MemoryFileListResponse,
    summary="Harness memory files on this agent's path.",
)
async def list_session_memory(
    request: Request,
    session_id: str,
    limit: int = Query(default=80, ge=1, le=200),
) -> MemoryFileListResponse:
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)
    session_row = await sessions_repo.get_for_user(session_id=session_id, user_id=user_id)
    if not session_row:
        raise HTTPException(404, "Session not found")
    rows = await sessions_repo.list_session_memory(
        session_id=session_id,
        user_id=user_id,
        provider=str(session_row.get("tool") or ""),
        cwd=session_row.get("cwd"),
        repo_name=session_row.get("repo_name"),
        limit=limit,
    )
    return MemoryFileListResponse(files=[_memory_row(row) for row in rows])


@telemetry_read_router.get(
    "/memory",
    response_model=MemoryFileListResponse,
    summary="Latest snapshot of each harness memory file for audit.",
)
async def list_memory_files(
    request: Request,
    tool: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
) -> MemoryFileListResponse:
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)
    rows = await sessions_repo.list_memory_files(user_id=user_id, provider=tool, limit=limit)
    return MemoryFileListResponse(files=[_memory_row(row, include_provider=True) for row in rows])


def _space_payload(rows: list[dict[str, Any]]) -> SpaceResponse:
    return SpaceResponse.model_validate(build_space(touches_from_rows(rows)))


@telemetry_read_router.get(
    "/sessions/{session_id}/space",
    response_model=SpaceResponse,
    summary="Burst-weighted code + memory trees for one session.",
)
async def get_session_space(request: Request, session_id: str) -> SpaceResponse:
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)
    session_row = await sessions_repo.get_for_user(session_id=session_id, user_id=user_id)
    if not session_row:
        raise HTTPException(404, "Session not found")
    rows = await sessions_repo.list_space_touches(user_id=user_id, session_id=session_id)
    return _space_payload(rows)


@telemetry_read_router.get(
    "/repos/{repo_key}/space",
    response_model=SpaceResponse,
    summary="Burst-weighted code + memory trees across a repo.",
)
async def get_repo_space(request: Request, repo_key: str) -> SpaceResponse:
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)
    key = repo_key.strip()
    if not key or key in {"__none__", "unattributed"}:
        return _space_payload([])
    rows = await sessions_repo.list_space_touches(user_id=user_id, repo_name=key)
    return _space_payload(rows)


@telemetry_read_router.get(
    "/sessions/{session_id}/events",
    response_model=EventListResponse,
    summary="Paginated event stream for one session (seq ASC).",
)
async def list_session_events(
    request: Request,
    response: Response,
    session_id: str,
    after_seq: int = Query(default=-1, ge=-1),
    event_type: str | None = Query(default=None),
    tool_class: _ToolClassParam = None,
    speaker: _SpeakerParam = None,
    payload_mode: Literal["summary", "full"] = Query(default="full"),
    limit: int = Query(default=200, ge=1, le=MAX_EVENTS_LIMIT),
) -> EventListResponse:
    started_at = perf_counter()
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
        event_type=event_type,
        tool_class=tool_class,
        speaker=speaker,
        # Over-fetch one to detect more.
        limit=limit + 1,
    )

    has_more = len(rows) > limit
    page = rows[:limit]
    next_after_seq: int | None = None
    if has_more and page:
        next_after_seq = int(page[-1]["seq"])

    # Rewind classification (Project 031). Claude-only: it is the only
    # tool whose transcript threads by ``parentUuid``. A lineage failure
    # must never 5xx the event list (ADR-0023 Decision 3 failure
    # contract), so this degrades to "unavailable" / all-active.
    branching = "unavailable"
    branch_version = ""
    branch_classified_at = 0.0
    branch_by_seq: dict[int, str] = {}
    fork_id_by_seq: dict[int, str] = {}
    forks: list[ForkSummary] = []
    if session_row.get("tool") == "claude":
        try:
            classification = await _cached_branch_classification(events_repo, session_id)
            branching = classification.status
            branch_version = classification.version
            branch_classified_at = classification.classified_at
            branch_by_seq = classification.branch_by_seq
            fork_id_by_seq = classification.fork_id_by_seq
            forks = [ForkSummary(**asdict(f)) for f in classification.forks]
        except Exception:
            log.warning("telemetry.branching.failed", session_id=session_id, exc_info=True)
            branching = "unavailable"
            branch_version = ""
            branch_classified_at = 0.0
            branch_by_seq = {}
            fork_id_by_seq = {}
            forks = []

    body = EventListResponse(
        events=[
            _row_to_event(
                r,
                payload_mode=payload_mode,
                branch=branch_by_seq.get(int(r["seq"]), "active"),  # type: ignore[arg-type]
                fork_id=fork_id_by_seq.get(int(r["seq"])),
            )
            for r in page
        ],
        next_after_seq=next_after_seq,
        forks=forks,
        branching=branching,
        branch_version=branch_version,
        branch_classified_at=branch_classified_at,
    )
    _set_route_metrics_headers(
        response,
        body,
        started_at=started_at,
        row_count=len(page),
        projection_mode=f"events:{payload_mode}",
        cursor_present=next_after_seq is not None,
    )
    return body


@telemetry_read_router.get(
    "/sessions/{session_id}/branches",
    response_model=SessionBranchMapResponse,
    summary="Whole-session rewind classification (sparse abandoned-seq map).",
    description=(
        "The seq → classification map for the WHOLE session, not one "
        "page. ``abandoned`` is sparse and seq ASC: every seq not "
        "listed is active. The reader calls this when the "
        "``branch_version`` on a fresh event page differs from the one "
        "its retained pages were stamped with, and re-stamps those "
        "pages in place instead of reloading the session. Self-scoped: "
        "404 for a session the caller does not own, and there is no "
        "parameter for reading another user's session."
    ),
)
async def get_session_branches(
    request: Request,
    response: Response,
    session_id: str,
) -> SessionBranchMapResponse:
    started_at = perf_counter()
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)
    events_repo = _events_repo(request)

    # 404-if-not-owned, BEFORE the cache is consulted: ``_cached_branch_
    # classification`` is keyed by session_id alone, so this check is
    # the only thing standing between it and a cross-user read.
    session_row = await sessions_repo.get_for_user(session_id=session_id, user_id=user_id)
    if not session_row:
        raise HTTPException(404, "Session not found")

    branching = "unavailable"
    branch_version = ""
    branch_classified_at = 0.0
    forks: list[ForkSummary] = []
    abandoned: list[AbandonedSeq] = []
    truncated = False
    # Claude-only and never-5xx, exactly as on the events route
    # (ADR-0023 Decision 3 failure contract).
    if session_row.get("tool") == "claude":
        try:
            classification = await _cached_branch_classification(events_repo, session_id)
            branching = classification.status
            branch_version = classification.version
            branch_classified_at = classification.classified_at
            forks = [ForkSummary(**asdict(f)) for f in classification.forks]
            seqs = sorted(classification.branch_by_seq)
            truncated = len(seqs) > _MAX_BRANCH_MAP_SEQS
            abandoned = [
                AbandonedSeq(seq=seq, fork_id=classification.fork_id_by_seq.get(seq))
                for seq in seqs[:_MAX_BRANCH_MAP_SEQS]
            ]
        except Exception:
            log.warning("telemetry.branching.failed", session_id=session_id, exc_info=True)
            branching = "unavailable"
            branch_version = ""
            branch_classified_at = 0.0
            forks = []
            abandoned = []
            truncated = False

    body = SessionBranchMapResponse(
        branching=branching,
        branch_version=branch_version,
        branch_classified_at=branch_classified_at,
        forks=forks,
        abandoned=abandoned,
        truncated=truncated,
    )
    _set_route_metrics_headers(
        response,
        body,
        started_at=started_at,
        row_count=len(abandoned),
        projection_mode="branches",
        cursor_present=False,
    )
    return body


@telemetry_read_router.get(
    "/sessions/{session_id}/search",
    response_model=SessionEventSearchResponse,
    summary="Search one session's event payloads server-side (seq ASC).",
    description=(
        "Substring match over the whole serialized event payload — the "
        "same thing the reader's Cmd-F does client-side, except it runs "
        "over the untruncated payload instead of the events already "
        "loaded in the browser. Keyset-paginated on ``seq`` via "
        "``after_seq``. Queries shorter than 2 characters short-circuit "
        'with ``scan="skipped"``; a statement-timeout abort surfaces as '
        '``scan="timed_out"`` rather than a 5xx.'
    ),
)
async def search_session_events(
    request: Request,
    response: Response,
    session_id: str,
    q: str = Query(default="", max_length=200),
    after_seq: int = Query(default=-1, ge=-1),
    limit: int = Query(default=50, ge=1, le=200),
) -> SessionEventSearchResponse:
    started_at = perf_counter()
    user_id = _user_id(request)
    sessions_repo = _sessions_repo(request)
    events_repo = _events_repo(request)

    # 404-if-not-owned, before any search work: reads here are strictly
    # self-scoped — there is no user_id parameter and no admin branch.
    session_row = await sessions_repo.get_for_user(session_id=session_id, user_id=user_id)
    if not session_row:
        raise HTTPException(404, "Session not found")

    found = await events_repo.search_in_session(
        session_id=session_id,
        query=q,
        after_seq=after_seq,
        # Over-fetch one to detect more.
        limit=limit + 1,
    )
    rows = found.rows
    has_more = len(rows) > limit
    page = rows[:limit]
    next_after_seq: int | None = None
    if has_more and page:
        next_after_seq = int(page[-1]["seq"])

    body = SessionEventSearchResponse(
        hits=[
            SessionEventSearchHit(
                event_id=str(r["id"]),
                seq=int(r["seq"]),
                type=str(r["type"]),
                occurred_at=r.get("occurred_at"),
                snippet=str(r.get("snippet") or ""),
                snippet_offset=int(r.get("snippet_offset", -1)),
                match_length=int(r.get("match_length", 0) or 0),
            )
            for r in page
        ],
        next_after_seq=next_after_seq,
        scan=found.scan,
    )
    _set_route_metrics_headers(
        response,
        body,
        started_at=started_at,
        row_count=len(page),
        projection_mode="events:search",
        cursor_present=next_after_seq is not None,
    )
    return body


# ---------------------------------------------------------------------------
# /agg/* — continuous-aggregate read endpoints (NEURA-649)
# ---------------------------------------------------------------------------
#
# Five endpoints over the five CAGGs created by migration 005. All share
# the same query-parameter envelope (bucket / from / to / scope /
# user_id / repo_name / group_by / limit) — see
# ``schemas/telemetry_agg.py`` for the model and the dimension/metric
# column contract per CAGG.
#
# Auth model is the same as the other ``/api/telemetry/*`` routes — the
# user must have a per-user identity (per-user API token directly or a
# shared-token + proxy-signed ``X-User-Id`` header).
#
# Scope model: ``scope`` (self / user / org, default ``self``) plus
# ``user_id`` decide whose rows come back, resolved by
# ``_resolve_read_scope``. Omitting ``scope`` keeps the historical
# behaviour — rows scoped to the authenticated user. Reading anybody
# else's rows (``scope=user`` with a different ``user_id``) or
# everybody's (``scope=org``) requires an org-admin role read from
# ``users.role`` server-side via ``_is_org_admin``; the unsigned
# ``X-User-Role`` header is not trusted. A cross-user request without
# the role is a 403, never a silent downgrade to the caller's own rows
# wearing the other user's label.
#
# Default time window: last 7 days. Matches the dashboard's default
# view and keeps the worst-case row count bounded.
#
# kind → CAGG mapping. The route handler maps ``/agg/<kind>`` to the
# matching ``CaggKind`` literal and passes it through to the repo. The
# repo enforces the (kind, group_by) compatibility check before
# building the SQL.

# Default window: last 7 days. Anchored at "now" at request time
# (computed inside the handler so test clocks can drive it via
# freezegun).
_DEFAULT_LOOKBACK = timedelta(days=7)


# Per-endpoint Query-parameter type aliases. We bind the FastAPI
# ``Query(...)`` metadata onto each parameter via ``Annotated`` so
# Ruff's B008 (function-call-in-default) stays happy on the
# ``Literal`` / ``datetime`` annotations — the older
# ``= Query(default=...)`` style works for ``str | None`` / ``int``
# but trips B008 for non-basic types. Five endpoints share the same
# six parameters, so naming the aliases once keeps the signatures
# readable.
_BucketParam = Annotated[BucketGrain, Query()]
_FromParam = Annotated[datetime | None, Query(alias="from")]
_ToParam = Annotated[datetime | None, Query()]
_UserIdParam = Annotated[str | None, Query()]
_ScopeParam = Annotated[ReadScope, Query()]
_RepoNameParam = Annotated[str | None, Query()]
_GroupByParam = Annotated[GroupByKey | None, Query()]
_LimitParam = Annotated[int, Query(ge=1, le=10000)]


def _resolve_window(from_: datetime | None, to: datetime | None) -> tuple[datetime, datetime]:
    """Resolve the (from, to) window with the default-7d-back rule.

    Edge cases:
    * Both unset → ``(now - 7d, now)``.
    * ``to`` unset → ``(from_, now)``.
    * ``from_`` unset → ``(to - 7d, to)``.
    * Both set → pass through.

    Raises ``HTTPException(400)`` if the resolved window has
    ``to <= from_`` — Timescale will happily run an empty-range query
    but the 400 surfaces the input mistake to the caller.
    """
    now = datetime.now(tz=UTC)
    if from_ is None and to is None:
        return (now - _DEFAULT_LOOKBACK, now)
    if to is None:
        # Use ``from_`` as the lower bound; cap upper at now.
        assert from_ is not None
        if from_.tzinfo is None:
            from_ = from_.replace(tzinfo=UTC)
        return (from_, now)
    if from_ is None:
        if to.tzinfo is None:
            to = to.replace(tzinfo=UTC)
        return (to - _DEFAULT_LOOKBACK, to)
    if from_.tzinfo is None:
        from_ = from_.replace(tzinfo=UTC)
    if to.tzinfo is None:
        to = to.replace(tzinfo=UTC)
    if to <= from_:
        raise HTTPException(400, "Query window 'to' must be > 'from'")
    return (from_, to)


def _build_agg_response(
    *,
    rows: list[dict[str, Any]],
    truncated: bool,
    spec_dimensions: tuple[str, ...],
    spec_metrics: tuple[str, ...],
    bucket: BucketGrain,
    from_: datetime,
    to: datetime,
    group_by: GroupByKey | None,
) -> AggResponse:
    """Project raw CAGG rows onto :class:`AggResponse`.

    ``truncated`` comes straight from the repo — it means the query
    hit ``limit`` and the oldest buckets were dropped. Passed through
    verbatim so the UI can say so rather than draw a short window as
    if it were the whole one.

    Split into dimensions vs. metrics using the repo's per-CAGG spec.
    When ``group_by=None`` we surface every natural dimension; when
    ``group_by='<key>'`` we surface only the matching dimension column;
    when ``group_by='none'`` the row carries no dimensions at all.
    """
    if group_by is None:
        projected_dims = spec_dimensions
    elif group_by == "none":
        projected_dims = ()
    else:
        # Map the API literal back to the column name. The repo's
        # ``_GROUP_BY_COLUMN`` table is the canonical mapping; we
        # inline-mirror it here to avoid coupling the route to the
        # repo's internal constant.
        _agg_key_to_col = {
            "user": "user_id",
            "repo": "repo_name",
            "tool": "tool_name_canonical",
            "skill": "skill_name",
            "model": "gen_ai_request_model",
        }
        projected_dims = (_agg_key_to_col[group_by],)

    out_rows: list[AggBucketRow] = []
    dim_keys: set[tuple[Any, ...]] = set()
    for row in rows:
        dimensions = {k: row.get(k) for k in projected_dims}
        metrics: dict[str, int | float] = {}
        for m in spec_metrics:
            v = row.get(m)
            # asyncpg returns SUM(bigint) as Decimal in some setups —
            # coerce to int when round-trippable, else float so the
            # JSON payload stays numeric instead of stringified.
            if v is None:
                metrics[m] = 0
            elif isinstance(v, int):
                metrics[m] = v
            else:
                try:
                    metrics[m] = int(v)
                except (TypeError, ValueError):
                    metrics[m] = float(v)
        out_rows.append(
            AggBucketRow(
                bucket=row["bucket"],
                dimensions=dimensions,
                metrics=metrics,
            )
        )
        dim_keys.add(tuple(sorted(dimensions.items())))

    return AggResponse(
        rows=out_rows,
        bucket=bucket,
        **{"from": from_},
        to=to,
        total_buckets=len({r.bucket for r in out_rows}),
        total_dimensions=len(dim_keys),
        truncated=truncated,
    )


async def _handle_agg(
    *,
    request: Request,
    kind: Literal["sessions", "tools", "skills", "tokens", "failures"],
    bucket: BucketGrain,
    from_: datetime | None,
    to: datetime | None,
    scope: str,
    user_id_filter: str | None,
    repo_name: str | None,
    group_by: GroupByKey | None,
    limit: int,
) -> AggResponse:
    """Shared handler for every ``/agg/<kind>`` route.

    Resolves the read scope, resolves the time window, asks the repo
    for the rows, projects them onto the envelope.

    ``scope`` + ``user_id_filter`` are the query-string ``scope`` /
    ``user_id`` parameters, handed to :func:`_resolve_read_scope`,
    which returns the effective user filter (or ``None`` for an
    admin-approved org-wide read) and raises 400/403 otherwise. The
    default ``scope="self"`` reproduces the historical behaviour:
    rows scoped to the authenticated user.
    """
    # Scope first so a missing identity still 401s ahead of the 503
    # for an unwired substrate, matching the pre-scope ordering.
    scoped_user_id = await _resolve_read_scope(
        request,
        scope=scope,
        user_id_filter=user_id_filter,
    )
    repo = _agg_repo(request)

    # 422 on a group_by that doesn't match the CAGG's dimension set.
    if not repo.kind_supports_group_by(kind, group_by):
        raise HTTPException(
            422,
            f"group_by={group_by!r} is not supported for kind={kind!r}",
        )

    resolved_from, resolved_to = _resolve_window(from_, to)
    spec = repo.spec(kind)
    rows, truncated = await repo.query(
        kind=kind,
        bucket=bucket,
        from_=resolved_from,
        to=resolved_to,
        user_id=scoped_user_id,
        repo_name=repo_name,
        group_by=group_by,
        limit=limit,
    )
    return _build_agg_response(
        rows=rows,
        truncated=truncated,
        spec_dimensions=spec.dimensions,
        spec_metrics=spec.metrics,
        bucket=bucket,
        from_=resolved_from,
        to=resolved_to,
        group_by=group_by,
    )


@telemetry_read_router.get(
    "/agg/sessions",
    response_model=AggResponse,
    summary="Continuous-aggregate sessions rollup (NEURA-649).",
)
async def agg_sessions(
    request: Request,
    bucket: _BucketParam = "day",
    from_: _FromParam = None,
    to: _ToParam = None,
    scope: _ScopeParam = "self",
    user_id: _UserIdParam = None,
    repo_name: _RepoNameParam = None,
    group_by: _GroupByParam = None,
    limit: _LimitParam = 1000,
) -> AggResponse:
    return await _handle_agg(
        request=request,
        kind="sessions",
        bucket=bucket,
        from_=from_,
        to=to,
        scope=scope,
        user_id_filter=user_id,
        repo_name=repo_name,
        group_by=group_by,
        limit=limit,
    )


@telemetry_read_router.get(
    "/agg/tools",
    response_model=AggResponse,
    summary="Continuous-aggregate per-tool rollup (NEURA-649).",
)
async def agg_tools(
    request: Request,
    bucket: _BucketParam = "day",
    from_: _FromParam = None,
    to: _ToParam = None,
    scope: _ScopeParam = "self",
    user_id: _UserIdParam = None,
    repo_name: _RepoNameParam = None,
    group_by: _GroupByParam = None,
    limit: _LimitParam = 1000,
) -> AggResponse:
    return await _handle_agg(
        request=request,
        kind="tools",
        bucket=bucket,
        from_=from_,
        to=to,
        scope=scope,
        user_id_filter=user_id,
        repo_name=repo_name,
        group_by=group_by,
        limit=limit,
    )


@telemetry_read_router.get(
    "/agg/skills",
    response_model=AggResponse,
    summary="Continuous-aggregate per-skill rollup (NEURA-649).",
)
async def agg_skills(
    request: Request,
    bucket: _BucketParam = "day",
    from_: _FromParam = None,
    to: _ToParam = None,
    scope: _ScopeParam = "self",
    user_id: _UserIdParam = None,
    repo_name: _RepoNameParam = None,
    group_by: _GroupByParam = None,
    limit: _LimitParam = 1000,
) -> AggResponse:
    return await _handle_agg(
        request=request,
        kind="skills",
        bucket=bucket,
        from_=from_,
        to=to,
        scope=scope,
        user_id_filter=user_id,
        repo_name=repo_name,
        group_by=group_by,
        limit=limit,
    )


@telemetry_read_router.get(
    "/agg/tokens",
    response_model=AggResponse,
    summary="Continuous-aggregate token-spend rollup (NEURA-649).",
)
async def agg_tokens(
    request: Request,
    bucket: _BucketParam = "day",
    from_: _FromParam = None,
    to: _ToParam = None,
    scope: _ScopeParam = "self",
    user_id: _UserIdParam = None,
    repo_name: _RepoNameParam = None,
    group_by: _GroupByParam = None,
    limit: _LimitParam = 1000,
) -> AggResponse:
    return await _handle_agg(
        request=request,
        kind="tokens",
        bucket=bucket,
        from_=from_,
        to=to,
        scope=scope,
        user_id_filter=user_id,
        repo_name=repo_name,
        group_by=group_by,
        limit=limit,
    )


@telemetry_read_router.get(
    "/agg/failures",
    response_model=AggResponse,
    summary="Continuous-aggregate failures rollup (NEURA-649).",
)
async def agg_failures(
    request: Request,
    bucket: _BucketParam = "day",
    from_: _FromParam = None,
    to: _ToParam = None,
    scope: _ScopeParam = "self",
    user_id: _UserIdParam = None,
    repo_name: _RepoNameParam = None,
    group_by: _GroupByParam = None,
    limit: _LimitParam = 1000,
) -> AggResponse:
    return await _handle_agg(
        request=request,
        kind="failures",
        bucket=bucket,
        from_=from_,
        to=to,
        scope=scope,
        user_id_filter=user_id,
        repo_name=repo_name,
        group_by=group_by,
        limit=limit,
    )


# ---------------------------------------------------------------------------
# /parallelism + /transitions* — Phase 5 read endpoints (NEURA-651)
# ---------------------------------------------------------------------------
#
# Three GET endpoints over the NEURA-651 fact tables. Auth model mirrors
# the /agg/* family — per-user identity required — and so does the
# scope model:
#
# * ``/parallelism`` and ``/transitions/aggregated`` take the same
#   ``scope`` (self / user / org, default ``self``) + ``user_id`` pair
#   and route it through ``_resolve_read_scope``. Default behaviour is
#   unchanged: the authenticated user's rows. Reading another user's
#   rows or the whole org needs an org-admin role resolved from
#   ``users.role`` server-side (``_is_org_admin``), not from the
#   unsigned ``X-User-Role`` header. Without it: 403, never a silent
#   fall back to the caller's own rows under someone else's label.
# * ``/transitions`` stays session-scoped rather than user-scoped: the
#   ownership check (does the authenticated user own the session?) is
#   enforced via the parallelism repo's ``get_session_owner`` lookup,
#   404 on not-owned so we don't leak session existence. No ``scope``
#   parameter here — a session belongs to exactly one user, so
#   "org-wide" has no meaning for it.
#
# Read bounds. The per-user predicate used to be the only thing
# bounding these two reads — worst case, one employee's history.
# ``scope=org`` removes it, so each grew a bound of its own: a default
# trailing-30d window when the caller gives neither bound
# (``_resolve_day_window`` / ``_resolve_transitions_window``) and a
# ``limit`` (default 1000) that reaches the SQL as a real ``LIMIT``.
# Both apply on the batch path too — batching is not a way around
# them.


_OptionalUserIdParam = Annotated[str | None, Query()]
_FromDayParam = Annotated[date | None, Query(alias="from")]
_ToDayParam = Annotated[date | None, Query(alias="to")]
_FromNodeParam = Annotated[str | None, Query()]
_ToNodeParam = Annotated[str | None, Query()]
_TransitionsLimitParam = Annotated[int, Query(ge=1, le=10000)]
_ParallelismLimitParam = Annotated[int, Query(ge=1, le=10000)]

# Default day window for ``/parallelism`` and default time window for
# ``/transitions/aggregated`` when the caller supplies neither bound.
#
# Both queries used to be bounded by their mandatory ``user_id``
# predicate — worst case, one employee's history. ``scope=org`` drops
# that predicate, so without a window the parallelism read degenerates
# to "every (user, day) ever" and the transitions read to an
# unfiltered ``fact_transitions ⋈ fact_events`` scan (its LIMIT caps
# the output rows, not the scan). 30 days is wider than the
# dashboard's own default window, so no existing UI call changes
# shape; it only bounds the caller who asks for nothing.
_DEFAULT_UNBOUNDED_LOOKBACK_DAYS = 30


def _resolve_day_window(
    from_day: date | None,
    to_day: date | None,
) -> tuple[date | None, date | None]:
    """Backfill a missing lower bound on a day-grain range.

    Mirrors :func:`_resolve_window`'s shape at day precision:

    * Both unset → ``(today - 30d, today)``.
    * ``to`` unset → pass through; bounded below is bound enough.
    * ``from`` unset → ``(to - 30d, to)``.

    No 400 on an inverted range here — ``list_parallelism`` builds a
    closed ``day >= %s AND day <= %s``, which simply returns nothing.
    """
    if from_day is None and to_day is None:
        today = datetime.now(tz=UTC).date()
        return (today - timedelta(days=_DEFAULT_UNBOUNDED_LOOKBACK_DAYS), today)
    if from_day is None:
        assert to_day is not None
        return (to_day - timedelta(days=_DEFAULT_UNBOUNDED_LOOKBACK_DAYS), to_day)
    return (from_day, to_day)


def _resolve_transitions_window(
    from_: datetime | None,
    to: datetime | None,
) -> tuple[datetime | None, datetime | None]:
    """Normalise + bound the ``/transitions/aggregated`` time window.

    Naive datetimes are stamped UTC (the columns are ``timestamptz``).
    An entirely unbounded ask is given the same trailing-30d floor
    ``/parallelism`` gets, so the org-wide JOIN is always time-boxed.
    A caller who supplies either bound is trusted with the other.
    """
    if from_ is not None and from_.tzinfo is None:
        from_ = from_.replace(tzinfo=UTC)
    if to is not None and to.tzinfo is None:
        to = to.replace(tzinfo=UTC)
    if from_ is None and to is None:
        now = datetime.now(tz=UTC)
        return (now - timedelta(days=_DEFAULT_UNBOUNDED_LOOKBACK_DAYS), now)
    if from_ is not None and to is not None and to <= from_:
        raise HTTPException(400, "Query window 'to' must be > 'from'")
    return (from_, to)


@telemetry_read_router.get(
    "/parallelism",
    response_model=ParallelismListResponse,
    summary="Per-user-per-day session-overlap rollup (NEURA-651).",
)
async def list_parallelism(
    request: Request,
    scope: _ScopeParam = "self",
    user_id: _OptionalUserIdParam = None,
    from_: _FromDayParam = None,
    to: _ToDayParam = None,
    limit: _ParallelismLimitParam = 1000,
) -> ParallelismListResponse:
    """Per-(user, day) overlap rollup, newest day first.

    Bounded on both axes, because ``scope=org`` removes the user
    predicate that used to be the only bound: ``from``/``to`` default
    to a trailing 30-day window when neither is given
    (:func:`_resolve_day_window`) and ``limit`` caps the row count at
    1000 by default. Ordering is ``day DESC``, so a truncated read
    keeps the newest days — and says so via ``truncated`` rather than
    letting a capped window pass for the whole one.
    """
    scoped_user_id = await _resolve_read_scope(
        request,
        scope=scope,
        user_id_filter=user_id,
    )
    from_day, to_day = _resolve_day_window(from_, to)
    repo = _parallelism_repo(request)
    rows, truncated = await repo.list_parallelism(
        user_id=scoped_user_id,
        from_day=from_day,
        to_day=to_day,
        limit=limit,
    )
    return ParallelismListResponse(
        truncated=truncated,
        rows=[
            ParallelismRow(
                user_id=row["user_id"],
                day=row["day"],
                peak_concurrent_sessions=int(row["peak_concurrent_sessions"]),
                total_overlap_minutes=int(row["total_overlap_minutes"]),
                longest_overlap_minutes=int(row["longest_overlap_minutes"]),
                sessions_with_overlap=int(row["sessions_with_overlap"]),
                sessions_total=int(row["sessions_total"]),
                computed_at=row["computed_at"],
            )
            for row in rows
        ],
    )


@telemetry_read_router.get(
    "/transitions",
    response_model=TransitionListResponse,
    summary="Per-session adjacent-event transitions, ordered by time (NEURA-651).",
)
async def list_transitions(
    request: Request,
    session_id: Annotated[str, Query(min_length=1)],
) -> TransitionListResponse:
    auth_user_id = _user_id(request)
    repo = _parallelism_repo(request)

    # 404 on not-owned: don't leak existence of other users' sessions.
    owner = await repo.get_session_owner(session_id)
    if owner is None or owner != auth_user_id:
        raise HTTPException(404, "Session not found")

    rows = await repo.list_transitions_for_session(session_id=session_id)
    return TransitionListResponse(
        rows=[
            TransitionRow(
                session_id=str(row["session_id"]),
                from_event_id=str(row["from_event_id"]),
                to_event_id=str(row["to_event_id"]),
                from_node_type=row["from_node_type"],
                from_node=row["from_node"],
                to_node_type=row["to_node_type"],
                to_node=row["to_node"],
                gap_seconds=int(row["gap_seconds"]),
                is_identical_repeat=bool(row["is_identical_repeat"]),
                occurred_at=row["occurred_at"],
            )
            for row in rows
        ]
    )


@telemetry_read_router.get(
    "/transitions/aggregated",
    response_model=AggregatedTransitionListResponse,
    summary="Markov-style rollup of (from_node, to_node) edges (NEURA-651).",
)
async def aggregate_transitions(
    request: Request,
    from_node: _FromNodeParam = None,
    to_node: _ToNodeParam = None,
    from_: _FromParam = None,
    to: _ToParam = None,
    scope: _ScopeParam = "self",
    user_id: _OptionalUserIdParam = None,
    limit: _TransitionsLimitParam = 1000,
) -> AggregatedTransitionListResponse:
    scoped_user_id = await _resolve_read_scope(
        request,
        scope=scope,
        user_id_filter=user_id,
    )
    repo = _parallelism_repo(request)

    # UTC-stamp naive bounds, and floor a fully-open window so the
    # org-wide transitions ⋈ events JOIN is never unfiltered.
    from_, to = _resolve_transitions_window(from_, to)

    rows = await repo.aggregate_transitions(
        user_id=scoped_user_id,
        from_node=from_node,
        to_node=to_node,
        from_ts=from_,
        to_ts=to,
        limit=limit,
    )
    return AggregatedTransitionListResponse(
        rows=[
            AggregatedTransitionRow(
                from_node=row["from_node"],
                to_node=row["to_node"],
                count=int(row["count"]),
                mean_gap_seconds=float(row["mean_gap_seconds"] or 0.0),
                identical_repeat_count=int(row["identical_repeat_count"]),
            )
            for row in rows
        ]
    )


# ---------------------------------------------------------------------------
# /capabilities — what read scopes this caller may ask for
# ---------------------------------------------------------------------------
#
# The counterpart to ``_resolve_read_scope``: that helper *enforces*
# the scope rules, this endpoint *advertises* them, so the dashboard
# can hide an org-wide preset instead of requesting one and rendering
# a flat-zero ghost line off the 403.
#
# User-scoped (unlike ``/health`` below), so it needs a per-user
# identity — but it touches no telemetry data, only ``users.role``.
# It deliberately does not call ``_agg_repo``: the answer is the same
# whether or not ``TELEMETRY_DATABASE_URL`` is wired, and a 503 here
# would make the UI fall back to guessing again.


@telemetry_read_router.get(
    "/capabilities",
    response_model=TelemetryCapabilities,
    summary="Read scopes available to the authenticated caller.",
)
async def get_telemetry_capabilities(request: Request) -> TelemetryCapabilities:
    """Report the caller's telemetry read capabilities.

    ``is_admin`` comes from the same server-side ``users.role`` lookup
    that gates every cross-user read (:func:`_is_org_admin`), so a
    spoofed ``X-User-Role`` proxy header cannot flip it. Fails closed
    the same way: an unwired ``user_repo`` or a DB error answers
    ``is_admin=false`` rather than 500ing.
    """
    user_id = _user_id(request)
    admin = await _is_org_admin(request)
    return TelemetryCapabilities(user_id=user_id, is_admin=admin, can_read_org=admin)


# ---------------------------------------------------------------------------
# /health — substrate freshness probe (NEURA-653)
# ---------------------------------------------------------------------------
#
# Not user-scoped. Returns row counts, derivation lag, derivation gap,
# and per-CAGG lag in one round trip. Auth model is the shared
# ``API_AUTH_TOKEN`` (the router's ``api_auth_dependency`` already
# accepts that path); no per-user identity is required because the
# response carries no user-scoped data — only aggregate plumbing
# metrics. This makes the endpoint reachable from an external uptime
# monitor authenticated with the shared token alone.


@telemetry_read_router.get(
    "/health",
    response_model=TelemetryHealthResponse,
    summary="Substrate freshness snapshot — row counts, derivation lag, CAGG lag (NEURA-653).",
)
async def get_telemetry_health(request: Request) -> TelemetryHealthResponse:
    """Single-shot health probe for the analytics substrate.

    Returns the data an on-call engineer (or an external uptime
    monitor) needs to answer two questions at a glance:

    1. *Is the derivation pipeline keeping up?* ``derivation_lag_seconds``
       is ``now() - max(telemetry_fact_events.ingested_at)``. Under
       healthy load this stays under a few seconds; a value > 60s for
       longer than a minute is the on-call signal that
       :meth:`EventRepository._derive_and_insert_fact_events` is
       failing for every batch (taxonomy load, FK violation, etc.).

    2. *Are the continuous aggregates refreshing?* Each ``caggs.<name>.lag_minutes``
       is ``now() - max(bucket)``. Timescale's default refresh policy
       lags the latest bucket by one ``schedule_interval`` (30m in our
       config), so a healthy value is ~30-60 min for hourly CAGGs. A
       value monotonically growing past 90 minutes is the signal that
       a refresh policy has stalled.

    The ``derivation_gap_count`` is the trailing-24h count of raw
    events that don't yet have a paired fact row. A non-zero value is
    the cue to run ``scripts/backfill_fact_events.py`` (per ADR-0023
    Decision 3 — the raw insert always wins; derivation is
    recomputable).

    Returns 503 when the agg repo isn't wired (``TELEMETRY_DATABASE_URL``
    unset), mirroring the contract on every other ``/agg/*`` route.
    """
    repo = _agg_repo(request)
    snapshot = await repo.get_substrate_health()
    return TelemetryHealthResponse(
        events_count=snapshot["events_count"],
        fact_events_count=snapshot["fact_events_count"],
        fact_sessions_count=snapshot["fact_sessions_count"],
        fact_parallelism_count=snapshot["fact_parallelism_count"],
        fact_transitions_count=snapshot["fact_transitions_count"],
        derivation_lag_seconds=snapshot["derivation_lag_seconds"],
        derivation_gap_count=snapshot["derivation_gap_count"],
        last_fact_ingested_at=snapshot["last_fact_ingested_at"],
        caggs={
            name: TelemetryCaggHealth(
                latest_bucket=payload["latest_bucket"],
                lag_minutes=payload["lag_minutes"],
            )
            for name, payload in snapshot["caggs"].items()
        },
    )


# ---------------------------------------------------------------------------
# /agg/batch — fan-out endpoint (NEURA-655)
# ---------------------------------------------------------------------------
#
# One POST → up to MAX_BATCH_QUERIES sub-queries dispatched in parallel.
# Cuts a preset's fan-out from 5-7 sequential SWR hooks to one request
# round-trip while keeping the per-primitive hooks available for the
# composer's live-query path.
#
# Design:
#
# * Auth + per-user identity is resolved ONCE for the batch (the
#   user_id applies to every sub-query — no privilege escalation).
# * Each sub-query is dispatched via its primitive-specific handler;
#   we reuse the repo-layer entrypoints directly (``_handle_agg`` for
#   the five CAGGs, the parallelism repo methods for the three
#   NEURA-651 primitives). This avoids any HTTP self-call overhead and
#   keeps the existing GET handlers untouched.
# * ``asyncio.gather(..., return_exceptions=True)`` runs the
#   sub-queries concurrently; per-item exceptions are mapped onto
#   ``BatchAggResponseItem.error`` without crashing the batch.
# * The whole batch only fails (5xx) when the shared setup itself
#   fails — repo missing (503) or auth missing (401). Those raise
#   before the gather and surface as the canonical HTTPException.


# Map each batch primitive name to the dispatcher coroutine that runs
# the underlying read. Kept as a registry so adding a new primitive
# (Phase 6 stretch) is a one-line addition + the typed Literal in
# schemas/telemetry_agg.py.
async def _dispatch_agg_kind(
    *,
    request: Request,
    kind: Literal["sessions", "tools", "skills", "tokens", "failures"],
    params: dict[str, Any],
) -> AggResponse:
    """Run one /agg/<kind> sub-query at the batch layer.

    Reuses :func:`_handle_agg` so the route logic stays in one place.
    Parameter validation mirrors what FastAPI's Query-binding would do
    on the GET path: ``bucket`` defaults to ``day``, datetimes are
    coerced from ISO strings, ``limit`` falls back to 1000.

    Raises ``ValueError`` on unknown parameter names so the dispatcher
    can surface them as ``invalid_params`` rather than swallowing the
    typo silently. ``scope`` is validated here for the same reason —
    the GET path gets it free from FastAPI's ``Literal`` binding.
    ``_handle_agg`` then resolves (scope, user_id) exactly as it does
    for the GET route, so the batch layer widens nothing.
    """
    allowed = {"bucket", "from", "to", "scope", "user_id", "repo_name", "group_by", "limit"}
    extras = set(params) - allowed
    if extras:
        raise ValueError(f"Unknown params for {kind!r}: {sorted(extras)}")

    scope = params.get("scope", "self")
    if scope not in ("self", "user", "org"):
        raise ValueError(f"Invalid scope={scope!r}")

    bucket = params.get("bucket", "day")
    if bucket not in ("hour", "day", "week"):
        raise ValueError(f"Invalid bucket={bucket!r}")
    group_by = params.get("group_by")
    if group_by is not None and group_by not in (
        "user",
        "repo",
        "tool",
        "skill",
        "model",
        "none",
    ):
        raise ValueError(f"Invalid group_by={group_by!r}")
    limit = int(params.get("limit", 1000))
    if not (1 <= limit <= 10000):
        raise ValueError(f"Invalid limit={limit}")

    from_ = _parse_optional_dt(params.get("from"))
    to = _parse_optional_dt(params.get("to"))

    return await _handle_agg(
        request=request,
        kind=kind,
        bucket=bucket,
        from_=from_,
        to=to,
        scope=scope,
        user_id_filter=params.get("user_id"),
        repo_name=params.get("repo_name"),
        group_by=group_by,
        limit=limit,
    )


async def _dispatch_parallelism(
    *,
    request: Request,
    params: dict[str, Any],
) -> ParallelismListResponse:
    """Run one /parallelism sub-query at the batch layer.

    Same (scope, user_id) contract as the GET route — an unauthorised
    cross-user ask raises ``HTTPException(403)``, which
    ``_exception_to_batch_error`` turns into a per-item ``forbidden``
    slot while the rest of the batch still returns data.
    """
    allowed = {"scope", "user_id", "from", "to", "limit"}
    extras = set(params) - allowed
    if extras:
        raise ValueError(f"Unknown params for 'parallelism': {sorted(extras)}")

    scope = params.get("scope", "self")
    if scope not in ("self", "user", "org"):
        raise ValueError(f"Invalid scope={scope!r}")

    limit = int(params.get("limit", 1000))
    if not (1 <= limit <= 10000):
        raise ValueError(f"Invalid limit={limit}")

    scoped_user_id = await _resolve_read_scope(
        request,
        scope=scope,
        user_id_filter=params.get("user_id"),
    )

    # Same default window + row cap as the GET route; a 10-slot batch
    # of org-wide parallelism reads must not be a way around them.
    from_day, to_day = _resolve_day_window(
        _parse_optional_date(params.get("from")),
        _parse_optional_date(params.get("to")),
    )

    repo = _parallelism_repo(request)
    rows, truncated = await repo.list_parallelism(
        user_id=scoped_user_id,
        from_day=from_day,
        to_day=to_day,
        limit=limit,
    )
    return ParallelismListResponse(
        truncated=truncated,
        rows=[
            ParallelismRow(
                user_id=row["user_id"],
                day=row["day"],
                peak_concurrent_sessions=int(row["peak_concurrent_sessions"]),
                total_overlap_minutes=int(row["total_overlap_minutes"]),
                longest_overlap_minutes=int(row["longest_overlap_minutes"]),
                sessions_with_overlap=int(row["sessions_with_overlap"]),
                sessions_total=int(row["sessions_total"]),
                computed_at=row["computed_at"],
            )
            for row in rows
        ],
    )


async def _dispatch_transitions(
    *,
    request: Request,
    params: dict[str, Any],
) -> TransitionListResponse:
    """Run one /transitions sub-query at the batch layer."""
    allowed = {"session_id"}
    extras = set(params) - allowed
    if extras:
        raise ValueError(f"Unknown params for 'transitions': {sorted(extras)}")

    session_id = params.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("'transitions' requires a 'session_id' string")

    auth_user_id = _user_id(request)
    repo = _parallelism_repo(request)

    # 404 on not-owned: don't leak existence of other users' sessions.
    owner = await repo.get_session_owner(session_id)
    if owner is None or owner != auth_user_id:
        raise HTTPException(404, "Session not found")

    rows = await repo.list_transitions_for_session(session_id=session_id)
    return TransitionListResponse(
        rows=[
            TransitionRow(
                session_id=str(row["session_id"]),
                from_event_id=str(row["from_event_id"]),
                to_event_id=str(row["to_event_id"]),
                from_node_type=row["from_node_type"],
                from_node=row["from_node"],
                to_node_type=row["to_node_type"],
                to_node=row["to_node"],
                gap_seconds=int(row["gap_seconds"]),
                is_identical_repeat=bool(row["is_identical_repeat"]),
                occurred_at=row["occurred_at"],
            )
            for row in rows
        ]
    )


async def _dispatch_transitions_aggregated(
    *,
    request: Request,
    params: dict[str, Any],
) -> AggregatedTransitionListResponse:
    """Run one /transitions/aggregated sub-query at the batch layer.

    Same (scope, user_id) contract as the GET route; an unauthorised
    cross-user ask surfaces as a per-item ``forbidden`` slot.
    """
    allowed = {"from_node", "to_node", "from", "to", "scope", "user_id", "limit"}
    extras = set(params) - allowed
    if extras:
        raise ValueError(f"Unknown params for 'transitions_aggregated': {sorted(extras)}")

    limit = int(params.get("limit", 1000))
    if not (1 <= limit <= 10000):
        raise ValueError(f"Invalid limit={limit}")

    scope = params.get("scope", "self")
    if scope not in ("self", "user", "org"):
        raise ValueError(f"Invalid scope={scope!r}")

    scoped_user_id = await _resolve_read_scope(
        request,
        scope=scope,
        user_id_filter=params.get("user_id"),
    )
    repo = _parallelism_repo(request)

    from_ts = _parse_optional_dt(params.get("from"))
    to_ts = _parse_optional_dt(params.get("to"))
    if from_ts is not None and to_ts is not None and to_ts <= from_ts:
        # Kept ahead of the shared resolver so an inverted window stays
        # an ``invalid_params`` slot rather than a 400-shaped one.
        raise ValueError("Query window 'to' must be > 'from'")
    # Same trailing-30d floor as the GET route on a fully-open window.
    from_ts, to_ts = _resolve_transitions_window(from_ts, to_ts)

    rows = await repo.aggregate_transitions(
        user_id=scoped_user_id,
        from_node=params.get("from_node"),
        to_node=params.get("to_node"),
        from_ts=from_ts,
        to_ts=to_ts,
        limit=limit,
    )
    return AggregatedTransitionListResponse(
        rows=[
            AggregatedTransitionRow(
                from_node=row["from_node"],
                to_node=row["to_node"],
                count=int(row["count"]),
                mean_gap_seconds=float(row["mean_gap_seconds"] or 0.0),
                identical_repeat_count=int(row["identical_repeat_count"]),
            )
            for row in rows
        ]
    )


def _parse_optional_dt(value: Any) -> datetime | None:
    """Coerce an ISO-8601 string into a UTC-aware datetime, or None.

    Accepts both ``...Z`` and ``...+00:00`` suffixes (Python's
    ``fromisoformat`` rejects ``Z`` pre-3.11 but the project pins
    3.11+; we still handle it explicitly to keep the contract obvious
    to a future reader).
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if not isinstance(value, str):
        raise ValueError(f"Expected ISO-8601 string, got {type(value).__name__}")
    s = value.replace("Z", "+00:00") if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(s)
    except ValueError as exc:
        raise ValueError(f"Invalid ISO-8601 datetime: {value!r}") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _parse_optional_date(value: Any) -> date | None:
    """Coerce an ISO-8601 ``YYYY-MM-DD`` string into a date, or None."""
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if not isinstance(value, str):
        raise ValueError(f"Expected ISO date string, got {type(value).__name__}")
    try:
        return date.fromisoformat(value[:10])
    except ValueError as exc:
        raise ValueError(f"Invalid ISO date: {value!r}") from exc


async def _dispatch_one(request: Request, q: BatchAggQuery) -> Any:
    """Route one BatchAggQuery to its primitive-specific dispatcher."""
    primitive = q.primitive
    if primitive in ("sessions", "tools", "skills", "tokens", "failures"):
        return await _dispatch_agg_kind(request=request, kind=primitive, params=q.params)
    if primitive == "parallelism":
        return await _dispatch_parallelism(request=request, params=q.params)
    if primitive == "transitions":
        return await _dispatch_transitions(request=request, params=q.params)
    if primitive == "transitions_aggregated":
        return await _dispatch_transitions_aggregated(request=request, params=q.params)
    # The Literal on BatchAggQuery.primitive already constrains this,
    # but a future caller bypassing Pydantic would land here.
    raise ValueError(f"Unknown primitive: {primitive!r}")


def _exception_to_batch_error(exc: BaseException) -> BatchAggError:
    """Map a dispatcher exception onto the per-item error envelope.

    Contract:
    * ``HTTPException`` → ``code`` derived from the status (404 →
      ``not_found``, 422 → ``unsupported``, etc.); message is the
      detail string.
    * ``ValueError`` / ``ValidationError`` → ``invalid_params``.
    * Anything else → ``internal`` with a generic message so we don't
      leak repo internals to the wire.
    """
    if isinstance(exc, HTTPException):
        code_map = {
            400: "invalid_params",
            401: "unauthenticated",
            403: "forbidden",
            404: "not_found",
            422: "unsupported",
            503: "unavailable",
        }
        code = code_map.get(exc.status_code, f"http_{exc.status_code}")
        message = str(exc.detail) if exc.detail is not None else "request failed"
        return BatchAggError(code=code, message=message)
    if isinstance(exc, ValidationError | ValueError):
        return BatchAggError(code="invalid_params", message=str(exc))
    log.warning(
        "telemetry.agg.batch.item_error",
        exc_type=type(exc).__name__,
        exc_message=str(exc),
    )
    return BatchAggError(code="internal", message="sub-query failed")


@telemetry_read_router.post(
    "/agg/batch",
    response_model=BatchAggResponse,
    summary="Fan multiple agg queries out in one round trip (NEURA-655).",
)
async def post_telemetry_agg_batch(
    request: Request,
    body: BatchAggRequest,
) -> BatchAggResponse:
    """Dispatch up to ``MAX_BATCH_QUERIES`` sub-queries concurrently.

    Shared setup (auth, repo presence) happens once before the gather
    and fails the whole batch with the canonical 4xx / 5xx if it
    can't proceed. Per-item failures are returned as
    ``BatchAggResponseItem.error`` slots with the same ordering as the
    input ``queries`` list — the client can pair them by index.

    The per-user auth identity applies to every sub-query, and each
    sub-query's ``scope`` / ``user_id`` params go through the same
    :func:`_resolve_read_scope` the GET routes use — batching widens
    nothing. A sub-query asking for data the caller may not read
    raises 403 inside its dispatcher, which
    :func:`_exception_to_batch_error` turns into a ``forbidden`` error
    slot; the other slots still return their data.
    """
    # Resolve auth + ensure the agg repo is wired up front. Either
    # check failing fails the entire batch — the response carries no
    # useful per-item state without an authenticated user, and 503
    # for a missing repo applies to every potential sub-query.
    _user_id(request)
    # We don't need the repo handle here; the per-kind dispatchers
    # pull their own (one for agg, one for parallelism). Calling
    # ``_agg_repo`` is a cheap presence-check so the whole batch can
    # fail fast when the substrate is unwired.
    _agg_repo(request)

    # Prime the org-admin memo before the gather. Every sub-query that
    # carries a ``scope`` resolves it through ``_is_org_admin``, and
    # under ``asyncio.gather`` they all reach the ``users`` lookup
    # before any of them writes the cache — so without this line a
    # 10-slot batch issues 10 identical OLTP round-trips per POST.
    # It cannot raise: ``_is_org_admin`` fails closed on every error
    # path, and ``_user_id`` has already been resolved above.
    await _is_org_admin(request)

    results = await asyncio.gather(
        *(_dispatch_one(request, q) for q in body.queries),
        return_exceptions=True,
    )

    items: list[BatchAggResponseItem] = []
    for q, result in zip(body.queries, results, strict=True):
        if isinstance(result, BaseException):
            items.append(
                BatchAggResponseItem(
                    primitive=q.primitive,
                    error=_exception_to_batch_error(result),
                )
            )
        else:
            items.append(
                BatchAggResponseItem(
                    primitive=q.primitive,
                    # ``model_dump`` so AggResponse / ParallelismListResponse /
                    # TransitionListResponse / AggregatedTransitionListResponse
                    # all serialise identically to the GET-route JSON shape.
                    response=result.model_dump(by_alias=True, mode="json"),
                )
            )

    log.info(
        "telemetry.agg.batch",
        n_queries=len(body.queries),
        n_errors=sum(1 for it in items if it.error is not None),
    )
    return BatchAggResponse(responses=items)
