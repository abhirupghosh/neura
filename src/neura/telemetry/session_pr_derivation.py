"""Write ``telemetry_session_prs`` / ``telemetry_session_branches`` (project 033 §1).

The extraction rules live in :mod:`neura.telemetry.session_prs`; this module
only moves rows. Every function takes an ``asyncpg`` connection on the
telemetry pool, same contract as :mod:`neura.telemetry.productivity_derivation`
(whose session-selection and state helpers it reuses).

Per session (one transaction each, replace-by-session so reruns are
idempotent):

* ``source='url'`` PR rows + all branch rows are re-derived from the
  session's raw events. Only events whose payload text could matter are
  read (PR URLs, ``gh pr create``, create-PR tools in every supported
  spelling, branch-creating commands — :data:`CANDIDATE_PATTERNS` and
  :data:`~neura.telemetry.session_prs.CREATE_PR_TOOL_SQL_RE`), plus the
  paired results of every such call, matched by tool-call id, even when a
  result carries no URL (a branch counts only once its command succeeded).
  Per-event ``gitBranch`` values are aggregated in SQL with the event's cwd
  (:data:`~neura.telemetry.session_prs.EVENT_BRANCH_SQL`), and every branch
  is stored with the repo it was seen in, resolved through the host's
  ``telemetry_git_contexts`` roots and the session cwd.
* ``telemetry_session_commits`` rows (telemetry migration 023_commits) are the
  short SHAs the session printed when it committed (``[branch abc1234] msg``,
  :data:`~neura.telemetry.session_prs.COMMIT_OUTPUT_SQL_RE` in the candidate
  filter), with the repo resolved like a branch's. Re-derived with the rest.
* ``source='branch'`` rows are re-matched from the stored branch rows
  against ``github_prs`` in the MAIN database, read through a
  :data:`PrHeadLookup` (no cross-DB join, ADR-0023). Without a lookup the
  branch rows are simply left as they were.

Failures are never dropped: a session whose derivation or PR lookup fails
is written to ``telemetry_session_pr_retry`` (telemetry migration 019)
before any watermark or cursor moves past it, and every incremental run
re-derives the pending ones first; a success clears the row.

Drivers:

* :func:`run_incremental` — the hourly cron. Re-derives pending retries and
  sessions with events ingested since the ``session_prs.computed_through``
  watermark, then re-matches branch links for every session active in the
  last :data:`RELINK_DAYS` (a PR opened after the session was derived must
  still link). Branch re-matching reads only the small linkage tables.
* :func:`run_backfill` — ``scripts/backfill_session_prs.py``. Keyset walk of
  every session; the cursor is saved under ``session_prs.backfill_cursor``
  after each page so an interrupted run resumes.

Both hold their own advisory lock (:data:`LOCK_KEY`), independent of the
productivity rollup's.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from neura.telemetry.git_context import GitContextRoot, RootIndex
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
    COMMIT_OUTPUT_SQL_RE,
    CREATE_PR_TOOL_SQL_RE,
    EVENT_BRANCH_SQL,
    EVENT_CWD_SQL,
    BranchSighting,
    EventRow,
    PrHead,
    PrLink,
    RepoResolver,
    SessionExtraction,
    SessionWindow,
    event_parts,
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
#: Pending retries re-derived per incremental run (oldest failure first).
MAX_RETRIES_PER_RUN = 2000
#: Git-context roots read per host, longest first (same cap as ingest).
MAX_ROOTS_PER_HOST = 5000
#: Tool-call ids shorter than this are not used to find paired results.
_MIN_CALL_ID_LEN = 6

#: ``LIKE`` patterns an event's payload text must hit to be worth parsing
#: (create-PR tool names are matched by the case-insensitive regex instead).
CANDIDATE_PATTERNS = (
    "%/pull/%",
    "%gh pr create%",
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
        "SELECT id::text AS id, tool, repo_owner, repo_name, started_at, last_event_at, cwd "
        "FROM telemetry_sessions WHERE id = ANY($1::uuid[]) ORDER BY id",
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
                cwd=r["cwd"],
            ),
        )
        for r in rows
    }


async def load_session_roots(conn: Any, session_ids: Sequence[str]) -> dict[str, RootIndex]:
    """Git-context roots of each session's host (``telemetry_devices`` binding)."""
    rows = await conn.fetch(
        "SELECT s.id::text AS sid, r.root_path, r.repo_owner, r.repo_name, r.branch "
        "FROM telemetry_sessions s "
        "JOIN telemetry_devices d ON d.id = s.device_id AND d.user_id = s.user_id "
        "CROSS JOIN LATERAL (SELECT g.root_path, g.repo_owner, g.repo_name, g.branch "
        "  FROM telemetry_git_contexts g "
        "  WHERE g.user_id = d.user_id AND g.hostname = d.hostname "
        "  ORDER BY length(g.root_path) DESC LIMIT $2) r "
        "WHERE s.id = ANY($1::uuid[])",
        list(session_ids),
        MAX_ROOTS_PER_HOST,
    )
    grouped: dict[str, list[GitContextRoot]] = defaultdict(list)
    for r in rows:
        grouped[r["sid"]].append(
            GitContextRoot(r["root_path"], r["repo_owner"], r["repo_name"], r["branch"])
        )
    return {sid: RootIndex(roots) for sid, roots in grouped.items()}


def _resolver(window: SessionWindow, roots: RootIndex | None) -> RepoResolver:
    return RepoResolver.for_session(window.repo_owner, window.repo_name, window.cwd, roots)


async def load_event_branches(
    conn: Any, session_ids: Sequence[str]
) -> dict[str, list[BranchSighting]]:
    """Per-event branch fields, first sighting per ``(branch, cwd)``."""
    rows = await conn.fetch(
        f"SELECT sid, b, cwd, extract(epoch FROM min(occurred_at))::float8 AS ts, "
        f"min(seq) AS seq "
        f"FROM (SELECT session_id::text AS sid, {EVENT_BRANCH_SQL} AS b, "
        f"      {EVENT_CWD_SQL} AS cwd, occurred_at, seq "
        f"      FROM telemetry_events WHERE session_id = ANY($1::uuid[])) e "
        f"WHERE b IS NOT NULL GROUP BY sid, b, cwd",
        list(session_ids),
    )
    out: dict[str, list[BranchSighting]] = defaultdict(list)
    for r in rows:
        out[r["sid"]].append(
            BranchSighting(r["b"], float(r["ts"]), int(r["seq"]), workdir=r["cwd"])
        )
    return out


def _event_row(r: Any, tools: dict[str, str]) -> EventRow | None:
    payload = _json(r["payload"])
    if not isinstance(payload, dict):
        return None
    return EventRow(
        provider=tools.get(r["sid"]) or "claude",
        event_type=r["type"],
        payload=payload,
        ts=float(r["ts"]),
        seq=int(r["seq"]),
    )


#: A commit-making ``git`` call in any form (``git -C x revert``): the output's ``[branch sha]``
#: line only counts once paired with its call (``session_prs.commit_commands``).
COMMIT_CALL_SQL_RE = r"\ygit\y[^\n]{0,200}\y(commit|revert|cherry-pick|merge|rebase|pull|am)\y"
_CANDIDATE_WHERE = "(payload::text LIKE ANY($2::text[]) OR payload::text ~* $3)"
#: ``$3`` of :data:`_CANDIDATE_WHERE`: create-PR tool names, or a ``git commit`` summary line
#: (``[branch abc1234] msg``) whose short SHA feeds ``telemetry_session_commits``.
CANDIDATE_SQL_RE = f"{CREATE_PR_TOOL_SQL_RE}|{COMMIT_OUTPUT_SQL_RE}|{COMMIT_CALL_SQL_RE}"


async def load_candidate_events(
    conn: Any, session_ids: Sequence[str], tools: dict[str, str]
) -> dict[str, list[EventRow]]:
    """The batch's candidate events plus their calls' paired results, ordered per session."""
    out: dict[str, list[EventRow]] = defaultdict(list)
    sql = (
        "SELECT session_id::text AS sid, type, seq, "
        "extract(epoch FROM occurred_at)::float8 AS ts, payload "
        f"FROM telemetry_events WHERE session_id = ANY($1::uuid[]) AND {_CANDIDATE_WHERE} "
        "ORDER BY session_id, occurred_at, seq"
    )
    args = (list(session_ids), list(CANDIDATE_PATTERNS), CANDIDATE_SQL_RE)
    async with conn.transaction():
        async for r in conn.cursor(sql, *args, prefetch=200):
            ev = _event_row(r, tools)
            if ev is not None:
                out[r["sid"]].append(ev)
    unpaired = _unpaired_call_ids(out)
    if unpaired:
        await _load_paired_results(conn, unpaired, tools, out)
    return out


def _unpaired_call_ids(events: dict[str, list[EventRow]]) -> dict[str, set[str]]:
    """Per session: tool-call ids among the loaded calls with no loaded result."""
    out: dict[str, set[str]] = {}
    for sid, rows in events.items():
        calls: set[str] = set()
        results: set[str] = set()
        for ev in rows:
            for part in event_parts(ev.provider, ev.event_type, ev.payload):
                if not part.call_id or len(part.call_id) < _MIN_CALL_ID_LEN:
                    continue
                (calls if part.kind == "call" else results).add(part.call_id)
        if calls - results:
            out[sid] = calls - results
    return out


async def _load_paired_results(
    conn: Any,
    unpaired: dict[str, set[str]],
    tools: dict[str, str],
    out: dict[str, list[EventRow]],
) -> None:
    """Add the events holding each unpaired call's result (by tool-call id)."""
    sids = sorted(unpaired)
    ids = sorted({i for s in unpaired.values() for i in s})
    rows = await conn.fetch(
        "SELECT session_id::text AS sid, type, seq, "
        "extract(epoch FROM occurred_at)::float8 AS ts, payload "
        "FROM telemetry_events WHERE session_id = ANY($1::uuid[]) "
        f"AND NOT {_CANDIDATE_WHERE} "
        "AND EXISTS (SELECT 1 FROM unnest($4::text[]) AS i(id) "
        "            WHERE strpos(payload::text, i.id) > 0)",
        sids,
        list(CANDIDATE_PATTERNS),
        CANDIDATE_SQL_RE,
        ids,
    )
    touched: set[str] = set()
    for r in rows:
        ev = _event_row(r, tools)
        if ev is None:
            continue
        wanted = unpaired.get(r["sid"], set())
        parts = event_parts(ev.provider, ev.event_type, ev.payload)
        if any(p.kind == "result" and p.call_id in wanted for p in parts):
            out[r["sid"]].append(ev)
            touched.add(r["sid"])
    for sid in touched:
        out[sid].sort(key=lambda e: (e.ts, e.seq))


async def load_stored_branches(
    conn: Any, session_ids: Sequence[str]
) -> dict[str, list[BranchSighting]]:
    rows = await conn.fetch(
        "SELECT session_id::text AS sid, branch, repo_full_name, workdir, "
        "extract(epoch FROM first_seen_at)::float8 AS ts, first_seq "
        "FROM telemetry_session_branches WHERE session_id = ANY($1::uuid[])",
        list(session_ids),
    )
    out: dict[str, list[BranchSighting]] = defaultdict(list)
    for r in rows:
        out[r["sid"]].append(
            BranchSighting(
                r["branch"],
                float(r["ts"]),
                int(r["first_seq"]),
                r["repo_full_name"] or None,
                r["workdir"],
            )
        )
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

_UPSERT_BRANCH_SQL = """
INSERT INTO telemetry_session_branches (
    session_id, branch, repo_full_name, workdir, first_seen_at, first_seq
) VALUES ($1::uuid, $2, $3, $4, $5, $6)
ON CONFLICT (session_id, branch, repo_full_name) DO UPDATE SET
    first_seen_at = LEAST(telemetry_session_branches.first_seen_at, EXCLUDED.first_seen_at),
    first_seq = LEAST(telemetry_session_branches.first_seq, EXCLUDED.first_seq)
"""


_UPSERT_COMMIT_SQL = """
INSERT INTO telemetry_session_commits (
    session_id, short_sha, repo_full_name, branch, first_seen_at
) VALUES ($1::uuid, $2, $3, $4, $5)
ON CONFLICT (session_id, short_sha, repo_full_name) DO UPDATE SET
    first_seen_at = LEAST(telemetry_session_commits.first_seen_at, EXCLUDED.first_seen_at)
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
    """Replace one session's ``url`` PR rows, branch rows and commit sightings atomically."""
    async with conn.transaction():
        await conn.execute(
            "DELETE FROM telemetry_session_prs WHERE session_id = $1::uuid AND source = 'url'",
            session_id,
        )
        await conn.execute(
            "DELETE FROM telemetry_session_branches WHERE session_id = $1::uuid", session_id
        )
        await conn.execute(
            "DELETE FROM telemetry_session_commits WHERE session_id = $1::uuid", session_id
        )
        if ext.commits:
            await conn.executemany(
                _UPSERT_COMMIT_SQL,
                [
                    (session_id, c.short_sha, c.repo or "", c.branch, _dt(c.first_seen_ts))
                    for c in ext.commits
                ],
            )
        if ext.prs:
            await conn.executemany(_UPSERT_PR_SQL, _pr_rows(session_id, ext.prs))
        if ext.branches:
            await conn.executemany(
                _UPSERT_BRANCH_SQL,
                [
                    (
                        session_id,
                        b.branch,
                        b.repo or "",
                        b.workdir,
                        _dt(b.first_seen_ts),
                        b.first_seq,
                    )
                    for b in ext.branches
                ],
            )


async def write_branch_links(conn: Any, session_id: str, links: Sequence[PrLink]) -> None:
    async with conn.transaction():
        await conn.execute(
            "DELETE FROM telemetry_session_prs WHERE session_id = $1::uuid AND source = 'branch'",
            session_id,
        )
        if links:
            await conn.executemany(_UPSERT_PR_SQL, _pr_rows(session_id, links))


# ---------------------------------------------------------------- retry queue


async def list_pending_retries(conn: Any, limit: int = MAX_RETRIES_PER_RUN) -> list[str]:
    rows = await conn.fetch(
        "SELECT session_id::text AS id FROM telemetry_session_pr_retry "
        "ORDER BY first_failed_at, session_id LIMIT $1",
        limit,
    )
    return [r["id"] for r in rows]


async def count_pending_retries(conn: Any) -> int:
    return int(await conn.fetchval("SELECT count(*) FROM telemetry_session_pr_retry") or 0)


async def settle_retries(conn: Any, succeeded: Iterable[str], failed: Iterable[str]) -> None:
    """Clear sessions that derived cleanly; queue (or re-queue) the failed ones."""
    failed_ids = sorted(set(failed))
    ok_ids = sorted(set(succeeded) - set(failed_ids))
    async with conn.transaction():
        if ok_ids:
            await conn.execute(
                "DELETE FROM telemetry_session_pr_retry WHERE session_id = ANY($1::uuid[])",
                ok_ids,
            )
        if failed_ids:
            # ``JOIN telemetry_sessions``: a session deleted meanwhile has
            # nothing left to retry (and would violate the FK).
            await conn.execute(
                "INSERT INTO telemetry_session_pr_retry (session_id) "
                "SELECT s.id FROM telemetry_sessions s WHERE s.id = ANY($1::uuid[]) "
                "ON CONFLICT (session_id) DO UPDATE SET "
                "attempts = telemetry_session_pr_retry.attempts + 1, last_failed_at = now()",
                failed_ids,
            )


# ---------------------------------------------------------------- batch


@dataclass
class BatchResult:
    sessions: int = 0
    url_links: int = 0
    branches: int = 0
    branch_links: int = 0
    errors: int = 0
    #: Session ids whose derivation or branch linking failed this run.
    failed: set[str] = field(default_factory=set)
    #: Session ids processed (successfully or not) this run.
    attempted: set[str] = field(default_factory=set)

    def merge(self, other: BatchResult) -> None:
        for k in ("sessions", "url_links", "branches", "branch_links", "errors"):
            setattr(self, k, getattr(self, k) + getattr(other, k))
        self.failed |= other.failed
        self.attempted |= other.attempted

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
    result.attempted |= set(windows)
    branches = await load_stored_branches(conn, session_ids)
    pairs: set[tuple[str, str]] = set()
    for sid in windows:
        pairs.update(
            (b.repo, b.branch)
            for b in branches.get(sid, ())
            if b.repo and linkable_branch(b.branch)
        )
    try:
        heads = await lookup(sorted(pairs)) if pairs else []
    except Exception:
        logger.warning("session_prs.pr_lookup_failed", exc_info=True)
        result.errors += 1
        result.failed |= set(windows)
        return result
    for sid, (_tool, w) in windows.items():
        try:
            links = match_branch_prs(w, branches.get(sid, ()), heads)
            await write_branch_links(conn, sid, links)
        except Exception:
            result.errors += 1
            result.failed.add(sid)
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
    result.attempted |= set(windows)
    tools = {sid: tool for sid, (tool, _w) in windows.items()}
    roots = await load_session_roots(conn, list(windows))
    event_branches = await load_event_branches(conn, session_ids)
    events = await load_candidate_events(conn, session_ids, tools)
    for sid, (_tool, w) in windows.items():
        try:
            ext = extract_session(
                events.get(sid, ()),
                event_branches=event_branches.get(sid, ()),
                resolver=_resolver(w, roots.get(sid)),
            )
            await write_session_extraction(conn, sid, ext)
        except Exception:
            result.errors += 1
            result.failed.add(sid)
            logger.warning("session_prs.derive_session_failed", session_id=sid, exc_info=True)
            continue
        result.sessions += 1
        result.url_links += len(ext.prs)
        result.branches += len(ext.branches)
    if lookup is not None:
        ok = [sid for sid in windows if sid not in result.failed]
        result.merge(await relink_branches(conn, ok, lookup, windows=_subset(windows, ok)))
    return result


def _subset(
    windows: dict[str, tuple[str, SessionWindow]], ids: Sequence[str]
) -> dict[str, tuple[str, SessionWindow]]:
    return {sid: windows[sid] for sid in ids}


async def _derive_and_settle(
    conn: Any, session_ids: Sequence[str], lookup: PrHeadLookup | None
) -> BatchResult:
    """One batch, with its outcome recorded in the retry queue before returning."""
    try:
        result = await derive_session_batch(conn, session_ids, lookup)
    except Exception:
        # A batch-level read failed: every session in it is pending.
        await settle_retries(conn, (), session_ids)
        raise
    await settle_retries(conn, result.attempted, result.failed)
    return result


def _chunks(items: Sequence[str], size: int) -> list[Sequence[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


async def list_recent_branch_sessions(conn: Any, since: datetime) -> list[str]:
    rows = await conn.fetch(
        "SELECT DISTINCT b.session_id::text AS id FROM telemetry_session_branches b "
        "JOIN telemetry_sessions s ON s.id = b.session_id "
        "WHERE s.last_event_at >= $1 AND b.repo_full_name <> '' ORDER BY 1",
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
    """Pending retries + sessions ingested since the watermark, then the relink pass.

    Each batch's failures are queued in ``telemetry_session_pr_retry``
    before the watermark is written, so moving it to ``until`` never skips
    an unresolved session; the next run retries it.
    """
    if not await try_lock(conn):
        return {"status": "locked"}
    try:
        until = await db_now(conn)
        since = until - timedelta(hours=lookback_hours)
        state = await get_state(conn, STATE_COMPUTED_THROUGH)
        if state is not None and state[0] is not None:
            since = min(since, state[0] - WATERMARK_MARGIN)
        retries = await list_pending_retries(conn)
        changed = sorted(set(await list_changed_sessions(conn, since, until)) | set(retries))
        total = BatchResult()
        for chunk in _chunks(changed, batch_size):
            total.merge(await _derive_and_settle(conn, chunk, lookup))
        relinked = 0
        if lookup is not None:
            done = set(changed)
            cutoff = until - timedelta(days=relink_days)
            recent = [s for s in await list_recent_branch_sessions(conn, cutoff) if s not in done]
            for chunk in _chunks(recent, batch_size):
                batch = await relink_branches(conn, chunk, lookup)
                await settle_retries(conn, (), batch.failed)
                total.merge(batch)
            relinked = len(recent)
        stats = {
            "status": "completed",
            **total.as_dict(),
            "retried_sessions": len(retries),
            "pending_retry": await count_pending_retries(conn),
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
    the next unfiltered run (``restart=True`` discards it). A page's failed
    sessions are queued in ``telemetry_session_pr_retry`` before the cursor
    moves past them, so clearing the cursor on completion loses nothing:
    the next incremental run (or backfill) retries them. On success the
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
            total.merge(await _derive_and_settle(conn, page, lookup))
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
            "pending_retry": await count_pending_retries(conn),
            "branch_linking": lookup is not None,
        }
        if resumable:
            await put_state(conn, STATE_COMPUTED_THROUGH, snapshot, stats)
            await delete_state(conn, STATE_BACKFILL_CURSOR)
        logger.info("session_prs.backfill.done", **stats)
        return stats
    finally:
        await unlock(conn)
