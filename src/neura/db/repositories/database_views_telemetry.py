"""Telemetry families of Neura database views, read on the telemetry DB.

``telemetry_session`` / ``telemetry_event`` / ``telemetry_fact`` rows live in
the Timescale telemetry database (``TELEMETRY_DATABASE_URL``, ADR-0023). The
main-DB copies of the ingestion tables stopped receiving writes at the
NEURA-646 cutover, so this repository is only ever constructed on the telemetry
pool: :class:`~neura.db.repositories.database_views.DatabaseViewRepository`
takes that pool as ``telemetry_db`` and builds one of these from it (the
bootstrap wiring is pinned by ``tests/test_telemetry_main_db_guard.py``).

Every fragment projects the same uniform ``(resource_family, resource_id,
project_id, row_values jsonb)`` shape as the main-DB families, so the shared
filter/sort/facet compiler (:mod:`neura.database_views.query_compiler`) runs
over it unchanged; ``DatabaseViewRepository`` composes and merges the two
databases.

**Scope (the security boundary).** A fragment never runs unscoped; it takes a
:class:`TelemetryScope`:

* personal: the caller's ``user_id`` (``telemetry_sessions.user_id``);
* project: the telemetry session ids linked to the project in the main DB's
  ``database_resource_project_links``, resolved by the caller *before* this
  repository is asked anything. Only those sessions, their events and their
  fact rows are admitted, exactly what the old same-database join admitted.

**Lineage.** ``telemetry_session`` rows are the sessions a person started,
judged by the same predicate as ``GET /api/telemetry/sessions``
(:func:`~neura.telemetry.session_lineage.is_top_level_sql` and
:func:`~neura.telemetry.session_lineage.launched_sql`): an agent run whose
launcher was captured is never a row (it lives on its parent's page), and an
orphan (launcher never captured) is a row only when the view asks for orphans
(:data:`LINEAGE_ORPHANS` / :data:`LINEAGE_TOP_LEVEL`). Events are attributed to
the session whose page shows them (the materialized family root), and fact rows
are hourly aggregates with no session identity, so both keep every row.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

import asyncpg

from neura.database_views.telemetry_redaction import (
    EVIDENCE_EVENT_LIMIT,
    PROJECTION_MAX_KEYS,
    PROJECTION_MAX_NAME_CHARS,
    PROJECTION_MAX_STRING_CHARS,
    PROJECTION_MORE_KEYS,
    SUMMARY_FULL_PAYLOAD_MAX_BYTES,
    payload_summary,
    redacted_event_row,
)
from neura.db.connection import PoolNotConnectedError, translate_placeholders
from neura.db.repositories.base import BaseRepository
from neura.telemetry.session_lineage import (
    is_top_level_sql,
    launched_sql,
    lineage_child_of_sql,
    orphan_reason_sql,
)

TELEMETRY_FAMILIES: frozenset[str] = frozenset(
    {"telemetry_session", "telemetry_event", "telemetry_fact"}
)

#: Which top-level sessions a ``telemetry_session`` fragment admits.
LineageMode = Literal["roots", "orphans", "top_level"]
#: The default: sessions a person started (``GET /telemetry/sessions``).
LINEAGE_ROOTS: LineageMode = "roots"
#: Agent runs whose launcher was never captured (``?orphans=true``).
LINEAGE_ORPHANS: LineageMode = "orphans"
#: Both, for a view whose own filter decides (it names the lineage field).
LINEAGE_TOP_LEVEL: LineageMode = "top_level"

_MEMORY_PREFIX = "memory:"

#: Per-statement budget of a view read on the telemetry DB. The pool is the
#: ingest pool too; a view query past this is cancelled, not left holding a
#: connection (the API answers 503 with a hint to narrow the view).
VIEW_STATEMENT_TIMEOUT_MS = 20_000
#: Most view statements one process runs on the telemetry DB at once. The
#: pool holds 10 connections and ingest needs them; view reads queue here
#: instead of starving it.
VIEW_READ_CONCURRENCY = 3
#: Longest a view read waits for one of those slots before giving up (503).
VIEW_GATE_WAIT_S = 10.0


class DatabaseViewTimeoutError(RuntimeError):
    """A database-view read ran out of time (statement, gate wait or whole read)."""


class DatabaseViewUnavailableError(RuntimeError):
    """The telemetry database could not answer a read that has no fallback."""


#: Telemetry failures that mean "the database is not answering", as opposed
#: to a bad request (a cast error) or a timeout.
TELEMETRY_FAILURES: tuple[type[BaseException], ...] = (
    OSError,
    asyncpg.exceptions.PostgresError,
    asyncpg.exceptions.InterfaceError,
    PoolNotConnectedError,
)


@dataclass(frozen=True)
class TelemetryBounds:
    """Raw-column bounds for the event and fact fragments.

    Event and fact rows are unbounded streams; the repository derives these
    from the view's own filter (a pinned session, a date lower bound) or a
    default window, and they are applied in the fragment, on indexed columns,
    before any ``row_values`` is built. Each is a superset of what the view's
    filter admits, except the default window, which is the bound itself.
    """

    #: Lower bound on ``occurred_at`` (events) / the fact hour.
    since: datetime | None = None
    #: Upper bound on ``occurred_at`` (events) / the fact hour.
    until: datetime | None = None
    #: Family roots the view's ``session_id`` filter pins (events only).
    root_ids: list[str] | None = None


@dataclass(frozen=True)
class TelemetryScope:
    """Who may see which telemetry rows; exactly one of the two is set.

    ``session_ids`` is the authorized id list of a project scope (already
    filtered to well-formed UUIDs); ``user_id`` the owner of a personal scope.
    """

    user_id: str | None = None
    project_id: str | None = None
    session_ids: list[str] = field(default_factory=list)
    #: The project links more sessions than one read admits; ``session_ids``
    #: holds the most recently linked ones.
    truncated: bool = False

    @classmethod
    def personal(cls, user_id: str) -> TelemetryScope:
        return cls(user_id=user_id)

    @classmethod
    def project(
        cls, project_id: str, session_ids: list[str], *, truncated: bool = False
    ) -> TelemetryScope:
        return cls(project_id=project_id, session_ids=valid_uuids(session_ids), truncated=truncated)

    @property
    def is_project(self) -> bool:
        return self.project_id is not None


def valid_uuids(values: list[str]) -> list[str]:
    """The well-formed UUIDs of ``values``, canonicalized, order kept.

    Link rows and URL path segments are free text; casting a malformed one to
    ``uuid`` in SQL would raise, so they are dropped here instead.
    """
    out: list[str] = []
    for value in values:
        try:
            out.append(str(uuid.UUID(str(value))))
        except (ValueError, AttributeError, TypeError):
            continue
    return out


def _project_column(scope: TelemetryScope) -> tuple[str, list[Any]]:
    if scope.is_project:
        return "%s::text", [scope.project_id]
    return "NULL::text", []


#: The family roots a project's linked sessions fold into. A project admits
#: a whole family when any member is linked to it (the transcripts list's
#: family match, ``_roll_up_children_clause``): an orchestrator started
#: outside the repository whose subagents worked inside it is the project's
#: row, and its events and facts are the project's too.
_PROJECT_ROOTS_SQL = (
    "SELECT COALESCE(l.lineage_root_id, l.id) FROM telemetry_sessions l "
    "WHERE l.id = ANY(%s::uuid[])"
)


def _session_scope(alias: str, scope: TelemetryScope) -> tuple[str, list[Any]]:
    """``alias`` (a session) is visible: owned, or a project's admitted root."""
    if scope.is_project:
        return f"{alias}.id IN ({_PROJECT_ROOTS_SQL})", [scope.session_ids]
    return f"{alias}.user_id = %s", [scope.user_id]


def _family_scope(alias: str, scope: TelemetryScope) -> tuple[str, list[Any]]:
    """``alias`` (a session) is in a visible family: owned, or of an admitted root."""
    if scope.is_project:
        return (
            f"COALESCE({alias}.lineage_root_id, {alias}.id) IN ({_PROJECT_ROOTS_SQL})",
            [scope.session_ids],
        )
    return f"{alias}.user_id = %s", [scope.user_id]


def _lineage_clause(alias: str, lineage: LineageMode) -> str:
    clauses = [
        f"NOT starts_with({alias}.external_session_id, '{_MEMORY_PREFIX}')",
        is_top_level_sql(alias),
    ]
    if lineage == LINEAGE_ROOTS:
        clauses.append(f"NOT {launched_sql(alias)}")
    elif lineage == LINEAGE_ORPHANS:
        clauses.append(launched_sql(alias))
    return " AND ".join(clauses)


#: The session columns a session's evidence returns (``to_jsonb`` would add the
#: first-prompt preview and any later free-text column).
_EVIDENCE_SESSION_COLUMNS = (
    "jsonb_build_object("
    "'id', s.id, 'tool', s.tool, 'external_session_id', s.external_session_id, "
    "'kind', s.kind, 'originator', s.originator, 'started_at', s.started_at, "
    "'last_event_at', s.last_event_at, 'created_at', s.created_at, 'cwd', s.cwd, "
    "'repo_owner', s.repo_owner, 'repo_name', s.repo_name, 'branch', s.branch, "
    "'base_commit', s.base_commit, 'parent_external_id', s.parent_external_id, "
    "'parent_via', s.parent_via, 'lineage_root_id', s.lineage_root_id, "
    "'status', CASE WHEN s.last_event_at IS NULL THEN 'unknown' ELSE 'active' END)"
)

#: An event row as evidence: the transcripts API's ``EventRow`` columns (no
#: idempotency key).
_EVIDENCE_EVENT_COLUMNS = (
    "jsonb_build_object('id', e.id, 'session_id', e.session_id, 'seq', e.seq, "
    "'type', e.type, 'payload', e.payload, 'occurred_at', e.occurred_at, "
    "'ingested_at', e.ingested_at)"
)

#: A bounded structural projection of an oversized payload: its first
#: top-level keys (in jsonb order: shorter keys first, so a pair's name key
#: always precedes its ``...Value`` key), with nested values and long strings
#: as placeholders, plus a :data:`PROJECTION_MORE_KEYS` marker when keys were
#: dropped. A pair-name-shaped key (``...name`` / ``...key``) keeps its string
#: whole up to :data:`PROJECTION_MAX_NAME_CHARS`, so the redactor can judge the
#: pair. The key-aware redactor walks this JSON (never a raw text head), and
#: :func:`~neura.database_views.telemetry_redaction.payload_summary` fails
#: closed on any pair whose name the projection hid.
_PAYLOAD_PROJECTION_SQL = (
    "(CASE jsonb_typeof(e.payload) WHEN 'object' THEN ("
    "SELECT COALESCE(jsonb_object_agg(kv.k, CASE jsonb_typeof(kv.v) "
    "WHEN 'object' THEN to_jsonb('{…}'::text) "
    "WHEN 'array' THEN to_jsonb('[…]'::text) "
    "WHEN 'string' THEN CASE "
    "WHEN length(kv.v #>> '{}') <= "
    f"{int(PROJECTION_MAX_STRING_CHARS)} THEN kv.v "
    "WHEN lower(replace(replace(kv.k, '_', ''), '-', '')) ~ '(name|key)$' "
    f"AND length(kv.v #>> '{{}}') <= {int(PROJECTION_MAX_NAME_CHARS)} THEN kv.v "
    "ELSE to_jsonb('<' || length(kv.v #>> '{}') || ' characters>') END "
    "ELSE kv.v END), '{}'::jsonb) "
    "FROM (SELECT k, v FROM jsonb_each(e.payload) AS each(k, v) "
    f"LIMIT {int(PROJECTION_MAX_KEYS)}) AS kv) "
    "|| (SELECT CASE WHEN count(*) > "
    f"{int(PROJECTION_MAX_KEYS)} THEN jsonb_build_object('{PROJECTION_MORE_KEYS}', "
    f"'<' || (count(*) - {int(PROJECTION_MAX_KEYS)}) || ' more keys>') "
    "ELSE '{}'::jsonb END FROM jsonb_object_keys(e.payload)) "
    "ELSE to_jsonb('<' || jsonb_typeof(e.payload) || ', ' "
    "|| pg_column_size(e.payload) || ' bytes>') END)"
)

_FACT_METRICS = """
                  CROSS JOIN LATERAL (
                    VALUES
                      ('events', 1::numeric),
                      ('input_tokens', COALESCE(fe.input_tokens, 0)::numeric),
                      ('output_tokens', COALESCE(fe.output_tokens, 0)::numeric),
                      ('cache_read_tokens', COALESCE(fe.cache_read_tokens, 0)::numeric),
                      ('cache_create_tokens', COALESCE(fe.cache_create_tokens, 0)::numeric),
                      ('tool_calls',
                        CASE WHEN fe.tool_name_canonical IS NULL THEN 0 ELSE 1 END::numeric),
                      ('tool_errors',
                        CASE WHEN fe.error_type = 'tool_error' THEN 1 ELSE 0 END::numeric),
                      ('errors',
                        CASE WHEN fe.error_type IS NULL THEN 0 ELSE 1 END::numeric),
                      ('skill_invocations',
                        CASE WHEN fe.skill_name IS NULL THEN 0 ELSE 1 END::numeric)
                  ) AS m(metric, value)
"""


class DatabaseViewTelemetrySource(BaseRepository):
    """Row fragments, evidence and link candidates for the telemetry families."""

    def __init__(self, db: Any) -> None:
        super().__init__(db)
        self._gate = asyncio.Semaphore(VIEW_READ_CONCURRENCY)

    async def view_execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
        """Run one view read: gated, read-only, under a statement timeout.

        At most :data:`VIEW_READ_CONCURRENCY` of these hold a telemetry
        connection at once, and each runs in a read-only transaction with
        ``SET LOCAL statement_timeout``, so a heavy view can neither starve
        ingest of connections nor run unbounded. A timeout raises
        :class:`DatabaseViewTimeoutError`, and so does waiting more than
        :data:`VIEW_GATE_WAIT_S` for a slot.
        """
        try:
            await asyncio.wait_for(self._gate.acquire(), timeout=VIEW_GATE_WAIT_S)
        except TimeoutError as exc:
            raise DatabaseViewTimeoutError("The telemetry database is busy") from exc
        try:
            return await self._gated_execute(query, args)
        finally:
            self._gate.release()

    async def _gated_execute(self, query: str, args: tuple) -> list[dict[str, Any]]:
        """One statement in a read-only transaction under the statement timeout."""
        pool = getattr(self._db, "pool", None)
        if pool is None or not hasattr(pool, "acquire"):
            # A test double without a real pool.
            return await self._execute(query, args)
        pg_query = translate_placeholders(query, len(args))
        try:
            async with pool.acquire() as conn, conn.transaction(readonly=True):
                await conn.execute(
                    f"SET LOCAL statement_timeout = {int(VIEW_STATEMENT_TIMEOUT_MS)}"
                )
                records = await conn.fetch(pg_query, *args)
        except asyncpg.exceptions.QueryCanceledError as exc:
            raise DatabaseViewTimeoutError(
                "The view took too long on the telemetry database"
            ) from exc
        return [dict(record) for record in records]

    def family_base_sql(
        self,
        family: str,
        *,
        scope: TelemetryScope,
        lineage: LineageMode = LINEAGE_ROOTS,
        bounds: TelemetryBounds | None = None,
    ) -> tuple[str, list[Any]] | None:
        """The scoped base SELECT of one telemetry family (no ORDER BY/LIMIT).

        ``None`` when the scope admits nothing (a project with no linked
        telemetry session), so the family contributes no fragment, and for
        fact rows when the view pins a session (fact rows carry none, so such
        a filter matches no fact row). ``bounds`` apply to events and facts.
        """
        if scope.is_project and not scope.session_ids:
            return None
        bounds = bounds or TelemetryBounds()
        if family == "telemetry_session":
            return self._session_sql(scope, lineage)
        if family == "telemetry_event":
            return self._event_sql(scope, bounds)
        if family == "telemetry_fact":
            if bounds.root_ids is not None:
                return None
            return self._fact_sql(scope, bounds)
        return None

    def _session_sql(self, scope: TelemetryScope, lineage: LineageMode) -> tuple[str, list[Any]]:
        project_col, project_params = _project_column(scope)
        where, where_params = _session_scope("s", scope)
        sql = f"""
            SELECT
              'telemetry_session' AS resource_family,
              s.id::text AS resource_id,
              {project_col} AS project_id,
              jsonb_build_object(
                'resource', 'Telemetry Session',
                'name_or_id', s.external_session_id,
                'project', {project_col},
                'repo',
                  CASE WHEN s.repo_owner IS NOT NULL AND s.repo_name IS NOT NULL
                  THEN s.repo_owner || '/' || s.repo_name ELSE s.repo_name END,
                'tool_or_runtime', s.tool,
                'status', CASE WHEN s.last_event_at IS NULL THEN 'unknown' ELSE 'active' END,
                'started_or_created_at', COALESCE(s.started_at, s.created_at),
                'finished_or_last_event_at', s.last_event_at,
                'duration_ms',
                  CASE WHEN s.started_at IS NOT NULL AND s.last_event_at IS NOT NULL
                  THEN EXTRACT(EPOCH FROM (s.last_event_at - s.started_at)) * 1000
                  ELSE NULL END,
                'tool', s.tool,
                'external_session_id', s.external_session_id,
                'cwd', s.cwd,
                'repo_owner', s.repo_owner,
                'repo_name', s.repo_name,
                'branch', s.branch,
                'base_commit', s.base_commit,
                'started_at', s.started_at,
                'last_event_at', s.last_event_at,
                'lineage', CASE WHEN {launched_sql("s")} THEN 'orphan' ELSE 'root' END,
                'orphan_reason', {orphan_reason_sql("s")}
              ) AS row_values
            FROM telemetry_sessions s
            WHERE {where} AND {_lineage_clause("s", lineage)}
        """
        return sql, [*project_params, *project_params, *where_params]

    def _event_sql(self, scope: TelemetryScope, bounds: TelemetryBounds) -> tuple[str, list[Any]]:
        project_col, project_params = _project_column(scope)
        where, where_params = _family_scope("s", scope)
        if bounds.root_ids is not None:
            where += " AND COALESCE(s.lineage_root_id, s.id) = ANY(%s::uuid[])"
            where_params = [*where_params, valid_uuids(bounds.root_ids)]
        if bounds.since is not None:
            where += " AND e.occurred_at >= %s"
            where_params = [*where_params, bounds.since]
        if bounds.until is not None:
            where += " AND e.occurred_at <= %s"
            where_params = [*where_params, bounds.until]
        # No payload text here: ``payload_summary`` is computed, redacted, for
        # the returned page only (``event_payload_summaries``), so no filter,
        # sort or facet can read raw payloads.
        # ``session_id`` is the session whose page shows the event: its family
        # root (an agent run is reached from its parent's page). A session the
        # lineage sweep has not rooted yet stands for itself.
        sql = f"""
            SELECT
              'telemetry_event' AS resource_family,
              e.id::text AS resource_id,
              {project_col} AS project_id,
              jsonb_build_object(
                'resource', 'Telemetry Event',
                'name_or_id', e.id::text,
                'project', {project_col},
                'repo',
                  CASE WHEN s.repo_owner IS NOT NULL AND s.repo_name IS NOT NULL
                  THEN s.repo_owner || '/' || s.repo_name ELSE s.repo_name END,
                'tool_or_runtime', s.tool,
                'status', e.type,
                'started_or_created_at', e.occurred_at,
                'finished_or_last_event_at', e.occurred_at,
                'seq', e.seq,
                'type', e.type,
                'occurred_at', e.occurred_at,
                'session_id', COALESCE(s.lineage_root_id, s.id)::text,
                'payload_mode', 'summary'
              ) AS row_values
            FROM telemetry_events e
            JOIN telemetry_sessions s ON s.id = e.session_id
            WHERE {where}
        """
        return sql, [*project_params, *project_params, *where_params]

    def _fact_sql(self, scope: TelemetryScope, bounds: TelemetryBounds) -> tuple[str, list[Any]]:
        """Compact hourly fact rows derived from ``telemetry_fact_events``.

        Analytical backing rows, not source-owned evidence rows: one non-zero
        metric per hour and repo (and project, in a project scope). Project
        reads count only the project's linked sessions, so unresolved
        telemetry never leaks into a project-shared view.
        """
        if scope.is_project:
            scoped_project, scoped_params = "%s::text AS project_id", [scope.project_id]
            family, family_params = _family_scope("m", scope)
            where = f"fe.session_id IN (SELECT m.id FROM telemetry_sessions m WHERE {family})"
            where_params = family_params
            resource_suffix = ", ':', project_id"
        else:
            scoped_project, scoped_params = "NULL::text AS project_id", []
            where, where_params = "fe.user_id = %s", [scope.user_id]
            resource_suffix = ""
        if bounds.since is not None:
            # The fact hour of an event at or after ``since`` starts at most an
            # hour before it, whichever bound the view's filter put on the hour.
            where += (
                " AND fe.occurred_at >= date_trunc('hour', %s::timestamptz) - interval '1 hour'"
            )
            where_params = [*where_params, bounds.since]
        if bounds.until is not None:
            # The hour (or its end) at or before ``until``: events before the
            # end of that hour.
            where += " AND fe.occurred_at < date_trunc('hour', %s::timestamptz) + interval '1 hour'"
            where_params = [*where_params, bounds.until]
        sql = f"""
                WITH scoped AS (
                  SELECT
                    date_trunc('hour', fe.occurred_at) AS bucket,
                    fe.repo_name,
                    {scoped_project},
                    m.metric,
                    m.value
                  FROM telemetry_fact_events fe
                  {_FACT_METRICS}
                  WHERE {where} AND m.value <> 0
                )
                SELECT
                  'telemetry_fact' AS resource_family,
                  concat(
                    'hour:', bucket::text, ':', metric, ':',
                    COALESCE(repo_name, '__none__'){resource_suffix}
                  ) AS resource_id,
                  project_id AS project_id,
                  jsonb_build_object(
                    'resource', 'Telemetry Fact',
                    'name_or_id', metric || ' ' || bucket::text,
                    'project', project_id,
                    'repo', repo_name,
                    'tool_or_runtime', 'telemetry',
                    'status', 'aggregate',
                    'started_or_created_at', bucket,
                    'finished_or_last_event_at', bucket + interval '1 hour',
                    'bucket', bucket,
                    'metric', metric,
                    'value', SUM(value)
                  ) AS row_values
                FROM scoped
                GROUP BY project_id, bucket, repo_name, metric
        """
        return sql, [*scoped_params, *where_params]

    async def rows_for_family(
        self,
        family: str,
        *,
        scope: TelemetryScope,
        lineage: LineageMode,
        limit: int,
        bounds: TelemetryBounds | None = None,
    ) -> list[dict[str, Any]]:
        """Newest-first rows of one family (the annotation-path superset fetch)."""
        base = self.family_base_sql(family, scope=scope, lineage=lineage, bounds=bounds)
        if base is None:
            return []
        sql, params = base
        order = {
            "telemetry_session": "COALESCE(s.last_event_at, s.created_at) DESC",
            "telemetry_event": "e.occurred_at DESC",
            "telemetry_fact": "bucket DESC, metric ASC",
        }[family]
        return await self.view_execute(f"{sql} ORDER BY {order} LIMIT %s", tuple([*params, limit]))

    async def child_run_counts(self, session_ids: list[str]) -> dict[str, int]:
        """Lineage children per session, as the transcripts list counts them.

        ``session_ids`` come from an already-scoped page; a session's children
        share its owner and tool, so this adds no scope of its own.
        """
        ids = valid_uuids(session_ids)
        if not ids:
            return {}
        rows = await self.view_execute(
            "SELECT p.id::text AS id, "
            "(SELECT COUNT(*)::int FROM telemetry_sessions k "
            f"WHERE {lineage_child_of_sql('k', 'p')}) AS child_runs "
            "FROM telemetry_sessions p WHERE p.id = ANY(%s::uuid[])",
            (ids,),
        )
        return {str(row["id"]): int(row.get("child_runs") or 0) for row in rows}

    async def session_evidence(
        self,
        resource_id: str,
        *,
        scope: TelemetryScope,
        limit: int,
    ) -> dict[str, Any] | None:
        ids = valid_uuids([resource_id])
        if not ids:
            return None
        where, where_params = _session_scope("s", scope)
        # Named columns, not ``to_jsonb(s)``: the first-prompt preview and any
        # later free-text column stay out of a team-readable payload.
        rows = await self._evidence_execute(
            f"SELECT {_EVIDENCE_SESSION_COLUMNS} AS row, {launched_sql('s')} AS launched, "
            f"{is_top_level_sql('s')} AS top_level, {orphan_reason_sql('s')} AS orphan_reason, "
            "(SELECT COUNT(*)::int FROM telemetry_sessions k "
            f"WHERE {lineage_child_of_sql('k', 's')}) AS child_runs "
            f"FROM telemetry_sessions s WHERE s.id = %s::uuid AND {where}",
            (ids[0], *where_params),
        )
        if not rows:
            return None
        events = await self._evidence_execute(
            f"SELECT {_EVIDENCE_EVENT_COLUMNS} AS row FROM telemetry_events e "
            "WHERE e.session_id = %s::uuid ORDER BY e.seq ASC LIMIT %s",
            (ids[0], max(1, min(limit, EVIDENCE_EVENT_LIMIT))),
        )
        top_level = bool(rows[0].get("top_level"))
        return {
            "resource_id": ids[0],
            "row": rows[0].get("row"),
            "events": [redacted_event_row(row.get("row")) for row in events],
            "child_runs": int(rows[0].get("child_runs") or 0),
            "lineage": (
                "child" if not top_level else "orphan" if rows[0].get("launched") else "root"
            ),
            "orphan_reason": rows[0].get("orphan_reason") if top_level else None,
        }

    async def event_evidence(
        self,
        resource_id: str,
        *,
        scope: TelemetryScope,
    ) -> dict[str, Any] | None:
        ids = valid_uuids([resource_id])
        if not ids:
            return None
        where, where_params = _family_scope("s", scope)
        rows = await self._evidence_execute(
            f"SELECT {_EVIDENCE_EVENT_COLUMNS} AS row, "
            "COALESCE(s.lineage_root_id, s.id)::text AS root "
            "FROM telemetry_events e JOIN telemetry_sessions s ON s.id = e.session_id "
            f"WHERE e.id = %s::uuid AND {where}",
            (ids[0], *where_params),
        )
        if not rows:
            return None
        return {
            "resource_id": ids[0],
            "row": redacted_event_row(rows[0].get("row")),
            "root_session_id": rows[0].get("root"),
        }

    async def _evidence_execute(self, query: str, args: tuple) -> list[dict[str, Any]]:
        """An evidence read: gated and timed like a view read; down means 503."""
        try:
            return await self.view_execute(query, args)
        except (DatabaseViewTimeoutError, asyncpg.exceptions.DataError):
            raise
        except TELEMETRY_FAILURES as exc:
            raise DatabaseViewUnavailableError("The telemetry database is unavailable") from exc

    async def event_payload_summaries(self, event_ids: list[str]) -> dict[str, str | None]:
        """Redacted ``payload_summary`` of each event on a returned page.

        ``event_ids`` come from an already-scoped page. A payload up to
        :data:`SUMMARY_FULL_PAYLOAD_MAX_BYTES` is read whole; a larger one as
        a bounded **structural** projection built in SQL (its first
        :data:`PROJECTION_MAX_KEYS` top-level keys; nested objects and arrays
        and strings longer than :data:`PROJECTION_MAX_STRING_CHARS` replaced
        by placeholders). Either way the key-aware redactor walks a JSON value,
        never a raw text head, so a secret is recognised by its key or its
        sibling (``ParameterKey`` / ``ParameterValue``, ``Authorization``)
        exactly as on the transcripts API.
        """
        ids = valid_uuids(event_ids)
        if not ids:
            return {}
        rows = await self.view_execute(
            "SELECT e.id::text AS id, "
            f"CASE WHEN pg_column_size(e.payload) <= {int(SUMMARY_FULL_PAYLOAD_MAX_BYTES)} "
            f"THEN e.payload ELSE {_PAYLOAD_PROJECTION_SQL} END AS payload, "
            f"pg_column_size(e.payload) > {int(SUMMARY_FULL_PAYLOAD_MAX_BYTES)} AS projected "
            "FROM telemetry_events e WHERE e.id = ANY(%s::uuid[])",
            (ids,),
        )
        return {
            str(row["id"]): payload_summary(
                row.get("payload"), projected=bool(row.get("projected"))
            )
            for row in rows
        }

    async def session_ids_page(
        self,
        *,
        after_id: str | None,
        since: datetime | None,
        limit: int,
    ) -> list[str]:
        """One keyset page of session ids (``id`` order) created at or after ``since``.

        For ``scripts/backfill_database_view_project_links.py``: walks the
        whole table by primary key, so a re-run or a resume from ``after_id``
        costs one index range scan per page.
        """
        clauses = ["TRUE"]
        args: list[Any] = []
        if after_id is not None:
            clauses.append("s.id > %s::uuid")
            args.append(after_id)
        if since is not None:
            clauses.append("s.created_at >= %s")
            args.append(since)
        args.append(limit)
        rows = await self._execute(
            f"SELECT s.id::text AS id FROM telemetry_sessions s WHERE {' AND '.join(clauses)} "
            "ORDER BY s.id LIMIT %s",
            tuple(args),
        )
        return [str(row["id"]) for row in rows]

    async def link_candidates(
        self,
        *,
        session_ids: list[str] | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Repo-attributed sessions as their family roots, for project-link materialization.

        Newest first, at most ``limit``; ``session_ids`` narrows to those ids.
        Each candidate session yields its repo attribution (lower-cased
        ``repo_name`` and, when the owner is known, ``repo_full_name``) twice
        over: once as itself and once as its **family root**
        (``COALESCE(lineage_root_id, id)``) when that differs. The root link
        is what the project lists (an orchestrator started elsewhere whose
        subagent worked in the repository); the session's own link keeps it
        in the project if it later detaches and re-roots to itself. Reads fold
        every linked id into its current root (``_PROJECT_ROOTS_SQL``).
        ``memory:`` rows are never linked.
        """
        clauses = [
            "NULLIF(s.repo_name, '') IS NOT NULL",
            f"NOT starts_with(s.external_session_id, '{_MEMORY_PREFIX}')",
        ]
        args: list[Any] = []
        if session_ids is not None:
            ids = valid_uuids(session_ids)
            if not ids:
                return []
            clauses.append("s.id = ANY(%s::uuid[])")
            args.append(ids)
        args.append(limit)
        return await self._execute(
            "SELECT DISTINCT r.resource_id, c.repo_name, c.repo_full_name FROM ("
            "SELECT s.id, s.lineage_root_id, "
            "lower(NULLIF(s.repo_name, '')) AS repo_name, "
            "CASE WHEN NULLIF(s.repo_owner, '') IS NOT NULL "
            "AND NULLIF(s.repo_name, '') IS NOT NULL "
            "THEN lower(s.repo_owner || '/' || s.repo_name) ELSE NULL END AS repo_full_name "
            f"FROM telemetry_sessions s WHERE {' AND '.join(clauses)} "
            "ORDER BY COALESCE(s.last_event_at, s.created_at) DESC LIMIT %s) c "
            "CROSS JOIN LATERAL (VALUES (c.id::text), "
            "(COALESCE(c.lineage_root_id, c.id)::text)) AS r(resource_id)",
            tuple(args),
        )
