"""Write ``telemetry_session_prs`` / ``telemetry_session_branches`` (project 033 §1).

The extraction rules live in :mod:`neura.telemetry.session_prs`; this module
only moves rows. Every function takes an ``asyncpg`` connection on the
telemetry pool, same contract as :mod:`neura.telemetry.productivity_derivation`
(whose session-selection and state helpers it reuses).

Per session (one transaction each, replace-by-session so reruns are
idempotent):

* ``source='url'`` PR rows + all branch rows are re-derived from the
  session's raw events. Only events whose payload text could matter are
  read (PR URLs, ``gh pr create``, create-PR tools, branch-creating git
  commands — :data:`CANDIDATE_PATTERNS`); per-event ``gitBranch`` values are
  aggregated in SQL (:data:`~neura.telemetry.session_prs.EVENT_BRANCH_SQL`).
* ``source='branch'`` rows are re-matched from the stored branch rows
  against ``github_prs`` in the MAIN database, read through a
  :data:`PrHeadLookup` (no cross-DB join, ADR-0023). Without a lookup the
  branch rows are simply left as they were.

Drivers:

* :func:`run_incremental` — the hourly cron. Re-derives sessions with events
  ingested since the ``session_prs.computed_through`` watermark, then
  re-matches branch links for every session active in the last
  :data:`RELINK_DAYS` (a PR opened after the session was derived must still
  link). Branch re-matching reads only the small linkage tables.
* :func:`run_backfill` — ``scripts/backfill_session_prs.py``. Keyset walk of
  every session; the cursor is saved under ``session_prs.backfill_cursor``
  after each page so an interrupted run resumes.

Both hold their own advisory lock (:data:`LOCK_KEY`), independent of the
productivity rollup's.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from neura.telemetry.productivity_derivation import (
    WATERMARK_MARGIN,
    db_now,
    delete_state,
    get_state,
    list_changed_sessions,
    list_session_page,
    put_state,
)
from neura.telemetry.session_prs import (
    EVENT_BRANCH_SQL,
    BranchSighting,
    EventRow,
    PrHead,
    PrLink,
    SessionExtraction,
    SessionWindow,
    extract_session,
    linkable_branch,
    match_branch_prs,
)

logger = structlog.get_logger(__name__)

LOCK_KEY = "neura.session_pr_linkage"
STATE_COMPUTED_THROUGH = "session_prs.computed_through"
STATE_BACKFILL_CURSOR = "session_prs.backfill_cursor"
DEFAULT_LOOKBACK_HOURS = 3
DEFAULT_BATCH_SIZE = 100
RELINK_DAYS = 14

#: ``LIKE`` patterns an event's payload text must hit to be worth parsing.
CANDIDATE_PATTERNS = (
    "%/pull/%",
    "%gh pr create%",
    "%create_pull_request%",
    "%checkout -b%",
    "%checkout -B%",
    "%switch -c%",
    "%switch -C%",
    "%switch --create%",
    "%worktree add%",
)

#: ``(repo_full_name lower, head_branch)`` pairs -> matching ``github_prs`` heads.
PrHeadLookup = Callable[[Sequence[tuple[str, str]]], Awaitable[list[PrHead]]]

_PR_HEADS_SQL = """
SELECT DISTINCT ON (lower(p.repo_full_name), p.pr_number)
    p.repo_full_name, p.pr_number, p.head_branch,
    coalesce(p.created_at_remote, p.created_at) AS created_at,
    coalesce(p.merged_at_remote, p.closed_at_remote) AS ended_at
FROM github_prs p
JOIN unnest($1::text[], $2::text[]) AS k(repo, branch)
  ON lower(p.repo_full_name) = k.repo AND p.head_branch = k.branch
ORDER BY lower(p.repo_full_name), p.pr_number, p.updated_at_remote DESC NULLS LAST
"""


async def fetch_pr_heads(conn: Any, pairs: Sequence[tuple[str, str]]) -> list[PrHead]:
    """Read ``github_prs`` heads for ``pairs`` on a MAIN-DB asyncpg connection."""
    if not pairs:
        return []
    rows = await conn.fetch(_PR_HEADS_SQL, [r.lower() for r, _ in pairs], [b for _, b in pairs])
    return [
        PrHead(
            repo_full_name=r["repo_full_name"],
            pr_number=int(r["pr_number"]),
            head_branch=r["head_branch"],
            created_at=_aware(r["created_at"]),
            ended_at=_aware(r["ended_at"]),
        )
        for r in rows
    ]


def lookup_from_connection(conn: Any) -> PrHeadLookup:
    async def lookup(pairs: Sequence[tuple[str, str]]) -> list[PrHead]:
        return await fetch_pr_heads(conn, pairs)

    return lookup


def lookup_from_db_pool(db_pool: Any) -> PrHeadLookup | None:
    """Wrap the worker's main-DB :class:`~neura.db.connection.DatabasePool`."""
    pool = getattr(db_pool, "pool", None)
    if pool is None:
        return None

    async def lookup(pairs: Sequence[tuple[str, str]]) -> list[PrHead]:
        async with pool.acquire() as conn:
            return await fetch_pr_heads(conn, pairs)

    return lookup


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _dt(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, UTC)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else (value or {})


# ---------------------------------------------------------------- locking


async def try_lock(conn: Any) -> bool:
    return bool(await conn.fetchval("SELECT pg_try_advisory_lock(hashtext($1))", LOCK_KEY))


async def unlock(conn: Any) -> None:
    await conn.execute("SELECT pg_advisory_unlock(hashtext($1))", LOCK_KEY)


# ---------------------------------------------------------------- reads


async def load_windows(
    conn: Any, session_ids: Sequence[str]
) -> dict[str, tuple[str, SessionWindow]]:
    """``session_id -> (tool, window)``."""
    rows = await conn.fetch(
        "SELECT id::text AS id, tool, repo_owner, repo_name, started_at, last_event_at "
        "FROM telemetry_sessions WHERE id = ANY($1::uuid[])",
        list(session_ids),
    )
    return {
        r["id"]: (
            r["tool"],
            SessionWindow(
                session_id=r["id"],
                repo_owner=r["repo_owner"],
                repo_name=r["repo_name"],
                started_at=r["started_at"],
                last_event_at=r["last_event_at"],
            ),
        )
        for r in rows
    }


async def load_event_branches(
    conn: Any, session_ids: Sequence[str]
) -> dict[str, list[BranchSighting]]:
    rows = await conn.fetch(
        f"SELECT sid, b, extract(epoch FROM min(occurred_at))::float8 AS ts, min(seq) AS seq "
        f"FROM (SELECT session_id::text AS sid, {EVENT_BRANCH_SQL} AS b, occurred_at, seq "
        f"      FROM telemetry_events WHERE session_id = ANY($1::uuid[])) e "
        f"WHERE b IS NOT NULL GROUP BY sid, b",
        list(session_ids),
    )
    out: dict[str, list[BranchSighting]] = defaultdict(list)
    for r in rows:
        out[r["sid"]].append(BranchSighting(r["b"], float(r["ts"]), int(r["seq"])))
    return out


async def load_candidate_events(
    conn: Any, session_ids: Sequence[str], tools: dict[str, str]
) -> dict[str, list[EventRow]]:
    """Stream the batch's candidate events, ordered per session."""
    out: dict[str, list[EventRow]] = defaultdict(list)
    sql = (
        "SELECT session_id::text AS sid, type, seq, "
        "extract(epoch FROM occurred_at)::float8 AS ts, payload "
        "FROM telemetry_events WHERE session_id = ANY($1::uuid[]) "
        "AND payload::text LIKE ANY($2::text[]) ORDER BY session_id, occurred_at, seq"
    )
    async with conn.transaction():
        async for r in conn.cursor(sql, list(session_ids), list(CANDIDATE_PATTERNS), prefetch=200):
            payload = _json(r["payload"])
            if not isinstance(payload, dict):
                continue
            out[r["sid"]].append(
                EventRow(
                    provider=tools.get(r["sid"]) or "claude",
                    event_type=r["type"],
                    payload=payload,
                    ts=float(r["ts"]),
                    seq=int(r["seq"]),
                )
            )
    return out


async def load_stored_branches(
    conn: Any, session_ids: Sequence[str]
) -> dict[str, list[BranchSighting]]:
    rows = await conn.fetch(
        "SELECT session_id::text AS sid, branch, "
        "extract(epoch FROM first_seen_at)::float8 AS ts, first_seq "
        "FROM telemetry_session_branches WHERE session_id = ANY($1::uuid[])",
        list(session_ids),
    )
    out: dict[str, list[BranchSighting]] = defaultdict(list)
    for r in rows:
        out[r["sid"]].append(BranchSighting(r["branch"], float(r["ts"]), int(r["first_seq"])))
    return out


# ---------------------------------------------------------------- writes

_UPSERT_PR_SQL = """
INSERT INTO telemetry_session_prs (
    session_id, repo_owner, repo_name, pr_number, source, confidence, first_seen_at,
    evidence, computed_at
) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, now())
ON CONFLICT (session_id, repo_owner, repo_name, pr_number, source) DO UPDATE SET
    confidence = EXCLUDED.confidence, evidence = EXCLUDED.evidence,
    first_seen_at = EXCLUDED.first_seen_at, computed_at = now()
"""


def _pr_rows(session_id: str, links: Sequence[PrLink]) -> list[tuple[Any, ...]]:
    return [
        (
            session_id,
            p.ref.owner,
            p.ref.repo,
            p.ref.number,
            p.source,
            p.confidence,
            _dt(p.first_seen_ts),
            p.evidence,
        )
        for p in links
    ]


async def write_session_extraction(conn: Any, session_id: str, ext: SessionExtraction) -> None:
    """Replace one session's ``url`` PR rows and branch rows atomically."""
    async with conn.transaction():
        await conn.execute(
            "DELETE FROM telemetry_session_prs WHERE session_id = $1::uuid AND source = 'url'",
            session_id,
        )
        await conn.execute(
            "DELETE FROM telemetry_session_branches WHERE session_id = $1::uuid", session_id
        )
        if ext.prs:
            await conn.executemany(_UPSERT_PR_SQL, _pr_rows(session_id, ext.prs))
        if ext.branches:
            await conn.executemany(
                "INSERT INTO telemetry_session_branches (session_id, branch, first_seen_at, "
                "first_seq) VALUES ($1::uuid, $2, $3, $4) ON CONFLICT (session_id, branch) "
                "DO UPDATE SET first_seen_at = LEAST(telemetry_session_branches.first_seen_at, "
                "EXCLUDED.first_seen_at), first_seq = LEAST(telemetry_session_branches.first_seq, "
                "EXCLUDED.first_seq)",
                [(session_id, b.branch, _dt(b.first_seen_ts), b.first_seq) for b in ext.branches],
            )


async def write_branch_links(conn: Any, session_id: str, links: Sequence[PrLink]) -> None:
    async with conn.transaction():
        await conn.execute(
            "DELETE FROM telemetry_session_prs WHERE session_id = $1::uuid AND source = 'branch'",
            session_id,
        )
        if links:
            await conn.executemany(_UPSERT_PR_SQL, _pr_rows(session_id, links))


# ---------------------------------------------------------------- batch


@dataclass
class BatchResult:
    sessions: int = 0
    url_links: int = 0
    branches: int = 0
    branch_links: int = 0
    errors: int = 0

    def merge(self, other: BatchResult) -> None:
        for k in ("sessions", "url_links", "branches", "branch_links", "errors"):
            setattr(self, k, getattr(self, k) + getattr(other, k))

    def as_dict(self) -> dict[str, int]:
        return {
            "sessions": self.sessions,
            "url_links": self.url_links,
            "branches": self.branches,
            "branch_links": self.branch_links,
            "errors": self.errors,
        }


async def relink_branches(
    conn: Any,
    session_ids: Sequence[str],
    lookup: PrHeadLookup,
    *,
    windows: dict[str, tuple[str, SessionWindow]] | None = None,
) -> BatchResult:
    """Re-match ``source='branch'`` rows from the stored branch rows."""
    result = BatchResult()
    if not session_ids:
        return result
    windows = windows if windows is not None else await load_windows(conn, session_ids)
    branches = await load_stored_branches(conn, session_ids)
    pairs: set[tuple[str, str]] = set()
    for sid, (_tool, w) in windows.items():
        if not w.repo_owner or not w.repo_name:
            continue
        repo = f"{w.repo_owner}/{w.repo_name}".lower()
        pairs.update((repo, b.branch) for b in branches.get(sid, ()) if linkable_branch(b.branch))
    try:
        heads = await lookup(sorted(pairs)) if pairs else []
    except Exception:
        logger.warning("session_prs.pr_lookup_failed", exc_info=True)
        result.errors += 1
        return result
    for sid, (_tool, w) in windows.items():
        try:
            links = match_branch_prs(w, branches.get(sid, ()), heads)
            await write_branch_links(conn, sid, links)
        except Exception:
            result.errors += 1
            logger.warning("session_prs.branch_link_failed", session_id=sid, exc_info=True)
            continue
        result.branch_links += len(links)
    return result


async def derive_session_batch(
    conn: Any, session_ids: Sequence[str], lookup: PrHeadLookup | None = None
) -> BatchResult:
    """Re-derive URL links + branches for a batch, then re-match branch links."""
    result = BatchResult()
    if not session_ids:
        return result
    windows = await load_windows(conn, session_ids)
    tools = {sid: tool for sid, (tool, _w) in windows.items()}
    event_branches = await load_event_branches(conn, session_ids)
    events = await load_candidate_events(conn, session_ids, tools)
    for sid in windows:
        try:
            ext = extract_session(events.get(sid, ()), event_branches=event_branches.get(sid, ()))
            await write_session_extraction(conn, sid, ext)
        except Exception:
            result.errors += 1
            logger.warning("session_prs.derive_session_failed", session_id=sid, exc_info=True)
            continue
        result.sessions += 1
        result.url_links += len(ext.prs)
        result.branches += len(ext.branches)
    if lookup is not None:
        result.merge(await relink_branches(conn, list(windows), lookup, windows=windows))
    return result


def _chunks(items: Sequence[str], size: int) -> list[Sequence[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


async def list_recent_branch_sessions(conn: Any, since: datetime) -> list[str]:
    rows = await conn.fetch(
        "SELECT DISTINCT b.session_id::text AS id FROM telemetry_session_branches b "
        "JOIN telemetry_sessions s ON s.id = b.session_id "
        "WHERE s.last_event_at >= $1 AND s.repo_name IS NOT NULL ORDER BY 1",
        since,
    )
    return [r["id"] for r in rows]


# ---------------------------------------------------------------- drivers


async def run_incremental(
    conn: Any,
    *,
    lookup: PrHeadLookup | None = None,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    batch_size: int = DEFAULT_BATCH_SIZE,
    relink_days: int = RELINK_DAYS,
) -> dict[str, Any]:
    if not await try_lock(conn):
        return {"status": "locked"}
    try:
        until = await db_now(conn)
        since = until - timedelta(hours=lookback_hours)
        state = await get_state(conn, STATE_COMPUTED_THROUGH)
        if state is not None and state[0] is not None:
            since = min(since, state[0] - WATERMARK_MARGIN)
        changed = await list_changed_sessions(conn, since, until)
        total = BatchResult()
        for chunk in _chunks(changed, batch_size):
            total.merge(await derive_session_batch(conn, chunk, lookup))
        relinked = 0
        if lookup is not None:
            done = set(changed)
            cutoff = until - timedelta(days=relink_days)
            recent = [s for s in await list_recent_branch_sessions(conn, cutoff) if s not in done]
            for chunk in _chunks(recent, batch_size):
                total.merge(await relink_branches(conn, chunk, lookup))
            relinked = len(recent)
        stats = {
            "status": "completed",
            **total.as_dict(),
            "relinked_sessions": relinked,
            "branch_linking": lookup is not None,
            "scanned_from": since.isoformat(),
        }
        await put_state(conn, STATE_COMPUTED_THROUGH, until, stats)
        logger.info("session_prs.incremental.done", **stats)
        return stats
    finally:
        await unlock(conn)


async def run_backfill(
    conn: Any,
    *,
    lookup: PrHeadLookup | None = None,
    since: datetime | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    progress: Callable[[BatchResult], None] | None = None,
    restart: bool = False,
) -> dict[str, Any]:
    """Walk every session (optionally ``last_event_at >= since``) by keyset.

    An unfiltered run saves ``{after, counters}`` under
    :data:`STATE_BACKFILL_CURSOR` after every page and resumes from it on
    the next unfiltered run (``restart=True`` discards it). On success the
    cursor row is deleted and the incremental watermark set to the clock
    read when the walk began.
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
            for k in total.as_dict():
                setattr(total, k, int(details.get(k) or 0))
            resumed = True
        else:
            snapshot = await db_now(conn)
            resumed = False
        while True:
            page = await list_session_page(conn, after_id=after, limit=batch_size, since=since)
            if not page:
                break
            total.merge(await derive_session_batch(conn, page, lookup))
            after = page[-1]
            if resumable:
                await put_state(
                    conn, STATE_BACKFILL_CURSOR, snapshot, {"after": after, **total.as_dict()}
                )
            if progress is not None:
                progress(total)
        stats = {
            "status": "completed",
            **total.as_dict(),
            "mode": "backfill",
            "resumed": resumed,
            "branch_linking": lookup is not None,
        }
        if resumable:
            await put_state(conn, STATE_COMPUTED_THROUGH, snapshot, stats)
            await delete_state(conn, STATE_BACKFILL_CURSOR)
        logger.info("session_prs.backfill.done", **stats)
        return stats
    finally:
        await unlock(conn)
