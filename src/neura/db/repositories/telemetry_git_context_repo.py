"""Repository for ``telemetry_git_contexts`` (telemetry migration 017).

Two jobs, both behind ``POST /api/telemetry/git-context``:

* :meth:`TelemetryGitContextRepository.upsert_many` — idempotent upsert
  keyed on ``(user_id, hostname, root_path)``. A re-send carrying the same
  ``(commit, branch, remote_url)`` writes nothing and counts as
  ``unchanged``; so does a re-send *older* than what is stored (by
  ``captured_at``), so a delayed retry can never roll a root back.
* :meth:`TelemetryGitContextRepository.reattribute` — after a root is
  stored (or its repo identity changes), re-attribute that user+host's
  already-ingested sessions that sit under it and whose stored
  attribution ranks below ``git_context``. The decision is the same pure
  function ingest uses (:func:`neura.telemetry.git_context.attribute_from_contexts`,
  evaluated against *all* of the host's roots so the longest root still
  wins), and each write is the same rank-gated tuple write + ``primary``
  fan-out re-sync + ``telemetry_fact_events.repo_name`` re-stamp that
  ``scripts/backfill_telemetry_repo_attribution.py`` performs.

The sweep is bounded: a per-call session cap, a statement timeout on the
touched-path candidate scan, short lock timeouts on the writes, and one
savepoint per session so a single contended row rolls back only itself.
It is meant to run *after* the HTTP response (see the route), never in the
daemon's request path.

Raw SQL + ``%s`` placeholders over :class:`BaseRepository`, like every
other telemetry repository. Bound to the telemetry pool in
:mod:`neura.bootstrap`.
"""

from __future__ import annotations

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
    attribute_from_contexts,
    match_root,
)
from neura.telemetry.repo_derivation import (
    REPO_SOURCE_FILE_PATHS,
    REPO_SOURCE_GIT_CONTEXT,
    repo_source_rank,
)

logger = structlog.get_logger(__name__)

# Sessions one ``reattribute`` call may examine. Beyond it the sweep stops
# and logs ``telemetry.git_context.reattribution_capped``; those sessions
# are picked up by ingest the next time they receive events, or by
# re-sending the context (a changed commit is enough).
DEFAULT_REATTRIBUTION_MAX_SESSIONS = 2000
# Sessions written per transaction.
REATTRIBUTION_CHUNK_SIZE = 100
# The touched-path candidate scan probes ``telemetry_fact_knowledge_touch``
# per session; on a host with years of history that is the expensive half.
REATTRIBUTION_TOUCH_SCAN_TIMEOUT = "10s"
# Writes contend with live ingest's ``SELECT … FOR UPDATE`` on the session
# row. Wait briefly, then give the row up rather than stall either side.
REATTRIBUTION_LOCK_TIMEOUT = "2s"
REATTRIBUTION_STATEMENT_TIMEOUT = "30s"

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
    "repo_name, branch, commit, is_worktree, main_repo_path, captured_at, resolver_version"
)
_VALUES_ROW = (
    "(%s::text, %s::text, %s::text, %s::text, %s::text, %s::text, %s::text, "
    "%s::text, %s::text, %s::text, %s::boolean, %s::text, %s::timestamptz, %s::int)"
)

# ``prev`` reads the pre-statement snapshot (a data-modifying CTE's
# siblings all see the same snapshot), which is how the result can tell an
# insert from an update and whether the repo identity moved. The ``WHERE``
# on the ``DO UPDATE`` is what makes a same-triple re-send (or an older
# one) a no-op: no row is updated, so no row is returned, so it is counted
# ``unchanged`` by the caller.
_UPSERT_SQL = (
    "WITH prev AS ("
    f"  SELECT root_path, repo_owner, repo_name FROM {_TABLE} "
    "  WHERE user_id = %s AND hostname = %s AND root_path = ANY(%s::text[])"
    "), up AS ("
    f"  INSERT INTO {_TABLE} ({_INSERT_COLUMNS}) VALUES {{values}} "
    "  ON CONFLICT (user_id, hostname, root_path) DO UPDATE SET "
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
    "    updated_at = CURRENT_TIMESTAMP "
    f"  WHERE ({_TABLE}.commit, {_TABLE}.branch, {_TABLE}.remote_url) "
    "        IS DISTINCT FROM (EXCLUDED.commit, EXCLUDED.branch, EXCLUDED.remote_url) "
    f"    AND (EXCLUDED.captured_at IS NULL OR {_TABLE}.captured_at IS NULL "
    f"         OR EXCLUDED.captured_at >= {_TABLE}.captured_at) "
    "  RETURNING root_path, repo_owner, repo_name"
    ") "
    "SELECT up.root_path, up.repo_owner, up.repo_name, "
    "       (prev.root_path IS NULL) AS inserted, "
    "       prev.repo_owner AS prev_owner, prev.repo_name AS prev_name "
    "FROM up LEFT JOIN prev ON prev.root_path = up.root_path"
)

_LIST_ROOTS_SQL = (
    "SELECT root_path, repo_owner, repo_name, branch "
    f"FROM {_TABLE} WHERE user_id = %s AND hostname = %s "
    "ORDER BY length(root_path) DESC LIMIT %s"
)

# Candidate sessions: this user, a device bound to this host, a stored
# attribution below ``git_context``, and a cwd under one of the target
# roots. ``left(cwd, len(root)+1) = root || '/'`` is the segment-aware
# prefix test without LIKE (a root may legally contain ``%`` or ``_``).
_CWD_CANDIDATES_SQL = (
    "SELECT s.id::text AS session_id, s.cwd, s.repo_owner, s.repo_name, s.repo_source "
    "FROM telemetry_sessions s "
    "JOIN telemetry_devices d ON d.id = s.device_id "
    "WHERE s.user_id = %s AND d.user_id = %s AND d.hostname = %s "
    f"  AND {_STORED_RANK_SQL} < {_GIT_CONTEXT_RANK} "
    "  AND s.cwd IS NOT NULL "
    "  AND EXISTS (SELECT 1 FROM unnest(%s::text[]) AS r(root) "
    "              WHERE s.cwd = r.root "
    "                 OR left(s.cwd, length(r.root) + 1) = r.root || '/') "
    "ORDER BY s.last_event_at DESC NULLS LAST "
    "LIMIT %s"
)

# Same, but the evidence is a touched file under a target root. Sessions
# whose cwd sits under *any* of the host's roots are excluded here: for
# them the cwd decides (named root → the cwd query above finds them;
# nameless root → the contract says their touches are not consulted).
_TOUCH_CANDIDATES_SQL = (
    "SELECT s.id::text AS session_id, s.cwd, s.repo_owner, s.repo_name, s.repo_source "
    "FROM telemetry_sessions s "
    "JOIN telemetry_devices d ON d.id = s.device_id "
    "WHERE s.user_id = %s AND d.user_id = %s AND d.hostname = %s "
    f"  AND {_STORED_RANK_SQL} < {_TOUCHED_MAX_STORED_RANK} "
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

_TOUCHED_PATHS_SQL = (
    "SELECT extras->>'path_abs' AS path_abs, COUNT(*)::int AS n "
    "FROM telemetry_fact_knowledge_touch "
    "WHERE session_id = %s::uuid AND kind = 'file' "
    "  AND COALESCE(extras->>'path_abs', '') <> '' "
    "GROUP BY 1"
)

# The rank gate is re-checked under the row lock, not trusted from the
# candidate read: a concurrent ingest may have landed a payload remote in
# between, and ``git_remote`` / ``mcp``-or-better must never be replaced.
_APPLY_SQL = (
    "UPDATE telemetry_sessions SET "
    "  repo_owner = %s::text, "
    "  repo_name = %s::text, "
    "  repo_source = %s::text, "
    "  branch = COALESCE(branch, %s::text) "
    "WHERE id = %s::uuid AND user_id = %s "
    f"  AND {_UNQUALIFIED_RANK_SQL} < %s::int "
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
    # Roots that were inserted or whose repo identity moved, and that carry
    # a GitHub identity — the ones worth a re-attribution sweep.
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
    touch_scan: str = "ok"

    def as_log_fields(self) -> dict[str, Any]:
        return {
            "candidates": self.candidates,
            "written": self.written,
            "no_match": self.no_match,
            "lost_rank": self.lost_rank,
            "failed": self.failed,
            "facts_restamped": self.facts_restamped,
            "capped": self.capped,
            "touch_scan": self.touch_scan,
        }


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


class TelemetryGitContextRepository(BaseRepository):
    """Git contexts per ``(user, host, root)`` and the sweep that applies them."""

    TABLE = _TABLE

    async def upsert_many(
        self,
        *,
        user_id: str,
        hostname: str,
        entries: list[GitContextUpsert],
    ) -> GitContextUpsertResult:
        result = GitContextUpsertResult()
        if not entries:
            return result
        unique, duplicates = _dedupe_latest(entries)
        # In-batch duplicates carried nothing the kept entry does not.
        result.unchanged += duplicates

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
                ]
            )
        rows = await self._execute(_UPSERT_SQL.format(values=", ".join(values)), tuple(args))

        result.accepted = len(rows)
        result.unchanged += len(unique) - len(rows)
        for row in rows:
            if not row.get("repo_name"):
                continue
            moved = (row.get("prev_owner"), row.get("prev_name")) != (
                row.get("repo_owner"),
                row.get("repo_name"),
            )
            if row.get("inserted") or moved:
                result.reattribute_roots.append(row["root_path"])
        return result

    async def list_roots(self, *, user_id: str, hostname: str) -> list[GitContextRoot]:
        rows = await self._execute(
            _LIST_ROOTS_SQL, (user_id, hostname, MAX_GIT_CONTEXT_ROOTS_PER_HOST)
        )
        return [
            GitContextRoot(
                root_path=row["root_path"],
                repo_owner=row.get("repo_owner"),
                repo_name=row.get("repo_name"),
                branch=row.get("branch"),
            )
            for row in rows
        ]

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

        Only sessions whose stored attribution ranks below ``git_context``
        are touched, and the gate is re-checked in the UPDATE itself.
        """
        result = ReattributionResult()
        if not root_paths or max_sessions <= 0:
            return result
        roots = await self.list_roots(user_id=user_id, hostname=hostname)
        wanted = set(root_paths)
        targets = [r.root_path for r in roots if r.root_path in wanted]
        if not targets:
            return result
        all_roots = [r.root_path for r in roots]

        cwd_rows = await self._execute(
            _CWD_CANDIDATES_SQL,
            (user_id, user_id, hostname, targets, max_sessions + 1),
        )
        touch_rows = await self._touch_candidates(
            user_id=user_id,
            hostname=hostname,
            all_roots=all_roots,
            targets=targets,
            limit=max_sessions + 1,
            result=result,
        )

        candidates: dict[str, dict] = {}
        for row in (*cwd_rows, *touch_rows):
            candidates.setdefault(row["session_id"], row)
        if len(cwd_rows) > max_sessions or len(touch_rows) > max_sessions:
            result.capped = True
        if len(candidates) > max_sessions:
            result.capped = True
        selected = list(candidates.values())[:max_sessions]
        result.candidates = len(selected)

        # (session_id, owner, name, branch, source, max stored rank)
        decisions: list[tuple[str, str | None, str, str | None, str, int]] = []
        for row in selected:
            session_id = row["session_id"]
            cwd = row.get("cwd")
            touched: list[tuple[str | None, int]] = []
            if match_root(cwd, roots) is None:
                try:
                    touched = [
                        (r["path_abs"], int(r["n"]))
                        for r in await self._execute(_TOUCHED_PATHS_SQL, (session_id,))
                    ]
                except Exception as exc:
                    if not _is_undefined_table(exc):
                        raise
            decision = attribute_from_contexts(cwd, touched, roots)
            if not decision.repo_name:
                result.no_match += 1
                continue
            if decision.via == "touched_path":
                source, max_rank = REPO_SOURCE_FILE_PATHS, _TOUCHED_MAX_STORED_RANK
            else:
                source, max_rank = REPO_SOURCE_GIT_CONTEXT, _GIT_CONTEXT_RANK
            decisions.append(
                (
                    session_id,
                    decision.repo_owner,
                    decision.repo_name,
                    decision.branch,
                    source,
                    max_rank,
                )
            )

        for start in range(0, len(decisions), REATTRIBUTION_CHUNK_SIZE):
            await self._apply_chunk(
                user_id=user_id,
                chunk=decisions[start : start + REATTRIBUTION_CHUNK_SIZE],
                result=result,
            )

        if result.capped:
            logger.warning(
                "telemetry.git_context.reattribution_capped",
                user_id=user_id,
                hostname=hostname,
                roots=len(targets),
                max_sessions=max_sessions,
                **result.as_log_fields(),
            )
        return result

    async def _touch_candidates(
        self,
        *,
        user_id: str,
        hostname: str,
        all_roots: list[str],
        targets: list[str],
        limit: int,
        result: ReattributionResult,
    ) -> list[dict]:
        """Touched-path candidates, under a statement timeout.

        A timeout (or a database without the knowledge-touch table) costs
        only this half of the sweep: the cwd candidates still get written.
        """
        try:
            async with self._transaction() as (_conn, cur):
                await cur.execute(
                    f"SET LOCAL statement_timeout = '{REATTRIBUTION_TOUCH_SCAN_TIMEOUT}'"
                )
                await cur.execute(
                    _TOUCH_CANDIDATES_SQL,
                    (user_id, user_id, hostname, all_roots, targets, limit),
                )
                return await cur.fetchall()
        except Exception as exc:
            if _is_query_canceled(exc):
                result.touch_scan = "timed_out"
            elif _is_undefined_table(exc):
                result.touch_scan = "unavailable"
            else:
                raise
            logger.warning(
                "telemetry.git_context.touch_scan_skipped",
                user_id=user_id,
                hostname=hostname,
                reason=result.touch_scan,
            )
            return []

    async def _apply_chunk(
        self,
        *,
        user_id: str,
        chunk: list[tuple[str, str | None, str, str | None, str, int]],
        result: ReattributionResult,
    ) -> None:
        written = lost = failed = facts = 0
        try:
            async with self._transaction() as (_conn, cur):
                await cur.execute(f"SET LOCAL lock_timeout = '{REATTRIBUTION_LOCK_TIMEOUT}'")
                await cur.execute(
                    f"SET LOCAL statement_timeout = '{REATTRIBUTION_STATEMENT_TIMEOUT}'"
                )
                for session_id, owner, name, branch, source, max_rank in chunk:
                    await cur.execute("SAVEPOINT git_context_reattribute")
                    try:
                        await cur.execute(
                            _APPLY_SQL,
                            (owner, name, source, branch, session_id, user_id, max_rank),
                        )
                        if await cur.fetchone() is None:
                            # The rank gate held (a better attribution
                            # landed since the candidate read) — not an
                            # error, never counted as written.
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
