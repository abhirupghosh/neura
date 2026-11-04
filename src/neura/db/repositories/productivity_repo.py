"""Repositories behind ``/api/productivity`` (project 032).

Two classes, two databases:

* :class:`ProductivityRepository` — the telemetry Timescale pool. Reads the
  migration-018 fact tables written by
  :mod:`neura.telemetry.productivity_derivation`, plus the admin GitHub
  identity overrides stored alongside them.
* :class:`ProductivityGithubRepository` — the main app pool. Reads the
  synced ``github_prs`` / ``github_pr_comments`` / ``github_issues`` tables,
  ``user_identity_links`` and ``users``. GitHub metrics are computed from
  these at query time rather than copied into the telemetry DB: the sync
  already keeps them current and the volume is small.

Scope: every read takes ``user_ids: list[str] | None``. A list adds a
``user_id = ANY(...)`` predicate; ``None`` is org-wide. Which one applies
is decided by the route (``api_productivity._resolve_user_ids``) after the
stored-role admin check; the repository does not re-derive scope.

``github_prs`` fans out one row per linked project for the same PR, so
every PR read dedupes on ``(repo_full_name, pr_number)`` with
``DISTINCT ON``.

Every read runs under ``SET LOCAL statement_timeout``
(:data:`STATEMENT_TIMEOUT_MS`): the dashboard is interactive, and a wide
window over a large team must fail fast (the route maps it to a 503)
rather than hold a pool connection.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from neura.db.connection import looks_like_select, translate_placeholders
from neura.db.repositories.base import BaseRepository
from neura.github.comment_objective import (
    ELIGIBLE_CLASSES,
    INELIGIBLE_REVIEWER_KINDS,
    LATEST_OBJECTIVE_SQL,
)
from neura.telemetry.insights import (
    APPROVAL_PATTERN,
    CRITERIA,
    CRITERION_THRESHOLD,
    task_prompt_sql,
)
from neura.telemetry.productivity import HOURLY_METRICS

Cursor = tuple[Any, ...] | None
#: ``count(*) FILTER`` per spec criterion; names come from a constant, never user input.
_CRITERIA_COUNTS = ", ".join(
    f"count(*) FILTER (WHERE (j.spec_criteria_probs->>'{c}')::float8 >= {CRITERION_THRESHOLD}) "
    f"AS c_{c}"
    for c in CRITERIA
)
STATEMENT_TIMEOUT_MS = 20_000


class _TimeoutMixin:
    """``_execute`` inside a transaction with a local ``statement_timeout``."""

    _db: Any

    async def _execute(self, query: str, args: tuple = ()) -> list[dict]:
        pool = getattr(self._db, "pool", None)
        if pool is None:  # unit-test doubles
            return await self._db.execute(query, args)
        pg_query = translate_placeholders(query, len(args))
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute(f"SET LOCAL statement_timeout = {int(STATEMENT_TIMEOUT_MS)}")
            if looks_like_select(pg_query):
                return [dict(r) for r in await conn.fetch(pg_query, *args)]
            await conn.execute(pg_query, *args)
            return []


def _scope(where: list[str], args: list[Any], user_ids: Sequence[str] | None, col: str) -> None:
    if user_ids is not None:
        where.append(f"{col} = ANY(%s::text[])")
        args.append(list(user_ids))


def _window(where: list[str], args: list[Any], col: str, start: datetime, end: datetime) -> None:
    where.append(f"{col} >= %s AND {col} < %s")
    args.extend([start, end])


def _pct(col: str, q: float) -> str:
    """SQL for the report's percentile: ``sorted[min(n - 1, int(q * n))]``, NULLs dropped.

    Mirrors :func:`neura.telemetry.productivity.pct` so breakdown medians
    match the summary (``percentile_disc`` would pick the lower median).
    """
    return (
        f"(array_agg({col} ORDER BY {col}) FILTER (WHERE {col} IS NOT NULL))"
        f"[LEAST(count({col}), floor({q} * count({col}))::int + 1)]"
    )


def _family_window(
    user_ids: Sequence[str] | None, start: datetime, end: datetime
) -> tuple[str, list[Any]]:
    """``(root, session_id, user_id)`` for every session of a family whose ROOT started
    in the window (project 035). Cost and hours both select families this way, so a
    family's digest hours and its compute units always cover the same sessions.
    """
    where: list[str] = []
    args: list[Any] = []
    _scope(where, args, user_ids, "r.user_id")
    _window(where, args, "r.started_at", start, end)
    return (
        "SELECT r.id AS root, s.id AS session_id, r.user_id "
        "FROM telemetry_sessions r JOIN telemetry_sessions s "
        "ON COALESCE(s.lineage_root_id, s.id) = r.id "
        f"{_where(where + ['COALESCE(r.lineage_root_id, r.id) = r.id'])}",
        args,
    )


def _where(where: list[str]) -> str:
    return f"WHERE {' AND '.join(where)} " if where else ""


class ProductivityRepository(_TimeoutMixin, BaseRepository):
    """Reads over the telemetry-DB productivity fact tables."""

    # ------------------------------------------------------------------ people

    async def list_people(self, user_ids: Sequence[str] | None) -> list[dict[str, Any]]:
        """``user_id`` / ``first_seen`` / ``last_seen`` for users with derived sessions."""
        where: list[str] = []
        args: list[Any] = []
        _scope(where, args, user_ids, "user_id")
        return await self._execute(
            "SELECT user_id, min(first_active_at) AS first_seen, max(last_active_at) AS last_seen "
            f"FROM telemetry_fact_productivity_sessions {_where(where)}"
            "GROUP BY user_id ORDER BY user_id",
            tuple(args),
        )

    async def computed_through(self) -> datetime | None:
        rows = await self._execute(
            "SELECT value_at FROM telemetry_productivity_state WHERE key = %s",
            ("computed_through",),
        )
        return rows[0]["value_at"] if rows else None

    # ------------------------------------------------------------------ hourly

    async def hourly(
        self, user_ids: Sequence[str] | None, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        args: list[Any] = []
        _scope(where, args, user_ids, "user_id")
        _window(where, args, "hour", start, end)
        return await self._execute(
            f"SELECT user_id, hour, {', '.join(HOURLY_METRICS)} "
            f"FROM telemetry_productivity_hourly {_where(where)}ORDER BY hour",
            tuple(args),
        )

    # ------------------------------------------------------------------ summary inputs

    async def summary_prompt_stats(
        self, user_ids: Sequence[str] | None, start: datetime, end: datetime, tz: str
    ) -> list[dict[str, Any]]:
        """Per-user prompt aggregates, computed in SQL.

        One row per user with prompts in the window, carrying exactly the keys
        of :func:`neura.telemetry.productivity.prompt_stats` (the Python
        reference, checked against this query in the integration tests).
        ``tz`` is a bound IANA zone name for the "active day" count.
        """
        where: list[str] = []
        args: list[Any] = []
        _scope(where, args, user_ids, "user_id")
        _window(where, args, "occurred_at", start, end)
        args.append(tz)
        return await self._execute(
            "WITH p AS (SELECT user_id, session_id, occurred_at, kind, chars, words, "
            "agent_run_sec, human_wait_sec FROM telemetry_fact_prompts "
            f"{_where(where)}), "
            "ps AS (SELECT user_id, count(*) AS c FROM p GROUP BY user_id, session_id), "
            "sa AS (SELECT user_id, count(*) AS sessions, "
            f"{_pct('c', 0.5)} AS per_session_p50, {_pct('c', 0.9)} AS per_session_p90 "
            "FROM ps GROUP BY user_id) "
            "SELECT p.user_id, count(*) AS n, "
            "count(DISTINCT (p.occurred_at AT TIME ZONE %s)::date) AS active_days, "
            "count(*) FILTER (WHERE p.kind = 'slash') AS slash, "
            "coalesce(sum(p.chars), 0) AS chars_sum, "
            f"{_pct('p.chars', 0.5)} AS chars_p50, {_pct('p.chars', 0.9)} AS chars_p90, "
            f"{_pct('p.words', 0.5)} AS words_p50, "
            "count(*) FILTER (WHERE p.chars >= 500) AS over_500, "
            "count(*) FILTER (WHERE p.chars < 20) AS under_20, "
            "min(sa.sessions) AS sessions, min(sa.per_session_p50) AS per_session_p50, "
            "min(sa.per_session_p90) AS per_session_p90, "
            f"{_pct('p.agent_run_sec', 0.5)} AS run_sec_p50, "
            f"{_pct('p.agent_run_sec', 0.9)} AS run_sec_p90, "
            f"{_pct('p.human_wait_sec', 0.5)} AS wait_sec_p50, "
            f"{_pct('p.human_wait_sec', 0.75)} AS wait_sec_p75 "
            "FROM p JOIN sa ON sa.user_id = p.user_id GROUP BY p.user_id ORDER BY p.user_id",
            tuple(args),
        )

    async def summary_session_classes(
        self, user_ids: Sequence[str] | None, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """``(user_id, session_class, n)`` for sessions whose activity overlaps the window."""
        where = ["last_active_at >= %s", "first_active_at < %s"]
        args: list[Any] = [start, end]
        _scope(where, args, user_ids, "user_id")
        return await self._execute(
            "SELECT user_id, session_class, count(*) AS n "
            f"FROM telemetry_fact_productivity_sessions {_where(where)}GROUP BY 1, 2",
            tuple(args),
        )

    async def summary_question_stats(
        self, user_ids: Sequence[str] | None, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Per-user question aggregates with the keys of ``question_stats``."""
        where: list[str] = []
        args: list[Any] = []
        _scope(where, args, user_ids, "user_id")
        _window(where, args, "occurred_at", start, end)
        return await self._execute(
            "SELECT user_id, count(*) FILTER (WHERE ask) AS asks, "
            "count(*) FILTER (WHERE ask AND answered) AS answered, "
            f"{_pct('ask_latency', 0.5)} AS latency_sec_p50, "
            "count(*) FILTER (WHERE ask AND answered AND picked_first_option) AS picked_first, "
            "count(*) FILTER (WHERE is_plan_approval) AS plan_approvals "
            "FROM (SELECT *, (NOT is_plan_approval AND session_class = 'interactive') AS ask, "
            "CASE WHEN NOT is_plan_approval AND session_class = 'interactive' "
            "THEN answer_latency_sec END AS ask_latency "
            f"FROM telemetry_fact_agent_questions {_where(where)}) q "
            "GROUP BY user_id ORDER BY user_id",
            tuple(args),
        )

    # ------------------------------------------------------------------ breakdowns

    async def prompt_breakdown(
        self,
        user_ids: Sequence[str] | None,
        start: datetime,
        end: datetime,
        key_sql: str,
        tz: str,
    ) -> list[dict[str, Any]]:
        """Prompt metrics grouped by ``(user_id, key_sql)``.

        ``key_sql`` is chosen by the route from a fixed allow-list, never
        from user input; ``tz`` is bound as a parameter.
        """
        where: list[str] = []
        args: list[Any] = [tz]
        _scope(where, args, user_ids, "user_id")
        _window(where, args, "occurred_at", start, end)
        return await self._execute(
            f"SELECT user_id, ({key_sql})::text AS key, count(*) AS prompts, "
            "sum(chars) AS chars, count(DISTINCT session_id) AS sessions, "
            "sum(agent_run_sec) / 3600.0 AS agent_run_hours, "
            f"{_pct('chars', 0.5)} AS median_chars, "
            f"round(({_pct('agent_run_sec', 0.5)} / 60.0)::numeric, 2) AS median_agent_run_min, "
            f"round(({_pct('human_wait_sec', 0.5)} / 60.0)::numeric, 2) "
            "AS median_human_wait_min "
            "FROM (SELECT *, %s::text AS _tz FROM telemetry_fact_prompts) p "
            f"{_where(where)}GROUP BY 1, 2 ORDER BY 1, 3 DESC",
            tuple(args),
        )

    async def session_breakdown(
        self, user_ids: Sequence[str] | None, start: datetime, end: datetime, key_col: str
    ) -> list[dict[str, Any]]:
        """Session metrics by ``key_col``, clipped to ``[start, end)``.

        A session that overlaps the window counts once, but only the part of
        it inside the window contributes: its prompts with ``occurred_at`` in
        the window and its active minutes in the window — not the whole
        session's totals.
        """
        first_minute = math.ceil(start.timestamp() / 60)
        end_minute = math.ceil(end.timestamp() / 60)
        args: list[Any] = [first_minute, end_minute, start, end, start, end]
        where = ["s.last_active_at >= %s", "s.first_active_at < %s"]
        _scope(where, args, user_ids, "s.user_id")
        return await self._execute(
            f"SELECT s.user_id, s.{key_col}::text AS key, count(*) AS sessions, "
            "coalesce(sum(p.n), 0) AS prompts, coalesce(sum(p.chars), 0) AS chars, "
            "sum((SELECT count(*) FROM unnest(s.active_minute_list) m "
            "WHERE m >= %s AND m < %s)) / 60.0 AS agent_hours "
            "FROM telemetry_fact_productivity_sessions s "
            "LEFT JOIN LATERAL (SELECT count(*) AS n, sum(fp.chars) AS chars "
            "FROM telemetry_fact_prompts fp WHERE fp.session_id = s.session_id "
            "AND fp.occurred_at >= %s AND fp.occurred_at < %s) p ON true "
            f"{_where(where)}GROUP BY 1, 2 ORDER BY 1, 3 DESC",
            tuple(args),
        )

    async def question_breakdown(
        self, user_ids: Sequence[str] | None, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        args: list[Any] = []
        _scope(where, args, user_ids, "user_id")
        _window(where, args, "occurred_at", start, end)
        return await self._execute(
            "SELECT user_id, tool_name AS key, count(*) AS asked, "
            "count(*) FILTER (WHERE answered) AS answered, "
            "count(*) FILTER (WHERE rejected) AS rejected, "
            f"round(({_pct('answer_latency_sec', 0.5)} / 60.0)::numeric, 2) "
            "AS median_latency_min, "
            "count(*) FILTER (WHERE picked_first_option) AS picked_first_option, "
            "count(*) FILTER (WHERE custom_answer) AS custom_answer, "
            "count(*) FILTER (WHERE session_class <> 'interactive') "
            "AS in_non_interactive_sessions "
            f"FROM telemetry_fact_agent_questions {_where(where)}"
            "GROUP BY 1, 2 ORDER BY 1, 3 DESC",
            tuple(args),
        )

    # ------------------------------------------------------------------ drill-downs

    async def list_prompts(
        self,
        user_ids: Sequence[str] | None,
        start: datetime,
        end: datetime,
        *,
        repo: str | None,
        tool: str | None,
        min_chars: int | None,
        q: str | None,
        cursor: Cursor,
        limit: int,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        args: list[Any] = []
        _scope(where, args, user_ids, "user_id")
        _window(where, args, "occurred_at", start, end)
        if repo:
            where.append("(repo_name = %s OR repo_label = %s)")
            args.extend([repo, repo])
        if tool:
            where.append("tool = %s")
            args.append(tool)
        if min_chars is not None:
            where.append("chars >= %s")
            args.append(min_chars)
        if q:
            where.append("preview ILIKE %s")
            args.append(f"%{_escape_like(q)}%")
        if cursor:
            where.append("(occurred_at, session_id, prompt_index) < (%s, %s::uuid, %s)")
            args.extend(cursor)
        args.append(limit)
        return await self._execute(
            "SELECT session_id::text AS session_id, prompt_index, user_id, occurred_at, tool, "
            "repo_label, repo_owner, repo_name, kind, chars, words, length_bucket, "
            "agent_run_sec, human_wait_sec, preview "
            f"FROM telemetry_fact_prompts {_where(where)}"
            "ORDER BY occurred_at DESC, session_id DESC, prompt_index DESC LIMIT %s",
            tuple(args),
        )

    async def list_questions(
        self,
        user_ids: Sequence[str] | None,
        start: datetime,
        end: datetime,
        *,
        tool: str | None,
        answered: bool | None,
        cursor: Cursor,
        limit: int,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        args: list[Any] = []
        _scope(where, args, user_ids, "user_id")
        _window(where, args, "occurred_at", start, end)
        if tool:
            where.append("(tool_name = %s OR tool = %s)")
            args.extend([tool, tool])
        if answered is not None:
            where.append("answered = %s")
            args.append(answered)
        if cursor:
            where.append("(occurred_at, source_event_id) < (%s, %s::uuid)")
            args.extend(cursor)
        args.append(limit)
        return await self._execute(
            "SELECT session_id::text AS session_id, source_event_id::text AS source_event_id, "
            "user_id, occurred_at, tool, tool_name, is_plan_approval, in_subagent, "
            "session_class, repo_label, questions, options, answered, answered_at, "
            "answer_latency_sec, rejected, answer_chars, picked_first_option, custom_answer, "
            "question_preview, answer_preview "
            f"FROM telemetry_fact_agent_questions {_where(where)}"
            "ORDER BY occurred_at DESC, source_event_id DESC LIMIT %s",
            tuple(args),
        )

    async def list_sessions(
        self,
        user_ids: Sequence[str] | None,
        start: datetime,
        end: datetime,
        *,
        session_class: str | None,
        repo: str | None,
        tool: str | None,
        cursor: Cursor,
        limit: int,
    ) -> list[dict[str, Any]]:
        where = ["last_active_at >= %s", "first_active_at < %s"]
        args: list[Any] = [start, end]
        _scope(where, args, user_ids, "user_id")
        if session_class:
            where.append("session_class = %s")
            args.append(session_class)
        if repo:
            where.append("(repo_name = %s OR repo_label = %s)")
            args.extend([repo, repo])
        if tool:
            where.append("tool = %s")
            args.append(tool)
        if cursor:
            where.append("(last_active_at, session_id) < (%s, %s::uuid)")
            args.extend(cursor)
        args.append(limit)
        return await self._execute(
            "SELECT session_id::text AS session_id, user_id, tool, session_class, originator, "
            "repo_label, repo_owner, repo_name, first_active_at, last_active_at, "
            "active_minutes, human_prompts, prompt_chars "
            f"FROM telemetry_fact_productivity_sessions {_where(where)}"
            "ORDER BY last_active_at DESC, session_id DESC LIMIT %s",
            tuple(args),
        )

    # ------------------------------------------------------------------ agent cost (035)

    async def agent_cost_rows(
        self, user_ids: Sequence[str] | None, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Token totals per ``(lineage root, user, provider, model)``, from the fact events.

        Each usage event is priced at its own model, so a session that hands work
        to a cheaper subagent model is not priced at its dominant one. An event
        that names no model (Codex usage arrives on ``token_usage`` lines; the
        model is on ``turn_context``) falls back to its session's dominant model.
        Families are selected by when their root session started (see
        :func:`_family_window`), and every session in a selected family counts.
        ``sessions`` is the family's session count, repeated on each of its rows.
        Priced in Python by :mod:`neura.telemetry.agent_pricing`, so a price
        change never needs a backfill.
        """
        fam_sql, args = _family_window(user_ids, start, end)
        return await self._execute(
            f"WITH fam AS ({fam_sql}), "
            "sizes AS (SELECT root, count(*) AS sessions FROM fam GROUP BY root) "
            "SELECT fam.root::text AS root_id, fam.user_id, e.provider, "
            "COALESCE(e.gen_ai_response_model, e.gen_ai_request_model, fs.dominant_model) "
            "AS model, "
            "max(sizes.sessions) AS sessions, "
            "sum(e.input_tokens) AS input_tokens, sum(e.output_tokens) AS output_tokens, "
            "sum(e.cache_read_tokens) AS cache_read_tokens, "
            "sum(e.cache_create_tokens) AS cache_create_tokens "
            "FROM fam JOIN sizes ON sizes.root = fam.root "
            "JOIN telemetry_fact_events e ON e.session_id = fam.session_id "
            "LEFT JOIN telemetry_fact_sessions fs ON fs.session_id = fam.session_id "
            "WHERE e.input_tokens IS NOT NULL OR e.output_tokens IS NOT NULL "
            "OR e.cache_read_tokens IS NOT NULL OR e.cache_create_tokens IS NOT NULL "
            "GROUP BY 1, 2, 3, 4 ORDER BY 1",
            tuple(args),
        )

    # ------------------------------------------------------------------ calibration (035)

    async def family_owner(self, root_id: str) -> str | None:
        """Owner of ``root_id`` when it is a family root, else ``None``."""
        rows = await self._execute(
            "SELECT user_id FROM telemetry_sessions "
            "WHERE id = %s::uuid AND COALESCE(lineage_root_id, id) = id",
            (root_id,),
        )
        return rows[0]["user_id"] if rows else None

    async def insert_calibration(
        self, root_id: str, user_id: str, hours: float, note: str | None
    ) -> dict[str, Any] | None:
        """Record a self-report, write-once: ``None`` if the family already has one.

        A self-report is calibration ground truth, and seeing the digest's
        estimate after answering must not let anyone revise toward it.
        """
        rows = await self._execute(
            "INSERT INTO telemetry_effort_calibration "
            "(family_root_session_id, user_id, self_reported_hours, note) "
            "VALUES (%s::uuid, %s, %s, %s) "
            "ON CONFLICT (family_root_session_id) DO NOTHING "
            "RETURNING family_root_session_id::text AS root_session_id, user_id, "
            "self_reported_hours, note, reported_at",
            (root_id, user_id, hours, note),
        )
        return rows[0] if rows else None

    async def has_calibration(self, root_id: str) -> bool:
        rows = await self._execute(
            "SELECT 1 FROM telemetry_effort_calibration WHERE family_root_session_id = %s::uuid",
            (root_id,),
        )
        return bool(rows)

    async def calibration_pairs(
        self, user_ids: Sequence[str] | None, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Self-reports in the window with the digest's estimate beside them."""
        where: list[str] = []
        args: list[Any] = []
        _scope(where, args, user_ids, "c.user_id")
        _window(where, args, "c.reported_at", start, end)
        return await self._execute(
            "SELECT c.family_root_session_id::text AS root_session_id, c.user_id, "
            "c.self_reported_hours, c.reported_at, d.title, d.complexity, "
            "d.human_equiv_hours, d.useful_work, d.prompt_version "
            "FROM telemetry_effort_calibration c "
            "LEFT JOIN telemetry_session_digests d "
            "ON d.family_root_session_id = c.family_root_session_id "
            f"{_where(where)}ORDER BY c.reported_at DESC",
            tuple(args),
        )

    async def calibration_candidates(self, user_id: str, limit: int) -> list[dict[str, Any]]:
        """The user's recent useful families with a v3+ digest and no self-report yet.

        Returns titles only. The digest's estimate is left out on purpose so it
        can't anchor the engineer's answer.
        """
        return await self._execute(
            "SELECT d.family_root_session_id::text AS root_session_id, d.title, d.tool, "
            "d.repo_name, d.family_started_at, d.family_last_activity_at "
            "FROM telemetry_session_digests d "
            "LEFT JOIN telemetry_effort_calibration c "
            "ON c.family_root_session_id = d.family_root_session_id "
            "WHERE d.user_id = %s AND c.family_root_session_id IS NULL "
            "AND d.useful_work IS TRUE AND d.human_equiv_hours IS NOT NULL "
            "ORDER BY d.family_last_activity_at DESC NULLS LAST LIMIT %s",
            (user_id, limit),
        )

    # ------------------------------------------------------------------ efficiency score (035)

    async def root_signals(
        self, user_ids: Sequence[str] | None, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Per lineage root with a session started in the window: the digest's
        effort verdict, whether any session stuck in a loop, dead ends, and the
        PRs linked with ``high`` / ``medium`` confidence (as ``owner/name#n``).
        """
        fam_sql, args = _family_window(user_ids, start, end)
        return await self._execute(
            f"WITH fam AS ({fam_sql}"
            ") SELECT fam.root::text AS root_id, min(fam.user_id) AS user_id, "
            "bool_or(fs.stuck_loop_detected) AS stuck, "
            "bool_or(d.useful_work) AS useful_work, max(d.human_equiv_hours) AS human_equiv_hours, "
            "max(d.prompt_version) AS prompt_version, "
            "bool_or(jsonb_array_length(d.dead_ends) > 0) AS dead_ends, "
            "array_agg(DISTINCT p.repo_owner || '/' || p.repo_name || '#' || p.pr_number) "
            "FILTER (WHERE p.pr_number IS NOT NULL) AS prs "
            "FROM fam LEFT JOIN telemetry_fact_sessions fs ON fs.session_id = fam.session_id "
            "LEFT JOIN telemetry_session_digests d ON d.family_root_session_id = fam.root "
            "LEFT JOIN telemetry_session_prs p ON p.session_id = fam.session_id "
            "AND p.confidence IN ('high', 'medium') "
            "GROUP BY fam.root",
            tuple(args),
        )

    async def active_days(
        self, user_ids: Sequence[str] | None, start: datetime, end: datetime
    ) -> dict[str, int]:
        """``user_id -> UTC days with any engaged minute`` in the window."""
        where = ["engaged_minutes > 0"]
        args: list[Any] = []
        _scope(where, args, user_ids, "user_id")
        _window(where, args, "hour", start, end)
        rows = await self._execute(
            "SELECT user_id, count(DISTINCT (hour AT TIME ZONE 'UTC')::date) AS days "
            f"FROM telemetry_productivity_hourly {_where(where)}GROUP BY user_id",
            tuple(args),
        )
        return {r["user_id"]: int(r["days"]) for r in rows}

    # ------------------------------------------------------------------ insights (033)

    async def insight_prompt_rows(
        self, user_ids: Sequence[str] | None, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Scored task prompts aggregated per ``(user, session, task_type)``.

        Only task prompts (:func:`neura.telemetry.insights.task_prompt_sql`) count.
        ``c_<criterion>`` counts prompts whose jev criterion probability is
        ``>= CRITERION_THRESHOLD``.
        """
        where = ["e.kind = 'human'", "j.spec_score IS NOT NULL", task_prompt_sql("e")]
        args: list[Any] = [APPROVAL_PATTERN]
        _scope(where, args, user_ids, "e.user_id")
        _window(where, args, "e.occurred_at", start, end)
        return await self._execute(
            "SELECT e.user_id, e.session_id::text AS session_id, "
            "coalesce(j.task_type, 'other') AS task_type, count(*) AS n, "
            f"sum(j.spec_score) AS spec_sum, {_CRITERIA_COUNTS} "
            "FROM telemetry_prompt_quality_effective e "
            "JOIN telemetry_fact_prompt_jev j "
            "ON j.session_id = e.session_id AND j.prompt_index = e.prompt_index "
            f"{_where(where)}GROUP BY 1, 2, 3",
            tuple(args),
        )

    async def insight_sessions(
        self, user_ids: Sequence[str] | None, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Interactive, human-steered sessions overlapping the window.

        Carries the jev outcome (NULL when not evaluated) and the confirmed
        failure modes from ``telemetry_session_failure_modes_effective``.
        """
        where = [
            "s.session_class = 'interactive'",
            "s.human_prompts > 0",
            "s.last_active_at >= %s",
            "s.first_active_at < %s",
        ]
        args: list[Any] = [start, end]
        _scope(where, args, user_ids, "s.user_id")
        return await self._execute(
            "SELECT s.user_id, s.session_id::text AS session_id, s.tool, s.repo_label, "
            "s.first_active_at, s.last_active_at, s.human_prompts, o.outcome, "
            "o.outcome_confidence, coalesce(m.modes, '{}'::text[]) AS modes "
            "FROM telemetry_fact_productivity_sessions s "
            "LEFT JOIN telemetry_fact_session_outcomes o ON o.session_id = s.session_id "
            "LEFT JOIN LATERAL (SELECT array_agg(DISTINCT fm.mode ORDER BY fm.mode) AS modes "
            "FROM telemetry_session_failure_modes_effective fm "
            "WHERE fm.session_id = s.session_id AND fm.confirmed IS TRUE) m ON true "
            f"{_where(where)}ORDER BY s.last_active_at DESC, s.session_id DESC",
            tuple(args),
        )

    async def insight_prompt_examples(
        self,
        user_ids: Sequence[str] | None,
        start: datetime,
        end: datetime,
        *,
        missing_criterion: str | None,
        task_type: str | None,
        descending: bool,
        cursor: Cursor,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Scored task prompts ordered by ``spec_score`` (then session, index).

        ``missing_criterion`` (one of :data:`CRITERIA`) keeps prompts whose
        criterion probability is below the threshold. ``preview`` is the stored
        prompt text — the field the ``/prompts`` drill-down returns under the
        same scope rule.
        """
        where = ["f.kind = 'human'", "j.spec_score IS NOT NULL", task_prompt_sql("f")]
        args: list[Any] = [APPROVAL_PATTERN]
        _scope(where, args, user_ids, "f.user_id")
        _window(where, args, "f.occurred_at", start, end)
        if missing_criterion is not None:
            if missing_criterion not in CRITERIA:
                raise ValueError(missing_criterion)
            where.append(
                f"coalesce((j.spec_criteria_probs->>'{missing_criterion}')::float8, 0) "
                f"< {CRITERION_THRESHOLD}"
            )
        if task_type is not None:
            where.append("coalesce(j.task_type, 'other') = %s")
            args.append(task_type)
        op, direction = ("<", "DESC") if descending else (">", "ASC")
        if cursor:
            where.append(
                f"(j.spec_score::float8, j.session_id, j.prompt_index) {op} (%s, %s::uuid, %s)"
            )
            args.extend(cursor)
        args.append(limit)
        return await self._execute(
            "SELECT f.session_id::text AS session_id, f.prompt_index, f.user_id, f.occurred_at, "
            "f.tool, f.repo_label, j.spec_score::float8 AS spec_score, j.spec_criteria_probs, "
            "j.task_type, fp.preview, o.outcome, f.matches "
            "FROM telemetry_fact_prompt_features f "
            "JOIN telemetry_fact_prompt_jev j "
            "ON j.session_id = f.session_id AND j.prompt_index = f.prompt_index "
            "LEFT JOIN telemetry_fact_prompts fp "
            "ON fp.session_id = f.session_id AND fp.prompt_index = f.prompt_index "
            "LEFT JOIN telemetry_fact_session_outcomes o ON o.session_id = f.session_id "
            f"{_where(where)}ORDER BY j.spec_score::float8 {direction}, "
            f"j.session_id {direction}, j.prompt_index {direction} LIMIT %s",
            tuple(args),
        )

    async def first_prompt_previews(self, session_ids: Sequence[str]) -> dict[str, str]:
        """``session_id -> preview`` of each session's first human prompt."""
        ids = [s for s in dict.fromkeys(session_ids) if s and _is_uuid(s)]
        if not ids:
            return {}
        rows = await self._execute(
            "SELECT DISTINCT ON (session_id) session_id::text AS session_id, preview "
            "FROM telemetry_fact_prompts WHERE session_id = ANY(%s::uuid[]) "
            "AND kind = 'human' ORDER BY session_id, prompt_index",
            (ids,),
        )
        return {r["session_id"]: r["preview"] for r in rows}

    async def prompt_event_rows(
        self, pairs: Sequence[tuple[str, datetime]], window_sec: float = 2.0
    ) -> list[dict[str, Any]]:
        """``user_message`` events within ``window_sec`` of each ``(session_id, occurred_at)``.

        Bounded to the caller's page (<= 50 pairs); tool results are dropped in
        SQL like ``originating_sessions.AsyncpgTelemetryReader.prompts``.
        """
        pairs = [(s, t) for s, t in pairs if s and _is_uuid(s)]
        if not pairs:
            return []
        return await self._execute(
            "SELECT DISTINCT ON (e.id) e.session_id::text AS session_id, e.occurred_at, "
            "e.payload FROM unnest(%s::uuid[], %s::timestamptz[]) AS w(sid, ts) "
            "JOIN telemetry_events e ON e.session_id = w.sid AND e.type = 'user_message' "
            "AND e.occurred_at >= w.ts - make_interval(secs => %s) "
            "AND e.occurred_at <= w.ts + make_interval(secs => %s) "
            "AND (jsonb_typeof(e.payload->'message'->'content') = 'array' "
            "AND e.payload->'message'->'content'->0->>'type' = 'tool_result') IS NOT TRUE "
            "ORDER BY e.id",
            ([s for s, _ in pairs], [t for _, t in pairs], window_sec, window_sec),
        )

    async def session_owners(self, session_ids: Sequence[str]) -> dict[str, str]:
        """``session_id -> user_id`` for ``session_ids`` (no prompt text)."""
        ids = [s for s in dict.fromkeys(session_ids) if s and _is_uuid(s)]
        if not ids:
            return {}
        rows = await self._execute(
            "SELECT id::text AS session_id, user_id FROM telemetry_sessions "
            "WHERE id = ANY(%s::uuid[])",
            (ids,),
        )
        return {r["session_id"]: r["user_id"] for r in rows}

    async def session_prompts(
        self,
        session_ids: Sequence[str],
        before: datetime | None,
        *,
        user_ids: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Stored human prompts of ``session_ids`` sent at or before ``before``.

        ``user_ids`` (``None`` = anyone) restricts to prompts those users sent.
        """
        ids = [s for s in dict.fromkeys(session_ids) if s and _is_uuid(s)]
        if not ids:
            return []
        where = ["session_id = ANY(%s::uuid[])", "kind = 'human'"]
        args: list[Any] = [ids]
        _scope(where, args, user_ids, "user_id")
        if before is not None:
            where.append("occurred_at <= %s")
            args.append(before)
        return await self._execute(
            "SELECT session_id::text AS session_id, prompt_index, occurred_at, tool, preview "
            f"FROM telemetry_fact_prompts {_where(where)}ORDER BY occurred_at",
            tuple(args),
        )

    async def insight_hourly(
        self, user_ids: Sequence[str] | None, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Per ``(user, UTC hour)`` base sums for the insight timeseries metrics.

        Prompts (task prompts only) are bucketed by ``occurred_at``; sessions (outcome, confirmed
        failure modes) by ``last_active_at``. Rows carry ``kind`` =
        ``prompts`` | ``sessions``.
        """
        p_where = ["e.kind = 'human'", "j.spec_score IS NOT NULL", task_prompt_sql("e")]
        p_args: list[Any] = [APPROVAL_PATTERN]
        _scope(p_where, p_args, user_ids, "e.user_id")
        _window(p_where, p_args, "e.occurred_at", start, end)
        s_where = ["s.session_class = 'interactive'", "s.human_prompts > 0"]
        s_args: list[Any] = []
        _scope(s_where, s_args, user_ids, "s.user_id")
        _window(s_where, s_args, "s.last_active_at", start, end)
        hour = "date_trunc('hour', {c} AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
        verify = f"(j.spec_criteria_probs->>'says_how_to_verify')::float8 >= {CRITERION_THRESHOLD}"
        prompts = await self._execute(
            f"SELECT e.user_id, {hour.format(c='e.occurred_at')} AS hour, "
            "count(*) AS jev_prompts, sum(j.spec_score) AS spec_sum, "
            f"count(*) FILTER (WHERE {verify}) AS verify_prompts "
            "FROM telemetry_prompt_quality_effective e JOIN telemetry_fact_prompt_jev j "
            "ON j.session_id = e.session_id AND j.prompt_index = e.prompt_index "
            f"{_where(p_where)}GROUP BY 1, 2",
            tuple(p_args),
        )
        sessions = await self._execute(
            f"SELECT s.user_id, {hour.format(c='s.last_active_at')} AS hour, "
            "count(o.session_id) FILTER (WHERE o.outcome <> 'unclear') AS rated_sessions, "
            "count(*) FILTER (WHERE o.outcome = 'satisfied') AS satisfied_sessions, "
            "coalesce(sum(m.k), 0) AS confirmed_modes "
            "FROM telemetry_fact_productivity_sessions s "
            "LEFT JOIN telemetry_fact_session_outcomes o ON o.session_id = s.session_id "
            "LEFT JOIN LATERAL (SELECT count(DISTINCT fm.mode) AS k "
            "FROM telemetry_session_failure_modes_effective fm "
            "WHERE fm.session_id = s.session_id AND fm.confirmed IS TRUE) m ON true "
            f"{_where(s_where)}GROUP BY 1, 2",
            tuple(s_args),
        )
        return [{"kind": "prompts", **r} for r in prompts] + [
            {"kind": "sessions", **r} for r in sessions
        ]

    # ------------------------------------------------------------------ identities

    async def github_overrides(self, user_ids: Sequence[str] | None) -> dict[str, str]:
        where: list[str] = []
        args: list[Any] = []
        _scope(where, args, user_ids, "user_id")
        rows = await self._execute(
            "SELECT user_id, github_login FROM telemetry_productivity_github_identities "
            f"{_where(where)}",
            tuple(args),
        )
        return {r["user_id"]: r["github_login"] for r in rows}

    async def set_github_override(
        self, user_id: str, github_login: str | None, updated_by: str
    ) -> None:
        """Set (or, with ``None``, clear) the admin override for ``user_id``."""
        if github_login is None:
            await self._execute(
                "DELETE FROM telemetry_productivity_github_identities WHERE user_id = %s",
                (user_id,),
            )
            return
        await self._execute(
            "INSERT INTO telemetry_productivity_github_identities "
            "(user_id, github_login, updated_by, updated_at) "
            "VALUES (%s, %s, %s, CURRENT_TIMESTAMP) ON CONFLICT (user_id) DO UPDATE SET "
            "github_login = EXCLUDED.github_login, updated_by = EXCLUDED.updated_by, "
            "updated_at = CURRENT_TIMESTAMP",
            (user_id, github_login, updated_by),
        )


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


_PR_COLUMNS = (
    "p.id::text AS id, p.repo_full_name, p.pr_number, p.title, p.state, p.draft, "
    "p.author_login, p.additions, p.deletions, p.changed_files, p.comment_count, "
    "p.review_comment_count, p.review_count, p.body, p.url, p.created_at_remote, "
    "p.merged_at_remote, p.closed_at_remote"
)
# Review threads: a top-level inline review comment starts a thread; replies
# carry ``in_reply_to_id`` and/or share a ``thread_id``. Rows synced before
# migration 073 have neither, so each of those counts as its own thread.
_THREADS_SQL = (
    "(SELECT count(DISTINCT COALESCE(c.thread_id, c.github_comment_id::text)) "
    "FROM github_pr_comments c WHERE c.pr_id = p.id AND c.kind = 'review_comment' "
    "AND (c.in_reply_to_id IS NULL OR c.thread_id IS NOT NULL)) AS review_threads"
)


class ProductivityGithubRepository(_TimeoutMixin, BaseRepository):
    """Reads over the main-DB GitHub cache, users and identity links."""

    async def users(self, user_ids: Sequence[str] | None) -> list[dict[str, Any]]:
        where: list[str] = []
        args: list[Any] = []
        _scope(where, args, user_ids, "id")
        return await self._execute(
            f"SELECT id, email, name FROM users {_where(where)}ORDER BY email", tuple(args)
        )

    async def merged_pr_keys(self, keys: Sequence[str]) -> set[str]:
        """The subset of ``owner/name#number`` keys (lower-case) whose PR has merged."""
        pairs = []
        for key in keys:
            repo, _, number = key.rpartition("#")
            if repo and number.isdigit():
                pairs.append((repo.lower(), int(number)))
        if not pairs:
            return set()
        rows = await self._execute(
            "SELECT DISTINCT lower(p.repo_full_name) AS repo, p.pr_number "
            "FROM github_prs p JOIN unnest(%s::text[], %s::int[]) AS k(repo, n) "
            "ON lower(p.repo_full_name) = k.repo AND p.pr_number = k.n "
            "WHERE p.merged_at_remote IS NOT NULL",
            ([r for r, _ in pairs], [n for _, n in pairs]),
        )
        return {f"{r['repo']}#{r['pr_number']}" for r in rows}

    async def linked_github_logins(self, user_ids: Sequence[str] | None) -> dict[str, str]:
        """``user_id -> github login`` from verified ``user_identity_links`` rows."""
        where = ["provider = 'github'"]
        args: list[Any] = []
        _scope(where, args, user_ids, "user_id")
        rows = await self._execute(
            f"SELECT user_id, external_id FROM user_identity_links {_where(where)}", tuple(args)
        )
        return {r["user_id"]: r["external_id"] for r in rows}

    async def prs(
        self,
        logins: Sequence[str],
        start: datetime,
        end: datetime,
        *,
        created_only: bool = False,
        repo: str | None = None,
        state: str | None = None,
        cursor: Cursor = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Deduped PRs authored by ``logins`` created (or merged) in the window.

        ``created_only`` restricts to PRs opened in the window (the summary's
        population); otherwise a PR merged in the window counts too (the
        hourly ``prs_merged`` series). The ``logins`` match is
        case-insensitive.
        """
        if not logins:
            return []
        args: list[Any] = [[login.lower() for login in logins], start, end]
        window = "(p.created_at_remote >= %s AND p.created_at_remote < %s)"
        if not created_only:
            window = f"({window} OR (p.merged_at_remote >= %s AND p.merged_at_remote < %s))"
            args.extend([start, end])
        inner = (
            f"SELECT DISTINCT ON (p.repo_full_name, p.pr_number) {_PR_COLUMNS}, {_THREADS_SQL} "
            "FROM github_prs p WHERE lower(p.author_login) = ANY(%s::text[]) "
            f"AND {window} "
            "ORDER BY p.repo_full_name, p.pr_number, p.updated_at_remote DESC NULLS LAST"
        )
        outer: list[str] = []
        if repo:
            outer.append("(repo_full_name = %s OR split_part(repo_full_name, '/', 2) = %s)")
            args.extend([repo, repo])
        if state == "merged":
            outer.append("merged_at_remote IS NOT NULL")
        elif state == "open":
            outer.append("state = 'open'")
        elif state == "closed":
            outer.append("state <> 'open' AND merged_at_remote IS NULL")
        if cursor:
            outer.append("(created_at_remote, repo_full_name, pr_number) < (%s, %s, %s)")
            args.extend(cursor)
        sql = (
            f"SELECT * FROM ({inner}) d {_where(outer)}"
            "ORDER BY created_at_remote DESC NULLS LAST, repo_full_name DESC, pr_number DESC"
        )
        if limit is not None:
            sql += " LIMIT %s"
            args.append(limit)
        return await self._execute(sql, tuple(args))

    async def issues_opened(
        self, logins: Sequence[str], start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        if not logins:
            return []
        return await self._execute(
            "SELECT DISTINCT ON (repo_full_name, issue_number) lower(author_login) AS login, "
            "created_at_remote FROM github_issues "
            "WHERE lower(author_login) = ANY(%s::text[]) "
            "AND created_at_remote >= %s AND created_at_remote < %s "
            "ORDER BY repo_full_name, issue_number",
            ([login.lower() for login in logins], start, end),
        )

    async def prs_reviewed_for_others(
        self, logins: Sequence[str], start: datetime, end: datetime
    ) -> dict[str, int]:
        """Distinct other-authored PRs each login submitted a review on in the window."""
        if not logins:
            return {}
        rows = await self._execute(
            "SELECT lower(c.author_login) AS login, "
            "count(DISTINCT (p.repo_full_name, p.pr_number)) AS n "
            "FROM github_pr_comments c JOIN github_prs p ON p.id = c.pr_id "
            "WHERE c.kind = 'review' AND lower(c.author_login) = ANY(%s::text[]) "
            "AND lower(coalesce(p.author_login, '')) <> lower(c.author_login) "
            "AND c.created_at_remote >= %s AND c.created_at_remote < %s GROUP BY 1",
            ([login.lower() for login in logins], start, end),
        )
        return {r["login"]: int(r["n"]) for r in rows}

    # ------------------------------------------------------------------ insights (033)

    async def review_comments(
        self, logins: Sequence[str], start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Eligible review comments on PRs authored by ``logins``, made in the window.

        The objective columns come from the latest question-set version evaluated for the
        comment (v1 rows stay readable; :data:`LATEST_OBJECTIVE_SQL`). ``comment_valid_p``
        is v2-only; the aftermath inputs (thread state, line anchor, facts evidence, later
        commits) feed :func:`neura.github.comment_objective.aftermath_from_row`.

        Eligible = the objective analysis' population: class in
        ``ELIGIBLE_CLASSES`` and not a CI bot. The objective columns are NULL
        when the comment has not been evaluated (no originating session yet,
        or still queued); ``evaluated`` says which. ``unattributed_reason`` is
        the queue's reason (migration 078) for comments with no session.

        ``github_prs`` fans out one row per linked project (and a comment can be
        cached once per PR row), so rows are deduped on ``(repo_full_name,
        pr_number, github_comment_id, kind)``, preferring an evaluated copy.
        """
        if not logins:
            return []
        return await self._execute(
            "SELECT * FROM (SELECT DISTINCT ON (p.repo_full_name, p.pr_number, "
            "c.github_comment_id, c.kind) c.id::text AS comment_id, "
            "left(c.body, 4000) AS body, c.path, c.url, "
            "coalesce(c.created_at_remote, c.created_at) AS ts, "
            "c.author_login AS reviewer_login, f.class, f.rule_id, f.reviewer_kind, "
            "f.addressed, p.repo_full_name, p.pr_number, p.title AS pr_title, "
            "p.url AS pr_url, lower(p.author_login) AS pr_author, "
            "o.comment_id IS NOT NULL AS evaluated, o.preventable_p, o.missing, "
            "o.question_set, o.comment_valid_p, "
            "coalesce(o.originating_session_ids, '{}'::text[]) AS originating_session_ids, "
            "o.link_rule, q.unattributed_reason, "
            "c.is_resolved, c.is_outdated, c.line, c.original_line, f.addressed_evidence, "
            "(lower(coalesce(p.state, '')) IN ('closed', 'merged') "
            "OR p.merged_at_remote IS NOT NULL OR p.closed_at_remote IS NOT NULL) AS pr_final, "
            "(SELECT count(*) FROM github_pr_commits pc "
            "WHERE lower(pc.repo_full_name) = lower(p.repo_full_name) "
            "AND pc.pr_number = p.pr_number "
            "AND pc.committed_at > coalesce(c.created_at_remote, c.created_at)) "
            "AS later_commits "
            "FROM github_pr_comment_facts f "
            "JOIN github_pr_comments c ON c.id = f.comment_id "
            "JOIN github_prs p ON p.id = f.pr_id "
            f"LEFT JOIN LATERAL ({LATEST_OBJECTIVE_SQL}) o ON true "
            "LEFT JOIN github_pr_comment_objective_queue q ON q.comment_id = f.comment_id "
            "WHERE f.class = ANY(%s::text[]) AND f.reviewer_kind <> ALL(%s::text[]) "
            "AND lower(p.author_login) = ANY(%s::text[]) "
            "AND coalesce(c.created_at_remote, c.created_at) >= %s "
            "AND coalesce(c.created_at_remote, c.created_at) < %s "
            "ORDER BY p.repo_full_name, p.pr_number, c.github_comment_id, c.kind, "
            "(o.comment_id IS NOT NULL) DESC, "
            "coalesce(substring(o.question_set FROM '\\.v([0-9]+)$')::int, 0) DESC, "
            "o.evaluated_at DESC NULLS LAST, c.id) d "
            "ORDER BY ts DESC, comment_id DESC",
            (
                sorted(ELIGIBLE_CLASSES),
                sorted(INELIGIBLE_REVIEWER_KINDS),
                [login.lower() for login in logins],
                start,
                end,
            ),
        )

    async def eligible_comment_counts(
        self, logins: Sequence[str], start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Per PR authored by ``logins`` and opened in the window: eligible review comments.

        ``github_prs`` fans out one row per linked project, so rows are grouped
        on ``(repo_full_name, pr_number)`` and comments counted distinct.
        """
        if not logins:
            return []
        return await self._execute(
            "SELECT p.repo_full_name, p.pr_number, min(lower(p.author_login)) AS pr_author, "
            "min(p.created_at_remote) AS created_at, "
            "count(DISTINCT c.github_comment_id) FILTER (WHERE f.class = ANY(%s::text[]) "
            "AND f.reviewer_kind <> ALL(%s::text[])) AS eligible_comments "
            "FROM github_prs p "
            "LEFT JOIN github_pr_comments c ON c.pr_id = p.id "
            "LEFT JOIN github_pr_comment_facts f ON f.comment_id = c.id "
            "WHERE lower(p.author_login) = ANY(%s::text[]) "
            "AND p.created_at_remote >= %s AND p.created_at_remote < %s "
            "GROUP BY 1, 2",
            (
                sorted(ELIGIBLE_CLASSES),
                sorted(INELIGIBLE_REVIEWER_KINDS),
                [login.lower() for login in logins],
                start,
                end,
            ),
        )
