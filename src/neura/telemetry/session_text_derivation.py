"""Project raw telemetry events into ``telemetry_session_text`` (L1, migration 024).

The extraction rules live in :mod:`neura.telemetry.session_text`; this module
only moves rows. Every function takes an ``asyncpg`` connection on the
telemetry pool, the same contract as
:mod:`neura.telemetry.prompt_quality_derivation`.

Per session, incrementally:

1. ``telemetry_session_text_state.projected_seq`` is the last
   ``telemetry_events.seq`` already projected. Ingest assigns ``seq``
   monotonically per session under a lock, so everything new is above it. A
   pass reads the session's ``max(seq)`` first and projects
   ``(projected_seq, max]`` in keyset pages of :data:`EVENT_PAGE_SIZE`,
   filtering in SQL to the event types / shapes that can carry text — tool
   results, ``event_msg`` copies and tool-only assistant lines never leave the
   database.
2. Each page is written in its own short transaction (``lock_timeout`` /
   ``statement_timeout`` bounded, so live ingest never queues behind it):
   its units, the state row advanced to the page's last ``seq``, and on the
   first page the session's family / repo / owner columns refreshed on its
   existing rows. Until the last page lands the state row carries
   :data:`INCOMPLETE_ERROR` in ``last_error``, so a pass cut short (a
   cancelled job, a crash) is resumed from its watermark by the retry queue.
   Re-running is a no-op. A session whose state was written by another
   :data:`~neura.telemetry.session_text.RULE_VERSION`, or under another
   speaker-attribution context (:attr:`TextSession.context_key` — a session
   promoted to a subagent, or gaining a parent, after it was projected), is
   rebuilt from scratch (``rebuild=True`` forces that): one short
   transaction clears its rows and resets the watermark, then the pages
   follow.

Lines a forked transcript copied from another session belong to that session
and are dropped (and deleted if an earlier pass stored them): Claude copies
are proven by :func:`~neura.telemetry.productivity_derivation.load_copied_event_ids`
(same line ``uuid`` at the same instant), Codex copies by the parent session
holding the same ``response_item`` id (a forked Codex child replays the
parent's whole history at its start).

``family_root_session_id`` is the top of the session's spawn tree, walked
through ``parent_external_id``, ``telemetry_session_edges`` and finally
``family_id`` (:func:`resolve_family_roots`). When a session names a parent
that has not been uploaded yet — or is a subagent / workflow session whose
spawn edge has not arrived — its root is provisional
(``root_complete = false``); every incremental run re-resolves a bounded
number of those and moves their rows once the parent arrives. A Claude
workflow run (``wf_<id>``) is the exception: no link to it is ever uploaded,
so it is a final root. Edges that
arrive after their child was projected also put the child back in the run.

Events whose ``occurred_at`` is the daemon's epoch-0 placeholder (a line with
no timestamp; every Grok ``chat_history`` line) take the nearest earlier real
timestamp of any event in ``seq`` order, else the session's first real event
time (``started_at`` itself is often the placeholder), else ``created_at``.
The stamp is carried forward through a pass (:class:`_StampCarry`): one
bounded backward probe, then one ``(seq, occurred_at)`` range read per page.

Failures are never dropped: a failed session keeps its old watermark, its
state row records ``last_error`` and every incremental run retries it. A
session that fails while its rows were produced by an older rule version has
those rows purged (:func:`purge_stale_rows`): a rule bump is how leaked text
gets scrubbed, and the stale sweep reaches failed sessions too, even after the
retry queue gave up on them.

The state row also records the repo the rows were stamped with; a session the
repo re-attribution rewrote (no new events) is found by comparing it with
``telemetry_sessions`` (:func:`list_reattributed_sessions`) and its rows are
restamped.

Drivers: :func:`run_incremental` (hourly arq cron, behind
``TELEMETRY_ROLLUPS_ENABLED``; bounded by :data:`INCREMENTAL_BUDGET_SECONDS`
and :data:`MAX_SESSIONS_PER_RUN`, and folding in a bounded sweep of sessions
stored under an older rule version) and :func:`run_backfill`
(``scripts/backfill_session_text.py``, resumable keyset walk).
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import defaultdict, deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

import asyncpg
import structlog

from neura.telemetry.chat_network import claude_workflow_run_sql, extract_cwd_git
from neura.telemetry.productivity_derivation import (
    WATERMARK_MARGIN,
    db_now,
    delete_state,
    get_state,
    list_changed_sessions,
    list_fork_candidates,
    list_session_page,
    load_copied_event_ids,
    put_state,
)
from neura.telemetry.session_text import (
    CHILD_KINDS,
    CODEX_COPY_TYPES,
    RULE_VERSION,
    TEXT_EVENT_FILTER_SQL,
    TEXT_EVENT_TYPES,
    SessionContext,
    project_event,
    session_context,
)

logger = structlog.get_logger(__name__)

LOCK_KEY = "neura.session_text"
STATE_COMPUTED_THROUGH = "session_text.computed_through"
STATE_BACKFILL_CURSOR = "session_text.backfill_cursor"
DEFAULT_LOOKBACK_HOURS = 3
DEFAULT_BATCH_SIZE = 50
#: Events per keyset page; each page is written in its own transaction. Read
#: at call time, so tests can shrink it.
EVENT_PAGE_SIZE = 500
#: Failed sessions retried per incremental run, and the attempts after which a
#: session waits for a backfill instead.
MAX_RETRIES_PER_RUN = 500
MAX_ATTEMPTS = 24
#: Sessions stored under an older rule version re-projected per incremental
#: run, oldest projection first, so a rule bump reaches idle sessions too.
MAX_STALE_PER_RUN = 500
#: Projected sessions whose repo was re-attributed (``telemetry_sessions.repo_*``
#: rewritten without new events) restamped per incremental run.
MAX_REATTRIBUTED_PER_RUN = 500
#: Provisional family roots re-resolved per incremental run.
MAX_ROOT_REFRESH_PER_RUN = 2000
MAX_FAMILY_DEPTH = 16
#: A Claude main-session transcript is named by a UUID, a subagent transcript
#: by its hex ``agentId``.
_UUID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
#: Wall-clock budget of one incremental run, under the cron's 1800 s arq
#: timeout: once it is spent no new session or page starts (a pass stops
#: between pages, resumable), and the run reports ``partial`` without moving
#: the watermark.
INCREMENTAL_BUDGET_SECONDS = 1500.0
#: What the arq timeout must leave after the budget: one page in flight, then
#: ``refresh_family_roots``, ``count_failed`` and ``put_state``.
FINALIZE_RESERVE_SECONDS = 60.0
#: Sessions an incremental run writes before it stops starting new batches.
MAX_SESSIONS_PER_RUN = 5000
#: Per-transaction bounds on every projection write. The FKs to
#: ``telemetry_sessions`` take ``FOR KEY SHARE``, which ingest's ``FOR UPDATE``
#: waits on: fail fast and retry rather than stall uploads (same budget as
#: ``telemetry_git_context_repo``'s re-attribution writes).
WRITE_LOCK_TIMEOUT = "2s"
WRITE_STATEMENT_TIMEOUT = "30s"
#: Longest a write transaction may sit idle between statements or before its
#: ``COMMIT``; only a stalled writer reaches it, and is rolled back rather than
#: committing late. The digest export's settle window
#: (``api_telemetry_export.SETTLE_SECONDS``) is sized over this and
#: :data:`WRITE_STATEMENT_TIMEOUT`.
WRITE_IDLE_TIMEOUT = "60s"
#: Events extracted between yields to the event loop (shared arq worker).
YIELD_EVERY = 50
#: ``last_error`` of a session whose pass has started but not finished.
INCOMPLETE_ERROR = "projection incomplete"
#: ``occurred_at`` at or before this is the daemon's epoch-0 placeholder.
REAL_START = datetime(1970, 1, 2, tzinfo=UTC)
#: How far back (in ``seq``) a placeholder-stamped event looks for a real stamp.
STAMP_LOOKBACK_EVENTS = 5000


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else (value or {})


def _real(at: datetime | None) -> bool:
    return at is not None and at > REAL_START


def is_connection_error(exc: BaseException) -> bool:
    """The connection itself is gone: every later statement on it fails too.

    Re-raised instead of recorded per session, so a failover ends the run with
    its real cause rather than a traceback per candidate. asyncpg's
    client-side argument errors (``DataError``) are ``InterfaceError`` and
    ``ValueError`` both, and belong to one session.
    """
    if isinstance(exc, asyncpg.InterfaceError):
        return not isinstance(exc, ValueError)
    return isinstance(
        exc,
        asyncpg.PostgresConnectionError
        | asyncpg.AdminShutdownError
        | asyncpg.CrashShutdownError
        | asyncpg.CannotConnectNowError
        | ConnectionError,
    )


# ---------------------------------------------------------------- locking


async def try_lock(conn: Any) -> bool:
    return bool(await conn.fetchval("SELECT pg_try_advisory_lock(hashtext($1))", LOCK_KEY))


async def unlock(conn: Any) -> None:
    await conn.execute("SELECT pg_advisory_unlock(hashtext($1))", LOCK_KEY)


async def _release(conn: Any) -> None:
    """Unlock in a driver's ``finally`` without masking the error that got there.

    On a dead connection the unlock fails too, and the session-level lock is
    gone with the connection anyway.
    """
    try:
        await unlock(conn)
    except Exception:
        logger.warning("session_text.unlock_failed", exc_info=True)


# ---------------------------------------------------------------- reads


@dataclass(frozen=True)
class TextSession:
    id: str
    user_id: str
    tool: str
    external_session_id: str
    kind: str | None = None
    parent_external_id: str | None = None
    originator: str | None = None
    repo_owner: str | None = None
    repo_name: str | None = None
    branch: str | None = None
    started_at: datetime | None = None
    created_at: datetime | None = None

    @property
    def context(self) -> SessionContext:
        # Claude subagent transcripts carry ``kind = human_root`` but always
        # name their parent; for Codex a parent can also mean a user fork. A
        # UUID-named Claude session is a main session: a parent it names was
        # read from free text (a quoted ``<source_thread_id>``) or comes from a
        # fork, and its prompts are still a person's.
        parent = (
            self.parent_external_id
            if self.tool == "claude" and not _UUID_RE.fullmatch(self.external_session_id)
            else None
        )
        return session_context(
            tool=self.tool, kind=self.kind, parent_external_id=parent, originator=self.originator
        )

    @property
    def context_key(self) -> str:
        """Fingerprint of :attr:`context`; stored rows are attributed under it."""
        ctx = self.context
        return f"{ctx.tool}:{int(ctx.is_child)}:{int(ctx.automated)}"


async def load_text_sessions(conn: Any, session_ids: Sequence[str]) -> list[TextSession]:
    rows = await conn.fetch(
        "SELECT id::text AS id, user_id, tool, external_session_id, kind, parent_external_id, "
        "originator, repo_owner, repo_name, branch, started_at, created_at "
        "FROM telemetry_sessions WHERE id = ANY($1::uuid[]) ORDER BY id",
        list(session_ids),
    )
    return [TextSession(**dict(r)) for r in rows]


@dataclass(frozen=True)
class FamilyRoot:
    root_id: str
    #: False while the top of the walk names a parent that is not uploaded.
    complete: bool


# The parent a session names (``parent_external_id``, else the earliest edge
# into it), and the next hop of the walk: that parent, else ``family_id``.
_LINKS_SQL = """
CROSS JOIN LATERAL (
    SELECT c.claimed, COALESCE(c.claimed, NULLIF({x}.family_id, {x}.external_session_id)) AS hop
    FROM (SELECT COALESCE(
        NULLIF({x}.parent_external_id, {x}.external_session_id),
        (SELECT e.src_external_id FROM telemetry_session_edges e
         WHERE e.user_id = {x}.user_id AND e.tool = {x}.tool
           AND e.dst_external_id = {x}.external_session_id
           AND e.src_external_id <> {x}.external_session_id
         ORDER BY e.occurred_at NULLS LAST, e.created_at, e.src_external_id LIMIT 1)
    ) AS claimed) c
) {alias}
"""
# A walk that tops out at a child kind with no parent link is provisional —
# except a Claude workflow run (``wf_<id>``): the daemon never ships a link
# from it to the session that launched it, so it is final as soon as it is
# the top. Without the exception every Claude workflow run would sit in the
# ``refresh_family_roots`` queue forever, crowding out roots that do resolve.
_FAMILY_ROOTS_SQL = f"""
WITH RECURSIVE walk AS (
    SELECT s.id AS sid, s.id AS cur, s.user_id, s.tool, s.kind, s.external_session_id AS ext,
           ARRAY[s.id] AS path, 0 AS depth, l.claimed, l.hop
    FROM telemetry_sessions s
    {_LINKS_SQL.format(x="s", alias="l")}
    WHERE s.id = ANY($1::uuid[])
  UNION ALL
    SELECT w.sid, p.id, p.user_id, p.tool, p.kind, p.external_session_id,
           w.path || p.id, w.depth + 1, l.claimed, l.hop
    FROM walk w
    JOIN telemetry_sessions p
      ON p.user_id = w.user_id AND p.tool = w.tool AND p.external_session_id = w.hop
    {_LINKS_SQL.format(x="p", alias="l")}
    WHERE w.hop IS NOT NULL AND w.depth < $2 AND NOT (p.id = ANY(w.path))
)
SELECT DISTINCT ON (sid) sid::text AS sid, cur::text AS root,
    claimed IS NULL AND (coalesce(kind, '') <> ALL($3::text[])
                         OR {claude_workflow_run_sql("tool", "ext")}) AS complete
FROM walk ORDER BY sid, depth DESC
"""


async def resolve_family_roots(conn: Any, session_ids: Sequence[str]) -> dict[str, FamilyRoot]:
    """``session_id -> FamilyRoot``: the top of each session's spawn tree."""
    if not session_ids:
        return {}
    rows = await conn.fetch(
        _FAMILY_ROOTS_SQL, list(session_ids), MAX_FAMILY_DEPTH, list(CHILD_KINDS)
    )
    return {r["sid"]: FamilyRoot(r["root"], bool(r["complete"])) for r in rows}


@dataclass(frozen=True)
class ProjectionState:
    projected_seq: int
    rule_version: str
    context_key: str = ""
    root: FamilyRoot | None = None
    last_error: str | None = None
    #: ``(repo_owner, repo_name)`` the stored rows carry.
    repo: tuple[str | None, str | None] = (None, None)


async def load_states(conn: Any, session_ids: Sequence[str]) -> dict[str, ProjectionState]:
    rows = await conn.fetch(
        "SELECT session_id::text AS sid, projected_seq, rule_version, context_key, "
        "family_root_session_id::text AS root, root_complete, last_error, repo_owner, repo_name "
        "FROM telemetry_session_text_state WHERE session_id = ANY($1::uuid[])",
        list(session_ids),
    )
    return {
        r["sid"]: ProjectionState(
            int(r["projected_seq"]),
            r["rule_version"],
            r["context_key"],
            FamilyRoot(r["root"], bool(r["root_complete"])),
            r["last_error"],
            (r["repo_owner"], r["repo_name"]),
        )
        for r in rows
    }


async def load_max_seqs(conn: Any, session_ids: Sequence[str]) -> dict[str, int]:
    """Each session's highest event ``seq`` (one backward index probe each)."""
    rows = await conn.fetch(
        "SELECT s.id::text AS sid, "
        "(SELECT max(e.seq) FROM telemetry_events e WHERE e.session_id = s.id) AS max_seq "
        "FROM unnest($1::uuid[]) AS s(id)",
        list(session_ids),
    )
    return {r["sid"]: int(r["max_seq"]) for r in rows if r["max_seq"] is not None}


async def load_codex_copied_event_ids(conn: Any, session_ids: Sequence[str]) -> list[str]:
    """Codex lines a session replayed from the parent it was forked from.

    A forked Codex thread (a ``fork_context`` subagent, or a user fork) starts
    by replaying the parent's rollout under its own file. The replayed
    ``response_item`` lines keep the parent's item ``id``; a line whose id the
    parent session also holds is the parent's. Lines without an id (older
    Codex) cannot be proven copies and are kept.
    """
    if not session_ids:
        return []
    rows = await conn.fetch(
        """
        WITH c AS (
            SELECT s.id AS cid, p.id AS pid FROM telemetry_sessions s
            JOIN telemetry_sessions p ON p.user_id = s.user_id AND p.tool = s.tool
                AND p.external_session_id = s.parent_external_id AND p.id <> s.id
            WHERE s.id = ANY($1::uuid[]) AND s.tool = 'codex'
        ), parent_ids AS MATERIALIZED (
            SELECT DISTINCT c.cid, pe.payload->'payload'->>'id' AS item_id
            FROM c JOIN telemetry_events pe ON pe.session_id = c.pid
            WHERE pe.type = ANY($2::text[]) AND pe.payload->'payload'->>'id' IS NOT NULL
        )
        SELECT e.id::text AS id
        FROM c JOIN telemetry_events e ON e.session_id = c.cid AND e.type = ANY($2::text[])
        JOIN parent_ids p ON p.cid = c.cid AND p.item_id = e.payload->'payload'->>'id'
        """,
        list(session_ids),
        list(CODEX_COPY_TYPES),
    )
    return [r["id"] for r in rows]


async def load_copied_seqs(conn: Any, sessions: Sequence[TextSession]) -> dict[str, set[int]]:
    """``session_id -> seqs`` of lines that are provably another session's copies."""
    claude = [s.id for s in sessions if s.tool == "claude"]
    codex = [s.id for s in sessions if s.tool == "codex" and s.parent_external_id]
    ids = (await load_copied_event_ids(conn, claude) if claude else []) + (
        await load_codex_copied_event_ids(conn, codex) if codex else []
    )
    out: dict[str, set[int]] = defaultdict(set)
    if ids:
        rows = await conn.fetch(
            "SELECT session_id::text AS sid, seq FROM telemetry_events WHERE id = ANY($1::uuid[])",
            ids,
        )
        for r in rows:
            out[r["sid"]].add(int(r["seq"]))
    return out


async def load_stored_seqs(conn: Any, copied: dict[str, set[int]]) -> dict[str, set[int]]:
    """``session_id -> seqs`` of ``copied`` lines that still have stored rows.

    One batched read: a copy proven and dropped on an earlier pass has no
    rows, so it is not dropped (or counted) again.
    """
    pairs = [(sid, seq) for sid, seqs in copied.items() for seq in seqs]
    out: dict[str, set[int]] = defaultdict(set)
    if not pairs:
        return out
    rows = await conn.fetch(
        "SELECT DISTINCT t.session_id::text AS sid, t.seq "
        "FROM unnest($1::uuid[], $2::int[]) AS c(sid, seq) "
        "JOIN telemetry_session_text t ON t.session_id = c.sid AND t.seq = c.seq",
        [p[0] for p in pairs],
        [p[1] for p in pairs],
    )
    for r in rows:
        out[r["sid"]].add(int(r["seq"]))
    return out


# The keep / drop filter is :data:`~neura.telemetry.session_text.TEXT_EVENT_FILTER_SQL`,
# pinned with the extraction rules; this only adds the keyset page around it.
_EVENTS_SQL = f"""
SELECT e.seq, e.type, e.payload, e.occurred_at
FROM telemetry_events e
WHERE e.session_id = $1::uuid AND e.seq > $2 AND e.seq <= $3 AND e.type = ANY($4::text[])
  AND {TEXT_EVENT_FILTER_SQL}
ORDER BY e.seq
LIMIT $5
"""


async def fetch_text_events(
    conn: Any, session_id: str, after_seq: int, upto_seq: int, limit: int
) -> list[Any]:
    """One keyset page of a session's events that can carry text, by ``seq``."""
    return await conn.fetch(
        _EVENTS_SQL, session_id, after_seq, upto_seq, list(TEXT_EVENT_TYPES), limit
    )


async def first_real_event_at(conn: Any, session_id: str) -> datetime | None:
    return await conn.fetchval(
        "SELECT min(occurred_at) FROM telemetry_events WHERE session_id = $1::uuid "
        "AND occurred_at > $2",
        session_id,
        REAL_START,
    )


class _StampCarry:
    """The nearest earlier real ``occurred_at`` (any event type, by ``seq``).

    Pages of a pass are read in ``seq`` order, so the last real stamp is
    carried forward instead of re-walked per event: one bounded backward probe
    when the carry starts (or restarts after pages that did not need it), then
    one ``(seq, occurred_at)`` range read per page that holds a placeholder.
    """

    def __init__(self, conn: Any, session_id: str) -> None:
        self.conn = conn
        self.session_id = session_id
        self.last: datetime | None = None
        self.through: int | None = None
        self.pending: deque[tuple[int, datetime]] = deque()

    async def load(self, after_seq: int, last_seq: int) -> None:
        """Make the stamps of ``(after_seq, last_seq]`` available, in order.

        ``after_seq`` is where the page starts reading; when the carry did not
        load the stretch right before it, it restarts with a backward probe.
        """
        while self.pending:  # stamps after the last placeholder of the previous page
            self.last = self.pending.popleft()[1]
        if self.through != after_seq:
            self.last = await self.conn.fetchval(
                "SELECT occurred_at FROM telemetry_events WHERE session_id = $1::uuid "
                "AND seq <= $2 AND seq > $3 AND occurred_at > $4 ORDER BY seq DESC LIMIT 1",
                self.session_id,
                after_seq,
                after_seq - STAMP_LOOKBACK_EVENTS,
                REAL_START,
            )
            self.through = after_seq
        rows = await self.conn.fetch(
            "SELECT seq, occurred_at FROM telemetry_events WHERE session_id = $1::uuid "
            "AND seq > $2 AND seq <= $3 AND occurred_at > $4 ORDER BY seq",
            self.session_id,
            self.through,
            last_seq,
            REAL_START,
        )
        self.pending = deque((int(r["seq"]), r["occurred_at"]) for r in rows)
        self.through = last_seq

    def before(self, seq: int) -> datetime | None:
        while self.pending and self.pending[0][0] < seq:
            self.last = self.pending.popleft()[1]
        return self.last


# ---------------------------------------------------------------- writes


class UnitRow(NamedTuple):
    """One ``telemetry_session_text`` row, in column order."""

    session_id: str
    seq: int
    unit_index: int
    family_root_session_id: str
    speaker: str
    occurred_at: datetime
    user_id: str
    tool: str
    repo_owner: str | None
    repo_name: str | None
    branch: str | None
    text: str
    redaction_hits: int


_UNIT_COLUMNS = UnitRow._fields
_UNIT_CASTS = {"session_id": "::uuid", "family_root_session_id": "::uuid"}
_UPSERT_UNIT_SQL = (
    f"INSERT INTO telemetry_session_text ({', '.join(_UNIT_COLUMNS)}) VALUES ("
    + ", ".join(f"${i}{_UNIT_CASTS.get(c, '')}" for i, c in enumerate(_UNIT_COLUMNS, 1))
    + ") "
    "ON CONFLICT (session_id, seq, unit_index) DO UPDATE SET "
    + ", ".join(
        f"{c} = EXCLUDED.{c}" for c in _UNIT_COLUMNS if c not in ("session_id", "seq", "unit_index")
    )
    + ", projected_at = now()"
)
_REFRESH_SESSION_COLUMNS_SQL = """
UPDATE telemetry_session_text SET family_root_session_id = $2::uuid, user_id = $3, tool = $4,
    repo_owner = $5, repo_name = $6
WHERE session_id = $1::uuid AND (family_root_session_id, user_id, tool, repo_owner, repo_name)
    IS DISTINCT FROM ($2::uuid, $3, $4, $5, $6)
"""
_UPSERT_STATE_SQL = """
INSERT INTO telemetry_session_text_state (
    session_id, family_root_session_id, root_complete, projected_seq, units, redaction_hits,
    rule_version, context_key, repo_owner, repo_name, projected_at, root_checked_at, last_error,
    attempts
)
SELECT $1::uuid, $2::uuid, $3, $4, c.units, c.hits, $5, $6, $9, $10,
    now(), now(), CASE WHEN $7 THEN NULL ELSE $8 END, 0
FROM (
    SELECT CASE WHEN $11 THEN (SELECT count(*) FROM telemetry_session_text
                               WHERE session_id = $1::uuid) ELSE 0 END AS units,
           CASE WHEN $11 THEN (SELECT coalesce(sum(redaction_hits), 0)
                               FROM telemetry_session_text WHERE session_id = $1::uuid)
                ELSE 0 END AS hits
) c
ON CONFLICT (session_id) DO UPDATE SET
    family_root_session_id = EXCLUDED.family_root_session_id,
    root_complete = EXCLUDED.root_complete, projected_seq = EXCLUDED.projected_seq,
    units = CASE WHEN $11 THEN EXCLUDED.units ELSE telemetry_session_text_state.units END,
    redaction_hits = CASE WHEN $11 THEN EXCLUDED.redaction_hits
        ELSE telemetry_session_text_state.redaction_hits END,
    rule_version = EXCLUDED.rule_version, context_key = EXCLUDED.context_key,
    repo_owner = EXCLUDED.repo_owner, repo_name = EXCLUDED.repo_name,
    projected_at = now(), root_checked_at = now(),
    last_error = CASE WHEN $7 THEN NULL
        ELSE coalesce(telemetry_session_text_state.last_error, $8) END,
    attempts = CASE WHEN $7 THEN 0 ELSE telemetry_session_text_state.attempts END
"""


async def bound_write_transaction(conn: Any) -> None:
    """Bounds (lock, statement and idle timeouts) for the transaction just opened.

    Shared with :mod:`neura.telemetry.session_digest_derivation`, whose writes
    take the same bounds. The idle timeout covers what ``statement_timeout``
    does not: the gaps between statements and before ``COMMIT``.
    """
    await conn.execute(f"SET LOCAL lock_timeout = '{WRITE_LOCK_TIMEOUT}'")
    await conn.execute(f"SET LOCAL statement_timeout = '{WRITE_STATEMENT_TIMEOUT}'")
    await conn.execute(f"SET LOCAL idle_in_transaction_session_timeout = '{WRITE_IDLE_TIMEOUT}'")


async def _upsert_state(
    conn: Any,
    s: TextSession,
    root: FamilyRoot,
    projected_seq: int,
    *,
    final: bool,
    recount: bool | None = None,
) -> None:
    """Write the state row; ``recount`` (default: on the final page) refreshes
    ``units`` / ``redaction_hits`` from the stored rows.

    Counting is left to the last page because it scans every row of the
    session, inside the bounded transaction ingest's ``FOR UPDATE`` waits on:
    per page it would be quadratic across a large session's pages. While a
    pass is in progress the counts are the previous pass's.
    """
    await conn.execute(
        _UPSERT_STATE_SQL,
        s.id,
        root.root_id,
        root.complete,
        projected_seq,
        RULE_VERSION,
        s.context_key,
        final,
        INCOMPLETE_ERROR,
        s.repo_owner,
        s.repo_name,
        final if recount is None else recount,
    )


async def reset_projection(conn: Any, s: TextSession, root: FamilyRoot) -> None:
    """Start a rebuild: drop the session's rows and rewind its watermark.

    The state row takes the new rule version and context at once, so a
    rebuild that is cut short resumes from the rewound watermark instead of
    starting over (or keeping rows from the old rules).
    """
    async with conn.transaction():
        await bound_write_transaction(conn)
        await conn.execute("DELETE FROM telemetry_session_text WHERE session_id = $1::uuid", s.id)
        await _upsert_state(conn, s, root, -1, final=False, recount=True)


async def purge_stale_rows(conn: Any, session_id: str) -> bool:
    """Delete a failing session's rows if older rules produced them.

    A rule bump is how leaked text is scrubbed from stored rows; a session
    whose rebuild fails must not keep serving what the old rules let through.
    Its watermark is rewound and its state takes the current rule version, so
    the retry (or the next backfill) projects it from scratch.
    """
    async with conn.transaction():
        await bound_write_transaction(conn)
        stale = await conn.fetchval(
            "UPDATE telemetry_session_text_state SET projected_seq = -1, units = 0, "
            "redaction_hits = 0, rule_version = $2 "
            "WHERE session_id = $1::uuid AND rule_version <> $2 RETURNING true",
            session_id,
            RULE_VERSION,
        )
        if stale:
            await conn.execute(
                "DELETE FROM telemetry_session_text WHERE session_id = $1::uuid", session_id
            )
    return bool(stale)


async def _fail_session(conn: Any, session_id: str, exc: BaseException) -> None:
    """Record a session's failure; scrub rows older rules left behind."""
    try:
        await purge_stale_rows(conn, session_id)
    except Exception:
        logger.warning("session_text.purge_failed", session_id=session_id, exc_info=True)
    await record_failure(conn, session_id, f"{type(exc).__name__}: {exc}")


@dataclass
class PageWrite:
    """One page of a pass, ready to write."""

    rows: list[UnitRow] = field(default_factory=list)
    #: ``seq``s of rows to delete first (lines proven to be another session's).
    drop_seqs: list[int] = field(default_factory=list)
    #: The watermark this page advances the session to.
    projected_seq: int = -1
    #: Refresh the session-level columns on the session's existing rows.
    refresh_columns: bool = False
    #: The last page of the pass: clears the in-progress marker.
    final: bool = False


async def write_page(conn: Any, s: TextSession, root: FamilyRoot, page: PageWrite) -> None:
    """Apply one page atomically: drops, units, session columns, state."""
    async with conn.transaction():
        await bound_write_transaction(conn)
        if page.drop_seqs:
            await conn.execute(
                "DELETE FROM telemetry_session_text WHERE session_id = $1::uuid "
                "AND seq = ANY($2::int[])",
                s.id,
                page.drop_seqs,
            )
        if page.rows:
            await conn.executemany(_UPSERT_UNIT_SQL, page.rows)
        if page.refresh_columns:
            await conn.execute(
                _REFRESH_SESSION_COLUMNS_SQL,
                s.id,
                root.root_id,
                s.user_id,
                s.tool,
                s.repo_owner,
                s.repo_name,
            )
        await _upsert_state(conn, s, root, page.projected_seq, final=page.final)


async def record_failure(conn: Any, session_id: str, error: str) -> None:
    """Queue a failed session for retry without moving its watermark."""
    try:
        await conn.execute(
            "INSERT INTO telemetry_session_text_state (session_id, family_root_session_id, "
            "root_complete, projected_seq, rule_version, last_error, attempts) "
            "VALUES ($1::uuid, $1::uuid, false, -1, '', $2, 1) "
            "ON CONFLICT (session_id) DO UPDATE SET last_error = EXCLUDED.last_error, "
            "attempts = telemetry_session_text_state.attempts + 1",
            session_id,
            error[:500],
        )
    except Exception:  # the session itself may be gone (FK)
        logger.warning("session_text.record_failure_failed", session_id=session_id, exc_info=True)


# ---------------------------------------------------------------- batch


@dataclass
class BatchResult:
    #: Sessions whose pass wrote something (``unchanged`` ones had nothing to do).
    sessions: int = 0
    unchanged: int = 0
    rebuilt: int = 0
    events: int = 0
    units: int = 0
    redaction_hits: int = 0
    copied_lines: int = 0
    errors: int = 0
    failed: set[str] = field(default_factory=set)
    #: Sessions the batch left for later because the run's deadline passed:
    #: never started, or stopped between pages (resumable from the watermark).
    deferred: int = 0

    _COUNTERS = (
        "sessions",
        "unchanged",
        "rebuilt",
        "events",
        "units",
        "redaction_hits",
        "copied_lines",
        "errors",
    )

    def merge(self, other: BatchResult) -> None:
        for k in self._COUNTERS:
            setattr(self, k, getattr(self, k) + getattr(other, k))
        self.failed |= other.failed
        self.deferred += other.deferred

    def as_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self._COUNTERS}


@dataclass
class SessionProjection:
    """What one session's pass did."""

    session: TextSession
    root: FamilyRoot
    rebuild: bool
    written: bool = False
    events: int = 0
    units: int = 0
    redaction_hits: int = 0
    copied_lines: int = 0
    #: The deadline passed before the pass finished; the state row still
    #: carries :data:`INCOMPLETE_ERROR` (or was not touched at all).
    stopped: bool = False


def _past(deadline: float | None) -> bool:
    return deadline is not None and time.monotonic() >= deadline


def _is_noop(
    state: ProjectionState, s: TextSession, root: FamilyRoot, upto: int, pending: set[int]
) -> bool:
    """Nothing new to read, drop, move, restamp or clear: skip the write entirely.

    ``pending`` holds the proven copies this pass still has to act on (copies
    dropped by an earlier pass are not pending).
    """
    return (
        state.projected_seq >= upto
        and not pending
        and state.root == root
        and state.repo == (s.repo_owner, s.repo_name)
        and state.last_error is None
    )


async def _project_one(
    conn: Any,
    s: TextSession,
    root: FamilyRoot,
    state: ProjectionState | None,
    max_seq: int | None,
    copied: set[int],
    stored_copies: set[int],
    *,
    rebuild: bool,
    deadline: float | None = None,
) -> SessionProjection:
    """One session's pass, page by page.

    ``deadline`` (a :func:`time.monotonic` value) is checked before the pass
    starts and before every page after the first: past it, the pass stops
    with ``stopped`` set. Pages already written stand and the state row keeps
    :data:`INCOMPLETE_ERROR`, so the retry queue resumes it from the watermark.
    """
    rebuild = (
        rebuild
        or state is None
        or state.rule_version != RULE_VERSION
        or state.context_key != s.context_key
    )
    upto = max_seq if max_seq is not None else -1
    # Copies still to act on: not read yet, or read and stored by an earlier
    # pass. Every proven copy is skipped below either way.
    watermark = -1 if state is None else state.projected_seq
    pending = {q for q in copied if q > watermark} | (stored_copies & copied)
    p = SessionProjection(
        session=s, root=root, rebuild=rebuild, copied_lines=len(copied if rebuild else pending)
    )
    if state is not None and not rebuild and _is_noop(state, s, root, upto, pending):
        return p
    if _past(deadline):
        p.stopped = True
        return p
    if rebuild and state is not None:
        await reset_projection(conn, s, root)
    cursor = -1 if rebuild else watermark
    page_size = EVENT_PAGE_SIZE
    ctx = s.context
    stamps = _StampCarry(conn, s.id)
    fallback: list[datetime] = []

    async def fallback_at() -> datetime:
        if not fallback:
            at = s.started_at if _real(s.started_at) else await first_real_event_at(conn, s.id)
            fallback.append(at or s.created_at or datetime.now(UTC))
        return fallback[0]

    # A rebuild deleted every row; otherwise drop proven copies and refresh
    # the session's columns with the first page.
    write = PageWrite(
        drop_seqs=[] if rebuild else sorted(stored_copies & copied), refresh_columns=not rebuild
    )
    while True:
        page = await fetch_text_events(conn, s.id, cursor, upto, page_size) if cursor < upto else []
        if any(not _real(r["occurred_at"]) for r in page):
            await stamps.load(cursor, int(page[-1]["seq"]))
        for r in page:
            cursor = int(r["seq"])
            if cursor in copied:
                continue
            p.events += 1
            if p.events % YIELD_EVERY == 0:
                await asyncio.sleep(0)  # extraction is CPU-bound; share the worker
            payload = _json(r["payload"])
            if not isinstance(payload, dict):
                continue
            units = project_event(r["type"], payload, ctx)
            if not units:
                continue
            at = r["occurred_at"]
            if not _real(at):
                at = stamps.before(cursor) or await fallback_at()
            branch = extract_cwd_git(payload).get("branch") or s.branch
            for u in units:
                write.rows.append(
                    UnitRow(
                        session_id=s.id,
                        seq=cursor,
                        unit_index=u.unit_index,
                        family_root_session_id=root.root_id,
                        speaker=u.speaker,
                        occurred_at=at,
                        user_id=s.user_id,
                        tool=s.tool,
                        repo_owner=s.repo_owner,
                        repo_name=s.repo_name,
                        branch=branch,
                        text=u.text,
                        redaction_hits=u.redaction_hits,
                    )
                )
        write.final = len(page) < page_size
        write.projected_seq = max(cursor, upto) if write.final else cursor
        await write_page(conn, s, root, write)
        p.written = True
        p.units += len(write.rows)
        p.redaction_hits += sum(row.redaction_hits for row in write.rows)
        if write.final:
            return p
        if _past(deadline):
            p.stopped = True
            return p
        write = PageWrite()


async def project_session_batch(
    conn: Any,
    session_ids: Sequence[str],
    *,
    rebuild: bool = False,
    deadline: float | None = None,
) -> BatchResult:
    """Project a batch of sessions' new events into ``telemetry_session_text``.

    Past ``deadline`` (:func:`time.monotonic`) no further session or page
    starts; ``deferred`` counts the sessions left unfinished.
    """
    result = BatchResult()
    if not session_ids:
        return result
    try:
        sessions = await load_text_sessions(conn, session_ids)
        ids = [s.id for s in sessions]
        roots = await resolve_family_roots(conn, ids)
        states = await load_states(conn, ids)
        max_seqs = await load_max_seqs(conn, ids)
        copied = await load_copied_seqs(conn, sessions)
        stored = await load_stored_seqs(conn, copied)
    except Exception as exc:
        if is_connection_error(exc):
            raise
        # One failing batch read must not sink the run: queue the batch.
        logger.warning("session_text.batch_read_failed", sessions=len(session_ids), exc_info=True)
        for sid in session_ids:
            result.errors += 1
            result.failed.add(sid)
            await _fail_session(conn, sid, exc)
        return result
    for i, s in enumerate(sessions):
        if _past(deadline):
            result.deferred += len(sessions) - i
            break
        try:
            p = await _project_one(
                conn,
                s,
                roots.get(s.id) or FamilyRoot(s.id, True),
                states.get(s.id),
                max_seqs.get(s.id),
                copied.get(s.id, set()),
                stored.get(s.id, set()),
                rebuild=rebuild,
                deadline=deadline,
            )
        except Exception as exc:
            if is_connection_error(exc):
                raise
            result.errors += 1
            result.failed.add(s.id)
            logger.warning("session_text.project_failed", session_id=s.id, exc_info=True)
            await _fail_session(conn, s.id, exc)
            continue
        if p.stopped and not p.written:
            result.deferred += len(sessions) - i
            break
        if not p.written:
            result.unchanged += 1
            continue
        result.sessions += 1
        result.rebuilt += int(p.rebuild)
        result.events += p.events
        result.units += p.units
        result.redaction_hits += p.redaction_hits
        result.copied_lines += p.copied_lines
        if p.stopped:
            result.deferred += len(sessions) - i
            break
    return result


# ---------------------------------------------------------------- maintenance


async def refresh_family_roots(conn: Any, limit: int = MAX_ROOT_REFRESH_PER_RUN) -> int:
    """Re-resolve provisional family roots; move the rows of those that changed."""
    rows = await conn.fetch(
        "SELECT session_id::text AS sid, family_root_session_id::text AS root "
        "FROM telemetry_session_text_state WHERE NOT root_complete AND last_error IS NULL "
        "ORDER BY root_checked_at NULLS FIRST, session_id LIMIT $1",
        limit,
    )
    if not rows:
        return 0
    current = {r["sid"]: r["root"] for r in rows}
    resolved = await resolve_family_roots(conn, list(current))
    moved = 0
    for sid, old_root in current.items():
        new = resolved.get(sid)
        if new is None or (new.root_id == old_root and not new.complete):
            continue
        async with conn.transaction():
            await conn.execute(
                "UPDATE telemetry_session_text SET family_root_session_id = $2::uuid "
                "WHERE session_id = $1::uuid AND family_root_session_id <> $2::uuid",
                sid,
                new.root_id,
            )
            await conn.execute(
                "UPDATE telemetry_session_text_state SET family_root_session_id = $2::uuid, "
                "root_complete = $3, root_checked_at = now() WHERE session_id = $1::uuid",
                sid,
                new.root_id,
                new.complete,
            )
        moved += int(new.root_id != old_root)
    await conn.execute(
        "UPDATE telemetry_session_text_state SET root_checked_at = now() "
        "WHERE session_id = ANY($1::uuid[]) AND NOT root_complete",
        list(current),
    )
    return moved


async def list_retry_sessions(conn: Any, limit: int = MAX_RETRIES_PER_RUN) -> list[str]:
    rows = await conn.fetch(
        "SELECT session_id::text AS id FROM telemetry_session_text_state "
        "WHERE last_error IS NOT NULL AND attempts < $1 "
        "ORDER BY attempts, projected_at, session_id LIMIT $2",
        MAX_ATTEMPTS,
        limit,
    )
    return [r["id"] for r in rows]


async def count_failed(conn: Any) -> int:
    return int(
        await conn.fetchval(
            "SELECT count(*) FROM telemetry_session_text_state WHERE last_error IS NOT NULL"
        )
        or 0
    )


async def list_codex_fork_children(
    conn: Any, session_ids: Sequence[str], *, created_since: datetime
) -> list[str]:
    """Already-projected Codex children of sessions created since ``created_since``.

    A child projected before its parent arrived kept the parent's replayed
    history; re-projecting it now proves and deletes those copies.
    """
    if not session_ids:
        return []
    rows = await conn.fetch(
        "SELECT DISTINCT c.id::text AS id FROM telemetry_sessions n "
        "JOIN telemetry_sessions c ON c.user_id = n.user_id AND c.tool = n.tool "
        "AND c.parent_external_id = n.external_session_id AND c.id <> n.id "
        "JOIN telemetry_session_text_state st ON st.session_id = c.id "
        "WHERE n.id = ANY($1::uuid[]) AND n.tool = 'codex' AND n.created_at >= $2 ORDER BY 1",
        list(session_ids),
        created_since,
    )
    return [r["id"] for r in rows]


async def list_stale_sessions(conn: Any, limit: int = MAX_STALE_PER_RUN) -> list[str]:
    """Sessions stored under another rule version: clean ones first, then failed.

    A rule bump otherwise only reaches sessions that get new events — and it
    is how leaked text is scrubbed from stored rows, so failed sessions are
    included too, even past :data:`MAX_ATTEMPTS` (the retry queue has given
    up on those). A failed one that fails again has its old rows purged
    (:func:`purge_stale_rows`), which also takes it off this list.
    """
    rows = await conn.fetch(
        "SELECT session_id::text AS id FROM telemetry_session_text_state "
        "WHERE rule_version <> $1 "
        "ORDER BY last_error IS NOT NULL, projected_at, session_id LIMIT $2",
        RULE_VERSION,
        limit,
    )
    return [r["id"] for r in rows]


async def list_reattributed_sessions(conn: Any, limit: int = MAX_REATTRIBUTED_PER_RUN) -> list[str]:
    """Projected sessions whose repo changed since their rows were stamped.

    The git-context re-attribution sweep and
    ``scripts/backfill_telemetry_repo_attribution.py`` rewrite
    ``telemetry_sessions.repo_*`` without adding events, so these sessions
    never show up as changed; re-projecting one restamps its rows
    (:func:`_is_noop` compares the repo).
    """
    rows = await conn.fetch(
        "SELECT st.session_id::text AS id FROM telemetry_session_text_state st "
        "JOIN telemetry_sessions s ON s.id = st.session_id "
        "WHERE st.last_error IS NULL AND (st.repo_owner, st.repo_name) "
        "IS DISTINCT FROM (s.repo_owner, s.repo_name) "
        "ORDER BY st.projected_at, st.session_id LIMIT $1",
        limit,
    )
    return [r["id"] for r in rows]


async def list_edge_children(
    conn: Any, session_ids: Sequence[str], *, created_since: datetime
) -> list[str]:
    """Already-projected sessions that ``session_ids`` gained a spawn edge to.

    An edge can land after its child was projected (uploads arrive in any
    order); the child's family root moves when it is projected again. Edges
    are written with an upload of either end, so walking the edges *from* the
    run's changed sessions covers the ones whose child did not change.
    """
    if not session_ids:
        return []
    rows = await conn.fetch(
        "SELECT DISTINCT d.id::text AS id FROM telemetry_sessions s "
        "JOIN telemetry_session_edges e ON e.user_id = s.user_id AND e.tool = s.tool "
        "AND e.src_external_id = s.external_session_id AND e.created_at >= $2 "
        "JOIN telemetry_sessions d ON d.user_id = e.user_id AND d.tool = e.tool "
        "AND d.external_session_id = e.dst_external_id AND d.id <> s.id "
        "JOIN telemetry_session_text_state st ON st.session_id = d.id "
        "WHERE s.id = ANY($1::uuid[]) ORDER BY 1",
        list(session_ids),
        created_since,
    )
    return [r["id"] for r in rows]


def _chunks(items: Sequence[str], size: int) -> list[Sequence[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _ordered_unique(*groups: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for group in groups:
        for sid in sorted(group):
            if sid not in seen:
                seen.add(sid)
                out.append(sid)
    return out


# ---------------------------------------------------------------- drivers


async def run_incremental(
    conn: Any,
    *,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    batch_size: int = DEFAULT_BATCH_SIZE,
    budget_seconds: float | None = None,
    max_sessions: int | None = None,
) -> dict[str, Any]:
    """Project sessions with events ingested since the watermark, plus retries.

    Same watermark contract as the productivity rollup: the scan covers
    ``ingested_at`` in ``[since, until)`` where ``until`` is the database clock
    read first and ``since`` reaches back to the stored watermark minus
    :data:`~neura.telemetry.productivity_derivation.WATERMARK_MARGIN`. Fork
    copies whose original arrived in the window and children that gained a
    spawn edge are folded into that *fresh* work; re-attributed sessions,
    failed sessions, a bounded sweep of sessions stored under an older rule
    version (the *tail*) and provisional family roots follow it.

    Bounded: once ``budget_seconds`` (default
    :data:`INCREMENTAL_BUDGET_SECONDS`) have passed no new batch, session or
    page starts — a session cut short between pages keeps
    :data:`INCOMPLETE_ERROR` and is resumed by the retry queue — and once
    ``max_sessions`` (default :data:`MAX_SESSIONS_PER_RUN`) sessions were
    written no new batch starts. Stopping inside the fresh work reports
    ``partial`` and leaves the watermark where it was, so the next run scans the same window again;
    sessions this run finished are no-ops then (nothing past their own
    watermark), so it picks up where this one stopped. Stopping inside the
    tail does not: the window's work is done, so the watermark moves and roots
    are refreshed, and ``tail_deferred`` says how many tail sessions wait for
    the next run (they are listed again by their own queries).
    """
    if not await try_lock(conn):
        return {"status": "locked"}
    started = time.monotonic()
    budget = INCREMENTAL_BUDGET_SECONDS if budget_seconds is None else budget_seconds
    deadline = started + budget
    cap = MAX_SESSIONS_PER_RUN if max_sessions is None else max_sessions
    try:
        until = await db_now(conn)
        since = until - timedelta(hours=lookback_hours)
        state = await get_state(conn, STATE_COMPUTED_THROUGH)
        if state is not None and state[0] is not None:
            since = min(since, state[0] - WATERMARK_MARGIN)
        changed = await list_changed_sessions(conn, since, until)
        copies: set[str] = set()
        edge_children: set[str] = set()
        for chunk in _chunks(changed, batch_size):
            copies.update(await list_fork_candidates(conn, chunk, created_since=since))
            copies.update(await list_codex_fork_children(conn, chunk, created_since=since))
            edge_children.update(await list_edge_children(conn, chunk, created_since=since))
        reattributed = await list_reattributed_sessions(conn)
        retries = await list_retry_sessions(conn)
        stale = await list_stale_sessions(conn)
        # Fresh data first; background work (repo restamps, retries, rule
        # sweep) last, in batches of its own so the two never share one.
        fresh = _ordered_unique(changed, copies, edge_children)
        fresh_ids = set(fresh)
        tail = [i for i in _ordered_unique(reattributed, retries, stale) if i not in fresh_ids]
        total = BatchResult()
        partial = False
        tail_deferred = 0
        done = 0
        chunks = [(c, True) for c in _chunks(fresh, batch_size)]
        chunks += [(c, False) for c in _chunks(tail, batch_size)]
        for chunk, is_fresh in chunks:
            if _past(deadline) or total.sessions >= cap:
                if is_fresh:
                    partial = True
                else:
                    tail_deferred = len(fresh) + len(tail) - done
                break
            batch = await project_session_batch(conn, chunk, deadline=deadline)
            total.merge(batch)
            done += len(chunk) - batch.deferred
            if batch.deferred:
                if is_fresh:
                    partial = True
                else:
                    tail_deferred = len(fresh) + len(tail) - done
                break
        roots_moved = 0 if partial else await refresh_family_roots(conn)
        stats = {
            "status": "partial" if partial else "completed",
            **total.as_dict(),
            "candidates": len(fresh) + len(tail),
            "tail_deferred": tail_deferred,
            "reattributed_sessions": len(reattributed),
            "retried_sessions": len(retries),
            "stale_sessions": len(stale),
            "fork_candidates": len(copies),
            "edge_children": len(edge_children),
            "roots_moved": roots_moved,
            "failed_pending": await count_failed(conn),
            "rule_version": RULE_VERSION,
            "scanned_from": since.isoformat(),
            "elapsed_seconds": round(time.monotonic() - started, 1),
        }
        # Stamped even when sessions failed: they wait in the state table. A
        # partial run is not stamped: the next one rescans the same window.
        if not partial:
            await put_state(conn, STATE_COMPUTED_THROUGH, until, stats)
        logger.info("session_text.incremental.done", **stats)
        return stats
    finally:
        await _release(conn)


async def run_backfill(
    conn: Any,
    *,
    since: datetime | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    rebuild: bool = False,
    restart: bool = False,
    progress: Callable[[BatchResult], None] | None = None,
) -> dict[str, Any]:
    """Walk every session (optionally ``last_event_at >= since``) by keyset.

    Each session is projected incrementally from its own watermark, so a
    re-run only reads what is new; ``rebuild=True`` re-projects every session
    from scratch. An unfiltered run saves ``{after, rebuild, rule_version,
    counters}`` under :data:`STATE_BACKFILL_CURSOR` after every page and
    resumes from it, then stamps the incremental watermark. A saved cursor is
    discarded (the walk starts over) when ``restart=True``, when it was written
    under another rule version, or when ``rebuild=True`` but the interrupted
    walk was not a rebuild — resuming it would leave every session before the
    cursor un-rebuilt.
    """
    if not await try_lock(conn):
        return {"status": "locked"}
    try:
        resumable = since is None
        saved = await get_state(conn, STATE_BACKFILL_CURSOR) if resumable else None
        discarded = False
        if saved is not None:
            details = saved[1]
            if (
                restart
                or details.get("rule_version") != RULE_VERSION
                or (rebuild and not details.get("rebuild"))
            ):
                await delete_state(conn, STATE_BACKFILL_CURSOR)
                discarded = True
                saved = None
        total = BatchResult()
        after: str | None = None
        if saved is not None and saved[0] is not None:
            snapshot, details = saved
            after = details.get("after")
            rebuild = rebuild or bool(details.get("rebuild"))
            for k in BatchResult._COUNTERS:
                setattr(total, k, int(details.get(k) or 0))
            resumed = True
        else:
            snapshot = await db_now(conn)
            resumed = False
        while True:
            page = await list_session_page(conn, after_id=after, limit=batch_size, since=since)
            if not page:
                break
            total.merge(await project_session_batch(conn, page, rebuild=rebuild))
            after = page[-1]
            if resumable:
                await put_state(
                    conn,
                    STATE_BACKFILL_CURSOR,
                    snapshot,
                    {
                        "after": after,
                        "rebuild": rebuild,
                        "rule_version": RULE_VERSION,
                        **total.as_dict(),
                    },
                )
            if progress is not None:
                progress(total)
        roots_moved = await refresh_family_roots(conn)
        stats = {
            "status": "completed",
            **total.as_dict(),
            "mode": "rebuild" if rebuild else "backfill",
            "resumed": resumed,
            "discarded_cursor": discarded,
            "roots_moved": roots_moved,
            "failed_pending": await count_failed(conn),
            "rule_version": RULE_VERSION,
        }
        if resumable:
            # A resumed walk's snapshot is from its first invocation; an
            # incremental run since then may have stamped a later watermark,
            # and rewinding it would make the cron rescan days of ingest.
            current = await get_state(conn, STATE_COMPUTED_THROUGH)
            through = snapshot
            if current is not None and current[0] is not None:
                through = max(current[0], snapshot)
            await put_state(conn, STATE_COMPUTED_THROUGH, through, stats)
            await delete_state(conn, STATE_BACKFILL_CURSOR)
        logger.info("session_text.backfill.done", **stats)
        return stats
    finally:
        await _release(conn)
