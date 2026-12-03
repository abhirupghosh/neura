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
  ``{accepted, deduped, truncated, rejected, edges_dropped,
  sessions: {external→internal}}``.
  Request/decompressed/edge bounds and the truncate-vs-reject contract:
  ``docs/telemetry-analytics.md`` §7.2.
* ``POST /api/telemetry/git-context`` — Upsert (≤ ``MAX_GIT_CONTEXT_ENTRIES``)
  daemon-resolved git toplevels for one host; returns
  ``{accepted, unchanged, rejected}``. Contract: ``docs/telemetry-ingest.md`` §4.1.
* ``POST /api/telemetry/commits`` — Commits reported by the agent-skills
  ``post-commit`` hook, stored in ``telemetry_commits`` (project 033,
  :mod:`neura.telemetry.commits`). The same items are also accepted as
  ``type='git_commit'`` events in a ``/events`` batch.
* ``GET /api/telemetry/sessions`` — Paginated list of sessions, newest
  activity first: the caller's (``scope=mine``, default) or the team's.
* ``GET /api/telemetry/sessions/search`` — Full-text search over the L1
  session text and each family's digest (telemetry migration 025), rolled up
  to session families (``scope=team`` default). A family can match by its
  digest alone: that hit has no unit matches, and its flat fields carry
  ``event_type='digest'`` and ``seq=-1``.
* ``GET /api/telemetry/team`` — Active users who own a session.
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
  search over one session's natural-language text.
* ``GET /api/telemetry/sessions/{session_id}/turns`` — Human turns in
  one session (``seq`` ASC) with a one-line assistant preview.
* ``GET /api/telemetry/sessions/{session_id}/digest`` — The digest of the
  session's family (any member resolves to the family root), redacted.

Auth model: per-user identity only. Shared-token (``API_AUTH_TOKEN``)
requests without a proxy-signed ``X-User-Id`` header are rejected with
401. Ingest is per-user. Transcript READS are team-wide (D2, 2026-10-03):
any active user can list, open and search any user's sessions —
:func:`_team_reader` / :func:`_readable_session` are the gate — and every
event payload, session subject and memory file is redacted on the way out
for every viewer. Aggregates (``/agg/*``) keep their own self/user/org
scope model.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import hashlib
import json
import re
import time
from collections import OrderedDict
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from time import monotonic, perf_counter
from typing import Annotated, Any, Literal, get_args

import structlog
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator

from neura.config import get_settings
from neura.db.repositories.telemetry_git_context_repo import GitContextUpsert
from neura.db.repositories.telemetry_repo import EventInput, _payload_for_jsonb
from neura.redis_keys import repos_installation_list
from neura.server.api_auth import (
    api_auth_dependency,
    rate_limit_dependency,
    read_rate_limit_dependency,
)
from neura.server.authz import is_admin, require_admin, user_value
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
    EdgeRel,
    atomic_id_from_payload,
    display_session_subject,
    edges_from_payload,
    session_identity_from_payloads,
    trim_cut_subject,
)
from neura.telemetry.commits import EVENT_TYPE as COMMIT_EVENT_TYPE
from neura.telemetry.commits import CommitRecord, normalize_commit
from neura.telemetry.derivation.event import codex_output_error_type
from neura.telemetry.efficiency import calibration_gate
from neura.telemetry.git_context import normalize_root_path, parse_remote
from neura.telemetry.payload_redaction import redact_json_preview, redact_value
from neura.telemetry.redacted_cut import (
    drop_partial_token,
    redact_head,
    redact_head_covered,
    redaction_memo,
)
from neura.telemetry.redaction import redact_text
from neura.telemetry.repo_catalog import canonical_name
from neura.telemetry.repo_derivation import REPO_KEY_NONE_SENTINEL
from neura.telemetry.repo_matcher import RegistryIndex, build_registry_index, match
from neura.telemetry.resume import infer_session_resume
from neura.telemetry.session_lineage import OrphanReason, is_lineage_child, orphan_reason
from neura.telemetry.session_prompt import session_prompt_context
from neura.telemetry.session_text import Speaker
from neura.telemetry.timestamps import is_real_time, real_time_or_none
from neura.telemetry.transcript_types import (
    FamilySearchScan,
    SessionSearchScan,
    TelemetryTool,
    TranscriptScope,
)

log = structlog.get_logger(__name__)

# Daemon-side batches are ≤500 (per spec). Server caps at 1000 as a
# defensive backstop against pathological clients.
MAX_BATCH_SIZE = 1000

# Each daemon-supplied edge costs one awaited round trip in
# ``upload_events`` (``sessions_repo.upsert_edge``), so an unbounded
# ``edges`` list is an unbounded number of sequential queries held open
# by a single request. 2000 is ~4x the largest plausible batch. Excess
# edges are DROPPED (reported as ``edges_dropped``), never a 422 — the
# sidecar's edge set only grows, so rejecting on it would wedge a
# long-lived laptop's event ingest permanently.
MAX_EDGES_PER_BATCH = 2000

# Sessions list cap matches the cli-sessions UI poll cadence
# (≤50 visible rows; SWR refreshes every 5s).
MAX_SESSIONS_LIMIT = 200
MAX_EVENTS_LIMIT = 500
# ``payload_mode=full`` returns raw payloads, each redacted whole (D2) — CPU
# work proportional to megabytes of tool output. Its pages are clamped to
# this many events (the reader fetches one full payload at a time); a larger
# ``limit`` just pages, through ``next_after_seq``.
MAX_FULL_EVENTS_LIMIT = 20
MAX_SUMMARY_TEXT_CHARS = 500
# Per-event cap on the structured ``blocks`` projection summary mode
# emits for the conversation reader. A real turn is a handful of blocks;
# the cap exists so a pathological line — a fan-out of hundreds of
# parallel tool calls, or a hand-rolled client — cannot turn one event
# into an unbounded list. Past the cap the tail collapses into a single
# ``{"type": "truncated", "dropped": N}`` entry so the reader can say
# so instead of silently rendering a partial turn.
MAX_SUMMARY_BLOCKS = 24
# Per-EVENT budget for the text carried inside ``blocks``. Without it
# every block re-applies ``MAX_SUMMARY_TEXT_CHARS`` independently, so a
# routine 10-way parallel tool batch multiplies the serialized event by
# an order of magnitude and a 40-way one by ~24x — and the loader asks
# for 200 events a page. The budget is spent in payload order (the first
# blocks are the ones a reader actually reads) and every block past it
# still gets ``MIN_SUMMARY_BLOCK_TEXT_CHARS`` so a fan-out degrades to
# short stubs rather than to silence.
MAX_SUMMARY_BLOCKS_TEXT_CHARS = 2000
MIN_SUMMARY_BLOCK_TEXT_CHARS = 64
# The SAME argument for ``diff_preview``, which needs a budget of its own
# because its per-block cap (``MAX_DIFF_PREVIEW_CHARS``) is eight times the
# text cap. Left out of the text loop it bypassed the per-event bound
# entirely: 24 parallel ``Edit`` blocks measured at 96,567 bytes on one
# event — 19 MB for a 200-event page against a nominal 2,000-char text
# budget. A single-edit event (the overwhelmingly common case) still gets
# the whole ``MAX_DIFF_PREVIEW_CHARS``; only a fan-out shares.
MAX_SUMMARY_BLOCKS_DIFF_CHARS = 4000
MIN_SUMMARY_BLOCK_DIFF_CHARS = 200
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
    "task_notification",
    "unknown",
]
_SessionViewParam = Annotated[SessionListView, Query()]
_ToolClassParam = Annotated[TelemetryToolClass | None, Query()]
_SinceParam = Annotated[
    datetime | None,
    Query(description="Only sessions whose last event landed at/after this instant."),
]

# Session outcome vocabulary. Deliberately NO "completed": see
# ``_derive_session_outcome``.
_SessionOutcome = Literal["active", "interrupted", "stuck", "ended"]
# A session whose last event landed inside this window is still "active".
_ACTIVE_WINDOW = timedelta(minutes=15)
# Columns the list query LEFT JOINs from ``telemetry_fact_sessions``. All
# None ⇒ there is no fact row (or the table is absent) ⇒ no outcome.
_SESSION_FACT_KEYS = (
    "duration_sec",
    "user_turn_count",
    "tool_calls",
    "hook_block_count",
    "tool_denial_count",
    "interruption_count",
    "stuck_loop_detected",
)
_SpeakerParam = Annotated[TelemetrySpeaker | None, Query()]
# Whose transcripts a read covers (D2: the team's are readable by anyone).
_TranscriptScopeParam = Annotated[
    TranscriptScope,
    Query(description="mine = the caller's own sessions; team = every user's."),
]
_SearchFromParam = Annotated[
    datetime | None, Query(alias="from", description="Only text at/after this instant.")
]
_SearchToParam = Annotated[datetime | None, Query(description="Only text before this instant.")]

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
    # Deliberately unbounded at the model layer, and deliberately not a
    # ``Literal``. Either would make ONE bad event a Pydantic 422 that
    # rejects the whole batch — including the 999 valid events beside
    # it, from other sessions — and the daemon re-reads that batch from
    # the same JSONL offset on every retry
    # (docs/telemetry-analytics.md §7.2). Both fields are handled
    # per-event in ``upload_events`` instead: an unknown ``tool`` drops
    # just that event (counted as ``rejected``), and an unknown ``type``
    # is absorbed into ``event_msg`` by ``_normalize_upload_event``,
    # which clips the preserved original to
    # ``_MAX_ORIGINAL_TYPE_CHARS``. Total wire size is already bounded
    # by ``RequestBodyLimitMiddleware``.
    tool: str
    type: str  # unknown values → event_msg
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
    device_id: str | None = Field(default=None, max_length=64)
    events: list[EventUpload] = Field(..., min_length=1, max_length=MAX_BATCH_SIZE)
    # No ``max_length``: unlike ``events``, the edge list is not data the
    # daemon can split. ``telemetry_session_edges`` is a first-wins
    # ``(src, dst, rel)`` set recomputed from the daemon's sqlite sidecar
    # on every upload (docs/telemetry-ingest.md), so it only grows — a
    # Pydantic cap would make every batch from a long-lived laptop a
    # permanent 422 and stop EVENT ingestion for that user outright.
    # ``upload_events`` persists the first ``MAX_EDGES_PER_BATCH`` and
    # reports the remainder as ``edges_dropped``.
    edges: list[SessionEdgeUpload] = Field(default_factory=list)


class BatchUploadResponse(BaseModel):
    accepted: int
    deduped: int
    # Events whose payload was over ``TELEMETRY_MAX_EVENT_PAYLOAD_BYTES``
    # and was replaced by a truncation marker. Still accepted — see
    # docs/telemetry-analytics.md §7.2 for why one huge event must never
    # make a batch permanently un-acceptable. Adding a field is
    # wire-compatible: Go's encoding/json ignores unknown fields.
    truncated: int = 0
    # Events dropped because their ``tool`` is not one the substrate can
    # store. Reported, not 422'd — see the ``EventUpload.tool`` comment.
    rejected: int = 0
    # Daemon-supplied edges past ``MAX_EDGES_PER_BATCH`` that were not
    # persisted this upload. Counted over the edges that are NOT already
    # stored, so every upload advances by up to the cap in new edges and
    # a dropped edge is at the front of the queue next time. (Counting it
    # over the raw request slice instead is why edge 2001 used to be
    # unreachable — see the ingest-route comment.)
    edges_dropped: int = 0
    # Daemon-supplied edges whose ``tool`` or ``rel`` is not one the
    # substrate can store. Same drop-and-count contract as ``rejected``:
    # letting one reach asyncpg is a CheckViolation → 500 → a 5xx the
    # daemon replays forever.
    edges_rejected: int = 0
    # Maps the daemon's external session UUIDs to the server's internal
    # session UUIDs so the daemon can cache the mapping and short-circuit
    # the session UPSERT on future batches.
    sessions: dict[str, str]
    # Tool-qualified mapping for collision-safe clients. The legacy
    # ``sessions`` map is keyed only by external_session_id; if Claude
    # and Codex ever emit the same external id in one user account, the
    # old response shape cannot represent both rows.
    session_keys: dict[str, str] = Field(default_factory=dict)
    # ``git_commit`` events stored in ``telemetry_commits`` (project 033). Invalid ones
    # (no full SHA, no remote) are counted in ``rejected``.
    commits: int = 0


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


class SessionRepoRef(BaseModel):
    """Another repository a session worked in (``telemetry_session_repos``, non-primary)."""

    repo_owner: str | None = None
    repo_name: str
    # ``extra`` (a path prefix the session worked under) or ``secondary`` (jev).
    role: str
    source: str | None = None
    # jev's probability for a ``source='jev'`` row; None for deterministic rows.
    confidence: float | None = None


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
    # Display name of ``user_id`` (transcripts are team-readable, D2), from
    # the main DB's ``users``. None when it cannot be resolved.
    owner_name: str | None = None
    # Title / outcome of the session family's digest (telemetry migration
    # 025) when this session is a digested family root; None otherwise.
    # Clients show the title in place of ``first_prompt_preview``.
    digest_title: str | None = None
    digest_outcome: str | None = None
    # Read-time canonical-repo enrichment (transcripts-repo-tying). Derived
    # from the cwd-based ``repo_name`` matched against the GitHub App's
    # accessible-repo registry. Additive + nullable: existing consumers
    # that ignore these keys are unaffected. ``repo_full_name`` /
    # ``repo_owner`` are populated only on an unambiguous single-owner
    # match; otherwise they stay ``None`` and ``matched`` is False.
    repo_full_name: str | None = None
    repo_owner_canonical: str | None = None
    repo_matched: bool = False
    # How ``repo_name`` was attributed (``git_remote``, ``git_context``,
    # ``cwd_heuristic``, ``mcp``, ``file_paths`` or ``jev`` — read from the
    # transcript by the evaluation model, telemetry migration 028).
    repo_source: str | None = None
    # Other repositories the session worked in ("also touched"), filled on the
    # single-session read only; list endpoints leave it empty.
    also_touched: list[SessionRepoRef] = Field(default_factory=list)
    resume: SessionResumeRow | None = None
    # Session-shape rollup LEFT JOINed from ``telemetry_fact_sessions``,
    # plus the subagent child count. All optional: a session with no fact
    # row — or a half-migrated database — leaves them at these defaults
    # and ``outcome`` stays None so the UI renders no pill.
    duration_sec: int | None = None
    turn_count: int | None = None
    tool_call_count: int | None = None
    error_count: int = 0
    stuck: bool = False
    child_count: int = 0
    outcome: _SessionOutcome | None = None
    # Set when an agent or a program launched this session and its launcher
    # was never captured, so no parent page can host it
    # (:func:`neura.telemetry.session_lineage.orphan_reason`):
    # ``parent_not_captured`` or ``automated``. None for a session a person
    # started and for one whose parent is on record.
    orphan_reason: OrphanReason | None = None

    @field_validator("started_at", "last_event_at")
    @classmethod
    def _real_times(cls, at: datetime | None) -> datetime | None:
        # The daemon's epoch-0 placeholder means "unknown", never 1970.
        return real_time_or_none(at)


class SessionSummaryRow(BaseModel):
    id: str
    # Owner and their display name: a team-scoped list mixes users' sessions.
    # Optional so a row source predating them still validates.
    user_id: str | None = None
    owner_name: str | None = None
    # Same digest label as ``SessionRow`` — see the note there.
    digest_title: str | None = None
    digest_outcome: str | None = None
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
    github_issue: str | None = None
    # Same read-time canonical-repo enrichment as ``SessionRow``, and here
    # for the reason it exists there: the row renders a repo label, and
    # without these it can only fall back to the cwd — printing
    # "Not linked · <dir>" beside a facet rail that, fed by the
    # registry-enriched ``/telemetry/repos``, names the very same repo as
    # linked. Every list surface fetches ``view=summary``, so this is the
    # projection that actually reaches the reader.
    repo_full_name: str | None = None
    repo_owner_canonical: str | None = None
    repo_matched: bool = False
    # Same rollup as ``SessionRow`` — see the note there.
    duration_sec: int | None = None
    turn_count: int | None = None
    tool_call_count: int | None = None
    error_count: int = 0
    stuck: bool = False
    child_count: int = 0
    outcome: _SessionOutcome | None = None
    # Same as ``SessionRow.orphan_reason``.
    orphan_reason: OrphanReason | None = None

    @field_validator("started_at", "last_event_at")
    @classmethod
    def _real_times(cls, at: datetime | None) -> datetime | None:
        # Same placeholder rule as ``SessionRow``.
        return real_time_or_none(at)


class SessionListResponse(BaseModel):
    sessions: list[SessionRow | SessionSummaryRow]
    next_cursor: str | None


class SearchHighlight(BaseModel):
    """A highlighted span of a snippet, in UTF-16 code units."""

    offset: int
    length: int


class SessionFamilyMatch(BaseModel):
    """One matching L1 unit inside a family hit — enough to deep-link it.

    ``session_id`` / ``kind`` / ``parent_external_id`` let the client build
    the unit's own transcript link (a subagent opens under
    ``/transcripts/agents/``); ``seq`` is the source event to jump to.
    """

    session_id: str
    seq: int
    #: One event can yield several units (reasoning and assistant text, a
    #: long text split): ``(session_id, seq, unit_index)`` identifies a match.
    unit_index: int = 0
    event_id: str | None = None
    speaker: str
    occurred_at: datetime | None = None
    snippet: str
    highlights: list[SearchHighlight] = Field(default_factory=list)
    is_root: bool = False
    tool: str | None = None
    kind: str | None = None
    parent_external_id: str | None = None
    #: The matched session's agent name (a subagent's nickname or type), so
    #: the hit can say which child of the family the match is in.
    nick: str | None = None


class SessionFamilyDigest(BaseModel):
    """The family's digest as a search hit shows it (telemetry migration 025).

    ``title`` names the family whenever it has a digest. ``snippet`` /
    ``highlights`` (UTF-16 code units) are set when the digest itself
    matched the query (``matched``).
    """

    title: str
    outcome: str
    matched: bool = False
    snippet: str | None = None
    highlights: list[SearchHighlight] = Field(default_factory=list)


class SessionMessageSearchHit(BaseModel):
    """One session FAMILY matching a cross-session search.

    ``session`` is the family root; its ``digest_title`` (when the family has
    a digest) is the family title, else its subject. ``matches`` are its
    best-matching units, best first. The flat ``event_id`` / ``seq`` /
    ``event_type`` / ``snippet`` fields repeat the best match for clients
    that predate ``matches`` — note its ``seq`` may belong to a subagent
    session, named by ``matches[0].session_id``. A family that matched only
    in its digest has no ``matches``: its flat fields carry the digest
    snippet, ``event_type="digest"`` and ``seq=-1`` (no event to jump to).
    """

    session: SessionSummaryRow
    family_root_session_id: str
    event_id: str | None = None
    seq: int
    event_type: str
    speaker: str | None = None
    occurred_at: datetime | None = None
    snippet: str
    highlights: list[SearchHighlight] = Field(default_factory=list)
    # Matching units across the whole family, and how many of its sessions
    # they came from.
    match_count: int = 1
    session_count: int = 1
    rank: float = 0.0
    matches: list[SessionFamilyMatch] = Field(default_factory=list)
    digest: SessionFamilyDigest | None = None
    hostname: str | None = None


class SessionMessageSearchResponse(BaseModel):
    hits: list[SessionMessageSearchHit]
    next_cursor: str | None
    # How far the search got (:data:`FamilySearchScan`): ``complete`` (every
    # session in scope searched through its latest activity, as of
    # ``indexed_through``) | ``partial`` (``stale_sessions`` +
    # ``pending_sessions`` sessions in scope have text the search could not
    # see, ``stale_digests`` digests await re-redaction, or ``capped``) |
    # ``timed_out`` (out of time or search slots: refine the query, or
    # retry) | ``skipped`` (too short, only stop words,
    # or only exclusions) | ``unavailable`` (L1 session text not migrated
    # here). Named for the scan it replaced.
    body_scan: FamilySearchScan = "complete"
    # Families matching across every page; 0 when this page is empty.
    total: int = 0
    # Sessions in scope still projected under older rules, not searched yet.
    stale_sessions: int = 0
    # Sessions in scope with text not indexed yet: activity since their last
    # (hourly) projection, never projected, or a failed / in-progress one.
    pending_sessions: int = 0
    # When the hourly projection last completed (None: it never has).
    indexed_through: datetime | None = None
    # The query matched more units than one search ranks; only that many
    # were ranked, so add words to narrow it.
    capped: bool = False
    # Session digests in scope stored under older redaction rules: not
    # searched until the hourly job re-redacts them.
    stale_digests: int = 0


class TeamMember(BaseModel):
    user_id: str
    name: str


class TeamResponse(BaseModel):
    """Who a transcript reader can filter by.

    Active users who own at least one session. Transcripts stay
    team-readable (D2). An account with no session is not a choice here:
    end-to-end signups create ``users`` rows and never upload one.
    """

    members: list[TeamMember]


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
    # L1 speaker of the matched unit; None for a not-yet-projected event.
    speaker: str | None = None


class SessionEventSearchResponse(BaseModel):
    hits: list[SessionEventSearchHit]
    next_after_seq: int | None
    # :data:`SessionSearchScan`. ``partial``: the scan stopped at its batch
    # or time bound and ``next_after_seq`` continues it — an empty page means
    # "nothing so far", not "nothing in the session".
    scan: SessionSearchScan = "skipped"


class SessionTurn(BaseModel):
    """One human turn and the assistant reply that follows it.

    ``parent_agent`` is not a user turn. ``text`` and ``assistant_text`` are
    the stored redacted projection, collapsed to one line and capped.
    ``assistant_text`` is null when no assistant unit sits before the next
    human turn.
    """

    seq: int
    occurred_at: datetime | None = None
    speaker: Literal["human"] = "human"
    text: str
    assistant_text: str | None = None


class SessionTurnsResponse(BaseModel):
    turns: list[SessionTurn]
    next_after_seq: int | None


class DigestDecision(BaseModel):
    what: str
    why: str = ""
    alternatives_rejected: list[str] = Field(default_factory=list)


class DigestDeadEnd(BaseModel):
    tried: str
    why_failed: str = ""


class DigestGotcha(BaseModel):
    symptom: str
    cause: str = ""
    fix: str = ""


class DigestPullRequest(BaseModel):
    repo: str
    number: int
    url: str
    confidence: str = ""


class DigestCommit(BaseModel):
    sha: str
    repo: str | None = None
    branch: str | None = None


class DigestArtifacts(BaseModel):
    """What the family produced, from the fact tables (never from the model)."""

    repos: list[str] = Field(default_factory=list)
    branches: list[str] = Field(default_factory=list)
    prs: list[DigestPullRequest] = Field(default_factory=list)
    commits: list[DigestCommit] = Field(default_factory=list)
    files_touched: list[str] = Field(default_factory=list)


class SessionDigestResponse(BaseModel):
    """The digest of a session's family (telemetry migration 025), redacted.

    ``session_id`` is the session asked about; ``family_root_session_id`` the
    root the digest is keyed by (``is_root`` when they are the same).
    ``source_watermark`` is the latest activity the digest covers — the
    family may have moved on since (it is re-digested once idle again).
    """

    session_id: str
    family_root_session_id: str
    is_root: bool
    title: str
    goal: str = ""
    outcome: str
    summary_md: str = ""
    decisions: list[DigestDecision] = Field(default_factory=list)
    dead_ends: list[DigestDeadEnd] = Field(default_factory=list)
    gotchas: list[DigestGotcha] = Field(default_factory=list)
    follow_ups: list[str] = Field(default_factory=list)
    artifacts: DigestArtifacts = Field(default_factory=DigestArtifacts)
    model: str
    prompt_version: str
    generated_at: datetime
    source_watermark: datetime | None = None
    source_sessions: int = 0
    family_started_at: datetime | None = None
    family_last_activity_at: datetime | None = None
    #: Prompt version 3+ (project 035); null on older digests.
    useful_work: bool | None = None
    useful_work_reason: str | None = None
    complexity: str | None = None
    human_equiv_hours: float | None = None


def session_digest_response(
    session_id: str, row: dict[str, Any], *, reveal_effort: bool = False
) -> SessionDigestResponse:
    """The one projection of a stored digest row, for REST and the workbench MCP tool.

    ``session_id`` must be the canonical (stored) id of the session asked
    about — ``is_root`` compares it with the root the row is keyed by.

    ``human_equiv_hours`` and ``complexity`` (project 035) are withheld unless
    ``reveal_effort``: shown before the owner self-reports, the estimate would
    anchor the self-report that calibrates it. :func:`effort_estimate_revealed`
    decides.
    """
    root = str(row["family_root_session_id"])
    data = {
        **row,
        "session_id": session_id,
        "family_root_session_id": root,
        "is_root": root == session_id,
    }
    if not reveal_effort:
        data["human_equiv_hours"] = None
        data["complexity"] = None
    return SessionDigestResponse.model_validate(data)


#: (computed_at monotonic seconds, passed) for the org calibration gate.
_EFFORT_GATE_CACHE: dict[str, tuple[float, bool]] = {}
_EFFORT_GATE_TTL_S = 300.0


async def effort_estimate_revealed(request: Request, root_id: str) -> bool:
    """True once the family's owner has self-reported, or the calibration gate passes."""
    repo = getattr(_ctx(request), "productivity_repo", None)
    if repo is None:
        return False
    try:
        if await repo.has_calibration(root_id):
            return True
        cached = _EFFORT_GATE_CACHE.get("org")
        now = time.monotonic()
        if cached is not None and now - cached[0] < _EFFORT_GATE_TTL_S:
            return cached[1]
        end = datetime.now(UTC)
        rows = await repo.calibration_pairs(None, end - timedelta(days=90), end)
        passed = calibration_gate(rows).passed
        _EFFORT_GATE_CACHE["org"] = (now, passed)
        return passed
    except Exception:
        log.warning("telemetry.digest.effort_reveal_check_failed", exc_info=True)
        return False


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
    # Rows the rolled-up list (the default ``GET /sessions``) renders for
    # this repo: the family roots a person started with any member in the
    # repo, the same family match ``list_for_user(roll_up_children=True)``
    # applies. The UI labels its facet rows and repo headers with this one,
    # because ``session_count`` includes agent runs the list folds under
    # their parent and so advertises a total the list can never reach.
    # Defaults to ``session_count`` at the route when a rollup source
    # predates the column, degrading to today's behaviour rather than to a
    # zero next to every repo.
    root_session_count: int
    # Rows the orphans view (``GET /sessions?orphans=true``) renders for this
    # repo: agent runs whose launcher was never captured. 0 when a rollup
    # source predates the column.
    orphan_root_count: int = 0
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


class SessionCountResponse(BaseModel):
    """How many rows ``GET /sessions`` pages through for the same facets."""

    count: int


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

# ``TelemetryTool`` (neura.telemetry.transcript_types) mirrors the DB's
# ``ck_telemetry_sessions_tool`` CHECK: an unlisted value used to reach asyncpg
# and raise CheckViolation → HTTP 500, which a retrying daemon replays forever.
_KNOWN_TELEMETRY_TOOLS = frozenset(get_args(TelemetryTool))

# Same contract, sibling axis. ``SessionEdgeUpload.rel`` is a free-form
# client string and the column behind it carries
# ``ck_telemetry_session_edges_rel`` (``_EDGE_RELS`` in the same
# migration). Taken from :data:`neura.telemetry.chat_network.EdgeRel`
# rather than re-typed, so the payload-derived edges and the
# daemon-supplied ones can never disagree about what is storable — and
# so widening the set is one edit, not three. Keep it in sync with the
# CHECK: an unlisted value used to reach asyncpg and raise
# CheckViolation → HTTP 500, which a retrying daemon replays forever.
_KNOWN_TELEMETRY_EDGE_RELS = frozenset(get_args(EdgeRel))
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
    # Vendor schema drift (trailing 24h). The count and the rate are
    # plumbing aggregates of the same class as ``events_count`` —
    # org-wide integers carrying NO user_id / session_id / cwd / repo /
    # branch / payload text, safe for the shared token.
    unknown_event_count_24h: int
    unknown_event_rate_24h: float | None
    # ``unknown_event_types_24h`` is NOT in that class and must not be
    # treated as if it were. Its keys are ``"<provider>:<type>"`` where
    # ``<type>`` is a string some *other* tenant's client chose and the
    # server merely echoed back (``_neura_original_type``). A branch or
    # project name smuggled into an event type would otherwise be
    # readable org-wide by anyone holding any per-user token, since
    # ``api_auth_dependency`` checks no role. So it is ``None`` for
    # everyone except an org admin, resolved server-side by
    # ``_is_org_admin`` (DB-backed role read, never a header). Payload
    # KEY NAMES remain a structured-log field
    # (``telemetry.ingest.unknown_shape``) and never an HTTP response
    # field at all.
    unknown_event_types_24h: dict[str, int] | None
    # "ok" | "timed_out" — "timed_out" means the unindexed scan was cut
    # off, NOT that drift is zero.
    unknown_scan: str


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
    return await _registry_index_for_ctx(_ctx(request))


async def _registry_index_for_ctx(ctx: Any) -> RegistryIndex:
    """:func:`_build_repo_registry_index` for callers holding the ctx (MCP)."""
    return await build_registry_index(
        redis=getattr(ctx, "redis", None),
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


def _git_context_repo(request: Request) -> Any:
    repo = getattr(_ctx(request), "telemetry_git_context_repo", None)
    if repo is None:
        raise HTTPException(503, "Telemetry git-context repo not available")
    return repo


def _events_repo(request: Request) -> Any:
    repo = getattr(_ctx(request), "telemetry_event_repo", None)
    if repo is None:
        raise HTTPException(503, "Telemetry events repo not available")
    return repo


def _session_text_repo(request: Request) -> Any:
    repo = getattr(_ctx(request), "telemetry_session_text_repo", None)
    if repo is None:
        raise HTTPException(503, "Telemetry session-text repo not available")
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
    """Thin delegate to :func:`neura.server.authz.require_admin`.

    The role it reads is the stored ``users.role``, never the unsigned
    ``X-User-Role`` header (see that module's docstring). The only caller
    runs :func:`_user_id` first, so the 401 branch is already covered.
    """
    require_admin(request)


def _team_reader(request: Request) -> str:
    """The caller's user_id, once they may read the team's transcripts.

    Transcripts are team-readable (D2, 2026-10-03): every authenticated,
    active Neura user can list, open and search any user's sessions. Neura
    has no organisation model, so "the team" is every active user — this is
    the one place that rule lives, so an org boundary lands here when one
    exists. Writes and admin routes keep their own gates. A deactivated
    account reads nothing (403).

    Release precondition: "authenticated" is only "a teammate" once the
    auth-server proves inbox ownership. With ``AUTH_REQUIRE_EMAIL_VERIFICATION``
    unset, anyone can sign up with an unverified @abhirupghosh.com address, get a
    first-login viewer row and read every transcript. Turn it on (see
    docs/runbooks/auth-email-verification.md) before this route ships.
    """
    user_id = _user_id(request)
    if user_value(getattr(request.state, "user", None), "is_active", default=True) is False:
        raise HTTPException(403, "Account is inactive")
    return user_id


def _owner_filter(caller_id: str, *, scope: TranscriptScope, user_id: str | None) -> str | None:
    """Resolve a transcript read's ``scope`` + ``user_id`` to an owner filter.

    ``mine`` is the caller's own sessions (naming anybody else is a 400 —
    never a silent swap); ``team`` is everybody's, narrowed to ``user_id``
    when one is given. ``None`` means no owner predicate. Any other value is
    a programming error, never a silent widening to the team.
    """
    if scope == "mine":
        if user_id and user_id != caller_id:
            raise HTTPException(400, "scope=mine cannot name another user_id")
        return caller_id
    if scope == "team":
        return user_id or None
    raise ValueError(f"Unknown transcript scope: {scope!r}")


async def _readable_session(request: Request, session_id: str) -> dict[str, Any]:
    """Fetch a session any team member may read, or 404.

    Replaces the owner-only ``get_for_user`` check on every transcript READ
    route. Callers that read per-owner side tables (files, memory, space,
    subagent children) must key them by the returned row's ``user_id`` —
    the session's owner — not by the caller.
    """
    _team_reader(request)
    row = await _sessions_repo(request).get(session_id)
    if not row:
        raise HTTPException(404, "Session not found")
    return row


def _display_name(row: dict[str, Any]) -> str:
    name = str(row.get("name") or "").strip()
    if name:
        return name
    email = str(row.get("email") or "")
    return email.split("@", 1)[0] or str(row.get("id") or "")


async def transcript_owner_names(ctx: Any, user_ids: Any) -> dict[str, str]:
    """``user_id → display name`` for transcript owners, best effort.

    Reads the main DB (telemetry lives in its own database, so this cannot be
    a join). Never fails a read: no user repo, or a lookup error, leaves the
    names unresolved and the rows still render.
    """
    repo = getattr(ctx, "user_repo", None)
    if repo is None:
        return {}
    try:
        rows = await repo.list_profiles([str(uid) for uid in user_ids if uid])
        return {str(row["id"]): _display_name(row) for row in rows}
    except Exception:
        log.warning("telemetry.owner_names_failed", exc_info=True)
        return {}


async def _is_org_admin(request: Request) -> bool:
    """Resolve "is this caller an org admin?" from the authenticated user.

    Delegates to :func:`neura.server.authz.is_admin`, the single helper
    every admin gate in the app shares, which reads ``role`` (and
    ``is_active``) off ``request.state.user``.

    **That value is the authority, and a DB re-read is not.** The user on
    the request is populated only from the HMAC-signed ``X-User-Id``:
    ``api_auth._populate_user_from_proxy`` never copies the unsigned
    ``X-User-Role`` header onto it (it only logs a mismatch), never writes
    a header-supplied role to ``users``, and pins the no-DB fallback user
    to ``viewer``.

    This helper used to re-read ``users.role`` via ``user_repo.get_by_id``
    keyed by the signed id, precisely *because* the header used to
    overwrite the in-memory role. Once the header stopped being authority,
    that re-read turned from a defence into a bypass. The email-match
    branch of ``_populate_user_from_proxy`` adopts a ``users`` row chosen
    by the **unsigned** ``X-User-Email`` whenever the signed id is absent
    from ``users``, and
    ``api_auth._drop_admin_on_unverified_email_link`` demotes such a row
    to ``viewer`` *in memory*. Re-reading the stored role by id discards
    that demotion, so a caller who signs an unused id and sends an admin's
    address would get ``scope=org`` and cross-user reads back. Any lookup
    keyed by something other than the already-verified
    ``request.state.user`` reintroduces the same hole.

    Fails closed: no user on the request (or an inactive one) returns
    False. A telemetry read should degrade to 403, never to a 500 or to
    somebody else's rows.

    No memo and no OLTP round-trip: the answer is a field read off an
    object the auth dependency already resolved, so
    ``post_telemetry_agg_batch``'s ten concurrent sub-queries cost
    nothing extra.
    """
    return is_admin(getattr(request.state, "user", None))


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
        | SessionTurnsResponse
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


def _derive_session_outcome(row: dict[str, Any], *, now: datetime) -> _SessionOutcome | None:
    """Classify a session from its rollup row.

    ``telemetry_fact_sessions.session_outcome`` is NOT read: that column
    has zero writers (the ingest UPSERT never sets it), so it is always
    NULL. The outcome is derived instead, in priority order:

    1. a detected stuck loop → ``stuck``
    2. activity inside :data:`_ACTIVE_WINDOW` → ``active``
    3. any interruption → ``interrupted``
    4. otherwise → ``ended``

    There is intentionally no ``completed``: nothing in the event stream
    records whether the user got what they wanted, so "the session
    stopped" is the strongest claim the data supports. Returns ``None``
    when no fact row exists at all, so the UI renders no pill rather than
    a guess.
    """
    if all(row.get(key) is None for key in _SESSION_FACT_KEYS):
        return None
    if row.get("stuck_loop_detected"):
        return "stuck"
    last_event_at = row.get("last_event_at")
    if isinstance(last_event_at, datetime):
        if last_event_at.tzinfo is None:
            last_event_at = last_event_at.replace(tzinfo=UTC)
        if now - last_event_at <= _ACTIVE_WINDOW:
            return "active"
    if (row.get("interruption_count") or 0) > 0:
        return "interrupted"
    return "ended"


#: How far a rollup ``duration_sec`` may exceed the session's own span
#: (``last_event_at - started_at``) before it is not believed. Both come from
#: the same events, so only clock noise and batch timing separate them.
_DURATION_SPAN_SLACK = timedelta(hours=1)


def _rollup_duration(row: dict[str, Any]) -> int | None:
    """The rollup's ``duration_sec``, or ``None`` when it cannot be a duration.

    A rollup row written before its session had a real start measured its
    duration from the daemon's epoch-0 placeholder (~56 years). The session
    row and the rollup row heal separately (the stored-row repair runs them
    as two passes, and ingest heals the session row on any batch but the
    rollup only on a batch that derives facts), so the session's
    ``started_at`` being real proves nothing about the rollup. The rollup's
    own start (``fact_started_at``) is judged instead, and as a backstop a
    duration longer than the session's own span (plus slack) is dropped.
    """
    duration = row.get("duration_sec")
    if duration is None:
        return None
    started = row.get("started_at")
    if not is_real_time(started):
        return None
    if "fact_started_at" in row and not is_real_time(row["fact_started_at"]):
        return None
    last = row.get("last_event_at")
    if isinstance(started, datetime) and isinstance(last, datetime) and is_real_time(last):
        span = (last - started) + _DURATION_SPAN_SLACK
        if duration > span.total_seconds():
            return None
    return int(duration)


def _session_rollup_fields(row: dict[str, Any]) -> dict[str, Any]:
    """Shared rollup projection for both session row shapes.

    ``duration_sec`` is only reported when it was measured from a real start
    (:func:`_rollup_duration`).
    """
    duration_sec = _rollup_duration(row)
    turn_count = row.get("user_turn_count")
    tool_call_count = row.get("tool_calls")
    return {
        "duration_sec": duration_sec,
        "turn_count": int(turn_count) if turn_count is not None else None,
        "tool_call_count": int(tool_call_count) if tool_call_count is not None else None,
        "error_count": int(row.get("hook_block_count") or 0)
        + int(row.get("tool_denial_count") or 0),
        "stuck": bool(row.get("stuck_loop_detected")),
        "child_count": int(row.get("child_count") or 0),
        "outcome": _derive_session_outcome(row, now=datetime.now(UTC)),
    }


#: A standalone 64-hex run (a Neura API token's shape) in a stored subject.
_SUBJECT_HEX64_RE = re.compile(r"(?<![0-9A-Za-z_\-])[0-9a-fA-F]{64}(?![0-9A-Za-z_\-])")
_SUBJECT_HEX_MARKER = "[REDACTED:hex_token]"


def _session_subject(row: dict[str, Any]) -> str | None:
    """The session's display subject, redacted.

    ``first_prompt_preview`` is cut from the first prompt, so it can hold a
    pasted credential; every team member sees it in lists and search. Rows
    stored before ingest redacted ahead of the cut may end inside a token,
    so a preview at the cut length loses its last word first
    (:func:`trim_cut_subject`).

    A stored subject has lost its line structure: ingest collapsed its
    whitespace (before redacting, for rows stored before that was fixed), so
    the contextual hex rule — which keys on a token sitting alone on its
    line or in a short paste — cannot tell a 64-hex token that was pasted on
    a line of its own from a digest quoted in prose. Every standalone 64-hex
    run left in a subject is therefore redacted: a subject is one short line,
    and showing a commit digest as redacted costs nothing.
    """
    subject = display_session_subject(
        first_prompt_preview=trim_cut_subject(row.get("first_prompt_preview")),
        nick=row.get("nick"),
    )
    if not subject:
        return subject
    return _SUBJECT_HEX64_RE.sub(_SUBJECT_HEX_MARKER, redact_text(subject))


def _digest_label(
    row: dict[str, Any], digests: dict[str, dict[str, str]] | None
) -> dict[str, str | None]:
    """``digest_title`` / ``digest_outcome`` for a row from a ``titles_for`` map."""
    found = (digests or {}).get(str(row.get("id")))
    if not found:
        return {"digest_title": None, "digest_outcome": None}
    return {"digest_title": found.get("title"), "digest_outcome": found.get("outcome")}


async def _digest_titles(ctx: Any, session_ids: Any) -> dict[str, dict[str, str]]:
    """``root id -> {title, outcome}`` for the listed sessions, best effort.

    No digest repo wired (telemetry unconfigured) means no labels;
    ``titles_for`` never raises.
    """
    repo = getattr(ctx, "telemetry_session_digest_repo", None)
    ids = [str(i) for i in session_ids if i]
    if repo is None or not ids:
        return {}
    return await repo.titles_for(ids)


def _row_to_session(
    row: dict[str, Any],
    index: RegistryIndex | None = None,
    *,
    include_resume: bool = False,
    owner_names: dict[str, str] | None = None,
    digests: dict[str, dict[str, str]] | None = None,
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
        m = match(row.get("repo_name"), index, repo_owner=row.get("repo_owner"))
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
        first_prompt_preview=_session_subject(row),
        owner_name=(owner_names or {}).get(str(row["user_id"])),
        **_digest_label(row, digests),
        repo_full_name=repo_full_name,
        repo_owner_canonical=repo_owner_canonical,
        repo_matched=repo_matched,
        repo_source=row.get("repo_source"),
        orphan_reason=orphan_reason(row),
        **_session_rollup_fields(row),
    )


def _row_to_session_summary(
    row: dict[str, Any],
    index: RegistryIndex | None = None,
    *,
    owner_names: dict[str, str] | None = None,
    digests: dict[str, dict[str, str]] | None = None,
) -> SessionSummaryRow:
    """Project a session row → :class:`SessionSummaryRow`, optionally enriched.

    ``index`` carries the same contract as :func:`_row_to_session`: when
    present, the cwd-derived ``repo_name`` is matched against the
    App-accessible repo registry to fill ``repo_full_name`` /
    ``repo_owner_canonical`` / ``repo_matched``; ``None`` leaves them at
    their unmatched defaults. Both list surfaces pass one — the summary
    projection is what `/transcripts` actually renders, and a row that
    cannot answer "is this repo linked?" prints "Not linked" next to a
    facet rail that says otherwise.
    """
    repo_full_name: str | None = None
    repo_owner_canonical: str | None = None
    repo_matched = False
    if index is not None:
        m = match(row.get("repo_name"), index, repo_owner=row.get("repo_owner"))
        repo_full_name = m.repo_full_name
        repo_owner_canonical = m.repo_owner
        repo_matched = m.matched
    owner_id = row.get("user_id")
    return SessionSummaryRow(
        repo_full_name=repo_full_name,
        repo_owner_canonical=repo_owner_canonical,
        repo_matched=repo_matched,
        id=str(row["id"]),
        user_id=str(owner_id) if owner_id else None,
        owner_name=(owner_names or {}).get(str(owner_id)) if owner_id else None,
        **_digest_label(row, digests),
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
        first_prompt_preview=_session_subject(row),
        github_issue=row.get("github_issue"),
        orphan_reason=orphan_reason(row),
        **_session_rollup_fields(row),
    )


def _trim_truncation_preview(payload: Any) -> Any:
    """An oversized event's marker with its preview's cut-off token dropped.

    Markers stored before ingest redacted the preview first were cut raw at
    :data:`_TRUNCATION_PREVIEW_CHARS`; a secret straddling that cut is too
    short for its pattern, so read-time redaction alone would show its
    prefix. A preview at the cut length loses its trailing token run.
    """
    if not isinstance(payload, dict) or payload.get("_neura_truncated") is not True:
        return payload
    preview = payload.get("_neura_truncated_preview")
    if not isinstance(preview, str) or len(preview) < _TRUNCATION_PREVIEW_CHARS:
        return payload
    return {**payload, "_neura_truncated_preview": drop_partial_token(preview)}


def _row_to_event(
    row: dict[str, Any],
    *,
    payload_mode: Literal["summary", "full"] = "full",
    branch: Literal["active", "abandoned"] = "active",
    fork_id: str | None = None,
) -> EventRow:
    payload = _trim_truncation_preview(row.get("payload") or {})
    if payload_mode == "summary":
        # One event's summary reads the same raw text along several paths
        # (its one-line summary, its blocks, a tool input under both):
        # redact each head once.
        with redaction_memo():
            payload = _summarize_event_payload(row["type"], payload)
    # Team-readable (D2): every viewer, the owner included, gets the payload
    # with credentials redacted. Summarise first so the redactor walks the
    # bounded projection, not a megabyte of raw tool output.
    payload = redact_value(payload)
    speaker = row.get("speaker")
    if speaker not in {
        "human",
        "parent_agent",
        "teammate",
        "injected",
        "system",
        "tool_result",
        "task_notification",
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


#: How far past a summary cut the redactor reads before the cut is made. A
#: secret straddling the cut must be redacted at full length — clipped first,
#: ``ghp_aB3dE5…`` is too short for its pattern and its prefix leaks. Bounded,
#: so a megabyte of tool output is not redacted to keep 500 characters of it.
#: Longer than any quoted multi-word value the assignment rule reads
#: (``MAX_QUOTED_VALUE``); a single token longer than the window (a big JWT)
#: is read to its end by :func:`~neura.telemetry.redacted_cut.redact_head`,
#: and a truncated PEM block is redacted from its BEGIN line on, so neither
#: needs the window itself to be long. A summary page redacts this per
#: clipped field, for every viewer: it was 8 KiB, ~2.7 s of GIL per page.
SUMMARY_REDACT_LOOKAHEAD_CHARS = 2560


def _truncate_summary_text(value: str, max_chars: int = MAX_SUMMARY_TEXT_CHARS) -> str:
    """:func:`_truncate_summary_text_flagged` when only the text is needed."""
    return _truncate_summary_text_flagged(value, max_chars)[0]


def _truncate_summary_text_flagged(
    value: str, max_chars: int = MAX_SUMMARY_TEXT_CHARS
) -> tuple[str, bool]:
    """``value`` cut to ``max_chars``, redacted BEFORE the cut, and whether
    the cut dropped anything.

    The flag is not ``len(text) < len(value)``: redaction alone shortens a
    value that then fits uncut, and a reader told "truncated" offers a full
    view that shows nothing new.

    A value that fits is returned untouched (the event's payload is redacted
    whole afterwards, in :func:`_row_to_event`). A value that does not is
    redacted over the cut plus :data:`SUMMARY_REDACT_LOOKAHEAD_CHARS`,
    stepped back to whitespace so the lookahead edge itself does not split a
    token, and only then truncated; cutting a ``[REDACTED:…]`` marker leaks
    nothing.
    """
    if len(value) <= max_chars:
        return value, False
    # ``covered``: the redacted head is the whole value — the head reads on
    # to the end of a long token straddling the window, so a raw length
    # against the window cannot say whether anything was left out.
    redacted, covered = redact_head_covered(value, max_chars, SUMMARY_REDACT_LOOKAHEAD_CHARS)
    if len(redacted) <= max_chars and covered:
        return redacted, False
    return redacted[: max_chars - 3] + "...", True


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


def _raw_summary_string(value: Any) -> str | None:
    """``_summary_string`` without the clip — the caller truncates once."""
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, (int, float, bool)):
        return str(value)
    return None


def _summarize_content_blocks_flagged(blocks: Any) -> tuple[str | None, bool]:
    """The flattened content string, plus whether the clip ATE anything.

    Parts are joined RAW and truncated once at the end rather than clipped
    per part: clipping first made the join's length meaningless, so there was
    no way to tell a 4 KB answer that lost its tail from a 300-char one that
    did not. The reader needs that distinction to know whether offering the
    full payload would show anything new. The returned string is unchanged in
    every case that fits the cap.
    """
    if isinstance(blocks, str):
        raw = _raw_summary_string(blocks)
        if raw is None:
            return None, False
        return _truncate_summary_text_flagged(raw)
    if not isinstance(blocks, list):
        return None, False
    parts: list[str] = []
    for block in blocks:
        if isinstance(block, str):
            parts.append(block)
            continue
        record = _summary_record(block)
        if not record:
            continue
        if record.get("type") == "text":
            text = _raw_summary_string(record.get("text"))
            if text:
                parts.append(text)
        elif record.get("type") == "tool_use":
            name = _summary_string(record.get("name")) or "tool"
            parts.append(f"[tool_use {name}]")
        elif record.get("type") == "tool_result":
            text = _raw_summary_string(record.get("content"))
            parts.append(f"[tool_result] {text}" if text else "[tool_result]")
    joined = "\n\n".join(p for p in parts if p)
    if not joined:
        return None, False
    return _truncate_summary_text_flagged(joined)


def _summarize_content_blocks(blocks: Any) -> str | None:
    return _summarize_content_blocks_flagged(blocks)[0]


#: Free-form tool-input keys, in the order the summary emits them. Order is
#: part of the wire contract: a value can contain spaces (``command=uv run
#: pytest -q``), so the reader's parser (``SUMMARY_INPUT_KEYS`` in
#: ``payload.ts``) can only split the summary on the known keys.
_TOOL_INPUT_TEXT_KEYS: tuple[str, ...] = (
    "cmd",
    "command",
    "path",
    "file_path",
    "target_file",
    "pattern",
    "query",
    "q",
    "url",
)

#: Integer keys, emitted LAST and always as a bare integer: a Read's line
#: window and an Edit's churn. The reader can only tell a genuine
#: ``offset=1 limit=120`` tail from an ``offset=``-shaped fragment inside a
#: shell command by requiring the whole tail to be well-formed integers
#: running to the end of the summary, so anything else must not be emitted
#: under these names.
_TOOL_INPUT_INT_KEYS: tuple[str, ...] = ("offset", "limit", "lines_added", "lines_removed")


def _summary_int_field(value: Any) -> str | None:
    """An integer key's value as text — never ``True``, never a float."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return str(value)


def _edit_churn(value: dict[str, Any]) -> tuple[int, int] | None:
    """
    ``(lines_added, lines_removed)`` for a replace-style edit, or ``None``.

    Claude's ``Edit`` tool ships ``old_string``/``new_string`` and no counts,
    and nothing else in the pipeline ever puts ``lines_added`` in a tool
    input — so without deriving here an edit's churn was unreachable on every
    production path: the conversation reader only requests
    ``payload_mode=summary``, which drops the raw ``input`` the frontend would
    otherwise have counted from.

    Counted the way the reader's diff pane RENDERS it — every old line out,
    every new line in — so the ``+a −b`` in the card title can never disagree
    with the pane below it. Deliberately not an LCS diff: a one-line change
    inside a three-line hunk reads as ``+3 −3``.
    """
    old = value.get("old_string")
    new = value.get("new_string")
    if not isinstance(old, str) or not isinstance(new, str):
        return None
    added = len(new.split("\n")) if new else 0
    removed = len(old.split("\n")) if old else 0
    return added, removed


#: How many diff lines a summary-mode edit block carries. The reader's pane
#: scrolls, so this is a payload budget rather than a layout one: a 2,000-line
#: rewrite must not turn one event into a megabyte of JSON on a page of 200.
MAX_DIFF_PREVIEW_LINES = 40

#: A hunk is many short lines, so it needs a bigger budget than the 500-char
#: cap every other summary string wears — 40 lines of code do not fit in 500.
MAX_DIFF_PREVIEW_CHARS = 4000


def _decoded_tool_input(value: Any) -> Any:
    """Tool arguments as a mapping, decoding the JSON-string form on the way."""
    if isinstance(value, str):
        trimmed = value.strip()
        if trimmed.startswith("{"):
            try:
                return json.loads(trimmed)
            except json.JSONDecodeError:
                return None
        return None
    return value


def _edit_diff_preview(value: Any) -> str | None:
    """
    A replace-style hunk for an edit, or ``None``.

    Summary mode drops the raw ``input``, so ``old_string``/``new_string``
    never reach the reader and its diff pane had nothing to draw — an ``Edit``
    card whose title promised ``+12 −3`` expanded to the single line
    ``Edit applied to …``. This ships the hunk itself, next to (not inside)
    ``input_summary``: that string has a strict ``key=value`` grammar the
    reader parses by splitting on known keys, and a multi-line value would
    break every card in the session, not just this one.

    Prefixed the way the pane RENDERS it and the way ``_edit_churn`` COUNTS
    it — every old line out, then every new line in. Deliberately not an LCS
    diff, so the hunk can never disagree with the ``+a −b`` above it.
    """
    if not isinstance(value, dict):
        return None
    old = value.get("old_string")
    new = value.get("new_string")
    if not isinstance(old, str) or not isinstance(new, str):
        return None
    if not old and not new:
        return None

    # Counted on the raw strings, exactly as ``_edit_churn`` counts them.
    removed_total = old.count("\n") + 1 if old else 0
    added_total = new.count("\n") + 1 if new else 0
    # Redacted BEFORE the ``-`` / ``+`` prefix goes on: a prefix glued to a
    # column-0 ``DB_PASSWORD=…`` defeats the assignment rule's name boundary,
    # so redacting the joined hunk afterwards would let the old value through.
    # Each side is redacted whole (bounded past what the preview can show),
    # so a multi-line secret is judged as one.
    removed = _diff_side_lines(old)
    added = _diff_side_lines(new)
    lines: list[str] = []
    budget = MAX_DIFF_PREVIEW_LINES
    # Split evenly rather than first-come: a big deletion followed by a small
    # insertion would otherwise spend the whole budget on the removals and
    # show none of what replaced them, which is the half a reader came for.
    old_budget = (
        min(removed_total, max(1, budget // 2)) if added_total else min(removed_total, budget)
    )
    new_budget = budget - old_budget
    shown_removed = removed[:old_budget]
    for line in shown_removed:
        lines.append(f"-{line}")
    if removed_total > len(shown_removed):
        lines.append(f"… {removed_total - len(shown_removed)} more removed lines")
    shown_added = added[:new_budget]
    for line in shown_added:
        lines.append(f"+{line}")
    if added_total > len(shown_added):
        lines.append(f"… {added_total - len(shown_added)} more added lines")
    return _truncate_summary_text("\n".join(lines), MAX_DIFF_PREVIEW_CHARS)


def _diff_side_lines(text: str) -> list[str]:
    """One side of an edit, redacted, as lines (empty side → no lines)."""
    if not text:
        return []
    return redact_head(text, MAX_DIFF_PREVIEW_CHARS, SUMMARY_REDACT_LOOKAHEAD_CHARS).split("\n")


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
        for key in _TOOL_INPUT_TEXT_KEYS:
            text = _summary_string(value.get(key))
            if text:
                parts.append(f"{key}={text}")
        churn = _edit_churn(value)
        for key in _TOOL_INPUT_INT_KEYS:
            text = _summary_int_field(value.get(key))
            # A count the harness supplied wins; the derived pair only fills
            # the gap Claude's Edit leaves.
            if text is None and churn is not None:
                if key == "lines_added":
                    text = str(churn[0])
                elif key == "lines_removed":
                    text = str(churn[1])
            if text is not None:
                parts.append(f"{key}={text}")
        if parts:
            # The text keys hold no name/value pairing for key-aware
            # redaction to see; the text rules judge them as they stand.
            return _truncate_summary_text(" ".join(parts))
        return _summary_json(value)
    if value is None:
        return None
    if isinstance(value, list):
        return _summary_json(value)
    return _truncate_summary_text(json.dumps(value, separators=(",", ":"), default=str))


def _summary_json(value: dict[str, Any] | list[Any]) -> str:
    """A tool input with no known text key, as JSON, redacted BY KEY first.

    Flattened to text, ``{"name": "DB_PASSWORD", "value": "…"}`` or
    ``{"password": "…"}`` loses the key the redactor judges the value by,
    and only the text rules would see it under ``input_summary``. Bounded:
    only the head the summary shows is redacted.
    """
    return redact_json_preview(value, MAX_SUMMARY_TEXT_CHARS, SUMMARY_REDACT_LOOKAHEAD_CHARS)


_CODEX_TOOL_CALL_TYPES: frozenset[str] = frozenset(
    {"function_call", "local_shell_call", "custom_tool_call"}
)
_CODEX_TOOL_OUTPUT_TYPES: frozenset[str] = frozenset(
    {"function_call_output", "local_shell_call_output", "custom_tool_call_output"}
)


def _summary_flag(value: Any) -> bool:
    """True for a real ``True`` or the JSONB text projection ``"true"``."""
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _summary_int(value: Any) -> int | None:
    # ``bool`` is an ``int`` subclass; an ``exit_code`` of ``True`` is a
    # malformed payload, not exit status 1.
    if isinstance(value, bool):
        return None
    return value if isinstance(value, int) else None


def _summarize_reasoning_text(value: Any) -> str | None:
    """Flatten a Codex ``reasoning`` summary/content field to one string."""
    if isinstance(value, str):
        return _summary_string(value)
    if not isinstance(value, list):
        return None
    parts: list[str] = []
    for entry in value:
        if isinstance(entry, str):
            parts.append(entry)
            continue
        record = _summary_record(entry)
        if not record:
            continue
        text = _first_summary_string(record, "text", "summary", "content")
        if text:
            parts.append(text)
    joined = "\n\n".join(p for p in parts if p)
    return _truncate_summary_text(joined) if joined else None


def _prose_block(block_type: str, raw: Any) -> dict[str, Any] | None:
    """A ``text``/``thinking`` block that SAYS when its tail was clipped.

    Summary mode is the only mode the conversation reader requests, so a
    500-char cap silently ate the rest of a long answer: the reader expanded
    the block and still saw 500 characters with nothing on screen saying more
    existed, and a search hit past the cut pointed at text that could never be
    displayed. ``truncated`` is what lets the reader offer the same
    full-payload fetch it already offers for an edit's full diff.
    """
    text = _raw_summary_string(raw)
    if text is None:
        return None
    clipped, cut = _truncate_summary_text_flagged(text)
    block: dict[str, Any] = {"type": block_type, "text": clipped}
    if cut:
        block["truncated"] = True
    return block


def _claude_content_block(record: dict[str, Any]) -> dict[str, Any] | None:
    """Project one Claude ``message.content`` entry to a reader block.

    Unrecognised block types return ``None`` — the reader renders what
    it understands, and an unknown block is better dropped than shown
    as an empty bubble.
    """
    block_type = record.get("type")
    if block_type == "text":
        return _prose_block("text", record.get("text"))
    if block_type == "redacted_thinking":
        return {"type": "thinking", "redacted": True}
    if block_type == "thinking":
        raw = record.get("thinking")
        if _raw_summary_string(raw) is None:
            raw = record.get("text")
        return _prose_block("thinking", raw)
    if block_type == "tool_use":
        block: dict[str, Any] = {"type": "tool_use"}
        block_id = _summary_string(record.get("id"))
        if block_id:
            block["id"] = block_id
        block["name"] = _summary_string(record.get("name")) or "tool"
        raw_input = record.get("input")
        input_summary = _summarize_tool_input(raw_input)
        if input_summary:
            block["input_summary"] = input_summary
        diff_preview = _edit_diff_preview(raw_input)
        if diff_preview:
            block["diff_preview"] = diff_preview
        return block
    if block_type == "tool_result":
        block = {"type": "tool_result"}
        tool_use_id = _summary_string(record.get("tool_use_id"))
        if tool_use_id:
            block["tool_use_id"] = tool_use_id
        if _summary_flag(record.get("is_error")):
            block["is_error"] = True
        text, truncated = _summarize_content_blocks_flagged(record.get("content"))
        if text:
            block["text"] = text
            if truncated:
                block["truncated"] = True
        return block
    return None


def _codex_inner_blocks(inner: dict[str, Any]) -> list[dict[str, Any]]:
    """Project a Codex ``payload.payload`` response item to reader blocks."""
    inner_type = _summary_string(inner.get("type"))
    if inner_type in _CODEX_TOOL_CALL_TYPES:
        block: dict[str, Any] = {"type": "tool_use"}
        call_id = _first_summary_string(inner, "call_id", "id")
        if call_id:
            block["id"] = call_id
        block["name"] = _first_summary_string(inner, "name", "tool", "tool_name") or "tool"
        raw_input = (
            inner.get("arguments")
            if inner.get("arguments") is not None
            else inner.get("input")
            if inner.get("input") is not None
            else inner.get("action")
        )
        input_summary = _summarize_tool_input(raw_input)
        if input_summary:
            block["input_summary"] = input_summary
        # Codex ships its edit arguments as a JSON STRING, so the raw value is
        # the wrong shape for the dict-only reader above until it is decoded.
        diff_preview = _edit_diff_preview(_decoded_tool_input(raw_input))
        if diff_preview:
            block["diff_preview"] = diff_preview
        return [block]
    if inner_type in _CODEX_TOOL_OUTPUT_TYPES:
        block = {"type": "tool_result"}
        call_id = _first_summary_string(inner, "call_id", "id")
        if call_id:
            block["tool_use_id"] = call_id
        raw_output = inner.get("output")
        text = _first_summary_string(inner, "output", "content", "text", "stdout", "stderr")
        if text:
            block["text"] = text
        exit_code = _summary_int(inner.get("exit_code") or inner.get("exitCode"))
        # Codex ships NEITHER ``is_error`` nor ``exit_code`` on a
        # ``function_call_output``: the only thing that says a command failed
        # is the ``process exited with code N`` signature inside ``output``
        # (see the repo's own ``codex/tool_result_nonzero_exit.json``).
        # Reading the numeric key alone rendered every failed Codex shell
        # call as ``data-status="ok"``.
        if exit_code or codex_output_error_type(raw_output) is not None:
            block["is_error"] = True
        return [block]
    if inner_type == "reasoning":
        for key in ("summary", "content", "text"):
            text = _summarize_reasoning_text(inner.get(key))
            if text:
                return [{"type": "thinking", "text": text}]
    return []


def _grok_tool_call_blocks(calls: list[Any]) -> list[dict[str, Any]]:
    """One block per Grok ``tool_calls`` entry, not just the first."""
    blocks: list[dict[str, Any]] = []
    for call in calls:
        record = _summary_record(call)
        if not record:
            continue
        block: dict[str, Any] = {"type": "tool_use"}
        call_id = _first_summary_string(record, "id", "tool_call_id", "call_id")
        if call_id:
            block["id"] = call_id
        block["name"] = _first_summary_string(record, "name", "tool", "tool_name") or "tool"
        raw_input = record.get("arguments")
        if raw_input is None:
            raw_input = record.get("input")
        input_summary = _summarize_tool_input(raw_input)
        if input_summary:
            block["input_summary"] = input_summary
        diff_preview = _edit_diff_preview(_decoded_tool_input(raw_input))
        if diff_preview:
            block["diff_preview"] = diff_preview
        blocks.append(block)
    return blocks


def _cap_summary_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(blocks) <= MAX_SUMMARY_BLOCKS:
        return blocks
    kept = MAX_SUMMARY_BLOCKS - 1
    return [*blocks[:kept], {"type": "truncated", "dropped": len(blocks) - kept}]


def _cap_summary_block_text(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Spend one per-event text budget across a block list, in order.

    The count cap above bounds how MANY blocks an event carries; this
    bounds how much text they carry between them. Applied after the
    projection rather than inside it so every provider branch is covered
    by one rule.
    """
    remaining = MAX_SUMMARY_BLOCKS_TEXT_CHARS
    remaining_diff = MAX_SUMMARY_BLOCKS_DIFF_CHARS
    for block in blocks:
        for key in ("text", "input_summary"):
            value = block.get(key)
            if not isinstance(value, str) or not value:
                continue
            allowance = min(MAX_SUMMARY_TEXT_CHARS, max(MIN_SUMMARY_BLOCK_TEXT_CHARS, remaining))
            block[key], cut = _truncate_summary_text_flagged(value, allowance)
            remaining -= len(block[key])
            # A block the BUDGET clipped is just as truncated as one the
            # per-string cap clipped, and the reader offers the full payload
            # off this flag alone.
            if key == "text" and cut:
                block["truncated"] = True
        diff = block.get("diff_preview")
        if isinstance(diff, str) and diff:
            allowance = min(
                MAX_DIFF_PREVIEW_CHARS, max(MIN_SUMMARY_BLOCK_DIFF_CHARS, remaining_diff)
            )
            block["diff_preview"] = _truncate_summary_text(diff, allowance)
            remaining_diff -= len(block["diff_preview"])
    return blocks


#: Top-level keys that carry a tool-call identity, in precedence order. One
#: tuple so a call and its result are looked up by the SAME rule — an id read
#: on one side and not the other is worse than no id at all.
_TOOL_IDENTITY_KEYS: tuple[str, ...] = ("tool_use_id", "tool_call_id", "call_id", "id")


def _flat_tool_blocks(event_type: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Blocks for a standalone ``tool_call`` / ``tool_result`` EVENT.

    Claude batches its calls and results inside ``message.content`` and Codex
    inside ``payload.payload``; Grok (and the flat Claude shape) ship one
    event per call with the identity at the TOP level. Summary mode used to
    copy only the output text on that path, so the ids — which are on the
    wire — were thrown away and the reader had to fall back to pairing
    results with calls by arrival order. Two calls whose results came back
    out of issue order then had their outputs, their ``is_error`` and their
    derived durations attached to each other's cards, silently.
    """
    identity = _first_summary_string(payload, *_TOOL_IDENTITY_KEYS)
    if event_type == "tool_result":
        block: dict[str, Any] = {"type": "tool_result"}
        if identity:
            block["tool_use_id"] = identity
        raw_output = payload.get("output")
        # RAW, never ``_first_summary_string``: that clips to 500 chars, which
        # would make the truncation flag below unreachable on exactly the long
        # output it exists for.
        raw_text: Any = None
        for key in ("content", "text", "output", "stdout", "stderr"):
            candidate = payload.get(key)
            if isinstance(candidate, list) or _raw_summary_string(candidate) is not None:
                raw_text = candidate
                break
        text, truncated = _summarize_content_blocks_flagged(raw_text)
        if text:
            block["text"] = text
            if truncated:
                block["truncated"] = True
        exit_code = _summary_int(payload.get("exit_code"))
        if exit_code is None:
            exit_code = _summary_int(payload.get("exitCode"))
        if (
            _summary_flag(payload.get("is_error"))
            or bool(exit_code)
            or codex_output_error_type(raw_output) is not None
        ):
            block["is_error"] = True
        return [block] if len(block) > 1 else []
    if event_type == "tool_call":
        name = _first_summary_string(payload, "name", "tool", "tool_name")
        raw_input = (
            payload.get("input")
            if payload.get("input") is not None
            else payload.get("arguments")
            if payload.get("arguments") is not None
            else payload.get("params")
            if payload.get("params") is not None
            else payload.get("args")
        )
        if not name and raw_input is None and not identity:
            return []
        block = {"type": "tool_use", "name": name or "tool"}
        if identity:
            block["id"] = identity
        input_summary = _summarize_tool_input(raw_input)
        if input_summary:
            block["input_summary"] = input_summary
        diff_preview = _edit_diff_preview(_decoded_tool_input(raw_input))
        if diff_preview:
            block["diff_preview"] = diff_preview
        return [block]
    return []


def _summarize_payload_blocks(
    event_type: str,
    payload: dict[str, Any],
    message: dict[str, Any] | None,
    inner: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Structured per-block projection, or ``[]`` when there is none.

    The legacy summary keys flatten a turn to one ``text`` string plus
    at most one tool name, which cannot pair a call with its result,
    show parallel calls, or show thinking. This is the additive
    structure the conversation reader pairs on. Empty when the payload
    carries no genuine block structure (a bare-string ``content``), so
    callers can keep treating ``blocks`` as optional.
    """
    blocks: list[dict[str, Any]] = []
    if message and isinstance(message.get("content"), list):
        for entry in message["content"]:
            record = _summary_record(entry)
            if not record:
                continue
            block = _claude_content_block(record)
            if block:
                blocks.append(block)
    if inner:
        blocks.extend(_codex_inner_blocks(inner))
    calls = payload.get("tool_calls")
    if isinstance(calls, list):
        # A Grok assistant message carries its prose in a sibling ``content``
        # string; emitting only the calls dropped the assistant's own words
        # from the transcript entirely (see ``grok/assistant_message.json``).
        prose = _prose_block("text", payload.get("content"))
        if prose:
            blocks.append(prose)
        blocks.extend(_grok_tool_call_blocks(calls))
    if not blocks:
        blocks = _flat_tool_blocks(event_type, payload)
    return _cap_summary_block_text(_cap_summary_blocks(blocks))


#: The scalars a plumbing/marker row is FOR, by event type.
#:
#: These event classes carry no ``message`` and no ``payload.payload``, so
#: every branch of the projection above skipped them and summary mode reduced
#: them to ``{"_summary": true, "type": "<event_type>"}`` — a disclosure that
#: opens onto the event-type word the reader already had from the label. The
#: reason a tool was denied, the mode a session switched to, the model and cwd
#: it ran under, the token counts, and a spawn's agent type and task were all
#: dropped on the only payload mode the conversation view requests.
#:
#: Carried additively: nothing here replaces a legacy key.
_MARKER_SCALAR_KEYS: dict[str, tuple[str, ...]] = {
    "token_usage": (
        "input_tokens",
        "output_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
        "cache_tokens",
    ),
    "session_meta": ("model", "cwd", "version", "cli_version", "ended"),
    "turn_context": (
        "turn_id",
        "turnId",
        "permission_mode",
        "permissionMode",
        "trigger",
        "source",
    ),
    "permission_mode_change": ("mode", "permission_mode", "permissionMode", "reason"),
    "tool_denial": ("reason", "denied_reason", "message"),
    "interruption": ("reason", "message", "text"),
    "plan_update": ("status", "text", "message"),
    "subagent_spawn": (
        "subagent_type",
        "agent_type",
        "subagentType",
        "description",
        "prompt",
    ),
}

#: Keys a legacy branch may already have filled. Carried with ``setdefault``
#: so the marker pass can never overwrite what the message/inner projection
#: decided the event says.
_MARKER_SCALAR_SOFT_KEYS = frozenset({"text", "message", "status"})


def _carry_marker_scalars(
    event_type: str,
    payload: dict[str, Any],
    inner: dict[str, Any] | None,
    summary: dict[str, Any],
) -> None:
    keys = _MARKER_SCALAR_KEYS.get(event_type)
    if not keys:
        return
    # ``inner`` first, top level second: the daemon wraps some clients'
    # events one level down, and the outer payload is the more specific
    # statement when both carry the key.
    for source in (inner or {}, payload):
        for key in keys:
            raw = source.get(key)
            # ``bool`` is an ``int`` subclass and both pass through as-is: a
            # token count the reader formats and a ``ended: true`` flag it
            # tests with ``=== true`` both lose their meaning as strings.
            value: Any = raw if isinstance(raw, (bool, int)) else _summary_string(raw)
            if value is None or value == "":
                continue
            if key in _MARKER_SCALAR_SOFT_KEYS:
                summary.setdefault(key, value)
            else:
                summary[key] = value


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

    # A Claude hook line says nothing about itself at the top level — its
    # ``type`` is ``"system"``, so ``meta`` above resolves to "system" and
    # the only part that says a hook BLOCKED the step lives in
    # ``payload.attachment``. Carried additively, and only for a
    # ``hook_*`` attachment: the reader shows ``hook_blocking_error`` by
    # default and leaves every other hook behind "show plumbing", which
    # it cannot do if summary mode has already thrown the distinction
    # away.
    attachment = _summary_record(payload.get("attachment"))
    if attachment:
        attachment_type = _summary_string(attachment.get("type"))
        if attachment_type and attachment_type.startswith("hook_"):
            carried: dict[str, Any] = {"type": attachment_type}
            for stream in ("stderr", "stdout"):
                text = _summary_string(attachment.get(stream))
                if text:
                    carried[stream] = text
                    break
            summary["attachment"] = carried

    # Additive structure for the conversation reader. Every key above
    # keeps its legacy value; these only add what a flat ``text`` +
    # single tool name cannot express: call/result pairing, parallel
    # calls, thinking, and compaction boundaries.
    blocks = _summarize_payload_blocks(event_type, payload, message, inner)
    if blocks:
        summary["blocks"] = blocks

    _carry_marker_scalars(event_type, payload, inner, summary)

    for source in (payload, inner or {}):
        exit_code = _summary_int(source.get("exit_code"))
        if exit_code is None:
            exit_code = _summary_int(source.get("exitCode"))
        if exit_code is not None:
            summary["exit_code"] = exit_code
        duration = _summary_int(source.get("duration_ms"))
        if duration is None:
            duration = _summary_int(source.get("durationMs"))
        if duration is not None:
            summary["duration_ms"] = duration

    # ``meta`` above takes the FIRST of type/status/event/subtype, so a
    # Claude ``{"type": "system", "subtype": "compact_boundary"}`` line
    # resolves to "system" and loses the only part that says a
    # compaction happened. Carry the subtype when it adds something.
    subtype = _summary_string(payload.get("subtype"))
    if subtype and subtype != summary.get("type"):
        summary["subtype"] = subtype

    # The post-compaction summary turn. Same JSONB-string tolerance as
    # ``isSidechain`` below.
    if _summary_flag(payload.get("isCompactSummary")):
        summary["isCompactSummary"] = True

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


# Cap on the preserved ``_neura_original_type`` marker. The raw ``type``
# is a free-form client string, and this marker is the one place it
# becomes durable: it is stored in JSONB and it keys the
# ``unknown_event_types_24h`` breakdown on ``/health``. No real vendor
# event class is anywhere near this long, so clipping costs nothing and
# keeps an unbounded client string out of the substrate.
_MAX_ORIGINAL_TYPE_CHARS = 64


def _normalize_upload_event(ev: EventUpload) -> EventUpload:
    """Map unsupported raw event classes onto a persistable generic event.

    The telemetry daemon tails evolving code-agent JSONL streams. One
    newly-added raw event type should not violate the database CHECK
    constraint and reject an otherwise valid batch, so unknown classes
    land as ``event_msg`` with the original class preserved for later
    extractor or backfill work.

    The preserved original is clipped to ``_MAX_ORIGINAL_TYPE_CHARS``.
    That is the bound on ``type`` — enforced by absorbing, not by
    rejecting, so an over-long vendor type name cannot 422 the 999 valid
    events sitting next to it.
    """
    if ev.type in _KNOWN_TELEMETRY_EVENT_TYPES:
        return ev

    original_type = _clip(ev.type, _MAX_ORIGINAL_TYPE_CHARS)
    payload = dict(ev.payload)
    payload.setdefault("type", original_type)
    payload["_neura_original_type"] = original_type
    return ev.model_copy(update={"type": "event_msg", "payload": payload})


# Cap on the key names carried in one drift log record. A pathological
# payload with thousands of top-level keys must not turn a warning into
# a log bomb; the hash still fingerprints the *full* key set, so two
# shapes that differ past the cap remain distinguishable.
_UNKNOWN_SHAPE_MAX_KEYS = 40
# Cap on the *length* of each displayed key name, and on the displayed
# ``provider`` / ``event_type``. Every one of these is a client-chosen
# string, so without a cap a single event carrying one 500 kB key name
# writes 500 kB into the structured-log pipeline. The full key set is
# still fingerprinted by the hash, so a truncated display name costs
# nothing in distinguishability.
_UNKNOWN_SHAPE_MAX_KEY_CHARS = 64
# Cap on how many distinct shapes actually get a log record. Grouping
# bounds cardinality by *distinct* shapes, but ``type`` is client-chosen
# and a batch may carry MAX_BATCH_SIZE distinct ones — which is a
# thousand warning records from one request, and a way to drown the
# genuine drift signal this exists to surface. Past the cap we emit one
# summary record instead.
_UNKNOWN_SHAPE_MAX_GROUPS = 20


def _unknown_shape_key_hash(sorted_keys: list[str]) -> str:
    """Stable 12-hex fingerprint of a payload's full top-level key set."""
    joined = " ".join(sorted_keys)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:12]


def _clip(value: str, limit: int = _UNKNOWN_SHAPE_MAX_KEY_CHARS) -> str:
    """Trim a client-supplied string down to a log-safe display length."""
    return value if len(value) <= limit else value[:limit] + "…"


def _log_unknown_shapes(events: list[EventUpload], *, user_id: str | None) -> None:
    """Emit one drift warning per distinct ``(provider, type, key-set)``.

    ``_normalize_upload_event`` absorbs an unrecognised ``type`` into a
    generic ``event_msg`` so one vendor JSONL change cannot reject an
    otherwise valid batch. That is the right ingest behaviour and it is
    deliberately silent — which means without this, a Claude Code /
    Codex / Grok schema change lands with no operator-visible signal at
    all.

    Grouping is per *shape*, not per event: a 500-event batch of one new
    class produces one record carrying ``count=500``.

    Grouping alone is not a bound, though. ``type`` and ``tool`` are
    client-chosen, so a hostile (or merely broken) daemon can mint
    ``MAX_BATCH_SIZE`` distinct shapes in one request. Two hard caps
    make the log output per request O(1) regardless of input:

    * at most ``_UNKNOWN_SHAPE_MAX_GROUPS`` shape records, ordered by
      count descending so the loudest real drift is the part that
      survives, plus one ``telemetry.ingest.unknown_shape_suppressed``
      summary carrying the shapes and events that did not fit;
    * every client-supplied string in the record —
      ``provider``, ``event_type`` and each key name — clipped to
      ``_UNKNOWN_SHAPE_MAX_KEY_CHARS``.

    Key *names* only — no values. A payload value can hold prompt text,
    paths or secrets; a key name is schema, which is exactly what an
    operator needs to see to write the extractor.
    """
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for ev in events:
        if ev.type in _KNOWN_TELEMETRY_EVENT_TYPES:
            continue
        payload = ev.payload if isinstance(ev.payload, dict) else {}
        sorted_keys = sorted(str(k) for k in payload)
        key_hash = _unknown_shape_key_hash(sorted_keys)
        group_key = (ev.tool, ev.type, key_hash)
        group = groups.get(group_key)
        if group is None:
            groups[group_key] = {
                "top_level_keys": [_clip(k) for k in sorted_keys[:_UNKNOWN_SHAPE_MAX_KEYS]],
                "count": 1,
            }
        else:
            group["count"] += 1

    ranked = sorted(groups.items(), key=lambda item: item[1]["count"], reverse=True)
    for (provider, original_type, key_hash), group in ranked[:_UNKNOWN_SHAPE_MAX_GROUPS]:
        log.warning(
            "telemetry.ingest.unknown_shape",
            provider=_clip(provider),
            event_type=_clip(original_type),
            top_level_keys=group["top_level_keys"],
            top_level_keys_hash=key_hash,
            count=group["count"],
            user_id=user_id,
        )

    suppressed = ranked[_UNKNOWN_SHAPE_MAX_GROUPS:]
    if suppressed:
        log.warning(
            "telemetry.ingest.unknown_shape_suppressed",
            suppressed_shapes=len(suppressed),
            suppressed_events=sum(group["count"] for _key, group in suppressed),
            logged_shapes=_UNKNOWN_SHAPE_MAX_GROUPS,
            user_id=user_id,
        )


# Keys a truncation marker must carry through: without them
# ``neura.telemetry.branching`` (uuid/parentUuid/isSidechain) and the repo
# derivation (cwd/gitBranch) stop working on the truncated event.
_TRUNCATION_PRESERVED_KEYS = (
    "type",
    "_neura_original_type",
    "cwd",
    "gitBranch",
    "uuid",
    "parentUuid",
    "isSidechain",
)
_TRUNCATION_PREVIEW_CHARS = 4096
# A short scalar is cheap to copy; anything longer is exactly the bloat we
# are trying to shed, so it does not survive into the marker.
_TRUNCATION_PRESERVED_MAX_CHARS = 512


def _bound_event_payload(ev: EventUpload, *, limit: int) -> tuple[EventUpload, int, str | None]:
    """Replace an oversized payload with a truncation marker.

    Returns ``(event, original_bytes, payload_json)``. ``original_bytes``
    is 0 when the payload was under *limit* and the event is returned
    unchanged. ``payload_json`` is the encoding of the *returned*
    event's payload, threaded onto :class:`EventInput` so
    ``_payload_for_jsonb`` in the repository can bind it straight to the
    ``jsonb`` parameter instead of serializing the identical dict a
    second time. Measuring and storing used to be two independent
    ``json.dumps`` passes over the same data, which doubled JSON work on
    the hottest ingest path — synchronously, on the event loop, with no
    thread offload — for a batch that may carry tens of megabytes.

    The encoder is :func:`_payload_for_jsonb` itself, not a bare
    ``json.dumps``: it is what actually lands in the column (it strips
    NULs and lone surrogates first), so measuring with it makes the
    limit check agree with the stored size, and makes the reused string
    byte-identical to what the repo would have produced.

    Over-limit events are never rejected. One huge event must not make a
    whole batch permanently un-acceptable, because the daemon re-reads it
    from the same JSONL offset on every retry (docs/telemetry-analytics.md §7.2).

    A payload the encoder refuses is treated as over-limit (with
    ``original_bytes`` reported as ``-1``) rather than allowed to raise
    mid-handler. Nothing arriving over HTTP reaches that branch — it
    already survived a JSON decode, and ``json.dumps`` escapes lone
    surrogates instead of raising — but a marker plus a log line beats a
    500.
    """
    try:
        encoded: str | None = _payload_for_jsonb(ev.payload)
    except (TypeError, ValueError):
        encoded = None
    else:
        if encoded is not None and len(encoded) <= limit:
            return ev, 0, encoded

    marker: dict[str, Any] = {}
    for key in _TRUNCATION_PRESERVED_KEYS:
        value = ev.payload.get(key)
        if isinstance(value, bool) or (
            isinstance(value, str) and len(value) <= _TRUNCATION_PRESERVED_MAX_CHARS
        ):
            marker[key] = value
    marker["_neura_truncated"] = True
    marker["_neura_original_bytes"] = len(encoded) if encoded is not None else -1
    marker["_neura_truncated_at"] = limit
    # Redacted before the cut (team-readable, D2): a token straddling it would
    # otherwise be stored too short for its pattern and leak its prefix.
    # Key-aware, like a read: a ``{"name": "DB_PASSWORD", "value": …}`` pair
    # or a JSON-string ``arguments`` is judged by its key, not as flat text.
    marker["_neura_truncated_preview"] = (
        _truncation_preview(ev.payload) if encoded is not None else ""
    )
    return (
        ev.model_copy(update={"payload": marker}),
        marker["_neura_original_bytes"],
        _payload_for_jsonb(marker),
    )


def _truncation_preview(payload: Any) -> str:
    """An oversized payload's stored preview, or ``""`` when the redactor fails.

    Same rule as an encoder-refused payload: an event the redactor cannot
    walk keeps its marker and loses its preview (and logs), rather than 500ing
    the batch — the daemon would re-send it from the same offset forever.
    """
    try:
        return redact_json_preview(
            payload, _TRUNCATION_PREVIEW_CHARS, SUMMARY_REDACT_LOOKAHEAD_CHARS
        )
    except Exception:
        log.warning("telemetry.truncation_preview_failed", exc_info=True)
        return ""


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
    # ``git_commit`` events (agent-skills post-commit hook, project 033) are not session
    # events: they carry tool='human' and often no session. Peel them off into
    # ``telemetry_commits`` before any per-event step that could drop or reject them.
    commit_events = [ev for ev in body.events if ev.type == COMMIT_EVENT_TYPE]
    commits_stored = 0
    if commit_events:
        commits_stored = await _store_commits(
            request,
            user_id,
            [
                normalize_commit(
                    user_id,
                    ev.payload,
                    default_tool=ev.tool,
                    default_session=ev.external_session_id,
                    default_time=ev.occurred_at,
                )
                for ev in commit_events
            ],
        )
        body = body.model_copy(
            update={"events": [ev for ev in body.events if ev.type != COMMIT_EVENT_TYPE]}
        )
        if not body.events and not body.edges:
            return BatchUploadResponse(
                accepted=0,
                deduped=0,
                rejected=len(commit_events) - commits_stored,
                commits=commits_stored,
                sessions={},
            )
    sessions_repo = _sessions_repo(request)
    events_repo = _events_repo(request)
    # Clipped and count-capped for the same reason as the drift record
    # below: ``type`` is a client-chosen string with no model-layer
    # bound, so a batch of 1000 distinct 500 kB types would otherwise
    # land whole in one structured-log field. The count beside it stays
    # exact.
    unknown_event_types = sorted(
        {_clip(ev.type) for ev in body.events if ev.type not in _KNOWN_TELEMETRY_EVENT_TYPES}
    )[:_UNKNOWN_SHAPE_MAX_GROUPS]
    unknown_event_type_count = sum(
        1 for ev in body.events if ev.type not in _KNOWN_TELEMETRY_EVENT_TYPES
    )
    _log_unknown_shapes(body.events, user_id=user_id)

    # Drop events with an unknown ``tool`` — per event, never per batch,
    # and BEFORE anything that can raise a batch-level 4xx.
    #
    # Left to asyncpg an unknown tool trips ``ck_telemetry_sessions_tool``
    # and surfaces as a 500, which a retrying daemon replays byte-for-byte
    # forever. But a whole-batch 422 is not the fix either: when a daemon
    # build starts emitting a runtime the server has not been widened for
    # yet (CLAUDE.md names OpenCode and Pi as P2 runtimes), every mixed
    # batch would take 999 perfectly valid claude/codex events down with
    # it, and per §7.2 a conforming client does not replay a 4xx — so those
    # siblings would be lost outright. Drop the offenders, ingest the rest,
    # and report the count.
    #
    # Ordering is load-bearing and was a review finding: this filter used
    # to run *after* ``_canonicalize_upload_session_id``, which raises 422
    # for the whole batch when an event has neither a usable
    # ``external_session_id`` nor a recoverable one in its payload. One
    # ``tool="aider"`` event with a missing session id therefore 422'd the
    # 999 valid events beside it — permanently, since the daemon does not
    # replay a 4xx — even though the offender was going to be dropped
    # anyway. Unsupported events must be counted out of the batch before
    # any per-event step that can reject the batch.
    rejected_tool_counts: dict[str, int] = {}
    ingestable_events: list[EventUpload] = []
    for ev in body.events:
        if ev.tool in _KNOWN_TELEMETRY_TOOLS:
            ingestable_events.append(ev)
        else:
            display = _clip(ev.tool)
            rejected_tool_counts[display] = rejected_tool_counts.get(display, 0) + 1
    rejected_event_count = sum(rejected_tool_counts.values())
    if rejected_tool_counts:
        log.warning(
            "telemetry.ingest.unknown_tool",
            user_id=user_id,
            tools=sorted(rejected_tool_counts),
            rejected=rejected_event_count,
            ingested=len(ingestable_events),
            allowed=sorted(_KNOWN_TELEMETRY_TOOLS),
        )

    canonicalized_events = [_canonicalize_upload_session_id(ev) for ev in ingestable_events]
    recovered_session_id_count = sum(
        1
        for original, canonicalized in zip(ingestable_events, canonicalized_events, strict=True)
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
        # started_at for the upsert: the earliest *real* time. The daemon's
        # epoch-0 placeholder (a line with no timestamp in a chunk with none,
        # e.g. Claude's leading ``permission-mode`` / ``file-history-snapshot``
        # lines) means "unknown", and the upsert keeps the LEAST it ever saw,
        # so one placeholder would pin the session to 1970 forever.
        started = min(
            (
                e.occurred_at
                for e in normalized_events
                if (e.tool, e.external_session_id) == key and is_real_time(e.occurred_at)
            ),
            default=None,
        )
        batch_payloads = [
            e.payload
            for e in normalized_events
            if (e.tool, e.external_session_id) == key and isinstance(e.payload, dict)
        ]
        identity = session_identity_from_payloads(
            batch_payloads, atomic_id=external_session_id, tool=ev.tool
        )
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

    # 1b. Bring the batch's lineage up to date (provenance an older release
    #     left blank, roots, and the subtree of a session whose root changed),
    #     so a child that just arrived folds under its parent right away and a
    #     parent that arrived after its children gathers them. Best effort and
    #     bounded (statement timeout, walk depth, descendant cap): the hourly
    #     sweep repairs anything this misses (``sweep_lineage_range``).
    await _refresh_lineage_roots(
        sessions_repo, [str(row["id"]) for row in session_mapping.values() if row.get("id")]
    )

    # 2. Build EventInput list with internal session_id stamped in.
    #
    #    Payload truncation happens HERE and nowhere earlier. Everything that
    #    reads the *whole* payload has already run against the original:
    #    ``_canonicalize_upload_session_id`` (needs all eleven session-id
    #    candidate keys), ``_normalize_upload_event`` (stamps
    #    ``_neura_original_type``) and ``session_identity_from_payloads``
    #    above; ``edges_from_payload`` in step 4 below still iterates
    #    ``normalized_events``, i.e. the untruncated payloads. Only storage
    #    and fact derivation see the marker. Truncate any earlier and session
    #    identity silently collapses.
    payload_limit = get_settings().TELEMETRY_MAX_EVENT_PAYLOAD_BYTES
    event_inputs: list[EventInput] = []
    truncated_event_count = 0
    for ev in normalized_events:
        external_session_id = ev.external_session_id
        if external_session_id is None:
            raise HTTPException(422, "external_session_id could not be resolved")
        session_row = session_mapping[(ev.tool, external_session_id)]
        stored, original_bytes, payload_json = _bound_event_payload(ev, limit=payload_limit)
        if original_bytes:
            truncated_event_count += 1
            log.warning(
                "telemetry.ingest.payload_truncated",
                user_id=user_id,
                event_type=stored.type,
                original_bytes=original_bytes,
                limit=payload_limit,
            )
        event_inputs.append(
            EventInput(
                session_id=str(session_row["id"]),
                type=stored.type,
                payload=stored.payload,
                occurred_at=stored.occurred_at,
                idempotency_key=stored.idempotency_key,
                # Already encoded during the size check above; handing it
                # over saves the repository a second identical dumps.
                payload_json=payload_json,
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
    # Daemon-supplied sidecar edges.
    #
    # Two things have to happen before the cap, and both were review
    # findings:
    #
    # a. ``SessionEdgeUpload.tool`` and ``.rel`` are free-form client
    #    strings, and the columns behind them carry
    #    ``ck_telemetry_session_edges_tool`` / ``..._rel``. Handed
    #    straight to ``upsert_edge`` an unrecognised value is an
    #    unhandled CheckViolation → HTTP 500 → a 5xx the daemon replays
    #    forever, which permanently wedges that user's whole event queue
    #    (§7.2). This is the same hazard ``EventUpload.tool`` validation
    #    exists for, on the sibling axis. Same contract: drop and count,
    #    never 4xx the batch and never let it reach asyncpg.
    # b. The cap must be applied to the edges that are NOT yet stored.
    #    The sidecar recomputes the full set on every upload and that set
    #    only grows, so slicing the raw request re-sends the same leading
    #    ``MAX_EDGES_PER_BATCH`` every time and edge 2001 is never
    #    reached — permanent loss, not the transient "it reappears next
    #    upload" the old comment claimed. Subtracting the already-stored
    #    links makes each upload advance by up to the cap in *new* edges.
    candidate_edges: list[tuple[tuple[str, str, str, str], SessionEdgeUpload]] = []
    rejected_edge_counts: dict[str, int] = {}
    for edge in body.edges:
        matched = {
            edge.src_external_id,
            edge.dst_external_id,
        }
        tool = edge.tool or next(
            (t for (t, ext) in session_mapping if ext in matched),
            (normalized_events[0].tool if normalized_events else "codex"),
        )
        if tool not in _KNOWN_TELEMETRY_TOOLS or edge.rel not in _KNOWN_TELEMETRY_EDGE_RELS:
            display = f"{_clip(tool)}:{_clip(edge.rel)}"
            rejected_edge_counts[display] = rejected_edge_counts.get(display, 0) + 1
            continue
        edge_key = (tool, edge.src_external_id, edge.dst_external_id, edge.rel)
        if edge_key in seen_edges:
            continue
        seen_edges.add(edge_key)
        candidate_edges.append((edge_key, edge))

    rejected_edge_count = sum(rejected_edge_counts.values())
    if rejected_edge_counts:
        log.warning(
            "telemetry.ingest.unknown_edge",
            user_id=user_id,
            edges=sorted(rejected_edge_counts)[:_UNKNOWN_SHAPE_MAX_GROUPS],
            rejected=rejected_edge_count,
            allowed_tools=sorted(_KNOWN_TELEMETRY_TOOLS),
            allowed_rels=sorted(_KNOWN_TELEMETRY_EDGE_RELS),
        )

    already_stored = await sessions_repo.existing_edge_keys(
        user_id=user_id,
        src_external_ids=[key[1] for key, _ in candidate_edges],
    )
    pending_edges = [(key, edge) for key, edge in candidate_edges if key not in already_stored]

    # Each edge costs one awaited round trip, so the cap is real work
    # control. What is dropped here is genuinely transient: the sidecar
    # re-sends it next upload and it will be at the front of the queue,
    # because everything ahead of it is stored by then.
    edges_dropped = max(0, len(pending_edges) - MAX_EDGES_PER_BATCH)
    if edges_dropped:
        log.warning(
            "telemetry.ingest.edges_truncated",
            user_id=user_id,
            supplied=len(body.edges),
            pending=len(pending_edges),
            persisted=MAX_EDGES_PER_BATCH,
            dropped=edges_dropped,
        )
    for edge_key, edge in pending_edges[:MAX_EDGES_PER_BATCH]:
        tool = edge_key[0]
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
        truncated_event_count=truncated_event_count,
        rejected_event_count=rejected_event_count,
        edges_dropped=edges_dropped,
        edges_rejected=rejected_edge_count,
        # The cheap per-batch derivation signal. ``/health``'s
        # ``derivation_gap_count`` is the authoritative one, but it is a
        # 24h scan; this is the number an operator greps for right after
        # a vendor JSONL change lands.
        derivation_failures=result.derivation_failures,
    )

    return BatchUploadResponse(
        accepted=result.accepted,
        deduped=result.deduped,
        truncated=truncated_event_count,
        rejected=rejected_event_count + len(commit_events) - commits_stored,
        commits=commits_stored,
        edges_dropped=edges_dropped,
        edges_rejected=rejected_edge_count,
        sessions={
            ext_id: str(session_row["id"])
            for (_tool, ext_id), session_row in session_mapping.items()
        },
        session_keys={
            f"{tool}:{ext_id}": str(session_row["id"])
            for (tool, ext_id), session_row in session_mapping.items()
        },
    )


# ---------------------------------------------------------------------------
# Git contexts (git-context contract v1, telemetry migration 017)
# ---------------------------------------------------------------------------

# Contract: 1..500 entries per request; more is a 413 ``too_many_entries``
# (never a 422 — the daemon treats a 413 as "split the batch").
MAX_GIT_CONTEXT_ENTRIES = 500
# Contract: 1 MiB of JSON. Checked on the *inflated* body, after
# ``GzipRequestMiddleware`` — the wire bytes are already bounded by
# ``RequestBodyLimitMiddleware`` exactly as for ``/events``.
MAX_GIT_CONTEXT_BODY_BYTES = 1024 * 1024
_MAX_GIT_PATH_CHARS = 4096
# ``resolver_version`` is stored as Postgres ``integer``.
_PG_INT_MAX = 2_147_483_647
# Re-attribution sweeps allowed to run at once in this process. Each holds
# a telemetry-pool connection (pool max 10) for its scans and chunk
# transactions; live ingest and dashboards must keep the rest.
MAX_CONCURRENT_GIT_CONTEXT_SWEEPS = 2


class GitContextEntry(BaseModel):
    """One entry of a ``POST /git-context`` body.

    Validated one at a time: a malformed entry is counted ``rejected``
    and its siblings are still stored, for the same reason ``/events``
    drops a bad event rather than 422ing the batch.
    """

    root_path: str = Field(..., min_length=1, max_length=_MAX_GIT_PATH_CHARS)
    observed_path: str | None = Field(default=None, max_length=_MAX_GIT_PATH_CHARS)
    kind: Literal["cwd", "touched_path"]
    remote_url: str | None = Field(default=None, max_length=2048)
    branch: str | None = Field(default=None, max_length=255)
    commit: str | None = Field(default=None, max_length=128)
    is_worktree: bool = False
    main_repo_path: str | None = Field(default=None, max_length=_MAX_GIT_PATH_CHARS)
    captured_at: datetime | None = None
    resolver_version: int | None = Field(default=None, ge=0, le=_PG_INT_MAX)


class GitContextUploadResponse(BaseModel):
    accepted: int
    unchanged: int
    rejected: int


async def _refresh_lineage_roots(sessions_repo: Any, session_ids: list[str]) -> None:
    """Re-root ingested sessions; never fails the upload (the sweep heals)."""
    refresh = getattr(sessions_repo, "refresh_lineage_roots", None)
    if refresh is None or not session_ids:
        return
    try:
        await refresh(session_ids)
    except Exception:
        log.warning(
            "telemetry.lineage_refresh_failed", session_count=len(session_ids), exc_info=True
        )


def _blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _has_nul(*values: str | None) -> bool:
    return any(v is not None and "\x00" in v for v in values)


def _git_context_upsert(raw: Any) -> GitContextUpsert | None:
    """Validate + normalise one entry, or ``None`` to count it rejected.

    Everything the database would refuse is refused *here*, per entry:
    the upsert is one multi-row statement, so a single value Postgres
    cannot store (a NUL in a text column, an ``integer`` overflow) would
    otherwise fail every sibling and 5xx a batch the daemon then retries
    forever.
    """
    try:
        entry = GitContextEntry.model_validate(raw)
    except ValidationError:
        return None
    if _has_nul(
        entry.root_path,
        entry.observed_path,
        entry.remote_url,
        entry.branch,
        entry.commit,
        entry.main_repo_path,
    ):
        return None
    root = normalize_root_path(entry.root_path)
    if root is None:
        return None
    # Userinfo stripped again server-side, then the host-checked GitHub
    # parse. A non-GitHub remote is kept with owner/name NULL.
    remote_url, repo_owner, repo_name = parse_remote(_blank_to_none(entry.remote_url))
    captured_at = entry.captured_at
    if captured_at is not None and captured_at.tzinfo is None:
        captured_at = captured_at.replace(tzinfo=UTC)
    return GitContextUpsert(
        root_path=root,
        kind=entry.kind,
        observed_path=_blank_to_none(entry.observed_path),
        remote_url=remote_url,
        repo_owner=repo_owner,
        repo_name=repo_name,
        branch=_blank_to_none(entry.branch),
        commit=_blank_to_none(entry.commit),
        is_worktree=entry.is_worktree,
        main_repo_path=normalize_root_path(entry.main_repo_path) if entry.is_worktree else None,
        captured_at=captured_at,
        resolver_version=entry.resolver_version,
    )


# Single-flight per (user, host): roots queued while that host's sweep is
# running are drained by the running sweep instead of starting a second
# one over the same sessions (they would fail each other on the lock
# timeout). Per process; the ``reattribution_pending`` column is what
# makes the work durable across processes and restarts.
_git_context_sweep_pending: dict[tuple[str, str], set[str]] = {}
_git_context_sweep_running: set[tuple[str, str]] = set()
_git_context_sweep_gate: tuple[asyncio.AbstractEventLoop, asyncio.Semaphore] | None = None


def _git_context_sweep_semaphore() -> asyncio.Semaphore:
    """Process-wide cap on concurrent sweeps, bound to the running loop."""
    global _git_context_sweep_gate
    loop = asyncio.get_running_loop()
    if _git_context_sweep_gate is None or _git_context_sweep_gate[0] is not loop:
        _git_context_sweep_gate = (loop, asyncio.Semaphore(MAX_CONCURRENT_GIT_CONTEXT_SWEEPS))
    return _git_context_sweep_gate[1]


async def _reattribute_git_contexts(
    repo: Any,
    *,
    user_id: str,
    hostname: str,
    root_paths: list[str],
) -> None:
    """Background half of ``POST /git-context``: apply new roots to old sessions.

    Runs after the response is sent, so the daemon never waits on it and a
    failure here can never turn a stored context into a 5xx the daemon
    would replay. Coalesced per (user, host) and capped process-wide
    (:data:`MAX_CONCURRENT_GIT_CONTEXT_SWEEPS`); bounded inside the
    repository (session cap, statement and lock timeouts). Whatever it
    does not finish stays ``reattribution_pending`` for the next upload.
    """
    key = (user_id, hostname)
    _git_context_sweep_pending.setdefault(key, set()).update(root_paths)
    if key in _git_context_sweep_running:
        return
    _git_context_sweep_running.add(key)
    try:
        while True:
            batch = _git_context_sweep_pending.pop(key, set())
            if not batch:
                return
            async with _git_context_sweep_semaphore():
                await _reattribute_git_contexts_once(
                    repo, user_id=user_id, hostname=hostname, root_paths=sorted(batch)
                )
    finally:
        _git_context_sweep_running.discard(key)


async def _reattribute_git_contexts_once(
    repo: Any,
    *,
    user_id: str,
    hostname: str,
    root_paths: list[str],
) -> None:
    try:
        result = await repo.reattribute(user_id=user_id, hostname=hostname, root_paths=root_paths)
    except Exception:
        log.exception(
            "telemetry.git_context.reattribution_failed",
            user_id=user_id,
            hostname=hostname,
            roots=len(root_paths),
        )
        return
    log.info(
        "telemetry.git_context.reattributed",
        user_id=user_id,
        hostname=hostname,
        roots=len(root_paths),
        **result.as_log_fields(),
    )


class CommitUpload(BaseModel):
    """One ``post-commit`` hook report (fields: :mod:`neura.telemetry.commits`)."""

    sha: str = Field(..., max_length=64)
    remote_url: str | None = Field(default=None, max_length=2048)
    branch: str | None = Field(default=None, max_length=1024)
    cwd: str | None = Field(default=None, max_length=4096)
    committed_at: datetime
    tool: str = Field(default="human", max_length=32)
    session_id: str | None = Field(default=None, max_length=255)


class CommitBatchUpload(BaseModel):
    commits: list[CommitUpload] = Field(..., min_length=1, max_length=MAX_BATCH_SIZE)


class CommitBatchResponse(BaseModel):
    accepted: int
    rejected: int


async def _store_commits(request: Request, user_id: str, records: list[CommitRecord | None]) -> int:
    """Upsert the valid records; returns how many were stored (0 when the repo is absent)."""
    valid = [r for r in records if r is not None]
    repo = getattr(_ctx(request), "telemetry_commit_repo", None)
    if not valid or repo is None:
        if valid:
            log.warning("telemetry.commits.repo_unavailable", user_id=user_id, n=len(valid))
        return 0
    stored = await repo.upsert_many(valid)
    log.info(
        "telemetry.commits.batch", user_id=user_id, stored=stored, invalid=len(records) - len(valid)
    )
    return len(valid)


@telemetry_router.post(
    "/commits",
    response_model=CommitBatchResponse,
    status_code=200,
    summary="Upload git commits reported by the post-commit hook (project 033).",
)
async def upload_commits(body: CommitBatchUpload, request: Request) -> CommitBatchResponse:
    """Tool-agnostic commit log. Invalid items are counted in ``rejected``, never a 4xx."""
    user_id = _user_id(request)
    records = [normalize_commit(user_id, c.model_dump()) for c in body.commits]
    stored = await _store_commits(request, user_id, records)
    if stored == 0 and any(r is not None for r in records):
        raise HTTPException(503, "Telemetry commit repo not available")
    return CommitBatchResponse(accepted=stored, rejected=len(records) - stored)


@telemetry_router.post(
    "/git-context",
    response_model=GitContextUploadResponse,
    status_code=200,
    summary="Upsert daemon-resolved git toplevels for one host.",
    responses={413: {"description": "Body over 1 MiB, or more than 500 entries."}},
)
async def upload_git_context(
    request: Request,
    background_tasks: BackgroundTasks,
) -> Any:
    """Git-context contract v1 (``docs/telemetry-ingest.md`` §4.1).

    The body is parsed by hand rather than bound to a Pydantic model so
    the contract's status codes hold: the entry cap is a 413 with
    ``{"error": "too_many_entries"}`` (a model ``max_length`` would 422),
    and one malformed entry is ``rejected`` instead of failing the batch.
    """
    user_id = _user_id(request)
    repo = _git_context_repo(request)

    raw = await request.body()
    if len(raw) > MAX_GIT_CONTEXT_BODY_BYTES:
        return JSONResponse(status_code=413, content={"error": "body_too_large"})
    try:
        body = json.loads(raw)
    except ValueError:
        raise HTTPException(422, "body must be JSON") from None
    if not isinstance(body, dict):
        raise HTTPException(422, "body must be a JSON object")
    hostname = body.get("hostname")
    if (
        not isinstance(hostname, str)
        or not hostname.strip()
        or len(hostname) > 255
        or "\x00" in hostname
    ):
        raise HTTPException(422, "hostname must be a non-empty string (<= 255 chars)")
    hostname = hostname.strip()
    entries = body.get("entries")
    if not isinstance(entries, list) or not entries:
        raise HTTPException(422, "entries must be a non-empty list")
    if len(entries) > MAX_GIT_CONTEXT_ENTRIES:
        return JSONResponse(status_code=413, content={"error": "too_many_entries"})

    upserts: list[GitContextUpsert] = []
    rejected = 0
    for item in entries:
        upsert = _git_context_upsert(item)
        if upsert is None:
            rejected += 1
        else:
            upserts.append(upsert)

    result = await repo.upsert_many(user_id=user_id, hostname=hostname, entries=upserts)
    # New roots refused by the per-host cap.
    rejected += int(getattr(result, "rejected", 0) or 0)
    if result.reattribute_roots:
        background_tasks.add_task(
            _reattribute_git_contexts,
            repo,
            user_id=user_id,
            hostname=hostname,
            root_paths=list(result.reattribute_roots),
        )

    log.info(
        "telemetry.git_context.batch",
        user_id=user_id,
        hostname=hostname,
        entries=len(entries),
        accepted=result.accepted,
        unchanged=result.unchanged,
        rejected=rejected,
        reattribute_roots=len(result.reattribute_roots),
    )
    return GitContextUploadResponse(
        accepted=result.accepted,
        unchanged=result.unchanged,
        rejected=rejected,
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
    summary="List telemetry sessions (yours, or the team's), newest activity first.",
)
async def list_sessions(
    request: Request,
    response: Response,
    scope: _TranscriptScopeParam = "mine",
    user_id: str | None = Query(
        default=None,
        description="Only this owner's sessions. With scope=mine it must be the caller.",
    ),
    tool: str | None = Query(default=None),
    repo_key: str | None = Query(
        default=None,
        description=(
            "Filter sessions to a single repo facet key (``GET /repos``): the session's own "
            "repository or one it also worked in, every telemetry spelling of a catalog "
            f"repository included. Pass ``{REPO_KEY_NONE_SENTINEL}`` for sessions with no "
            "catalog repository (none, or a name like ``workspace``)."
        ),
    ),
    cursor: str | None = Query(default=None),
    view: _SessionViewParam = "full",
    limit: int = Query(default=50, ge=1, le=MAX_SESSIONS_LIMIT),
    roll_up_children: bool = Query(
        default=True,
        description=(
            "List family roots only (the default). A session another agent or a "
            "program launched (a subagent, a workflow run or one of its agents) is "
            "never a top-level row when its parent was captured: it is reached from "
            "the parent's ``/sessions/{id}/tree``. Every facet matches a root when "
            "the root or any session below it matches. Agent runs whose launcher "
            "was never captured are listed by ``orphans=true`` instead. Pass "
            "``false`` for the flat list of every session, children included."
        ),
    ),
    orphans: bool = Query(
        default=False,
        description=(
            "With ``roll_up_children`` (the default): list the agent runs whose "
            "launcher was never captured instead of the sessions people started. "
            "A child naming a parent that was never uploaded, a subagent or "
            "workflow kind with no parent link, or a session a program started "
            "(``codex exec``, Codex launched by Claude Code). Each row carries "
            "``orphan_reason``. Ignored when ``roll_up_children=false``."
        ),
    ),
    since: _SinceParam = None,
    has_errors: bool = Query(
        default=False,
        description="Only sessions with hook blocks, tool denials or a stuck loop.",
    ),
    has_issue_ref: bool = Query(
        default=False, description="Only sessions carrying a GitHub issue reference."
    ),
) -> SessionListResponse:
    started_at = perf_counter()
    owner = _owner_filter(_team_reader(request), scope=scope, user_id=user_id)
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
        user_id=owner,
        tool=tool,
        repo_name=repo_name_filter,
        repo_name_is_null=repo_name_is_null,
        before_last_event_at=before_lea,
        before_id=before_id,
        view=view,
        # Over-fetch one to know whether there's a next page.
        limit=limit + 1,
        roll_up_children=roll_up_children,
        orphans=orphans and roll_up_children,
        since=since,
        has_errors=has_errors,
        has_issue_ref=has_issue_ref,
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

    # Build the canonical-repo registry index ONCE per request and enrich
    # every row from it, in both projections. The summary path used to skip
    # it to keep the payload compact; the compactness was real and the cost
    # was that `/transcripts` — which fetches nothing else — could never say
    # a repo was linked, and printed "Not linked · <cwd basename>" beside a
    # facet rail whose counts came from the enriched `/telemetry/repos`.
    # The index is cached (Redis, else in-process LRU) and never raises.
    index = await _build_repo_registry_index(request)
    names = await transcript_owner_names(_ctx(request), (r.get("user_id") for r in page))
    digests = await _digest_titles(_ctx(request), (r.get("id") for r in page))
    if view == "summary":
        sessions = [
            _row_to_session_summary(r, index, owner_names=names, digests=digests) for r in page
        ]
    else:
        sessions = [_row_to_session(r, index, owner_names=names, digests=digests) for r in page]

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
    "/sessions/count",
    response_model=SessionCountResponse,
    summary="How many sessions GET /sessions lists for the same facets (no paging).",
)
async def count_sessions(
    request: Request,
    scope: _TranscriptScopeParam = "mine",
    user_id: str | None = Query(default=None),
    tool: str | None = Query(default=None),
    repo_key: str | None = Query(default=None),
    roll_up_children: bool = Query(default=True),
    orphans: bool = Query(default=False),
    since: _SinceParam = None,
    has_errors: bool = Query(default=False),
    has_issue_ref: bool = Query(default=False),
) -> SessionCountResponse:
    """The size of the list ``GET /sessions`` would page through.

    Same parameters and the same WHERE, minus the cursor. The transcripts
    rail asks it for ``orphans=true`` with the facets the reader has set, so
    the number beside "No captured parent" is the length of the list that
    toggle opens.
    """
    owner = _owner_filter(_team_reader(request), scope=scope, user_id=user_id)
    sessions_repo = _sessions_repo(request)
    counter = getattr(sessions_repo, "count_for_user", None)
    if counter is None:
        raise HTTPException(503, "Session counts are not available")
    count = await counter(
        user_id=owner,
        tool=tool,
        repo_name=repo_key if repo_key and repo_key != REPO_KEY_NONE_SENTINEL else None,
        repo_name_is_null=repo_key == REPO_KEY_NONE_SENTINEL,
        roll_up_children=roll_up_children,
        orphans=orphans and roll_up_children,
        since=since,
        has_errors=has_errors,
        has_issue_ref=has_issue_ref,
    )
    return SessionCountResponse(count=int(count))


#: Deepest family a search cursor may page to. Relevance pages that deep are
#: noise; past it a crafted cursor would reach Postgres' bigint ``OFFSET``
#: bound and surface as a 500 rather than a 400.
MAX_SEARCH_OFFSET = 10_000


def _encode_offset_cursor(offset: int) -> str:
    raw = json.dumps({"o": offset}, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_offset_cursor(cursor: str) -> int:
    """Decode a cross-session search cursor (an offset into ranked families).

    Search results are relevance-ordered, so the cursor is a position, not a
    keyset. ``ValueError`` on anything else — including a cursor from the
    pre-L1 search, whose keyset no longer means anything.
    """
    pad = "=" * (-len(cursor) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(cursor + pad))
        offset = payload["o"]
    except (ValueError, KeyError, TypeError) as e:
        raise ValueError(f"Invalid cursor: {e}") from None
    # The server only mints integers. ``int()`` of what JSON also decodes
    # (``Infinity`` → OverflowError, ``NaN``, ``2.5``, ``true``, ``"7"``)
    # either raised past the except or quietly coerced.
    if not isinstance(offset, int) or isinstance(offset, bool):
        raise ValueError("Invalid cursor: offset is not an integer")
    if offset < 0:
        raise ValueError("Invalid cursor: negative offset")
    if offset > MAX_SEARCH_OFFSET:
        raise ValueError("Invalid cursor: offset too large")
    return offset


def _speaker_event_type(speaker: str) -> str:
    """The legacy ``event_type`` of a hit: who spoke, as a message type."""
    return "user_message" if speaker in {"human", "parent_agent"} else "assistant_message"


async def _lift_stale_family_roots(
    sessions_repo: Any,
    page: list[Any],
    by_id: dict[str, dict[str, Any]],
) -> tuple[list[Any], list[dict[str, Any]], set[str]]:
    """Surface each hit as the root the session list shows for its family.

    A hit's family root is resolved when its text is projected. A subagent
    projected before its parent was uploaded is its own (provisional) root
    until the hourly root refresh moves it, and in that window search showed
    an agent run as a family of its own, which the session list never does.
    A hit whose root has a captured parent (``parent_listed``) is relabelled
    to the top of its family, the matches become that family's matches, and
    hits that turn out to share a root merge into the better-ranked one.

    Returns the page, the root rows it had to fetch, and the roots whose hit
    carries a digest written for a different (provisional) family: that
    digest's snippet still explains the match, but its title must not label
    the real root. Best effort: any failure leaves the page as ranked.

    Merging is per page. Pages are offsets into the ranking, so a lifted hit
    on page 1 and the real root's own hit on page 2 both carry the root's id:
    the transcripts page keeps the first card per family across its pages
    (``dedupeFamilies``), and an MCP caller paging by cursor sees the root
    twice, once per page, until the hourly family-root refresh re-keys the
    child's text and the two hits become one.
    """
    stale = [
        hit.family_root_session_id
        for hit in page
        if (by_id.get(hit.family_root_session_id) or {}).get("parent_listed")
    ]
    resolver = getattr(sessions_repo, "resolve_family_tops", None)
    if not stale or resolver is None:
        return page, [], set()
    try:
        tops = await resolver(stale)
        missing = sorted({top for top in tops.values() if top not in by_id})
        extra = await sessions_repo.list_summaries_by_ids(missing) if missing else []
    except Exception:
        log.warning("telemetry.search_root_lift_failed", exc_info=True)
        return page, [], set()
    for row in extra:
        by_id[str(row["id"])] = row
    foreign: set[str] = set()
    out: list[Any] = []
    position: dict[str, int] = {}
    for hit in page:
        root = tops.get(hit.family_root_session_id, hit.family_root_session_id)
        lifted = root != hit.family_root_session_id and root in by_id
        if lifted:
            hit = dataclasses.replace(hit, family_root_session_id=root)
        index = position.get(hit.family_root_session_id)
        if index is None:
            position[hit.family_root_session_id] = len(out)
            out.append(hit)
            if lifted and hit.digest is not None:
                foreign.add(root)
            continue
        kept = out[index]
        # The root's own digest outranks one written for a provisional family.
        take_new_digest = hit.digest is not None and (
            kept.digest is None or (root in foreign and not lifted)
        )
        if take_new_digest:
            if lifted:
                foreign.add(root)
            else:
                foreign.discard(root)
        out[index] = dataclasses.replace(
            kept,
            matches=[*kept.matches, *hit.matches],
            match_count=kept.match_count + hit.match_count,
            session_count=kept.session_count + hit.session_count,
            digest=hit.digest if take_new_digest else kept.digest,
        )
    return out, list(extra), foreign


async def search_session_families(
    ctx: Any,
    *,
    caller_id: str,
    query: str,
    scope: TranscriptScope = "team",
    owner_id: str | None = None,
    repo_key: str | None = None,
    branch: str | None = None,
    tool: TelemetryTool | None = None,
    speakers: list[Speaker] | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    has_pr: bool = False,
    offset: int = 0,
    limit: int = 30,
) -> SessionMessageSearchResponse:
    """Cross-session search over L1 session text, one hit per session family.

    Shared by ``GET /sessions/search`` and the workbench MCP's
    ``search_transcripts``. ``scope`` / ``owner_id`` resolve through
    :func:`_owner_filter` (raises 400 for ``mine`` + somebody else). Family
    roots and matched sessions are fetched in one round trip to label each
    hit with its root's subject, repo and owner.
    """
    from neura.db.repositories.telemetry_session_text_repo import FamilySearchFilters

    text_repo = getattr(ctx, "telemetry_session_text_repo", None)
    sessions_repo = getattr(ctx, "telemetry_session_repo", None)
    if text_repo is None or sessions_repo is None:
        raise HTTPException(503, "Telemetry session-text repo not available")
    owner = _owner_filter(caller_id, scope=scope, user_id=owner_id)
    filters = FamilySearchFilters(
        user_id=owner,
        repo_name=repo_key if repo_key and repo_key != REPO_KEY_NONE_SENTINEL else None,
        repo_name_is_null=repo_key == REPO_KEY_NONE_SENTINEL,
        branch=branch or None,
        tool=tool or None,
        speakers=tuple(dict.fromkeys(speakers or ())),
        since=since,
        until=until,
        has_pr=has_pr,
    )
    found = await text_repo.search_families(
        query=query, filters=filters, offset=offset, limit=limit + 1
    )
    page = found.hits[:limit]
    # Never mint a cursor :func:`_decode_offset_cursor` would refuse: the
    # deepest "load more" would answer 400 instead of ending the list.
    next_offset = offset + limit
    next_cursor = (
        _encode_offset_cursor(next_offset)
        if len(found.hits) > limit and next_offset <= MAX_SEARCH_OFFSET
        else None
    )

    session_ids = {hit.family_root_session_id for hit in page}
    session_ids.update(m.session_id for hit in page for m in hit.matches)
    rows = await sessions_repo.list_summaries_by_ids(sorted(session_ids)) if page else []
    by_id = {str(row["id"]): row for row in rows}
    page, extra_rows, foreign_digests = await _lift_stale_family_roots(sessions_repo, page, by_id)
    rows = [*rows, *extra_rows]
    names = await transcript_owner_names(ctx, (row.get("user_id") for row in rows))
    index = await _registry_index_for_ctx(ctx) if page else None

    hits: list[SessionMessageSearchHit] = []
    for hit in page:
        matches: list[SessionFamilyMatch] = []
        for m in hit.matches:
            session_row = by_id.get(m.session_id) or {}
            matches.append(
                SessionFamilyMatch(
                    session_id=m.session_id,
                    seq=m.seq,
                    unit_index=m.unit_index,
                    event_id=m.event_id,
                    speaker=m.speaker,
                    occurred_at=m.occurred_at,
                    snippet=m.snippet,
                    highlights=[SearchHighlight(offset=o, length=n) for o, n in m.highlights],
                    is_root=m.session_id == hit.family_root_session_id,
                    tool=session_row.get("tool"),
                    kind=session_row.get("kind"),
                    parent_external_id=session_row.get("parent_external_id"),
                    nick=session_row.get("nick"),
                )
            )
        digest = (
            SessionFamilyDigest(
                title=hit.digest.title,
                outcome=hit.digest.outcome,
                matched=hit.digest.matched,
                snippet=hit.digest.snippet or None,
                highlights=[SearchHighlight(offset=o, length=n) for o, n in hit.digest.highlights],
            )
            if hit.digest is not None
            else None
        )
        # The root labels the family. A root that is gone (purged) falls back
        # to the best match's session rather than dropping a real hit.
        root = by_id.get(hit.family_root_session_id)
        if root is None and matches:
            root = by_id.get(matches[0].session_id)
        if root is None or not (matches or (digest is not None and digest.matched)):
            continue
        labels = (
            {str(root["id"]): {"title": digest.title, "outcome": digest.outcome}}
            if digest is not None
            and str(root["id"]) == hit.family_root_session_id
            and hit.family_root_session_id not in foreign_digests
            else None
        )
        summary = _row_to_session_summary(root, index, owner_names=names, digests=labels)
        if matches:
            best = matches[0]
            flat: dict[str, Any] = {
                "event_id": best.event_id,
                "seq": best.seq,
                "event_type": _speaker_event_type(best.speaker),
                "speaker": best.speaker,
                "occurred_at": best.occurred_at,
                "snippet": best.snippet,
                "highlights": best.highlights,
            }
        else:
            # Only the digest matched: no event to point at.
            assert digest is not None
            flat = {
                "event_id": None,
                "seq": -1,
                "event_type": "digest",
                "speaker": None,
                "occurred_at": hit.last_match_at,
                "snippet": digest.snippet or digest.title,
                "highlights": digest.highlights,
            }
        hits.append(
            SessionMessageSearchHit(
                session=summary,
                family_root_session_id=hit.family_root_session_id,
                **flat,
                match_count=hit.match_count,
                session_count=hit.session_count,
                rank=hit.best_rank,
                matches=matches,
                digest=digest,
                hostname=root.get("hostname"),
            )
        )
    return SessionMessageSearchResponse(
        hits=hits,
        next_cursor=next_cursor,
        body_scan=found.scan,
        total=found.total,
        stale_sessions=found.stale_sessions,
        pending_sessions=found.pending_sessions,
        indexed_through=found.indexed_through,
        capped=found.capped,
        stale_digests=found.stale_digests,
    )


@telemetry_read_router.get(
    "/sessions/search",
    response_model=SessionMessageSearchResponse,
    summary="Full-text search across the team's coding sessions, by session family.",
    description=(
        "Searches the redacted natural-language session text (human prompts, "
        "subagent briefs, assistant text, compaction summaries, reasoning) with "
        "``websearch_to_tsquery`` syntax — quoted phrases, ``or``, ``-term`` — "
        "all time. Hits roll up to the session family (a root and its "
        "subagents), ranked by best match, with highlighted snippets. "
        "``scope=team`` (default) covers every user's sessions, ``mine`` the "
        "caller's. ``days`` is a shorthand lower bound when ``from`` is absent. "
        "Deadline bounded: ``body_scan='timed_out'`` asks for a more specific "
        "query (or a retry, when the server was busy). ``body_scan='partial'`` "
        "means some sessions in the search's scope have text it could not see "
        "— ``stale_sessions`` are being re-indexed under newer redaction rules, "
        "``pending_sessions`` have activity the hourly indexing has not reached "
        "(``indexed_through`` says when it last ran), or never indexed / failed "
        "— ``stale_digests`` session digests are being re-redacted under newer "
        "rules, or ``capped``: the query matched more messages than one search "
        "ranks. ``complete`` means every session in scope was searched through "
        "its latest activity."
    ),
)
async def search_session_messages(
    request: Request,
    response: Response,
    q: str = Query(default="", max_length=200),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    scope: _TranscriptScopeParam = "team",
    user_id: str | None = Query(default=None, description="Only this owner's sessions."),
    repo_key: str | None = Query(
        default=None, description=f"Repo name, or ``{REPO_KEY_NONE_SENTINEL}`` for unattributed."
    ),
    branch: str | None = Query(default=None, max_length=255),
    tool: Annotated[TelemetryTool | None, Query()] = None,
    speaker: Annotated[list[Speaker] | None, Query()] = None,
    from_: _SearchFromParam = None,
    to: _SearchToParam = None,
    days: int | None = Query(default=None, ge=1, le=3650),
    has_pr: bool = Query(default=False, description="Only families with a linked PR."),
) -> SessionMessageSearchResponse:
    started_at = perf_counter()
    caller_id = _team_reader(request)
    offset = 0
    if cursor:
        try:
            offset = _decode_offset_cursor(cursor)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
    since = from_
    if since is None and days is not None:
        since = datetime.now(UTC) - timedelta(days=days)
    body = await search_session_families(
        _ctx(request),
        caller_id=caller_id,
        query=q,
        scope=scope,
        owner_id=user_id,
        repo_key=repo_key,
        branch=branch,
        tool=tool,
        speakers=list(speaker or []),
        since=since,
        until=to,
        has_pr=has_pr,
        offset=offset,
        limit=limit,
    )
    _set_route_metrics_headers(
        response,
        body,
        started_at=started_at,
        row_count=len(body.hits),
        projection_mode="sessions:family_search",
        cursor_present=body.next_cursor is not None,
    )
    return body


@telemetry_read_router.get(
    "/team",
    response_model=TeamResponse,
    summary="Team members who own a coding session.",
)
async def list_team(request: Request) -> TeamResponse:
    """Active users who own at least one telemetry session.

    The Person facet filters transcripts, so a ``users`` row with no session
    stays off it. Sign-up inserts that row on first API use, and end-to-end
    runs do so against production.

    Any failure — no user repo, no session repo, or a lookup raising — is a
    503, never an empty 200: the reader would cache that as an empty facet.
    A successful lookup that finds no session owners is a real empty list.
    """
    _team_reader(request)
    repo = getattr(_ctx(request), "user_repo", None)
    if repo is None:
        raise HTTPException(503, "Team members are unavailable")
    sessions = _sessions_repo(request)
    try:
        rows = await repo.list_active_profiles()
        owner_ids = {str(user_id) for user_id in await sessions.list_owner_ids()}
    except Exception:
        log.warning("telemetry.team_members_failed", exc_info=True)
        raise HTTPException(503, "Team members are unavailable") from None
    return TeamResponse(
        members=[
            TeamMember(user_id=str(row["id"]), name=_display_name(row))
            for row in rows
            if str(row["id"]) in owner_ids
        ]
    )


@telemetry_read_router.get(
    "/repos",
    response_model=RepoListResponse,
    summary="List repos with telemetry sessions — yours, or the team's (NEURA-656).",
)
async def list_repos(
    request: Request,
    scope: _TranscriptScopeParam = "mine",
    user_id: str | None = Query(default=None, description="Only this owner's sessions."),
) -> RepoListResponse:
    """Per-repo rollup of the caller's sessions, or the team's (``scope=team``).

    Backs the ``/transcripts`` UI's "group by repo" view. Each row is a
    distinct ``repo_name`` value derived server-side from the daemon's
    per-event ``cwd`` (see :mod:`neura.telemetry.repo_derivation`),
    annotated with the session count, the most recent activity
    timestamp, and the distinct set of tools observed in that repo.

    Keys are canonical catalog repositories
    (:mod:`neura.telemetry.repo_catalog`): every spelling telemetry uses for
    one (``pepper``, ``platform-worktrees``) counts under its catalog name.
    Sessions with no repository, or one the catalog does not list
    (``workspace``, a scratch directory), are grouped under the ``__none__``
    sentinel ("unattributed") so the landing page can link users to the
    same ``/sessions?repo_key=__none__`` filtered view.
    """
    owner = _owner_filter(_team_reader(request), scope=scope, user_id=user_id)
    sessions_repo = _sessions_repo(request)
    rows = await sessions_repo.list_repos_for_user(user_id=owner)

    # Build the canonical-repo registry index ONCE, then enrich each
    # rollup entry with the matched ``owner/repo`` (or the ambiguous /
    # unmatched flags). Resilient: an empty index leaves every entry
    # unmatched — the read never 5xxs on a missing GitHub App.
    index = await _build_repo_registry_index(request)

    def _enrich(row: dict[str, Any]) -> RepoSummary:
        m = match(row["repo_key"], index)
        session_count = int(row["session_count"])
        # Absent (not zero) → the total, so a rollup source predating the
        # column reads as "every session is top-level" rather than putting
        # a zero beside a repo that plainly has sessions. A genuine zero is
        # kept: a repo whose every session is a child of a parent in
        # another repo really does render no top-level rows.
        root_raw = row.get("root_session_count")
        return RepoSummary(
            repo_key=row["repo_key"],
            session_count=session_count,
            root_session_count=session_count if root_raw is None else int(root_raw),
            orphan_root_count=int(row.get("orphan_root_count") or 0),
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
    summary="Fetch one telemetry session by id (any team member's).",
)
async def get_session(
    request: Request,
    session_id: str,
) -> SessionRow:
    session_row = await _readable_session(request, session_id)
    names = await transcript_owner_names(_ctx(request), [session_row.get("user_id")])
    digests = await _digest_titles(_ctx(request), [session_row.get("id")])
    row = _row_to_session(session_row, include_resume=True, owner_names=names, digests=digests)
    row.also_touched = await _also_touched(request, str(session_row["id"]))
    return row


async def _also_touched(request: Request, session_id: str) -> list[SessionRepoRef]:
    """The session's other repositories; ``[]`` (logged) when the read fails.

    Enrichment for the header, so a failure here never fails the session read.
    """
    reader = getattr(_sessions_repo(request), "list_session_repos", None)
    if reader is None:
        return []
    try:
        rows = await reader(session_id)
    except Exception:
        log.warning("telemetry.session_repos_failed", session_id=session_id, exc_info=True)
        return []
    return [
        SessionRepoRef(
            repo_owner=row.get("repo_owner") or None,
            repo_name=row["repo_name"],
            role=row["role"],
            source=row.get("source"),
            confidence=(float(row["confidence"]) if row.get("confidence") is not None else None),
        )
        for row in rows
    ]


@telemetry_read_router.get(
    "/sessions/{session_id}/digest",
    response_model=SessionDigestResponse,
    summary="The digest of a session's family (any team member's), resolved to the root.",
)
async def get_session_digest(request: Request, session_id: str) -> SessionDigestResponse:
    """The LLM-written page for the family ``session_id`` belongs to.

    Any member (a subagent included) resolves to the family root. 404 when
    the session is unknown or its family has no digest yet — digests are
    written once a human family has been idle for a while, and only where
    ``TELEMETRY_DIGESTS_ENABLED`` is on.
    """
    session_row = await _readable_session(request, session_id)
    # The stored id, not the path's spelling (an upper-case UUID is the same session).
    sid = str(session_row["id"])
    repo = getattr(_ctx(request), "telemetry_session_digest_repo", None)
    if repo is None:
        raise HTTPException(503, "Session digests are not available")
    row = await repo.get_for_session(sid)
    if row is None:
        raise HTTPException(404, "No digest for this session yet")
    reveal = await effort_estimate_revealed(request, str(row["family_root_session_id"]))
    return session_digest_response(sid, row, reveal_effort=reveal)


@telemetry_read_router.get(
    "/sessions/{session_id}/tree",
    response_model=SessionTreeResponse,
    summary="Ancestor chain and children for one session.",
)
async def get_session_tree(
    request: Request,
    session_id: str,
) -> SessionTreeResponse:
    session_row = await _readable_session(request, session_id)
    sessions_repo = _sessions_repo(request)
    # A family never crosses owners: walk it under the session's owner.
    user_id = str(session_row["user_id"])

    ancestors_rows: list[dict[str, Any]] = []
    seen: set[str] = {str(session_row["id"])}
    current = session_row
    for _ in range(8):
        # Lineage parents only: a fork's origin, or a thread id the session
        # quoted, is not the session that launched it.
        if not is_lineage_child(current):
            break
        parent_ext = current.get("parent_external_id")
        parent = await sessions_repo.get_by_external(
            user_id=user_id,
            tool=current["tool"],
            external_session_id=parent_ext,
        )
        if not parent or str(parent["id"]) in seen:
            break
        seen.add(str(parent["id"]))
        ancestors_rows.append(parent)
        current = parent
    ancestors_rows.reverse()

    children_rows = [
        row
        for row in await sessions_repo.list_children(
            user_id=user_id,
            tool=session_row["tool"],
            parent_external_id=session_row["external_session_id"],
        )
        if str(row["id"]) not in seen
    ]
    # The same digest label list_sessions / get_session carry, one lookup.
    digests = await _digest_titles(
        _ctx(request),
        [r.get("id") for r in (session_row, *ancestors_rows, *children_rows)],
    )
    return SessionTreeResponse(
        session=_row_to_session(session_row, digests=digests),
        ancestors=[
            SessionTreeNode(session=_row_to_session(row, digests=digests)) for row in ancestors_rows
        ],
        children=[
            SessionTreeNode(session=_row_to_session(row, digests=digests), rel=row.get("kind"))
            for row in children_rows
        ],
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
    session_row = await _readable_session(request, session_id)
    sessions_repo = _sessions_repo(request)
    rows = await sessions_repo.list_file_hotspots(
        session_id=session_id, user_id=str(session_row["user_id"]), limit=limit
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
        # Memory files are whatever the harness loaded — a CLAUDE.md can hold
        # a pasted credential like any other file.
        content=redact_text(row["content"]) if row.get("content") else row.get("content"),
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
    session_row = await _readable_session(request, session_id)
    sessions_repo = _sessions_repo(request)
    rows = await sessions_repo.list_session_memory(
        session_id=session_id,
        user_id=str(session_row["user_id"]),
        provider=str(session_row.get("tool") or ""),
        cwd=session_row.get("cwd"),
        repo_name=session_row.get("repo_name"),
        limit=limit,
    )
    # Redaction is CPU-bound regex over whole files: off the event loop.
    files = await asyncio.to_thread(lambda: [_memory_row(row) for row in rows])
    return MemoryFileListResponse(files=files)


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
    files = await asyncio.to_thread(
        lambda: [_memory_row(row, include_provider=True) for row in rows]
    )
    return MemoryFileListResponse(files=files)


def _space_payload(rows: list[dict[str, Any]]) -> SpaceResponse:
    return SpaceResponse.model_validate(build_space(touches_from_rows(rows)))


@telemetry_read_router.get(
    "/sessions/{session_id}/space",
    response_model=SpaceResponse,
    summary="Burst-weighted code + memory trees for one session.",
)
async def get_session_space(request: Request, session_id: str) -> SpaceResponse:
    session_row = await _readable_session(request, session_id)
    sessions_repo = _sessions_repo(request)
    rows = await sessions_repo.list_space_touches(
        user_id=str(session_row["user_id"]), session_id=session_id
    )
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
    # A catalog key's touches are namespaced under its catalog name.
    key = canonical_name(key)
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
    limit: int = Query(
        default=200,
        ge=1,
        le=MAX_EVENTS_LIMIT,
        description=f"Page size; ``payload_mode=full`` pages hold at most {MAX_FULL_EVENTS_LIMIT}.",
    ),
) -> EventListResponse:
    started_at = perf_counter()
    events_repo = _events_repo(request)

    # Team-readable (D2); payloads are redacted for every viewer in
    # ``_row_to_event``.
    session_row = await _readable_session(request, session_id)
    if payload_mode == "full":
        limit = min(limit, MAX_FULL_EVENTS_LIMIT)

    prompt_ctx = session_prompt_context(
        tool=str(session_row.get("tool") or ""),
        kind=session_row.get("kind") if isinstance(session_row.get("kind"), str) else None,
        external_session_id=str(session_row.get("external_session_id") or ""),
        parent_external_id=(
            session_row.get("parent_external_id")
            if isinstance(session_row.get("parent_external_id"), str)
            else None
        ),
        originator=(
            session_row.get("originator")
            if isinstance(session_row.get("originator"), str)
            else None
        ),
    )
    rows = await events_repo.list_for_session(
        session_id=session_id,
        after_seq=after_seq,
        event_type=event_type,
        tool_class=tool_class,
        speaker=speaker,
        agent_driven=prompt_ctx.agent_driven,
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

    # Summarising and redacting a page is CPU-bound regex (about a second for
    # 200 capped events): off the single event loop, so ingest, MCP and Slack
    # keep moving while a reader pages through a session.
    events = await asyncio.to_thread(
        lambda: [
            _row_to_event(
                r,
                payload_mode=payload_mode,
                branch=branch_by_seq.get(int(r["seq"]), "active"),  # type: ignore[arg-type]
                fork_id=fork_id_by_seq.get(int(r["seq"])),
            )
            for r in page
        ]
    )
    body = EventListResponse(
        events=events,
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
        "pages in place instead of reloading the session. Team-readable "
        "like every transcript read: 404 only for a session that does not "
        "exist."
    ),
)
async def get_session_branches(
    request: Request,
    response: Response,
    session_id: str,
) -> SessionBranchMapResponse:
    started_at = perf_counter()
    events_repo = _events_repo(request)

    # Readability check BEFORE the cache is consulted: ``_cached_branch_
    # classification`` is keyed by session_id alone, so this check is the
    # only thing standing between it and a read the caller may not make.
    session_row = await _readable_session(request, session_id)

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
    summary="Search one session's natural-language text server-side (seq ASC).",
    description=(
        "Matches the session's redacted L1 session text — human prompts, "
        "briefs, assistant text, compaction summaries, reasoning — by full "
        "text (``plainto_tsquery``: every word, any order, no operators) or literal "
        "substring, so JSON keys "
        "and tool output no longer match. ``speaker``, repeated, keeps only "
        "those speakers on both the projected text and the not-yet-projected "
        "tail (human, parent_agent, assistant, compaction, reasoning); omit "
        "it to search every speaker. Events the projection has not "
        "reached yet are matched in their raw message text, redacted. One "
        "hit per event, keyset-paginated on ``seq`` via ``after_seq``; "
        "``snippet_offset`` / ``match_length`` locate the highlight. Queries "
        'shorter than 2 characters short-circuit with ``scan="skipped"``; a '
        'statement-timeout abort surfaces as ``scan="timed_out"``; a scan that '
        'stopped at its batch or time bound returns ``scan="partial"`` with '
        "``next_after_seq`` to continue from."
    ),
)
async def search_session_events(
    request: Request,
    response: Response,
    session_id: str,
    q: str = Query(default="", max_length=200),
    after_seq: int = Query(default=-1, ge=-1),
    limit: int = Query(default=50, ge=1, le=200),
    speaker: Annotated[list[Speaker] | None, Query()] = None,
) -> SessionEventSearchResponse:
    started_at = perf_counter()
    text_repo = _session_text_repo(request)

    # Readability check before any search work.
    await _readable_session(request, session_id)

    search_args: dict[str, Any] = {
        "session_id": session_id,
        "query": q,
        "after_seq": after_seq,
        # Over-fetch one to detect more.
        "limit": limit + 1,
    }
    # Omitted speaker stays the repo's default (every speaker). An empty
    # list is the same as omitted; repeats collapse.
    if speaker:
        search_args["speakers"] = tuple(dict.fromkeys(speaker))
    found = await text_repo.search_in_session(**search_args)
    rows = found.rows
    has_more = len(rows) > limit
    page = rows[:limit]
    # A short page can still have more behind it: the tail scan stops at a
    # batch bound when most raw matches only occurred inside redacted text.
    next_after_seq: int | None = found.resume_after_seq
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
                speaker=r.get("speaker"),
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


@telemetry_read_router.get(
    "/sessions/{session_id}/turns",
    response_model=SessionTurnsResponse,
    summary="Human turns in one session, oldest first, with the assistant reply.",
    description=(
        "Reads the redacted L1 session text. One turn per human ``seq`` (the "
        "lowest unit at that seq). ``parent_agent`` is not a user turn and is "
        "not returned. ``text`` is the stored text collapsed to one line and "
        "capped; it is not redacted again. ``assistant_text`` is that same "
        "preview of the first assistant unit after the turn and before the "
        "next human turn, or null. Keyset-paginated on ``seq`` via "
        "``after_seq``. A session with nothing projected is an empty list, "
        "not a 404."
    ),
)
async def list_session_turns(
    request: Request,
    response: Response,
    session_id: str,
    after_seq: int = Query(default=-1, ge=-1),
    limit: int = Query(default=200, ge=1, le=500),
) -> SessionTurnsResponse:
    started_at = perf_counter()
    text_repo = _session_text_repo(request)

    # Readability check before any projection read. A missing projection is
    # an empty rail, not a missing session.
    await _readable_session(request, session_id)

    rows = await text_repo.list_turns(
        session_id=session_id,
        after_seq=after_seq,
        # Over-fetch one to detect another page.
        limit=limit + 1,
    )
    has_more = len(rows) > limit
    page = rows[:limit]
    next_after_seq = int(page[-1]["seq"]) if has_more and page else None
    body = SessionTurnsResponse(
        turns=[
            SessionTurn(
                seq=int(row["seq"]),
                occurred_at=row.get("occurred_at"),
                speaker="human",
                text=str(row.get("text") or ""),
                assistant_text=row.get("assistant_text"),
            )
            for row in page
            if row.get("speaker", "human") == "human"
        ],
        next_after_seq=next_after_seq,
    )
    _set_route_metrics_headers(
        response,
        body,
        started_at=started_at,
        row_count=len(body.turns),
        projection_mode="events:turns",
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
# everybody's (``scope=org``) requires an org-admin role, taken via
# ``_is_org_admin`` from the authenticated ``request.state.user`` —
# whose role comes from ``users.role`` and never from the unsigned
# ``X-User-Role`` header. A cross-user request without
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
#   rows or the whole org needs an org-admin role, taken by
#   ``_is_org_admin`` from the authenticated user's stored
#   ``users.role``, not from the unsigned ``X-User-Role`` header.
#   Without it: 403, never a silent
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
# identity — but it touches no telemetry data, only the authenticated
# user's role. It deliberately does not call ``_agg_repo``: the answer
# is the same whether or not ``TELEMETRY_DATABASE_URL`` is wired, and a
# 503 here would make the UI fall back to guessing again.


@telemetry_read_router.get(
    "/capabilities",
    response_model=TelemetryCapabilities,
    summary="Read scopes available to the authenticated caller.",
)
async def get_telemetry_capabilities(request: Request) -> TelemetryCapabilities:
    """Report the caller's telemetry read capabilities.

    ``is_admin`` comes from the same gate that decides every cross-user
    read (:func:`_is_org_admin`) — the stored ``users.role`` carried on
    the authenticated ``request.state.user`` — so a spoofed
    ``X-User-Role`` proxy header cannot flip it, and neither can an
    ``X-User-Email`` that adopts an admin row under an unsigned id.
    Fails closed the same way ``_resolve_read_scope`` does, so this
    endpoint and the 403 it predicts can never disagree.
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
# accepts that path); no per-user identity is required because every
# field in the base response is an aggregate plumbing metric — integers
# and timestamps, no user-scoped data. This makes the endpoint reachable
# from an external uptime monitor authenticated with the shared token
# alone.
#
# One field is the exception and is gated accordingly:
# ``unknown_event_types_24h`` echoes client-chosen ``type`` strings from
# across the org, so it is populated only when ``_is_org_admin`` says
# yes and is ``None`` for the shared token and for every non-admin
# per-user token. That is the whole of the cross-user read surface here;
# everything else stays identity-free by construction.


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
       is ``now() - max(bucket)``. Every ``agg_*_hourly`` CAGG carries
       **two** refresh policies (attached in telemetry migration 005,
       re-attached by 013/015 after the ``agg_failures_hourly``
       recreates): a *live* one — ``start_offset`` 7 days,
       ``end_offset`` 1 hour, ``schedule_interval`` 10 minutes since
       telemetry migration 034 (1 minute before), and a
       *historical* one — ``start_offset`` NULL, ``end_offset`` 7 days,
       ``schedule_interval`` 1 day.

       The floor on ``lag_minutes`` therefore comes from the live
       policy's ``end_offset``, not from its cadence: the live job runs
       every 10 minutes but refuses to materialise the last hour, so the
       newest complete bucket is always ~60-120 min old even when
       everything is healthy. A value monotonically growing past ~180
       minutes is the signal that the live policy has stalled; a
       ``lag_minutes`` in the *days* on a CAGG with no recent events is
       expected (no rows, no buckets) and is not by itself an alert.

    3. *Are the vendors drifting?* ``unknown_event_rate_24h`` is the
       share of the trailing 24h of raw events whose ``type`` the
       ingest route did not recognise and rewrote to ``event_msg``.
       A rising rate means Claude Code / Codex / Grok changed their
       JSONL. ``unknown_event_types_24h`` names which
       ``provider:type`` pairs — **org admins only**; every other
       caller gets ``None`` there, because those keys echo strings
       other tenants' clients chose (see the field comment on
       :class:`TelemetryHealthResponse`). The payload *shape* behind
       each pair is in the ``telemetry.ingest.unknown_shape``
       structured log, not here. ``unknown_scan == "timed_out"`` means
       the drift scan was cut off — read it as "unknown", never as
       "drift is zero".

       The window is ``ingested_at`` (server clock), not
       ``occurred_at`` (client-supplied and unvalidated): a laptop
       replaying three-day-old JSONL is drift that arrived *today*,
       and a client with a skewed clock must not be able to move the
       denominator.

    The ``derivation_gap_count`` is the trailing-24h count of raw
    events that don't yet have a paired fact row. A non-zero value is
    the cue to run ``scripts/backfill_fact_events.py`` (per ADR-0023
    Decision 3 — the raw insert always wins; derivation is
    recomputable).

    Returns 503 when the agg repo isn't wired (``TELEMETRY_DATABASE_URL``
    unset), mirroring the contract on every other ``/agg/*`` route.
    """
    repo = _agg_repo(request)
    # Server-side role check, default-deny. ``_is_org_admin`` re-reads
    # ``users.role`` from the main app DB keyed by the *signed* user id,
    # so a caller cannot promote themselves with an ``X-User-Role``
    # header; it fails closed to False on any error. Non-admins keep the
    # integer aggregates and lose only the cross-tenant string keys.
    #
    # Resolved BEFORE the snapshot, not after, so the gate skips the
    # *work* and not just the field. The breakdown query detoasts every
    # JSONB payload in the 24h window to read
    # ``payload->>'_neura_original_type'``; the documented external
    # uptime monitor holds the shared ``API_AUTH_TOKEN``, is never an
    # org admin, and would otherwise pay for that scan on every poll for
    # a value it is never shown.
    is_org_admin = await _is_org_admin(request)
    snapshot = await repo.get_substrate_health(include_type_breakdown=is_org_admin)
    unknown_types = snapshot["unknown_event_types_24h"] if is_org_admin else None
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
        unknown_event_count_24h=snapshot["unknown_event_count_24h"],
        unknown_event_rate_24h=snapshot["unknown_event_rate_24h"],
        unknown_event_types_24h=unknown_types,
        unknown_scan=snapshot["unknown_scan"],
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

    # Every sub-query that carries a ``scope`` resolves it through
    # ``_is_org_admin``, which reads the role off the already-resolved
    # ``request.state.user``. No lookup, no memo to prime — the ten
    # concurrent slots below share one field read each, on exactly the
    # same authority the single-query GET routes use.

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
