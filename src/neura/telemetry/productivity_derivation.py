"""Derive the productivity fact tables from raw telemetry (project 032).

Reads ``telemetry_sessions`` / ``telemetry_events`` / ``telemetry_fact_events``
and writes the migration-018 tables:

* per session (replace-by-session, one transaction each):
  ``telemetry_fact_productivity_sessions``, ``telemetry_fact_prompts``,
  ``telemetry_fact_agent_questions``;
* per user (replace-by-hour-range): ``telemetry_productivity_hourly``.

The math lives in :mod:`neura.telemetry.productivity`; this module only
moves rows. Every function takes an ``asyncpg`` connection on the
telemetry pool (the same contract as :mod:`neura.telemetry.parallelism`).

Two drivers:

* :func:`run_incremental` — the hourly cron. Sessions whose
  ``last_event_at`` or ``created_at`` falls in the trailing ``lookback``
  window are re-derived whole, then each affected user's hourly rows are
  rebuilt from that session set's first active minute (capped at
  ``max_rebuild_days``) to now.
* :func:`run_backfill` — the operator path (``scripts/backfill_productivity.py``
  / ``POST /api/productivity/refresh?full=true``). Walks every session by
  keyset in batches, then rebuilds hourly rows per user in 30-day chunks.

Payload reads are bounded: sessions are processed in batches, their
``user_message`` rows are streamed through a server-side cursor with the
tool-result rows filtered out in SQL, and each payload is reduced to the
handful of fields the classifier reads before it is kept.

Both drivers take a session-level advisory lock so two cron ticks (or a
tick and a backfill) never interleave writes; the loser returns
``{"status": "locked"}``.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from neura.telemetry.productivity import (
    ASK_TOOL_NAMES,
    HOURLY_INT_METRICS,
    HOURLY_METRICS,
    HourlyPrompt,
    HourlyQuestion,
    HourlySession,
    QuestionFact,
    SessionFacts,
    SessionInput,
    UserLine,
    compact_user_payload,
    compute_user_hourly,
    derive_question,
    derive_session,
    pair_answers,
)

logger = structlog.get_logger(__name__)

LOCK_KEY = "neura.productivity_rollup"
STATE_COMPUTED_THROUGH = "computed_through"
DEFAULT_LOOKBACK_HOURS = 3
DEFAULT_MAX_REBUILD_DAYS = 30
DEFAULT_BATCH_SIZE = 100
# Engaged blocks are cross-session; prompts this far before a rebuild window
# are loaded so a block that started just before the window merges correctly.
HOURLY_CONTEXT = timedelta(days=1)
BACKFILL_CHUNK = timedelta(days=30)

QUESTION_EVENT_TYPES = ("tool_call", "assistant_message", "response_item", "event_msg", "raw_event")
ANSWER_EVENT_TYPES = ("user_message", "tool_result", "response_item", "event_msg", "raw_event")


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else (value or {})


def _dt(epoch: float | None) -> datetime | None:
    return datetime.fromtimestamp(epoch, UTC) if epoch is not None else None


def _floor_hour(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


# ---------------------------------------------------------------- locking


async def try_lock(conn: Any) -> bool:
    return bool(await conn.fetchval("SELECT pg_try_advisory_lock(hashtext($1))", LOCK_KEY))


async def unlock(conn: Any) -> None:
    await conn.execute("SELECT pg_advisory_unlock(hashtext($1))", LOCK_KEY)


# ---------------------------------------------------------------- reads


async def list_changed_sessions(conn: Any, since: datetime) -> list[str]:
    """Sessions with new activity, or first seen (late uploads), since ``since``."""
    rows = await conn.fetch(
        "SELECT id::text AS id FROM telemetry_sessions "
        "WHERE last_event_at >= $1 OR created_at >= $1 ORDER BY id",
        since,
    )
    return [r["id"] for r in rows]


async def list_session_page(
    conn: Any,
    *,
    after_id: str | None,
    limit: int,
    since: datetime | None = None,
    user_ids: Sequence[str] | None = None,
) -> list[str]:
    """Keyset page of session ids for the backfill walk."""
    where = ["($1::uuid IS NULL OR id > $1::uuid)"]
    args: list[Any] = [after_id]
    if since is not None:
        args.append(since)
        where.append(f"last_event_at >= ${len(args)}")
    if user_ids:
        args.append(list(user_ids))
        where.append(f"user_id = ANY(${len(args)}::text[])")
    args.append(limit)
    rows = await conn.fetch(
        f"SELECT id::text AS id FROM telemetry_sessions WHERE {' AND '.join(where)} "
        f"ORDER BY id LIMIT ${len(args)}",
        *args,
    )
    return [r["id"] for r in rows]


async def load_sessions(conn: Any, session_ids: Sequence[str]) -> list[SessionInput]:
    rows = await conn.fetch(
        "SELECT id::text AS id, user_id, tool, kind, originator, cwd, repo_owner, repo_name "
        "FROM telemetry_sessions WHERE id = ANY($1::uuid[])",
        list(session_ids),
    )
    return [SessionInput(**dict(r)) for r in rows]


async def load_user_lines(conn: Any, session_ids: Sequence[str]) -> dict[str, list[UserLine]]:
    """Stream the batch's ``user_message`` rows, compacted, grouped by session.

    Rows whose ``message.content`` starts with a ``tool_result`` block are
    dropped in SQL: :func:`~neura.telemetry.prompt_classifier.extract_user_text`
    would return ``is_tool_result`` for them anyway, and on Claude sessions
    they are most of the ``user_message`` volume.
    """
    out: dict[str, list[UserLine]] = defaultdict(list)
    sql = (
        "SELECT session_id::text AS sid, extract(epoch FROM occurred_at)::float8 AS ts, payload "
        "FROM telemetry_events WHERE session_id = ANY($1::uuid[]) AND type = 'user_message' "
        "AND NOT (jsonb_typeof(payload->'message'->'content') = 'array' "
        "AND payload->'message'->'content'->0->>'type' = 'tool_result')"
    )
    async with conn.transaction():
        async for r in conn.cursor(sql, list(session_ids), prefetch=500):
            compact = compact_user_payload(_json(r["payload"]))
            if compact is not None:
                out[r["sid"]].append(UserLine(ts=float(r["ts"]), payload=compact))
    return out


async def load_active_minutes(conn: Any, session_ids: Sequence[str]) -> dict[str, list[int]]:
    rows = await conn.fetch(
        "SELECT session_id::text AS sid, "
        "array_agg(DISTINCT (floor(extract(epoch FROM occurred_at) / 60))::bigint) AS mins "
        "FROM telemetry_events WHERE session_id = ANY($1::uuid[]) GROUP BY session_id",
        list(session_ids),
    )
    return {r["sid"]: sorted(int(m) for m in (r["mins"] or [])) for r in rows}


@dataclass
class _RawQuestion:
    source_event_id: str
    ts: float
    tool_name: str
    tool_call_id: str | None
    is_sidechain: bool | None
    payload_text: str


async def load_questions(conn: Any, session_ids: Sequence[str]) -> dict[str, list[_RawQuestion]]:
    rows = await conn.fetch(
        "SELECT f.session_id::text AS sid, f.source_event_id::text AS eid, "
        "extract(epoch FROM f.occurred_at)::float8 AS ts, f.tool_name_raw AS tn, "
        "f.tool_call_id AS cid, f.is_sidechain AS sc, e.payload::text AS payload "
        "FROM telemetry_fact_events f JOIN telemetry_events e ON e.id = f.source_event_id "
        "WHERE f.session_id = ANY($1::uuid[]) AND f.tool_name_raw = ANY($2::text[]) "
        "AND f.event_type = ANY($3::text[])",
        list(session_ids),
        list(ASK_TOOL_NAMES),
        list(QUESTION_EVENT_TYPES),
    )
    out: dict[str, list[_RawQuestion]] = defaultdict(list)
    for r in rows:
        out[r["sid"]].append(
            _RawQuestion(
                source_event_id=r["eid"],
                ts=float(r["ts"]),
                tool_name=r["tn"],
                tool_call_id=r["cid"],
                is_sidechain=r["sc"],
                payload_text=r["payload"] or "{}",
            )
        )
    return out


async def load_answer_candidates(
    conn: Any, session_id: str, t0: float, call_ids: Sequence[str]
) -> list[tuple[float, str]]:
    """Events from one minute before the first question on that mention a call id."""
    rows = await conn.fetch(
        "SELECT extract(epoch FROM occurred_at)::float8 AS ts, payload::text AS p "
        "FROM telemetry_events WHERE session_id = $1::uuid "
        "AND occurred_at >= to_timestamp($2) - interval '1 minute' AND type = ANY($3::text[]) "
        "AND EXISTS (SELECT 1 FROM unnest($4::text[]) c WHERE strpos(payload::text, c) > 0) "
        "ORDER BY occurred_at, seq",
        session_id,
        t0,
        list(ANSWER_EVENT_TYPES),
        list(call_ids),
    )
    return [(float(r["ts"]), r["p"]) for r in rows]


async def derive_questions_for_session(
    conn: Any, session_id: str, raw: Sequence[_RawQuestion]
) -> list[QuestionFact]:
    call_ids = [q.tool_call_id for q in raw if q.tool_call_id]
    answers: dict[str, tuple[float, str]] = {}
    if call_ids:
        t0 = min(q.ts for q in raw)
        candidates = await load_answer_candidates(conn, session_id, t0, call_ids)
        answers = pair_answers(call_ids, candidates)
    facts = []
    for q in raw:
        # Re-serialise so the call text matches the report's json.dumps form.
        call = json.dumps(_json(q.payload_text))
        facts.append(
            derive_question(
                source_event_id=q.source_event_id,
                ts=q.ts,
                tool_name=q.tool_name,
                tool_call_id=q.tool_call_id,
                is_sidechain=q.is_sidechain,
                call_payload=call,
                answer=answers.get(q.tool_call_id) if q.tool_call_id else None,
            )
        )
    return facts


# ---------------------------------------------------------------- writes


async def write_session_facts(
    conn: Any, facts: SessionFacts, questions: Sequence[QuestionFact]
) -> None:
    """Replace one session's derived rows atomically."""
    s = facts.session
    prompts = facts.prompts
    async with conn.transaction():
        await conn.execute("DELETE FROM telemetry_fact_prompts WHERE session_id = $1::uuid", s.id)
        await conn.execute(
            "DELETE FROM telemetry_fact_agent_questions WHERE session_id = $1::uuid", s.id
        )
        await conn.execute(
            """
            INSERT INTO telemetry_fact_productivity_sessions (
                session_id, user_id, tool, session_class, originator, repo_owner, repo_name,
                repo_label, first_active_at, last_active_at, active_minutes, active_minute_list,
                human_prompts, prompt_chars, first_prompt_at, computed_at
            ) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, now())
            ON CONFLICT (session_id) DO UPDATE SET
                user_id = EXCLUDED.user_id, tool = EXCLUDED.tool,
                session_class = EXCLUDED.session_class, originator = EXCLUDED.originator,
                repo_owner = EXCLUDED.repo_owner, repo_name = EXCLUDED.repo_name,
                repo_label = EXCLUDED.repo_label, first_active_at = EXCLUDED.first_active_at,
                last_active_at = EXCLUDED.last_active_at,
                active_minutes = EXCLUDED.active_minutes,
                active_minute_list = EXCLUDED.active_minute_list,
                human_prompts = EXCLUDED.human_prompts, prompt_chars = EXCLUDED.prompt_chars,
                first_prompt_at = EXCLUDED.first_prompt_at, computed_at = now()
            """,
            s.id,
            s.user_id,
            s.tool,
            facts.session_class,
            s.originator,
            s.repo_owner,
            s.repo_name,
            facts.repo_label,
            _dt(facts.first_active_ts),
            _dt(facts.last_active_ts),
            len(facts.active_minutes),
            facts.active_minutes,
            len(prompts),
            sum(p.chars for p in prompts),
            _dt(prompts[0].ts) if prompts else None,
        )
        if prompts:
            await conn.executemany(
                """
                INSERT INTO telemetry_fact_prompts (
                    session_id, prompt_index, user_id, occurred_at, tool, repo_owner, repo_name,
                    repo_label, kind, chars, words, length_bucket, agent_run_sec,
                    human_wait_sec, preview
                ) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)
                """,
                [
                    (
                        s.id,
                        p.prompt_index,
                        s.user_id,
                        _dt(p.ts),
                        s.tool,
                        s.repo_owner,
                        s.repo_name,
                        facts.repo_label,
                        p.kind,
                        p.chars,
                        p.words,
                        p.length_bucket,
                        p.agent_run_sec,
                        p.human_wait_sec,
                        p.preview,
                    )
                    for p in prompts
                ],
            )
        if questions:
            await conn.executemany(
                """
                INSERT INTO telemetry_fact_agent_questions (
                    session_id, source_event_id, user_id, occurred_at, tool, tool_name,
                    tool_call_id, is_plan_approval, in_subagent, session_class, repo_label,
                    questions, options, answered, answered_at, answer_latency_sec, rejected,
                    answer_chars, picked_first_option, custom_answer, question_preview,
                    answer_preview
                ) VALUES ($1::uuid, $2::uuid, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13,
                          $14, $15, $16, $17, $18, $19, $20, $21, $22)
                ON CONFLICT (session_id, source_event_id) DO NOTHING
                """,
                [
                    (
                        s.id,
                        q.source_event_id,
                        s.user_id,
                        _dt(q.ts),
                        s.tool,
                        q.tool_name,
                        q.tool_call_id,
                        q.is_plan_approval,
                        q.in_subagent,
                        facts.session_class,
                        facts.repo_label,
                        q.questions,
                        q.options,
                        q.answered,
                        _dt(q.answered_ts),
                        q.answer_latency_sec,
                        q.rejected,
                        q.answer_chars,
                        q.picked_first_option,
                        q.custom_answer,
                        q.question_preview,
                        q.answer_preview,
                    )
                    for q in questions
                ],
            )


@dataclass
class BatchResult:
    sessions: int = 0
    prompts: int = 0
    questions: int = 0
    errors: int = 0
    # user_id -> (earliest, latest) active epoch second across derived sessions
    user_spans: dict[str, tuple[float, float]] = field(default_factory=dict)

    def merge(self, other: BatchResult) -> None:
        self.sessions += other.sessions
        self.prompts += other.prompts
        self.questions += other.questions
        self.errors += other.errors
        for uid, (lo, hi) in other.user_spans.items():
            cur = self.user_spans.get(uid)
            self.user_spans[uid] = (min(lo, cur[0]), max(hi, cur[1])) if cur else (lo, hi)


async def derive_session_batch(conn: Any, session_ids: Sequence[str]) -> BatchResult:
    """Derive and write facts for a batch of sessions."""
    result = BatchResult()
    if not session_ids:
        return result
    sessions = await load_sessions(conn, session_ids)
    lines = await load_user_lines(conn, session_ids)
    minutes = await load_active_minutes(conn, session_ids)
    raw_questions = await load_questions(conn, session_ids)
    for s in sessions:
        try:
            facts = derive_session(s, lines.get(s.id, ()), minutes.get(s.id, ()))
            questions = (
                await derive_questions_for_session(conn, s.id, raw_questions[s.id])
                if raw_questions.get(s.id)
                else []
            )
            await write_session_facts(conn, facts, questions)
        except Exception:
            result.errors += 1
            logger.warning("productivity.derive_session_failed", session_id=s.id, exc_info=True)
            continue
        result.sessions += 1
        result.prompts += len(facts.prompts)
        result.questions += len(questions)
        stamps = [t for t in (facts.first_active_ts, facts.last_active_ts) if t is not None]
        stamps += [p.ts for p in facts.prompts] + [q.ts for q in questions]
        if stamps:
            result.merge(BatchResult(user_spans={s.user_id: (min(stamps), max(stamps))}))
    return result


# ---------------------------------------------------------------- hourly


async def rebuild_user_hourly(conn: Any, user_id: str, start: datetime, end: datetime) -> int:
    """Recompute ``telemetry_productivity_hourly`` for ``user_id`` in ``[start, end)``.

    ``start`` / ``end`` are floored to the hour. Returns rows written.
    """
    start, end = _floor_hour(start), _floor_hour(end)
    if end <= start:
        return 0
    load_from = start - HOURLY_CONTEXT
    s_rows = await conn.fetch(
        "SELECT session_id::text AS sid, session_class, active_minute_list "
        "FROM telemetry_fact_productivity_sessions "
        "WHERE user_id = $1 AND last_active_at >= $2 AND first_active_at < $3",
        user_id,
        start,
        end,
    )
    p_rows = await conn.fetch(
        "SELECT session_id::text AS sid, extract(epoch FROM occurred_at)::float8 AS ts, kind, "
        "chars, words, agent_run_sec, human_wait_sec, prompt_index "
        "FROM telemetry_fact_prompts WHERE user_id = $1 AND occurred_at >= $2 AND occurred_at < $3",
        user_id,
        load_from,
        end,
    )
    q_rows = await conn.fetch(
        "SELECT extract(epoch FROM occurred_at)::float8 AS ts, answered, answer_latency_sec "
        "FROM telemetry_fact_agent_questions "
        "WHERE user_id = $1 AND occurred_at >= $2 AND occurred_at < $3",
        user_id,
        start,
        end,
    )
    hourly = compute_user_hourly(
        [
            HourlySession(r["sid"], r["session_class"], r["active_minute_list"] or [])
            for r in s_rows
        ],
        [
            HourlyPrompt(
                session_id=r["sid"],
                ts=float(r["ts"]),
                kind=r["kind"],
                chars=int(r["chars"]),
                words=int(r["words"]),
                agent_run_sec=float(r["agent_run_sec"]),
                human_wait_sec=(
                    float(r["human_wait_sec"]) if r["human_wait_sec"] is not None else None
                ),
                prompt_index=int(r["prompt_index"]),
            )
            for r in p_rows
        ],
        [
            HourlyQuestion(float(r["ts"]), bool(r["answered"]), r["answer_latency_sec"])
            for r in q_rows
        ],
    )
    rows = [
        (user_id, hk, *[_cast(m, vals[m]) for m in HOURLY_METRICS])
        for hk, vals in sorted(hourly.items())
        if start <= hk < end and any(vals.values())
    ]
    cols = ", ".join(HOURLY_METRICS)
    placeholders = ", ".join(f"${i}" for i in range(3, 3 + len(HOURLY_METRICS)))
    async with conn.transaction():
        await conn.execute(
            "DELETE FROM telemetry_productivity_hourly WHERE user_id = $1 AND hour >= $2 "
            "AND hour < $3",
            user_id,
            start,
            end,
        )
        if rows:
            await conn.executemany(
                f"INSERT INTO telemetry_productivity_hourly (user_id, hour, {cols}) "
                f"VALUES ($1, $2, {placeholders})",
                rows,
            )
    return len(rows)


def _cast(metric: str, value: float) -> float | int:
    return int(round(value)) if metric in HOURLY_INT_METRICS else float(value)


async def set_computed_through(conn: Any, at: datetime, details: dict[str, Any]) -> None:
    await conn.execute(
        "INSERT INTO telemetry_productivity_state (key, value_at, details, updated_at) "
        "VALUES ($1, $2, $3::jsonb, now()) ON CONFLICT (key) DO UPDATE SET "
        "value_at = EXCLUDED.value_at, details = EXCLUDED.details, updated_at = now()",
        STATE_COMPUTED_THROUGH,
        at,
        json.dumps(details, default=str),
    )


# ---------------------------------------------------------------- drivers


def _chunks(items: Sequence[str], size: int) -> Iterable[Sequence[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


async def run_incremental(
    conn: Any,
    *,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    max_rebuild_days: int = DEFAULT_MAX_REBUILD_DAYS,
    batch_size: int = DEFAULT_BATCH_SIZE,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Re-derive recently touched sessions and rebuild their users' hourly rows."""
    now = now or datetime.now(UTC)
    if not await try_lock(conn):
        return {"status": "locked"}
    try:
        changed = await list_changed_sessions(conn, now - timedelta(hours=lookback_hours))
        total = BatchResult()
        for chunk in _chunks(changed, batch_size):
            total.merge(await derive_session_batch(conn, chunk))
        floor = now - timedelta(days=max_rebuild_days)
        hourly_rows = 0
        for user_id, (lo, _hi) in total.user_spans.items():
            start = max(datetime.fromtimestamp(lo, UTC), floor)
            hourly_rows += await rebuild_user_hourly(
                conn, user_id, start, _floor_hour(now) + timedelta(hours=1)
            )
        stats = {
            "status": "completed",
            "sessions": total.sessions,
            "prompts": total.prompts,
            "questions": total.questions,
            "users": len(total.user_spans),
            "hourly_rows": hourly_rows,
            "errors": total.errors,
            "lookback_hours": lookback_hours,
        }
        # Stamped even when some sessions failed (they are counted in the
        # details): one permanently broken session must not freeze freshness.
        await set_computed_through(conn, now, stats)
        logger.info("productivity.incremental.done", **stats)
        return stats
    finally:
        await unlock(conn)


async def run_backfill(
    conn: Any,
    *,
    since: datetime | None = None,
    user_ids: Sequence[str] | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    now: datetime | None = None,
    progress: Any = None,
) -> dict[str, Any]:
    """Re-derive every session (optionally filtered), then rebuild hourly rows."""
    now = now or datetime.now(UTC)
    if not await try_lock(conn):
        return {"status": "locked"}
    try:
        total = BatchResult()
        after: str | None = None
        while True:
            page = await list_session_page(
                conn, after_id=after, limit=batch_size, since=since, user_ids=user_ids
            )
            if not page:
                break
            total.merge(await derive_session_batch(conn, page))
            after = page[-1]
            if progress is not None:
                progress(total)
        hourly_rows = 0
        end = _floor_hour(now) + timedelta(hours=1)
        for user_id, (lo, _hi) in total.user_spans.items():
            cursor = _floor_hour(datetime.fromtimestamp(lo, UTC))
            if since is not None:
                cursor = max(cursor, _floor_hour(since))
            while cursor < end:
                nxt = min(cursor + BACKFILL_CHUNK, end)
                hourly_rows += await rebuild_user_hourly(conn, user_id, cursor, nxt)
                cursor = nxt
        stats = {
            "status": "completed",
            "sessions": total.sessions,
            "prompts": total.prompts,
            "questions": total.questions,
            "users": len(total.user_spans),
            "hourly_rows": hourly_rows,
            "errors": total.errors,
            "mode": "backfill",
        }
        if since is None and not user_ids:
            await set_computed_through(conn, now, stats)
        logger.info("productivity.backfill.done", **stats)
        return stats
    finally:
        await unlock(conn)
