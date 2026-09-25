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

* :func:`run_incremental` — the hourly cron. Selects sessions by *ingest*
  time, not event time: every session with a ``telemetry_events`` row whose
  ``ingested_at`` is past the stored watermark (``computed_through`` minus
  :data:`WATERMARK_MARGIN`, or the trailing ``lookback`` if that reaches
  further back). A daemon that catches up days later uploads events whose
  ``occurred_at`` is old but whose ``ingested_at`` is new, so they are still
  picked up; so is everything ingested while the cron was down. The
  watermark only advances to the database clock read *before* the scan, so
  it never claims rows the run did not look at. Each affected user's hourly
  rows are then rebuilt over the span the re-derived sessions cover — old
  and new facts, widened by the engaged-block reach.
* :func:`run_backfill` — the operator path (``scripts/backfill_productivity.py``
  / ``POST /api/productivity/refresh?full=true``). Walks every session by
  keyset in batches, then rebuilds hourly rows per user in 30-day chunks.
  An unfiltered backfill persists its keyset cursor in
  ``telemetry_productivity_state`` after every step, so a run cancelled by a
  job timeout or a deploy resumes where it stopped instead of restarting.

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
    ENGAGED_GAP_SEC,
    ENGAGED_TAIL_SEC,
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
# ``started_at`` values at or before this are the daemon's epoch-0 placeholder.
_REAL_START = "timestamptz '1970-01-02'"
# Main-conversation transcripts are ``<uuid>.jsonl``; subagents use a hex agent id.
_UUID_RE = "'^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'"
STATE_COMPUTED_THROUGH = "computed_through"
STATE_BACKFILL_CURSOR = "backfill_cursor"
DEFAULT_LOOKBACK_HOURS = 3
DEFAULT_BATCH_SIZE = 100
# ``ingested_at`` defaults to the inserting transaction's start time, so a
# row can commit a little after a later-stamped row was already visible.
# Re-scanning this much before the watermark catches those stragglers.
WATERMARK_MARGIN = timedelta(minutes=15)
# Engaged blocks are cross-session; prompts this far either side of a rebuild
# window are loaded so a block crossing a window edge merges correctly.
HOURLY_CONTEXT = timedelta(days=1)
# Adding or removing one prompt at ``t`` can only change engaged minutes in
# ``[t - gap, t + gap + tail]`` (it joins / splits the blocks around it).
ENGAGED_REACH_SEC = ENGAGED_GAP_SEC + ENGAGED_TAIL_SEC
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


async def db_now(conn: Any) -> datetime:
    """The database clock (``ingested_at`` is stamped by it, not by us)."""
    return await conn.fetchval("SELECT clock_timestamp()")


async def list_changed_sessions(conn: Any, since: datetime, until: datetime) -> list[str]:
    """Sessions with events *ingested* in ``[since, until)``, or created then.

    Keyed on ``telemetry_events.ingested_at`` (``ix_telemetry_events_ingested_at``,
    migration 014) so late uploads of old events are found; ``occurred_at`` /
    ``last_event_at`` would miss them.
    """
    rows = await conn.fetch(
        "SELECT DISTINCT session_id::text AS id FROM telemetry_events "
        "WHERE ingested_at >= $1 AND ingested_at < $2 "
        "UNION SELECT id::text FROM telemetry_sessions "
        "WHERE created_at >= $1 AND created_at < $2 ORDER BY 1",
        since,
        until,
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


async def load_copied_event_ids(conn: Any, session_ids: Sequence[str]) -> list[str]:
    """Events of the batch that are verbatim copies of another session's lines.

    Forking, branching or resuming-as-new a Claude Code conversation writes a
    new transcript file whose first lines are the parent's, copied verbatim
    with the same ``uuid`` and ``timestamp``. The daemon uploads it as its
    own session, so without this filter every copied human prompt, agent
    question and active minute would be counted in both sessions.

    Two copy shapes exist in prod:

    * the copy keeps the parent's ``sessionId`` (``/branch``-style forks), and
    * the copy's ``sessionId`` is rewritten to the new session's own id
      (``--resume … --fork-session``-style), so it looks native.

    The proof is the same for both: another session ``T`` of the same user
    and tool holds an event with the same payload ``uuid`` at the same
    ``occurred_at``. Exactly one holder of a shared line keeps it, ranked by

    1. whose copy of the line carries its own ``external_session_id`` as
       ``sessionId`` (the file the line was written in), then
    2. the earliest ``telemetry_sessions.created_at``, then ``id``.

    So an original always keeps its lines, and among lookalike copies the
    first-uploaded one does. Within a session that lost at least one line to
    ``T``, lines without a ``uuid`` (queue / snapshot bookkeeping) stamped
    with ``T``'s ``sessionId`` are copies too.

    Only UUID-named sessions take part, on both sides. Subagent transcripts
    are named by their 17-hex ``agentId``, carry the parent's ``sessionId``
    and have their own ``uuid``s; including them would read every parent's
    events for nothing. Peers are found by time overlap on
    ``telemetry_sessions`` and their events are read per peer through the
    ``(session_id, seq)`` index; payloads are only unpacked for rows whose
    ``occurred_at`` matches a batch line (prod: 500-session batch 2 s).

    Codex rollouts and Grok transcripts carry no per-line ``uuid``, so no copy
    can be proven for them and they are left alone.
    """
    if not session_ids:
        return []
    rows = await conn.fetch(
        """
        WITH b AS (
            SELECT id, user_id, tool, external_session_id AS ext, created_at FROM telemetry_sessions
            WHERE id = ANY($1::uuid[]) AND tool = 'claude'
              AND external_session_id ~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
        ), cand AS MATERIALIZED (
            SELECT e.id, b.id AS sid, b.user_id, b.tool, b.ext, b.created_at, e.occurred_at,
                   e.payload->>'uuid' AS line_uuid, e.payload->>'sessionId' AS psid
            FROM b JOIN telemetry_events e ON e.session_id = b.id
        ), span AS (
            SELECT sid, user_id, tool, min(occurred_at) AS lo, max(occurred_at) AS hi
            FROM cand WHERE line_uuid IS NOT NULL GROUP BY 1, 2, 3
        ), peers AS MATERIALIZED (
            SELECT sp.sid, t.id AS tid, t.external_session_id AS text, t.created_at AS tcreated
            FROM span sp JOIN telemetry_sessions t ON t.user_id = sp.user_id AND t.tool = sp.tool
                AND t.id <> sp.sid AND t.last_event_at >= sp.lo AND t.started_at <= sp.hi
                AND t.external_session_id ~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
        ), px AS MATERIALIZED (
            -- LATERAL keeps this on the (session_id, seq) index, one peer at a time.
            SELECT x.tid, x.occurred_at, x.line_uuid, x.psid
            FROM (SELECT DISTINCT tid FROM peers) pt
            CROSS JOIN LATERAL (
                SELECT e.session_id AS tid, e.occurred_at,
                       e.payload->>'uuid' AS line_uuid, e.payload->>'sessionId' AS psid
                FROM telemetry_events e
                WHERE e.session_id = pt.tid
                  AND e.occurred_at IN (SELECT occurred_at FROM cand WHERE line_uuid IS NOT NULL)
            ) x
        ), lost AS MATERIALIZED (
            SELECT c.id, c.sid, pe.tid, pe.text
            FROM px p
            JOIN peers pe ON pe.tid = p.tid
            JOIN cand c ON c.sid = pe.sid AND c.occurred_at = p.occurred_at
                AND c.line_uuid = p.line_uuid
            WHERE (c.psid IS DISTINCT FROM c.ext AND p.psid IS NOT DISTINCT FROM pe.text)
               OR ((c.psid IS NOT DISTINCT FROM c.ext) = (p.psid IS NOT DISTINCT FROM pe.text)
                   AND (pe.tcreated, pe.tid) < (c.created_at, c.sid))
        )
        SELECT id::text AS id FROM lost
        UNION
        SELECT c.id::text AS id FROM cand c
        JOIN (SELECT DISTINCT sid, text FROM lost) o ON o.sid = c.sid
        WHERE c.line_uuid IS NULL AND c.psid = o.text
        """,
        list(session_ids),
    )
    return [r["id"] for r in rows]


async def list_fork_candidates(
    conn: Any, session_ids: Sequence[str], *, created_since: datetime | None = None
) -> list[str]:
    """Claude sessions whose copy ranking may change because of ``session_ids``.

    When a session arrives, an existing peer that shares lines with it may
    lose them (the newcomer is the original, or the peer was derived before
    the newcomer existed). Re-deriving the time-overlapping UUID-named peers
    of *newly created* sessions (``created_at >= created_since``) fixes that;
    old sessions only gain their own new lines, which cannot change who owns
    an earlier shared line. Epoch-0 placeholder spans are skipped (they
    overlap everything); the one-off ``--forked-only`` run covers those.
    Only a candidate list: the copy test is :func:`load_copied_event_ids`.
    """
    if not session_ids:
        return []
    rows = await conn.fetch(
        "SELECT DISTINCT t.id::text AS id FROM telemetry_sessions s "
        "JOIN telemetry_sessions t ON t.user_id = s.user_id AND t.tool = s.tool "
        "AND t.id <> s.id AND t.last_event_at >= s.started_at AND t.started_at <= s.last_event_at "
        f"AND t.external_session_id ~* {_UUID_RE} "
        "WHERE s.id = ANY($1::uuid[]) AND s.tool = 'claude' AND NOT (t.id = ANY($1::uuid[])) "
        f"AND s.external_session_id ~* {_UUID_RE} AND s.started_at > {_REAL_START} "
        "AND ($2::timestamptz IS NULL OR s.created_at >= $2) "
        "ORDER BY 1",
        list(session_ids),
        created_since,
    )
    return [r["id"] for r in rows]


async def load_user_lines(
    conn: Any, session_ids: Sequence[str], exclude: Sequence[str] = ()
) -> dict[str, list[UserLine]]:
    """Stream the batch's ``user_message`` rows, compacted, grouped by session.

    Rows whose ``message.content`` starts with a ``tool_result`` block are
    dropped in SQL: :func:`~neura.telemetry.prompt_classifier.extract_user_text`
    would return ``is_tool_result`` for them anyway, and on Claude sessions
    they are most of the ``user_message`` volume.

    The predicate is ``IS NOT TRUE``, not ``NOT``: Codex (``payload.message``
    is a string) and Grok (top-level ``content``) have no
    ``message.content``, the test is NULL for them, and ``NOT NULL`` would
    drop every one of their prompts.
    """
    out: dict[str, list[UserLine]] = defaultdict(list)
    sql = (
        "SELECT session_id::text AS sid, extract(epoch FROM occurred_at)::float8 AS ts, payload "
        "FROM telemetry_events WHERE session_id = ANY($1::uuid[]) AND type = 'user_message' "
        "AND (jsonb_typeof(payload->'message'->'content') = 'array' "
        "AND payload->'message'->'content'->0->>'type' = 'tool_result') IS NOT TRUE "
        "AND NOT (id = ANY($2::uuid[]))"
    )
    async with conn.transaction():
        async for r in conn.cursor(sql, list(session_ids), list(exclude), prefetch=500):
            compact = compact_user_payload(_json(r["payload"]))
            if compact is not None:
                out[r["sid"]].append(UserLine(ts=float(r["ts"]), payload=compact))
    return out


async def load_active_minutes(
    conn: Any, session_ids: Sequence[str], exclude: Sequence[str] = ()
) -> dict[str, list[int]]:
    rows = await conn.fetch(
        "SELECT session_id::text AS sid, "
        "array_agg(DISTINCT (floor(extract(epoch FROM occurred_at) / 60))::bigint) AS mins "
        "FROM telemetry_events WHERE session_id = ANY($1::uuid[]) "
        "AND NOT (id = ANY($2::uuid[])) GROUP BY session_id",
        list(session_ids),
        list(exclude),
    )
    return {r["sid"]: sorted(int(m) for m in (r["mins"] or [])) for r in rows}


async def load_previous_spans(
    conn: Any, session_ids: Sequence[str]
) -> dict[str, tuple[str, float, float]]:
    """``session_id -> (user_id, lo, hi)`` of the facts currently stored.

    Read before a session is re-derived so the hourly rebuild also covers
    what the old facts contributed: the previous owner's hours when the
    session's ``user_id`` changed, and the old time span when it moved.
    """
    rows = await conn.fetch(
        "SELECT s.session_id::text AS sid, s.user_id, "
        "extract(epoch FROM least(s.first_active_at, p.lo, q.lo))::float8 AS lo, "
        "extract(epoch FROM greatest(s.last_active_at, p.hi, q.hi))::float8 AS hi "
        "FROM telemetry_fact_productivity_sessions s "
        "LEFT JOIN LATERAL (SELECT min(occurred_at) AS lo, max(occurred_at) AS hi "
        "  FROM telemetry_fact_prompts WHERE session_id = s.session_id) p ON true "
        "LEFT JOIN LATERAL (SELECT min(occurred_at) AS lo, max(occurred_at) AS hi "
        "  FROM telemetry_fact_agent_questions WHERE session_id = s.session_id) q ON true "
        "WHERE s.session_id = ANY($1::uuid[])",
        list(session_ids),
    )
    return {
        r["sid"]: (r["user_id"], float(r["lo"]), float(r["hi"]))
        for r in rows
        if r["lo"] is not None and r["hi"] is not None
    }


@dataclass
class _RawQuestion:
    source_event_id: str
    ts: float
    tool_name: str
    tool_call_id: str | None
    is_sidechain: bool | None
    payload_text: str


async def load_questions(
    conn: Any, session_ids: Sequence[str], exclude: Sequence[str] = ()
) -> dict[str, list[_RawQuestion]]:
    rows = await conn.fetch(
        "SELECT f.session_id::text AS sid, f.source_event_id::text AS eid, "
        "extract(epoch FROM f.occurred_at)::float8 AS ts, f.tool_name_raw AS tn, "
        "f.tool_call_id AS cid, f.is_sidechain AS sc, e.payload::text AS payload "
        "FROM telemetry_fact_events f JOIN telemetry_events e ON e.id = f.source_event_id "
        "WHERE f.session_id = ANY($1::uuid[]) AND f.tool_name_raw = ANY($2::text[]) "
        "AND f.event_type = ANY($3::text[]) AND NOT (f.source_event_id = ANY($4::uuid[]))",
        list(session_ids),
        list(ASK_TOOL_NAMES),
        list(QUESTION_EVENT_TYPES),
        list(exclude),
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
    copied_lines: int = 0
    # user_id -> (earliest, latest) active epoch second across derived sessions
    user_spans: dict[str, tuple[float, float]] = field(default_factory=dict)

    def merge(self, other: BatchResult) -> None:
        self.sessions += other.sessions
        self.prompts += other.prompts
        self.questions += other.questions
        self.errors += other.errors
        self.copied_lines += other.copied_lines
        for uid, (lo, hi) in other.user_spans.items():
            cur = self.user_spans.get(uid)
            self.user_spans[uid] = (min(lo, cur[0]), max(hi, cur[1])) if cur else (lo, hi)


async def derive_session_batch(conn: Any, session_ids: Sequence[str]) -> BatchResult:
    """Derive and write facts for a batch of sessions."""
    result = BatchResult()
    if not session_ids:
        return result
    sessions = await load_sessions(conn, session_ids)
    previous = await load_previous_spans(conn, session_ids)
    # Lines a forked / branched transcript copied from another session belong
    # to that session; dropping them here keeps prompts, questions and agent
    # minutes from being counted twice.
    copied = await load_copied_event_ids(conn, session_ids)
    lines = await load_user_lines(conn, session_ids, copied)
    minutes = await load_active_minutes(conn, session_ids, copied)
    raw_questions = await load_questions(conn, session_ids, copied)
    result.copied_lines = len(copied)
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
        old = previous.get(s.id)
        if old is not None:
            old_user, old_lo, old_hi = old
            if old_user == s.user_id:
                stamps += [old_lo, old_hi]
            else:
                # The session moved to another user: the old owner's hourly
                # rows still count it until they are rebuilt.
                result.merge(BatchResult(user_spans={old_user: (old_lo, old_hi)}))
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
    load_from, load_to = start - HOURLY_CONTEXT, end + HOURLY_CONTEXT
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
        load_to,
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
    """Advance the ingest watermark; it never moves backwards."""
    await conn.execute(
        "INSERT INTO telemetry_productivity_state (key, value_at, details, updated_at) "
        "VALUES ($1, $2, $3::jsonb, now()) ON CONFLICT (key) DO UPDATE SET "
        "value_at = GREATEST(telemetry_productivity_state.value_at, EXCLUDED.value_at), "
        "details = EXCLUDED.details, updated_at = now()",
        STATE_COMPUTED_THROUGH,
        at,
        json.dumps(details, default=str),
    )


async def get_state(conn: Any, key: str) -> tuple[datetime | None, dict[str, Any]] | None:
    row = await conn.fetchrow(
        "SELECT value_at, details FROM telemetry_productivity_state WHERE key = $1", key
    )
    if row is None:
        return None
    return row["value_at"], _json(row["details"])


async def put_state(conn: Any, key: str, at: datetime | None, details: dict[str, Any]) -> None:
    await conn.execute(
        "INSERT INTO telemetry_productivity_state (key, value_at, details, updated_at) "
        "VALUES ($1, $2, $3::jsonb, now()) ON CONFLICT (key) DO UPDATE SET "
        "value_at = EXCLUDED.value_at, details = EXCLUDED.details, updated_at = now()",
        key,
        at,
        json.dumps(details, default=str),
    )


async def delete_state(conn: Any, key: str) -> None:
    await conn.execute("DELETE FROM telemetry_productivity_state WHERE key = $1", key)


# ---------------------------------------------------------------- drivers


def _chunks(items: Sequence[str], size: int) -> Iterable[Sequence[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


async def _rebuild_span(conn: Any, user_id: str, lo: float, hi: float) -> int:
    """Rebuild ``user_id``'s hourly rows over every hour ``[lo, hi]`` can affect."""
    start = _floor_hour(datetime.fromtimestamp(lo - ENGAGED_REACH_SEC, UTC))
    end = _floor_hour(datetime.fromtimestamp(hi + ENGAGED_REACH_SEC, UTC)) + timedelta(hours=1)
    rows = 0
    while start < end:
        nxt = min(start + BACKFILL_CHUNK, end)
        rows += await rebuild_user_hourly(conn, user_id, start, nxt)
        start = nxt
    return rows


async def run_incremental(
    conn: Any,
    *,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> dict[str, Any]:
    """Re-derive sessions with newly ingested events; rebuild their users' hours.

    The scan covers ``ingested_at`` in ``[since, until)``: ``until`` is the
    database clock read first, ``since`` is the stored watermark minus
    :data:`WATERMARK_MARGIN` (or ``until - lookback_hours`` when that is
    earlier, or no watermark exists yet). ``computed_through`` then advances
    to ``until`` — exactly what was scanned.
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
        # A fork derived before its original was uploaded could not prove its
        # copies; re-derive it now that the original has arrived.
        forks: set[str] = set()
        for chunk in _chunks(changed, batch_size):
            forks.update(await list_fork_candidates(conn, chunk, created_since=since))
        changed = sorted(set(changed) | forks)
        total = BatchResult()
        for chunk in _chunks(changed, batch_size):
            total.merge(await derive_session_batch(conn, chunk))
        hourly_rows = 0
        for user_id, (lo, hi) in total.user_spans.items():
            hourly_rows += await _rebuild_span(conn, user_id, lo, hi)
        stats = {
            "status": "completed",
            "sessions": total.sessions,
            "prompts": total.prompts,
            "questions": total.questions,
            "users": len(total.user_spans),
            "hourly_rows": hourly_rows,
            "errors": total.errors,
            "copied_lines": total.copied_lines,
            "lookback_hours": lookback_hours,
            "scanned_from": since.isoformat(),
        }
        # Stamped even when some sessions failed (they are counted in the
        # details): one permanently broken session must not freeze freshness.
        await set_computed_through(conn, until, stats)
        logger.info("productivity.incremental.done", **stats)
        return stats
    finally:
        await unlock(conn)


async def list_forked_session_groups(conn: Any) -> list[str]:
    """Claude sessions that may contain (or own) copied lines, for the one-off repair.

    The union of

    * sessions whose stored prompt facts duplicate another session's (same
      user, ``occurred_at`` and preview) — every fork that double-counted a
      prompt shows up here, whatever its ``started_at``; and
    * sessions sharing their ``started_at`` with a sibling (forks whose
      copies were not prompts, e.g. only agent minutes), epoch-0 included.

    Read from derived facts and ``telemetry_sessions`` only.
    :func:`run_rederive_forks` re-derives exactly these.
    """
    rows = await conn.fetch(
        "SELECT p.session_id::text AS id FROM telemetry_fact_prompts p "
        "WHERE EXISTS (SELECT 1 FROM telemetry_fact_prompts q WHERE q.user_id = p.user_id "
        "AND q.occurred_at = p.occurred_at AND q.preview = p.preview "
        "AND q.session_id <> p.session_id) "
        "UNION "
        "SELECT id::text FROM telemetry_sessions s WHERE tool = 'claude' "
        "AND started_at IS NOT NULL AND EXISTS (SELECT 1 FROM telemetry_sessions f "
        "WHERE f.user_id = s.user_id AND f.tool = s.tool AND f.started_at = s.started_at "
        "AND f.id <> s.id) ORDER BY 1"
    )
    return [r["id"] for r in rows]


async def run_rederive_forks(conn: Any, *, batch_size: int = DEFAULT_BATCH_SIZE) -> dict[str, Any]:
    """Re-derive only forked / branched Claude sessions and rebuild their users' hours.

    The narrow rollout path for the forked-transcript dedup: instead of a
    full backfill, re-derive every session that shares its ``started_at``
    with a sibling (forks and their originals), then rebuild hourly rows
    over the spans their old and new facts cover. Does not move the
    incremental watermark.
    """
    if not await try_lock(conn):
        return {"status": "locked"}
    try:
        ids = await list_forked_session_groups(conn)
        total = BatchResult()
        for chunk in _chunks(ids, batch_size):
            total.merge(await derive_session_batch(conn, chunk))
        hourly_rows = 0
        for user_id, (lo, hi) in sorted(total.user_spans.items()):
            hourly_rows += await _rebuild_span(conn, user_id, lo, hi)
        stats = {
            "status": "completed",
            "mode": "forked_only",
            "sessions": total.sessions,
            "prompts": total.prompts,
            "questions": total.questions,
            "copied_lines": total.copied_lines,
            "users": len(total.user_spans),
            "hourly_rows": hourly_rows,
            "errors": total.errors,
        }
        logger.info("productivity.rederive_forks.done", **stats)
        return stats
    finally:
        await unlock(conn)


def _spans_to_json(spans: dict[str, tuple[float, float]]) -> dict[str, list[float]]:
    return {uid: [lo, hi] for uid, (lo, hi) in spans.items()}


def _spans_from_json(raw: Any) -> dict[str, tuple[float, float]]:
    return {uid: (float(v[0]), float(v[1])) for uid, v in (raw or {}).items()}


async def run_backfill(
    conn: Any,
    *,
    since: datetime | None = None,
    user_ids: Sequence[str] | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    now: datetime | None = None,
    progress: Any = None,
    restart: bool = False,
) -> dict[str, Any]:
    """Re-derive every session (optionally filtered), then rebuild hourly rows.

    An unfiltered run is resumable: its keyset cursor, the user spans seen so
    far and the users whose hourly rows are done are saved under
    ``backfill_cursor`` after every step, and the next unfiltered run picks
    them up (``restart=True`` discards them). The row is deleted on success,
    and ``computed_through`` advances to the clock read when the walk began.
    """
    if not await try_lock(conn):
        return {"status": "locked"}
    try:
        resumable = since is None and not user_ids
        saved = await get_state(conn, STATE_BACKFILL_CURSOR) if resumable else None
        if saved is not None and restart:
            await delete_state(conn, STATE_BACKFILL_CURSOR)
            saved = None
        total = BatchResult()
        after: str | None = None
        phase = "sessions"
        users_done: list[str] = []
        if saved is not None and saved[0] is not None:
            snapshot, details = saved
            after = details.get("after")
            phase = details.get("phase", "sessions")
            users_done = list(details.get("users_done") or [])
            total.user_spans = _spans_from_json(details.get("spans"))
            for k in ("sessions", "prompts", "questions", "errors"):
                setattr(total, k, int(details.get(k) or 0))
            resumed = True
        else:
            # Everything ingested before this instant is covered by the walk.
            snapshot = await db_now(conn)
            resumed = False
        now = now or datetime.now(UTC)

        async def save() -> None:
            if resumable:
                await put_state(
                    conn,
                    STATE_BACKFILL_CURSOR,
                    snapshot,
                    {
                        "after": after,
                        "phase": phase,
                        "users_done": users_done,
                        "spans": _spans_to_json(total.user_spans),
                        "sessions": total.sessions,
                        "prompts": total.prompts,
                        "questions": total.questions,
                        "errors": total.errors,
                    },
                )

        if phase == "sessions":
            await save()
            while True:
                page = await list_session_page(
                    conn, after_id=after, limit=batch_size, since=since, user_ids=user_ids
                )
                if not page:
                    break
                total.merge(await derive_session_batch(conn, page))
                after = page[-1]
                await save()
                if progress is not None:
                    progress(total)
            phase = "hourly"
            await save()
        hourly_rows = 0
        end = _floor_hour(now) + timedelta(hours=1)
        for user_id, (lo, _hi) in sorted(total.user_spans.items()):
            if user_id in users_done:
                continue
            cursor_at = _floor_hour(datetime.fromtimestamp(lo - ENGAGED_REACH_SEC, UTC))
            if since is not None:
                cursor_at = max(cursor_at, _floor_hour(since))
            while cursor_at < end:
                nxt = min(cursor_at + BACKFILL_CHUNK, end)
                hourly_rows += await rebuild_user_hourly(conn, user_id, cursor_at, nxt)
                cursor_at = nxt
            users_done.append(user_id)
            await save()
        stats = {
            "status": "completed",
            "sessions": total.sessions,
            "prompts": total.prompts,
            "questions": total.questions,
            "users": len(total.user_spans),
            "hourly_rows": hourly_rows,
            "errors": total.errors,
            "mode": "backfill",
            "resumed": resumed,
        }
        if resumable:
            await set_computed_through(conn, snapshot, stats)
            await delete_state(conn, STATE_BACKFILL_CURSOR)
        logger.info("productivity.backfill.done", **stats)
        return stats
    finally:
        await unlock(conn)
