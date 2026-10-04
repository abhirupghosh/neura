"""Repository for ``telemetry_git_contexts`` (telemetry migration 017).

Two jobs, both behind ``POST /api/telemetry/git-context``:

* :meth:`TelemetryGitContextRepository.upsert_many` — idempotent upsert
  keyed on ``(user_id, hostname, root_path)``. A re-send carrying the same
  ``(commit, branch, remote_url)`` counts as ``unchanged``; so does a
  re-send *older* than what is stored (by ``captured_at``), so a delayed
  retry can never roll a root back. ``captured_at`` is a watermark: a
  newer same-triple re-send still advances it (and still counts
  ``unchanged``), and an undated entry never replaces a dated row.
* :meth:`TelemetryGitContextRepository.reattribute` — after a root is
  stored (or its repo identity changes), re-attribute that user+host's
  already-ingested sessions that sit under it. The decision is the same
  pure function ingest uses (:func:`neura.telemetry.git_context.attribute_from_contexts`,
  evaluated against *all* of the host's roots so the longest root still
  wins), and each write is the same rank-gated tuple write + ``primary``
  fan-out re-sync + ``telemetry_fact_events.repo_name`` re-stamp that
  ``scripts/backfill_telemetry_repo_attribution.py`` performs.

Which sessions a sweep may rewrite:

* **cwd evidence** (written as ``git_context``): a stored rank below 3,
  *or* an earlier ``git_context`` that now names a different repo than the
  longest matching root — a nested root (submodule, worktree inside the
  main clone) uploaded after its parent, or a root whose remote moved.
  ``git_remote`` is never replaced.
* **touched-path evidence** (written as ``file_paths``): an empty slot, or
  a ``file_paths`` guess that no stored root vouches for. A ``file_paths``
  value that already names one of the host's roots is git-verified and is
  not re-litigated by later touches (only a cwd root replaces it), which
  is also what keeps repeated sweeps convergent.

Resumable: ``reattribution_pending`` is set on a root when it is inserted
or its identity moves, and cleared only when a sweep finishes it uncapped
and without failures. :meth:`upsert_many` returns every pending named root
of the host, so each upload resumes whatever an earlier sweep left
(capped, lock-timed-out, or killed with the process).

Bounded: a per-call session cap, statement timeouts on both candidate
scans and on the touched-path evidence reads (at most
``MAX_TOUCHED_PATHS_PER_SESSION`` distinct paths per session, weighted,
never expanded), short lock timeouts on the writes, and one savepoint per
session so a single contended row rolls back only itself. It runs *after*
the HTTP response (see the route), never in the daemon's request path.

Raw SQL + ``%s`` placeholders over :class:`BaseRepository`, like every
other telemetry repository. Bound to the telemetry pool in
:mod:`neura.bootstrap`.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import structlog

from neura.db.repositories.base import BaseRepository
from neura.db.repositories.telemetry_repo import (
    MAX_GIT_CONTEXT_ROOTS_PER_HOST,
    _is_query_canceled,
    _is_undefined_table,
    _repo_rank_sql,
    _sync_primary_session_repo_on_cursor,
)
from neura.telemetry.git_context import (
    GitContextRoot,
    RootIndex,
    attribute_from_contexts,
)
from neura.telemetry.repo_derivation import (
    REPO_SOURCE_FILE_PATHS,
    REPO_SOURCE_GIT_CONTEXT,
    REPO_SOURCE_JEV,
    repo_source_rank,
)

logger = structlog.get_logger(__name__)

# Sessions one ``reattribute`` call may examine. Beyond it the sweep stops,
# logs ``telemetry.git_context.reattribution_capped`` and leaves the root's
# ``reattribution_pending`` flag set, so the host's next upload resumes it.
DEFAULT_REATTRIBUTION_MAX_SESSIONS = 2000
# Sessions written per transaction.
REATTRIBUTION_CHUNK_SIZE = 100
# Both candidate scans (cwd and touched-path) and each chunk of
# touched-path evidence reads run under this. The touched-path scan probes
# ``telemetry_fact_knowledge_touch`` per session and is the expensive half.
REATTRIBUTION_SCAN_TIMEOUT = "10s"
# Kept for callers/tests that referred to the touched-path scan budget.
REATTRIBUTION_TOUCH_SCAN_TIMEOUT = REATTRIBUTION_SCAN_TIMEOUT
# Writes contend with live ingest's ``SELECT … FOR UPDATE`` on the session
# row. Wait briefly, then give the row up rather than stall either side.
REATTRIBUTION_LOCK_TIMEOUT = "2s"
REATTRIBUTION_STATEMENT_TIMEOUT = "30s"
# Distinct touched paths read per session (most-touched first). The modal
# repo over the top paths is the modal repo in every realistic session; the
# cap is what keeps one long-lived session from dominating the sweep.
MAX_TOUCHED_PATHS_PER_SESSION = 1000
# Yield to the event loop this often while deciding (pure CPU work).
_DECIDE_YIELD_EVERY = 50

_GIT_CONTEXT_RANK = repo_source_rank(REPO_SOURCE_GIT_CONTEXT)
# A touched-path match is written at the ``file_paths`` rank and may only
# fill an empty slot or replace a ``file_paths`` guess. At ``git_context``
# rank it would lock out the session's own cwd root if that root arrives in
# a later upload — equal ranks never replace each other.
_TOUCHED_MAX_STORED_RANK = repo_source_rank(REPO_SOURCE_FILE_PATHS) + 1
_STORED_RANK_SQL = _repo_rank_sql("s.repo_source", "s.repo_name")
_UNQUALIFIED_RANK_SQL = _repo_rank_sql("repo_source", "repo_name")

_TABLE = "telemetry_git_contexts"

_INSERT_COLUMNS = (
    "user_id, hostname, root_path, observed_path, kind, remote_url, repo_owner, "
    "repo_name, branch, commit, is_worktree, main_repo_path, captured_at, resolver_version, "
    "reattribution_pending"
)
_VALUES_ROW = (
    "(%s::text, %s::text, %s::text, %s::text, %s::text, %s::text, %s::text, "
    "%s::text, %s::text, %s::text, %s::boolean, %s::text, %s::timestamptz, %s::int, "
    "%s::boolean)"
)

_T = _TABLE
_TRIPLE_CHANGED = (
    f"({_T}.commit, {_T}.branch, {_T}.remote_url) "
    "IS DISTINCT FROM (EXCLUDED.commit, EXCLUDED.branch, EXCLUDED.remote_url)"
)
_IDENTITY_MOVED = (
    f"({_T}.repo_owner, {_T}.repo_name) IS DISTINCT FROM (EXCLUDED.repo_owner, EXCLUDED.repo_name)"
)

# How many roots the host already has, and which of this batch's exist —
# the per-host cap applies to *new* roots only.
_EXISTING_SQL = (
    f"SELECT (SELECT count(*) FROM {_TABLE} WHERE user_id = %s AND hostname = %s) AS total, "
    f"ARRAY(SELECT root_path FROM {_TABLE} "
    "      WHERE user_id = %s AND hostname = %s AND root_path = ANY(%s::text[])) AS existing"
)

# ``prev`` reads the pre-statement snapshot (a data-modifying CTE's
# siblings all see the same snapshot), which is how the result can tell an
# insert from an update, whether the triple changed (``accepted`` vs
# ``unchanged``) and whether the repo identity moved.
#
# The ``DO UPDATE`` gate:
#   * a strictly newer dated entry always writes — even with the same
#     triple, so ``captured_at`` is a real watermark and a delayed older
#     observation cannot pass the gate later;
#   * an entry dated the *same* as the row writes only if the triple moved;
#   * an undated entry never replaces a dated row (it cannot be ordered);
#     two undated observations are last-write-wins on a changed triple;
#   * ``root_path`` is re-checked because the conflict key is
#     ``md5(root_path)``: a digest collision is a no-op, never a write to
#     another root.
_UPSERT_SQL = (
    "WITH prev AS ("
    f"  SELECT root_path, repo_owner, repo_name, commit, branch, remote_url FROM {_TABLE} "
    "  WHERE user_id = %s AND hostname = %s AND root_path = ANY(%s::text[])"
    "), up AS ("
    f"  INSERT INTO {_TABLE} ({_INSERT_COLUMNS}) VALUES {{values}} "
    "  ON CONFLICT (user_id, hostname, md5(root_path)) DO UPDATE SET "
    "    observed_path = EXCLUDED.observed_path, "
    "    kind = EXCLUDED.kind, "
    "    remote_url = EXCLUDED.remote_url, "
    "    repo_owner = EXCLUDED.repo_owner, "
    "    repo_name = EXCLUDED.repo_name, "
    "    branch = EXCLUDED.branch, "
    "    commit = EXCLUDED.commit, "
    "    is_worktree = EXCLUDED.is_worktree, "
    "    main_repo_path = EXCLUDED.main_repo_path, "
    "    captured_at = EXCLUDED.captured_at, "
    "    resolver_version = EXCLUDED.resolver_version, "
    f"    reattribution_pending = {_T}.reattribution_pending "
    f"      OR (EXCLUDED.repo_name IS NOT NULL AND {_IDENTITY_MOVED}), "
    f"    updated_at = CASE WHEN {_TRIPLE_CHANGED} THEN CURRENT_TIMESTAMP "
    f"                      ELSE {_T}.updated_at END "
    f"  WHERE {_T}.root_path = EXCLUDED.root_path "
    "    AND ("
    "      (EXCLUDED.captured_at IS NOT NULL "
    f"       AND ({_T}.captured_at IS NULL OR EXCLUDED.captured_at > {_T}.captured_at)) "
    f"      OR (EXCLUDED.captured_at IS NOT DISTINCT FROM {_T}.captured_at "
    f"          AND {_TRIPLE_CHANGED})"
    "    ) "
    "  RETURNING root_path, repo_owner, repo_name, commit, branch, remote_url"
    ") "
    "SELECT up.root_path, up.repo_owner, up.repo_name, "
    "       (prev.root_path IS NULL) AS inserted, "
    "       prev.repo_owner AS prev_owner, prev.repo_name AS prev_name, "
    "       (up.commit, up.branch, up.remote_url) "
    "         IS DISTINCT FROM (prev.commit, prev.branch, prev.remote_url) AS triple_changed "
    "FROM up LEFT JOIN prev ON prev.root_path = up.root_path"
)

_PENDING_ROOTS_SQL = (
    f"SELECT root_path FROM {_TABLE} "
    "WHERE user_id = %s AND hostname = %s AND reattribution_pending "
    "  AND repo_name IS NOT NULL "
    "ORDER BY length(root_path) DESC LIMIT %s"
)

_LIST_ROOTS_SQL = (
    "SELECT root_path, repo_owner, repo_name, branch, updated_at "
    f"FROM {_TABLE} WHERE user_id = %s AND hostname = %s "
    "ORDER BY length(root_path) DESC LIMIT %s"
)

# Cleared per root only if the row is exactly the version the sweep read
# (``updated_at`` moves on every triple change, so a concurrent identity
# change keeps the flag for the next sweep).
_CLEAR_PENDING_SQL = (
    f"UPDATE {_TABLE} t SET reattribution_pending = false "
    "FROM unnest(%s::text[], %s::timestamptz[]) AS v(root_path, updated_at) "
    "WHERE t.user_id = %s AND t.hostname = %s "
    "  AND t.root_path = v.root_path AND t.updated_at = v.updated_at"
)

# Candidate sessions for cwd evidence. ``best`` is the longest of *all*
# the host's roots containing the cwd (same rule as :class:`RootIndex`);
# the session is a candidate when that root is one being swept, names a
# GitHub repo, and would change the stored answer. The ``EXISTS`` on the
# target roots is a session-only predicate so the planner filters before
# the lateral. ``left(cwd, len(root)+1) = root || '/'`` is the
# segment-aware prefix test without LIKE (a root may contain ``%``/``_``).
_CWD_CANDIDATES_SQL = (
    "SELECT s.id::text AS session_id, s.cwd, s.repo_owner, s.repo_name, s.repo_source, "
    "       s.last_event_at "
    "FROM telemetry_sessions s "
    "JOIN telemetry_devices d ON d.id = s.device_id "
    "CROSS JOIN LATERAL ("
    "  SELECT r.root_path, r.repo_owner, r.repo_name "
    "  FROM unnest(%s::text[], %s::text[], %s::text[]) AS r(root_path, repo_owner, repo_name) "
    "  WHERE s.cwd = r.root_path "
    "     OR left(s.cwd, length(r.root_path) + 1) = r.root_path || '/' "
    "  ORDER BY length(r.root_path) DESC LIMIT 1"
    ") best "
    "WHERE s.user_id = %s AND d.user_id = %s AND d.hostname = %s "
    "  AND s.cwd IS NOT NULL "
    "  AND EXISTS (SELECT 1 FROM unnest(%s::text[]) AS t(root) "
    "              WHERE s.cwd = t.root "
    "                 OR left(s.cwd, length(t.root) + 1) = t.root || '/') "
    "  AND best.root_path = ANY(%s::text[]) "
    "  AND best.repo_name IS NOT NULL "
    f"  AND ({_STORED_RANK_SQL} < {_GIT_CONTEXT_RANK} "
    f"       OR (s.repo_source = '{REPO_SOURCE_GIT_CONTEXT}' "
    "           AND (s.repo_owner, s.repo_name) "
    "               IS DISTINCT FROM (best.repo_owner, best.repo_name))) "
    "ORDER BY s.last_event_at DESC NULLS LAST "
    "LIMIT %s"
)

# Same, but the evidence is a touched file under a target root. Sessions
# whose cwd sits under *any* of the host's roots are excluded here: for
# them the cwd decides (named root → the cwd query above finds them;
# nameless root → the contract says their touches are not consulted). A
# ``file_paths`` value that already names one of the host's roots is
# git-verified and excluded too (see the module docstring); a ``jev``
# value is an inference, never verified, so it stays a candidate.
_TOUCH_CANDIDATES_SQL = (
    "SELECT s.id::text AS session_id, s.cwd, s.repo_owner, s.repo_name, s.repo_source, "
    "       s.last_event_at "
    "FROM telemetry_sessions s "
    "JOIN telemetry_devices d ON d.id = s.device_id "
    "WHERE s.user_id = %s AND d.user_id = %s AND d.hostname = %s "
    f"  AND {_STORED_RANK_SQL} < {_TOUCHED_MAX_STORED_RANK} "
    "  AND NOT (s.repo_name IS NOT NULL "
    f"           AND s.repo_source IS DISTINCT FROM '{REPO_SOURCE_JEV}' AND EXISTS ("
    "    SELECT 1 FROM unnest(%s::text[], %s::text[]) AS v(repo_owner, repo_name) "
    "    WHERE v.repo_name = s.repo_name AND v.repo_owner IS NOT DISTINCT FROM s.repo_owner)) "
    "  AND NOT EXISTS (SELECT 1 FROM unnest(%s::text[]) AS h(root) "
    "                  WHERE s.cwd = h.root "
    "                     OR left(s.cwd, length(h.root) + 1) = h.root || '/') "
    "  AND EXISTS ("
    "    SELECT 1 FROM telemetry_fact_knowledge_touch k "
    "    WHERE k.session_id = s.id AND k.kind = 'file' "
    "      AND EXISTS (SELECT 1 FROM unnest(%s::text[]) AS r(root) "
    "                  WHERE k.extras->>'path_abs' = r.root "
    "                     OR left(k.extras->>'path_abs', length(r.root) + 1) = r.root || '/')"
    "  ) "
    "ORDER BY s.last_event_at DESC NULLS LAST "
    "LIMIT %s"
)

# Touched-path evidence for a chunk of sessions: distinct paths with their
# counts, the ``MAX_TOUCHED_PATHS_PER_SESSION`` most-touched per session.
_TOUCHED_PATHS_SQL = (
    "SELECT session_id, path_abs, n FROM ("
    "  SELECT session_id::text AS session_id, extras->>'path_abs' AS path_abs, "
    "         COUNT(*)::bigint AS n, "
    "         row_number() OVER (PARTITION BY session_id "
    "                            ORDER BY COUNT(*) DESC, extras->>'path_abs') AS rn "
    "  FROM telemetry_fact_knowledge_touch "
    "  WHERE session_id = ANY(%s::text[]::uuid[]) AND kind = 'file' "
    "    AND COALESCE(extras->>'path_abs', '') <> '' "
    "  GROUP BY session_id, extras->>'path_abs'"
    ") g WHERE rn <= %s"
)

# The gate is re-checked under the row lock, not trusted from the
# candidate read: a concurrent ingest may have landed a payload remote in
# between, and ``git_remote`` must never be replaced. ``%s::boolean`` says
# whether an existing ``git_context`` may be corrected (cwd evidence
# only); the ``IS DISTINCT FROM`` makes a no-op write impossible. The
# ``IS NOT DISTINCT FROM`` on the values the candidate read saw is a
# compare-and-swap: if ingest rewrote the row in between (with roots this
# sweep may not have seen, e.g. a nested root uploaded mid-sweep), the
# sweep's older decision loses instead of overwriting the fresher one.
_APPLY_SQL = (
    "UPDATE telemetry_sessions SET "
    "  repo_owner = %s::text, "
    "  repo_name = %s::text, "
    "  repo_source = %s::text, "
    "  branch = COALESCE(branch, %s::text) "
    "WHERE id = %s::uuid AND user_id = %s "
    f"  AND ({_UNQUALIFIED_RANK_SQL} < %s::int "
    f"       OR (%s::boolean AND repo_source = '{REPO_SOURCE_GIT_CONTEXT}')) "
    "  AND (repo_owner, repo_name, repo_source) IS DISTINCT FROM (%s::text, %s::text, %s::text) "
    "  AND (repo_owner, repo_name, repo_source) "
    "      IS NOT DISTINCT FROM (%s::text, %s::text, %s::text) "
    "RETURNING id"
)

# Facts carry a de-normalised copy of the session's repo_name; the
# ``/agg/*`` analytics (and the CAGGs over them) filter on it. Same
# statement as the backfill script's ``_SYNC_FACTS_SQL``.
_SYNC_FACTS_SQL = (
    "UPDATE telemetry_fact_events SET repo_name = %s::text "
    "WHERE session_id = %s::uuid AND repo_name IS DISTINCT FROM %s::text"
)


@dataclass(frozen=True)
class GitContextUpsert:
    """One validated, normalised entry ready to store."""

    root_path: str
    kind: str
    observed_path: str | None = None
    remote_url: str | None = None
    repo_owner: str | None = None
    repo_name: str | None = None
    branch: str | None = None
    commit: str | None = None
    is_worktree: bool = False
    main_repo_path: str | None = None
    captured_at: datetime | None = None
    resolver_version: int | None = None


@dataclass
class GitContextUpsertResult:
    accepted: int = 0
    unchanged: int = 0
    # New roots refused because the host already stores
    # ``MAX_GIT_CONTEXT_ROOTS_PER_HOST`` roots.
    rejected: int = 0
    # Every named root of this host still marked ``reattribution_pending``
    # (this batch's inserts and identity moves, plus anything an earlier
    # sweep did not finish) — the roots worth a re-attribution sweep now.
    reattribute_roots: list[str] = field(default_factory=list)


@dataclass
class ReattributionResult:
    candidates: int = 0
    written: int = 0
    no_match: int = 0
    lost_rank: int = 0
    failed: int = 0
    facts_restamped: int = 0
    capped: bool = False
    cwd_scan: str = "ok"
    touch_scan: str = "ok"
    touched_paths: str = "ok"
    completed_roots: int = 0

    @property
    def complete(self) -> bool:
        """Every session under the swept roots was reached and settled."""
        return (
            not self.capped
            and self.failed == 0
            and self.cwd_scan == "ok"
            and self.touch_scan == "ok"
            and self.touched_paths == "ok"
        )

    def as_log_fields(self) -> dict[str, Any]:
        return {
            "candidates": self.candidates,
            "written": self.written,
            "no_match": self.no_match,
            "lost_rank": self.lost_rank,
            "failed": self.failed,
            "facts_restamped": self.facts_restamped,
            "capped": self.capped,
            "cwd_scan": self.cwd_scan,
            "touch_scan": self.touch_scan,
            "touched_paths": self.touched_paths,
            "completed_roots": self.completed_roots,
        }


@dataclass(frozen=True)
class _StoredRoot:
    root: GitContextRoot
    updated_at: datetime | None


# (session_id, owner, name, branch, source, max stored rank,
#  may_correct_git_context, (owner, name, source) as the candidate read saw it)
_Decision = tuple[
    str, str | None, str, str | None, str, int, bool, tuple[str | None, str | None, str | None]
]


def _dedupe_latest(entries: list[GitContextUpsert]) -> tuple[list[GitContextUpsert], int]:
    """One entry per ``root_path`` (a multi-row upsert cannot touch a row twice).

    The latest ``captured_at`` wins; an undated entry loses to a dated one
    and otherwise the last one sent wins. Returns ``(kept, dropped)``.
    """
    kept: dict[str, GitContextUpsert] = {}
    for entry in entries:
        current = kept.get(entry.root_path)
        if current is None:
            kept[entry.root_path] = entry
            continue
        if current.captured_at is not None and (
            entry.captured_at is None or entry.captured_at < current.captured_at
        ):
            continue
        kept[entry.root_path] = entry
    return list(kept.values()), len(entries) - len(kept)


def _sort_key(row: dict) -> tuple[bool, float]:
    """Newest ``last_event_at`` first, NULLs last (as the SQL orders)."""
    ts = row.get("last_event_at")
    if ts is None:
        return (True, 0.0)
    return (False, -ts.timestamp())


class TelemetryGitContextRepository(BaseRepository):
    """Git contexts per ``(user, host, root)`` and the sweep that applies them."""

    TABLE = _TABLE

    async def upsert_many(
        self,
        *,
        user_id: str,
        hostname: str,
        entries: list[GitContextUpsert],
        max_roots: int = MAX_GIT_CONTEXT_ROOTS_PER_HOST,
    ) -> GitContextUpsertResult:
        result = GitContextUpsertResult()
        if not entries:
            return result
        unique, duplicates = _dedupe_latest(entries)
        # In-batch duplicates carried nothing the kept entry does not.
        result.unchanged += duplicates

        unique = await self._apply_root_cap(
            user_id=user_id,
            hostname=hostname,
            entries=unique,
            max_roots=max_roots,
            result=result,
        )
        if unique:
            values: list[str] = []
            args: list[Any] = [user_id, hostname, [e.root_path for e in unique]]
            for entry in unique:
                values.append(_VALUES_ROW)
                args.extend(
                    [
                        user_id,
                        hostname,
                        entry.root_path,
                        entry.observed_path,
                        entry.kind,
                        entry.remote_url,
                        entry.repo_owner,
                        entry.repo_name,
                        entry.branch,
                        entry.commit,
                        bool(entry.is_worktree),
                        entry.main_repo_path,
                        entry.captured_at,
                        entry.resolver_version,
                        # A new named root has sessions to find.
                        bool(entry.repo_name),
                    ]
                )
            rows = await self._execute(_UPSERT_SQL.format(values=", ".join(values)), tuple(args))
            changed = sum(1 for row in rows if row.get("inserted") or row.get("triple_changed"))
            result.accepted = changed
            # Watermark-only writes (newer ``captured_at``, same triple) and
            # gated no-ops are both ``unchanged`` to the daemon.
            result.unchanged += len(unique) - changed

        pending = await self._execute(
            _PENDING_ROOTS_SQL, (user_id, hostname, MAX_GIT_CONTEXT_ROOTS_PER_HOST)
        )
        result.reattribute_roots = [row["root_path"] for row in pending]
        return result

    async def _apply_root_cap(
        self,
        *,
        user_id: str,
        hostname: str,
        entries: list[GitContextUpsert],
        max_roots: int,
        result: GitContextUpsertResult,
    ) -> list[GitContextUpsert]:
        """Refuse *new* roots past ``max_roots`` for this host.

        Updates to roots already stored always go through. Two concurrent
        requests can overshoot by at most one batch; the read cap in
        :meth:`list_roots` still bounds what attribution consults.
        """
        rows = await self._execute(
            _EXISTING_SQL,
            (user_id, hostname, user_id, hostname, [e.root_path for e in entries]),
        )
        total = int(rows[0]["total"]) if rows else 0
        existing = set(rows[0]["existing"] or []) if rows else set()
        room = max(max_roots - total, 0)
        kept: list[GitContextUpsert] = []
        refused = 0
        for entry in entries:
            if entry.root_path in existing:
                kept.append(entry)
            elif room > 0:
                kept.append(entry)
                room -= 1
            else:
                refused += 1
        if refused:
            result.rejected += refused
            logger.warning(
                "telemetry.git_context.root_cap_reached",
                user_id=user_id,
                hostname=hostname,
                max_roots=max_roots,
                refused=refused,
            )
        return kept

    async def _list_stored_roots(self, *, user_id: str, hostname: str) -> list[_StoredRoot]:
        rows = await self._execute(
            _LIST_ROOTS_SQL, (user_id, hostname, MAX_GIT_CONTEXT_ROOTS_PER_HOST)
        )
        return [
            _StoredRoot(
                root=GitContextRoot(
                    root_path=row["root_path"],
                    repo_owner=row.get("repo_owner"),
                    repo_name=row.get("repo_name"),
                    branch=row.get("branch"),
                ),
                updated_at=row.get("updated_at"),
            )
            for row in rows
        ]

    async def list_roots(self, *, user_id: str, hostname: str) -> list[GitContextRoot]:
        return [s.root for s in await self._list_stored_roots(user_id=user_id, hostname=hostname)]

    async def get(self, *, user_id: str, hostname: str, root_path: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE user_id = %s AND hostname = %s AND root_path = %s",
            (user_id, hostname, root_path),
        )
        return dict(rows[0]) if rows else None

    async def reattribute(
        self,
        *,
        user_id: str,
        hostname: str,
        root_paths: list[str],
        max_sessions: int = DEFAULT_REATTRIBUTION_MAX_SESSIONS,
    ) -> ReattributionResult:
        """Re-attribute this host's sessions that sit under *root_paths*.

        See the module docstring for which stored attributions may be
        replaced; the gate is re-checked in the UPDATE itself. When the
        sweep is :attr:`ReattributionResult.complete`, the swept roots'
        ``reattribution_pending`` flags are cleared.
        """
        result = ReattributionResult()
        if not root_paths or max_sessions <= 0:
            return result
        stored = await self._list_stored_roots(user_id=user_id, hostname=hostname)
        roots = [s.root for s in stored]
        wanted = set(root_paths)
        swept = [s for s in stored if s.root.root_path in wanted and s.root.repo_name]
        targets = [s.root.root_path for s in swept]
        if not targets:
            return result
        index = RootIndex(roots)

        cwd_rows = await self._timed_scan(
            _CWD_CANDIDATES_SQL,
            (
                [r.root_path for r in roots],
                [r.repo_owner for r in roots],
                [r.repo_name for r in roots],
                user_id,
                user_id,
                hostname,
                targets,
                targets,
                max_sessions + 1,
            ),
            user_id=user_id,
            hostname=hostname,
            scan="cwd",
            result=result,
        )
        named = [r for r in roots if r.repo_name]
        touch_rows = await self._timed_scan(
            _TOUCH_CANDIDATES_SQL,
            (
                user_id,
                user_id,
                hostname,
                [r.repo_owner for r in named],
                [r.repo_name for r in named],
                [r.root_path for r in roots],
                targets,
                max_sessions + 1,
            ),
            user_id=user_id,
            hostname=hostname,
            scan="touch",
            result=result,
        )

        candidates: dict[str, dict] = {}
        for row in (*cwd_rows, *touch_rows):
            candidates.setdefault(row["session_id"], row)
        if len(cwd_rows) > max_sessions or len(touch_rows) > max_sessions:
            result.capped = True
        if len(candidates) > max_sessions:
            result.capped = True
        # The two scans are each newest-first; the union must be too, or a
        # recent touched-path session loses to thousands of older cwd ones.
        selected = sorted(candidates.values(), key=_sort_key)[:max_sessions]
        result.candidates = len(selected)

        decisions = await self._decide(selected, index=index, result=result)
        for start in range(0, len(decisions), REATTRIBUTION_CHUNK_SIZE):
            await self._apply_chunk(
                user_id=user_id,
                chunk=decisions[start : start + REATTRIBUTION_CHUNK_SIZE],
                result=result,
            )

        if result.complete:
            await self._execute(
                _CLEAR_PENDING_SQL,
                (
                    [s.root.root_path for s in swept],
                    [s.updated_at for s in swept],
                    user_id,
                    hostname,
                ),
            )
            result.completed_roots = len(swept)
        else:
            logger.warning(
                "telemetry.git_context.reattribution_incomplete"
                if not result.capped
                else "telemetry.git_context.reattribution_capped",
                user_id=user_id,
                hostname=hostname,
                roots=len(targets),
                max_sessions=max_sessions,
                **result.as_log_fields(),
            )
        return result

    async def _decide(
        self,
        selected: list[dict],
        *,
        index: RootIndex,
        result: ReattributionResult,
    ) -> list[_Decision]:
        # Touched-path evidence only matters when the cwd matched no root.
        needs_touches = [
            row["session_id"] for row in selected if index.match(row.get("cwd")) is None
        ]
        touched_by_session = await self._touched_paths(needs_touches, result=result)

        decisions: list[_Decision] = []
        for i, row in enumerate(selected):
            if i and i % _DECIDE_YIELD_EVERY == 0:
                # Pure CPU; do not starve the API's event loop.
                await asyncio.sleep(0)
            session_id = row["session_id"]
            decision = attribute_from_contexts(
                row.get("cwd"), touched_by_session.get(session_id, ()), index
            )
            if not decision.repo_name:
                result.no_match += 1
                continue
            if decision.via == "touched_path":
                source, max_rank, may_correct = (
                    REPO_SOURCE_FILE_PATHS,
                    _TOUCHED_MAX_STORED_RANK,
                    False,
                )
            else:
                source, max_rank, may_correct = REPO_SOURCE_GIT_CONTEXT, _GIT_CONTEXT_RANK, True
            seen = (row.get("repo_owner"), row.get("repo_name"), row.get("repo_source"))
            if seen == (decision.repo_owner, decision.repo_name, source):
                continue
            decisions.append(
                (
                    session_id,
                    decision.repo_owner,
                    decision.repo_name,
                    decision.branch,
                    source,
                    max_rank,
                    may_correct,
                    seen,
                )
            )
        return decisions

    async def _touched_paths(
        self, session_ids: list[str], *, result: ReattributionResult
    ) -> dict[str, list[tuple[str | None, int]]]:
        """Grouped touched paths per session, bounded in rows and time.

        One query per chunk of sessions, each under the scan timeout. A
        timed-out chunk yields no evidence for its sessions (they count as
        ``no_match``) and keeps the roots pending for the next sweep.
        """
        out: dict[str, list[tuple[str | None, int]]] = {}
        for start in range(0, len(session_ids), REATTRIBUTION_CHUNK_SIZE):
            chunk = session_ids[start : start + REATTRIBUTION_CHUNK_SIZE]
            try:
                async with self._transaction() as (_conn, cur):
                    await cur.execute(
                        f"SET LOCAL statement_timeout = '{REATTRIBUTION_SCAN_TIMEOUT}'"
                    )
                    await cur.execute(_TOUCHED_PATHS_SQL, (chunk, MAX_TOUCHED_PATHS_PER_SESSION))
                    rows = await cur.fetchall()
            except Exception as exc:
                if _is_query_canceled(exc):
                    result.touched_paths = "timed_out"
                    continue
                if _is_undefined_table(exc):
                    result.touched_paths = "unavailable"
                    return out
                raise
            for row in rows:
                out.setdefault(row["session_id"], []).append((row["path_abs"], int(row["n"])))
        return out

    async def _timed_scan(
        self,
        sql: str,
        args: tuple,
        *,
        user_id: str,
        hostname: str,
        scan: str,
        result: ReattributionResult,
    ) -> list[dict]:
        """One candidate scan under a statement timeout.

        A timeout (or, for the touched-path scan, a database without the
        knowledge-touch table) costs only this half of the sweep and leaves
        the roots pending; the other half still gets written.
        """
        try:
            async with self._transaction() as (_conn, cur):
                await cur.execute(f"SET LOCAL statement_timeout = '{REATTRIBUTION_SCAN_TIMEOUT}'")
                await cur.execute(sql, args)
                return await cur.fetchall()
        except Exception as exc:
            if _is_query_canceled(exc):
                outcome = "timed_out"
            elif _is_undefined_table(exc):
                outcome = "unavailable"
            else:
                raise
            setattr(result, f"{scan}_scan", outcome)
            logger.warning(
                f"telemetry.git_context.{scan}_scan_skipped",
                user_id=user_id,
                hostname=hostname,
                reason=outcome,
            )
            return []

    async def _apply_chunk(
        self,
        *,
        user_id: str,
        chunk: list[_Decision],
        result: ReattributionResult,
    ) -> None:
        written = lost = failed = facts = 0
        try:
            async with self._transaction() as (_conn, cur):
                await cur.execute(f"SET LOCAL lock_timeout = '{REATTRIBUTION_LOCK_TIMEOUT}'")
                await cur.execute(
                    f"SET LOCAL statement_timeout = '{REATTRIBUTION_STATEMENT_TIMEOUT}'"
                )
                for (
                    session_id,
                    owner,
                    name,
                    branch,
                    source,
                    max_rank,
                    may_correct,
                    seen,
                ) in chunk:
                    await cur.execute("SAVEPOINT git_context_reattribute")
                    try:
                        await cur.execute(
                            _APPLY_SQL,
                            (
                                owner,
                                name,
                                source,
                                branch,
                                session_id,
                                user_id,
                                max_rank,
                                may_correct,
                                owner,
                                name,
                                source,
                                *seen,
                            ),
                        )
                        if await cur.fetchone() is None:
                            # The gate held (the row changed since the
                            # candidate read — a better or fresher answer,
                            # or the same one) — not an error, never
                            # counted as written.
                            lost += 1
                            await cur.execute("RELEASE SAVEPOINT git_context_reattribute")
                            continue
                        await _sync_primary_session_repo_on_cursor(cur, session_id)
                        facts += await self._restamp_facts(cur, session_id=session_id, name=name)
                    except Exception:
                        await cur.execute("ROLLBACK TO SAVEPOINT git_context_reattribute")
                        failed += 1
                        logger.warning(
                            "telemetry.git_context.reattribute_failed",
                            session_id=session_id,
                            exc_info=True,
                        )
                        continue
                    await cur.execute("RELEASE SAVEPOINT git_context_reattribute")
                    written += 1
        except Exception:
            # The chunk did not commit: nothing in it was written.
            result.failed += len(chunk)
            logger.warning(
                "telemetry.git_context.reattribute_chunk_failed",
                size=len(chunk),
                exc_info=True,
            )
            return
        result.written += written
        result.lost_rank += lost
        result.failed += failed
        result.facts_restamped += facts

    @staticmethod
    async def _restamp_facts(cur: Any, *, session_id: str, name: str) -> int:
        """Re-stamp the session's fact rows; a missing fact table is a no-op."""
        await cur.execute("SAVEPOINT git_context_restamp")
        try:
            await cur.execute(_SYNC_FACTS_SQL, (name, session_id, name))
        except Exception as exc:
            await cur.execute("ROLLBACK TO SAVEPOINT git_context_restamp")
            if not _is_undefined_table(exc):
                raise
            return 0
        restamped = int(cur.rowcount or 0)
        await cur.execute("RELEASE SAVEPOINT git_context_restamp")
        return restamped
