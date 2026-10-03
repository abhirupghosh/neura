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
2. The new units are written, the session's family / repo / owner columns
   refreshed on its existing rows and the state row advanced — one short
   transaction per session. Re-running is a no-op; a session whose state was
   written by another :data:`~neura.telemetry.session_text.RULE_VERSION` is
   rebuilt from scratch (``rebuild=True`` forces that).

Lines a forked transcript copied from another session belong to that session
and are dropped (and deleted if an earlier pass stored them): Claude copies
are proven by :func:`~neura.telemetry.productivity_derivation.load_copied_event_ids`
(same line ``uuid`` at the same instant), Codex copies by the parent session
holding the same ``response_item`` id (a forked Codex child replays the
parent's whole history at its start).

``family_root_session_id`` is the top of the session's spawn tree, walked
through ``parent_external_id``, ``telemetry_session_edges`` and finally
``family_id`` (:func:`resolve_family_roots`). When a session names a parent
that has not been uploaded yet its root is provisional
(``root_complete = false``); every incremental run re-resolves a bounded
number of those and moves their rows once the parent arrives.

Events whose ``occurred_at`` is the daemon's epoch-0 placeholder (a line with
no timestamp; every Grok ``chat_history`` line) take the nearest earlier real
timestamp of any event in ``seq`` order, else the session's first real event
time (``started_at`` itself is often the placeholder), else ``created_at``.

Failures are never dropped: a failed session keeps its old watermark, its
state row records ``last_error`` and every incremental run retries it.

Drivers: :func:`run_incremental` (hourly arq cron, behind
``TELEMETRY_ROLLUPS_ENABLED``) and :func:`run_backfill`
(``scripts/backfill_session_text.py``, resumable keyset walk).
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from neura.telemetry.chat_network import extract_cwd_git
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
    RULE_VERSION,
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
EVENT_PAGE_SIZE = 500
#: Failed sessions retried per incremental run, and the attempts after which a
#: session waits for a backfill instead.
MAX_RETRIES_PER_RUN = 500
MAX_ATTEMPTS = 24
#: Provisional family roots re-resolved per incremental run.
MAX_ROOT_REFRESH_PER_RUN = 2000
MAX_FAMILY_DEPTH = 16
#: ``occurred_at`` at or before this is the daemon's epoch-0 placeholder.
REAL_START = datetime(1970, 1, 2, tzinfo=UTC)
#: How far back (in ``seq``) a placeholder-stamped event looks for a real stamp.
STAMP_LOOKBACK_EVENTS = 5000
#: Event types a Codex fork replays from its parent.
_CODEX_COPY_TYPES = ("user_message", "assistant_message", "reasoning")


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else (value or {})


def _real(at: datetime | None) -> bool:
    return at is not None and at > REAL_START


# ---------------------------------------------------------------- locking


async def try_lock(conn: Any) -> bool:
    return bool(await conn.fetchval("SELECT pg_try_advisory_lock(hashtext($1))", LOCK_KEY))


async def unlock(conn: Any) -> None:
    await conn.execute("SELECT pg_advisory_unlock(hashtext($1))", LOCK_KEY)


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
        # name their parent; for Codex a parent can also mean a user fork.
        parent = self.parent_external_id if self.tool == "claude" else None
        return session_context(
            tool=self.tool, kind=self.kind, parent_external_id=parent, originator=self.originator
        )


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
_FAMILY_ROOTS_SQL = f"""
WITH RECURSIVE walk AS (
    SELECT s.id AS sid, s.id AS cur, s.user_id, s.tool, ARRAY[s.id] AS path, 0 AS depth,
           l.claimed, l.hop
    FROM telemetry_sessions s
    {_LINKS_SQL.format(x="s", alias="l")}
    WHERE s.id = ANY($1::uuid[])
  UNION ALL
    SELECT w.sid, p.id, p.user_id, p.tool, w.path || p.id, w.depth + 1, l.claimed, l.hop
    FROM walk w
    JOIN telemetry_sessions p
      ON p.user_id = w.user_id AND p.tool = w.tool AND p.external_session_id = w.hop
    {_LINKS_SQL.format(x="p", alias="l")}
    WHERE w.hop IS NOT NULL AND w.depth < $2 AND NOT (p.id = ANY(w.path))
)
SELECT DISTINCT ON (sid) sid::text AS sid, cur::text AS root, claimed IS NULL AS complete
FROM walk ORDER BY sid, depth DESC
"""


async def resolve_family_roots(conn: Any, session_ids: Sequence[str]) -> dict[str, FamilyRoot]:
    """``session_id -> FamilyRoot``: the top of each session's spawn tree."""
    if not session_ids:
        return {}
    rows = await conn.fetch(_FAMILY_ROOTS_SQL, list(session_ids), MAX_FAMILY_DEPTH)
    return {r["sid"]: FamilyRoot(r["root"], bool(r["complete"])) for r in rows}


@dataclass(frozen=True)
class ProjectionState:
    projected_seq: int
    rule_version: str


async def load_states(conn: Any, session_ids: Sequence[str]) -> dict[str, ProjectionState]:
    rows = await conn.fetch(
        "SELECT session_id::text AS sid, projected_seq, rule_version "
        "FROM telemetry_session_text_state WHERE session_id = ANY($1::uuid[])",
        list(session_ids),
    )
    return {r["sid"]: ProjectionState(int(r["projected_seq"]), r["rule_version"]) for r in rows}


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
        list(_CODEX_COPY_TYPES),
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


# ``stamped_at``: the event's own time, or for an epoch-0 placeholder the
# nearest earlier real stamp in ``seq`` order (any event type, bounded walk).
_EVENTS_SQL = f"""
SELECT e.seq, e.type, e.payload,
    CASE WHEN e.occurred_at > $6 THEN e.occurred_at ELSE (
        SELECT p.occurred_at FROM telemetry_events p
        WHERE p.session_id = e.session_id AND p.seq < e.seq
          AND p.seq >= e.seq - {STAMP_LOOKBACK_EVENTS} AND p.occurred_at > $6
        ORDER BY p.seq DESC LIMIT 1
    ) END AS stamped_at
FROM telemetry_events e
WHERE e.session_id = $1::uuid AND e.seq > $2 AND e.seq <= $3 AND e.type = ANY($4::text[])
  AND coalesce(e.payload->>'type', '') <> 'event_msg'
  AND (e.type <> 'raw_event' OR e.payload->>'type' = 'reasoning')
  AND (e.type <> 'user_message' OR (jsonb_typeof(e.payload->'message'->'content') = 'array'
       AND e.payload->'message'->'content'->0->>'type' = 'tool_result') IS NOT TRUE)
  AND (e.type <> 'assistant_message' OR (jsonb_typeof(e.payload->'message'->'content') = 'array'
       AND NOT (e.payload->'message'->'content' @> '[{{"type": "text"}}]'
                OR e.payload->'message'->'content' @> '[{{"type": "thinking"}}]')) IS NOT TRUE)
ORDER BY e.seq
LIMIT $5
"""


async def fetch_text_events(
    conn: Any, session_id: str, after_seq: int, upto_seq: int, limit: int = EVENT_PAGE_SIZE
) -> list[Any]:
    """One keyset page of a session's events that can carry text, by ``seq``."""
    return await conn.fetch(
        _EVENTS_SQL, session_id, after_seq, upto_seq, list(TEXT_EVENT_TYPES), limit, REAL_START
    )


async def first_real_event_at(conn: Any, session_id: str) -> datetime | None:
    return await conn.fetchval(
        "SELECT min(occurred_at) FROM telemetry_events WHERE session_id = $1::uuid "
        "AND occurred_at > $2",
        session_id,
        REAL_START,
    )


# ---------------------------------------------------------------- writes

_UNIT_COLUMNS = (
    "session_id",
    "seq",
    "unit_index",
    "family_root_session_id",
    "speaker",
    "occurred_at",
    "user_id",
    "tool",
    "repo_owner",
    "repo_name",
    "branch",
    "text",
    "redaction_hits",
)
_UPSERT_UNIT_SQL = (
    f"INSERT INTO telemetry_session_text ({', '.join(_UNIT_COLUMNS)}) VALUES ("
    "$1::uuid, $2, $3, $4::uuid, $5, $6, $7, $8, $9, $10, $11, $12, $13) "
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
    rule_version, projected_at, root_checked_at, last_error, attempts
)
SELECT $1::uuid, $2::uuid, $3, $4, count(*), coalesce(sum(redaction_hits), 0), $5, now(), now(),
    NULL, 0
FROM telemetry_session_text WHERE session_id = $1::uuid
ON CONFLICT (session_id) DO UPDATE SET
    family_root_session_id = EXCLUDED.family_root_session_id,
    root_complete = EXCLUDED.root_complete, projected_seq = EXCLUDED.projected_seq,
    units = EXCLUDED.units,
    redaction_hits = EXCLUDED.redaction_hits, rule_version = EXCLUDED.rule_version,
    projected_at = now(), root_checked_at = now(), last_error = NULL, attempts = 0
"""


@dataclass
class SessionProjection:
    """One session's pass, ready to write."""

    session: TextSession
    root: FamilyRoot
    rebuild: bool
    projected_seq: int
    rows: list[tuple] = field(default_factory=list)
    drop_seqs: list[int] = field(default_factory=list)
    redaction_hits: int = 0


async def write_projection(conn: Any, p: SessionProjection) -> None:
    """Apply one session's pass atomically: units, session columns, state."""
    s = p.session
    async with conn.transaction():
        if p.rebuild:
            await conn.execute(
                "DELETE FROM telemetry_session_text WHERE session_id = $1::uuid", s.id
            )
        elif p.drop_seqs:
            await conn.execute(
                "DELETE FROM telemetry_session_text WHERE session_id = $1::uuid "
                "AND seq = ANY($2::int[])",
                s.id,
                p.drop_seqs,
            )
        if p.rows:
            await conn.executemany(_UPSERT_UNIT_SQL, p.rows)
        if not p.rebuild:
            await conn.execute(
                _REFRESH_SESSION_COLUMNS_SQL,
                s.id,
                p.root.root_id,
                s.user_id,
                s.tool,
                s.repo_owner,
                s.repo_name,
            )
        await conn.execute(
            _UPSERT_STATE_SQL,
            s.id,
            p.root.root_id,
            p.root.complete,
            p.projected_seq,
            RULE_VERSION,
        )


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
    sessions: int = 0
    rebuilt: int = 0
    events: int = 0
    units: int = 0
    redaction_hits: int = 0
    copied_lines: int = 0
    errors: int = 0
    failed: set[str] = field(default_factory=set)

    _COUNTERS = (
        "sessions",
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

    def as_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self._COUNTERS}


async def _project_one(
    conn: Any,
    s: TextSession,
    root: FamilyRoot,
    state: ProjectionState | None,
    max_seq: int | None,
    copied: set[int],
    *,
    rebuild: bool,
    result: BatchResult,
) -> SessionProjection:
    rebuild = rebuild or state is None or state.rule_version != RULE_VERSION
    after = -1 if rebuild or state is None else state.projected_seq
    upto = max_seq if max_seq is not None else -1
    p = SessionProjection(
        session=s,
        root=root,
        rebuild=rebuild,
        projected_seq=max(after, upto),
        drop_seqs=sorted(copied),
    )
    ctx = s.context
    fallback: list[datetime] = []

    async def fallback_at() -> datetime:
        if not fallback:
            at = s.started_at if _real(s.started_at) else await first_real_event_at(conn, s.id)
            fallback.append(at or s.created_at or datetime.now(UTC))
        return fallback[0]

    cursor = after
    while cursor < upto:
        page = await fetch_text_events(conn, s.id, cursor, upto)
        if not page:
            break
        for r in page:
            cursor = int(r["seq"])
            if cursor in copied:
                continue
            result.events += 1
            payload = _json(r["payload"])
            if not isinstance(payload, dict):
                continue
            units = project_event(r["type"], payload, ctx)
            if not units:
                continue
            at = r["stamped_at"] or await fallback_at()
            branch = extract_cwd_git(payload).get("branch") or s.branch
            for u in units:
                p.redaction_hits += u.redaction_hits
                p.rows.append(
                    (
                        s.id,
                        cursor,
                        u.unit_index,
                        root.root_id,
                        u.speaker,
                        at,
                        s.user_id,
                        s.tool,
                        s.repo_owner,
                        s.repo_name,
                        branch,
                        u.text,
                        u.redaction_hits,
                    )
                )
        if len(page) < EVENT_PAGE_SIZE:
            break
    return p


async def project_session_batch(
    conn: Any, session_ids: Sequence[str], *, rebuild: bool = False
) -> BatchResult:
    """Project a batch of sessions' new events into ``telemetry_session_text``."""
    result = BatchResult()
    if not session_ids:
        return result
    sessions = await load_text_sessions(conn, session_ids)
    ids = [s.id for s in sessions]
    roots = await resolve_family_roots(conn, ids)
    states = await load_states(conn, ids)
    max_seqs = await load_max_seqs(conn, ids)
    copied = await load_copied_seqs(conn, sessions)
    for s in sessions:
        try:
            root = roots.get(s.id) or FamilyRoot(s.id, True)
            p = await _project_one(
                conn,
                s,
                root,
                states.get(s.id),
                max_seqs.get(s.id),
                copied.get(s.id, set()),
                rebuild=rebuild,
                result=result,
            )
            await write_projection(conn, p)
        except Exception as exc:
            result.errors += 1
            result.failed.add(s.id)
            logger.warning("session_text.project_failed", session_id=s.id, exc_info=True)
            await record_failure(conn, s.id, f"{type(exc).__name__}: {exc}")
            continue
        result.sessions += 1
        result.rebuilt += int(p.rebuild)
        result.units += len(p.rows)
        result.redaction_hits += p.redaction_hits
        result.copied_lines += len(p.drop_seqs)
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


def _chunks(items: Sequence[str], size: int) -> list[Sequence[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


# ---------------------------------------------------------------- drivers


async def run_incremental(
    conn: Any,
    *,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> dict[str, Any]:
    """Project sessions with events ingested since the watermark, plus retries.

    Same watermark contract as the productivity rollup: the scan covers
    ``ingested_at`` in ``[since, until)`` where ``until`` is the database clock
    read first and ``since`` reaches back to the stored watermark minus
    :data:`~neura.telemetry.productivity_derivation.WATERMARK_MARGIN`. Fork
    copies whose original arrived in the window, failed sessions and
    provisional family roots are folded in.
    """
    if not await try_lock(conn):
        return {"status": "locked"}
    try:
        until = await db_now(conn)
        since = until - timedelta(hours=lookback_hours)
        state = await get_state(conn, STATE_COMPUTED_THROUGH)
        if state is not None and state[0] is not None:
            since = min(since, state[0] - WATERMARK_MARGIN)
        changed = await list_changed_sessions(conn, since, until)
        copies: set[str] = set()
        for chunk in _chunks(changed, batch_size):
            copies.update(await list_fork_candidates(conn, chunk, created_since=since))
            copies.update(await list_codex_fork_children(conn, chunk, created_since=since))
        retries = await list_retry_sessions(conn)
        ids = sorted(set(changed) | copies | set(retries))
        total = BatchResult()
        for chunk in _chunks(ids, batch_size):
            total.merge(await project_session_batch(conn, chunk))
        roots_moved = await refresh_family_roots(conn)
        stats = {
            "status": "completed",
            **total.as_dict(),
            "retried_sessions": len(retries),
            "fork_candidates": len(copies),
            "roots_moved": roots_moved,
            "failed_pending": await count_failed(conn),
            "rule_version": RULE_VERSION,
            "scanned_from": since.isoformat(),
        }
        # Stamped even when sessions failed: they wait in the state table.
        await put_state(conn, STATE_COMPUTED_THROUGH, until, stats)
        logger.info("session_text.incremental.done", **stats)
        return stats
    finally:
        await unlock(conn)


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
    from scratch. An unfiltered run saves ``{after, rebuild, counters}`` under
    :data:`STATE_BACKFILL_CURSOR` after every page and resumes from it
    (``restart=True`` discards it), then stamps the incremental watermark.
    """
    if not await try_lock(conn):
        return {"status": "locked"}
    try:
        resumable = since is None
        saved = await get_state(conn, STATE_BACKFILL_CURSOR) if resumable else None
        if saved is not None and restart:
            await delete_state(conn, STATE_BACKFILL_CURSOR)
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
                    {"after": after, "rebuild": rebuild, **total.as_dict()},
                )
            if progress is not None:
                progress(total)
        roots_moved = await refresh_family_roots(conn)
        stats = {
            "status": "completed",
            **total.as_dict(),
            "mode": "rebuild" if rebuild else "backfill",
            "resumed": resumed,
            "roots_moved": roots_moved,
            "failed_pending": await count_failed(conn),
            "rule_version": RULE_VERSION,
        }
        if resumable:
            await put_state(conn, STATE_COMPUTED_THROUGH, snapshot, stats)
            await delete_state(conn, STATE_BACKFILL_CURSOR)
        logger.info("session_text.backfill.done", **stats)
        return stats
    finally:
        await unlock(conn)
