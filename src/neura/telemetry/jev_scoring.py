"""jev ingestion scoring for one interactive session (project 033).

Called by :mod:`neura.telemetry.prompt_quality_derivation` *after* a session's deterministic rows
are committed, and only when :func:`neura.telemetry.jev.client_from_settings` returns a client, so
jev can never block or roll back the audit-trail facts. Per session it asks:

* :data:`~neura.telemetry.jev_questions.PROMPT_SEMANTIC` for each non-slash human prompt
  → ``telemetry_fact_prompt_jev``;
* :func:`~neura.telemetry.jev_questions.failure_mode_set` for each confirmable failure-mode row
  (strict detections and widened candidates) still lacking ``jev_prob`` → columns on
  ``telemetry_fact_session_failure_modes``;
* :data:`~neura.telemetry.jev_questions.SESSION_OUTCOME` once the session has been idle for
  :data:`OUTCOME_IDLE` → ``telemetry_fact_session_outcomes``.

Every answer is keyed by :func:`~neura.telemetry.jev_windows.input_hash`; an unchanged state is
never re-asked, so the hourly re-derivation of a live session costs tokens only for what changed.
Any failed request queues the session in ``telemetry_prompt_quality_jev_retry`` (answers that did
succeed are kept); the next incremental run retries it.

**Durability and budget.** Each answer is written as soon as its request completes, so a run that
is cancelled (arq timeout) keeps every answer it paid for. A :class:`JevBudget` caps the calls and
wall time of one run; a session whose questions did not all fit is *deferred*: queued in the retry
table without spending one of its :data:`MAX_JEV_ATTEMPTS`, and picked up by the next run.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import structlog

from neura.telemetry.jev import JevClient, JevResult, QuestionSet, safe_error
from neura.telemetry.jev_questions import (
    CONFIRMABLE_MODES,
    CURRENT_KEYS,
    FAILURE_MODE_CONFIRM,
    OUTCOMES,
    PROMPT_BOOLEAN_FEATURES,
    PROMPT_SEMANTIC,
    SESSION_OUTCOME,
    failure_mode_set,
    spec_probabilities,
    spec_score,
)
from neura.telemetry.jev_windows import answer_summary, input_hash, prompt_state

logger = structlog.get_logger(__name__)

OUTCOME_IDLE = timedelta(hours=2)
#: The incremental sweep only picks idle sessions this recent; older history is backfilled.
OUTCOME_SWEEP_LOOKBACK = timedelta(days=7)
OUTCOME_SWEEP_LIMIT = 200
#: A session whose jev pass failed this often is left for a manual ``--jev-only`` run.
MAX_JEV_ATTEMPTS = 5
MAX_ERROR_CHARS = 500
DEFERRED_ERROR = "deferred: run budget exhausted"


@dataclass
class JevBudget:
    """Calls and wall time one run may spend on jev (``None`` = unbounded)."""

    max_calls: int | None = None
    max_seconds: float | None = None
    started: float = field(default_factory=time.monotonic)
    calls: int = 0

    @classmethod
    def from_settings(cls, settings: Any) -> JevBudget:
        return cls(
            max_calls=getattr(settings, "JEV_RUN_MAX_CALLS", None),
            max_seconds=getattr(settings, "JEV_RUN_MAX_SECONDS", None),
        )

    def exhausted(self) -> bool:
        if self.max_calls is not None and self.calls >= self.max_calls:
            return True
        return self.max_seconds is not None and time.monotonic() - self.started >= self.max_seconds

    def take(self) -> bool:
        """Reserve one call; ``False`` once the budget is spent."""
        if self.exhausted():
            return False
        self.calls += 1
        return True

    def as_dict(self) -> dict[str, Any]:
        return {"jev_budget_calls": self.calls, "jev_budget_exhausted": self.exhausted()}


@dataclass
class ModeCandidate:
    """One failure-mode row as written, with the window jev would judge."""

    mode: str
    window: str
    jev_prob: float | None = None

    @property
    def hash(self) -> str:
        return input_hash(FAILURE_MODE_CONFIRM.key, self.window)


@dataclass
class SessionJevInput:
    session_id: str
    prompts: Sequence[tuple[int, str, str]]  # (prompt_index, kind, text)
    modes: Sequence[ModeCandidate]
    outcome_state: str | None
    last_event_at: datetime | None
    idle: bool


@dataclass
class JevStats:
    calls: int = 0
    tokens: int = 0
    errors: int = 0
    prompts: int = 0
    modes: int = 0
    outcomes: int = 0
    deferred_calls: int = 0
    failed: dict[str, str] = field(default_factory=dict)  # session_id -> error
    succeeded: set[str] = field(default_factory=set)
    attempted: set[str] = field(default_factory=set)
    deferred: set[str] = field(default_factory=set)

    COUNTERS = ("calls", "tokens", "errors", "prompts", "modes", "outcomes", "deferred_calls")

    def merge(self, other: JevStats) -> None:
        for k in self.COUNTERS:
            setattr(self, k, getattr(self, k) + getattr(other, k))
        self.failed.update(other.failed)
        self.succeeded |= other.succeeded
        self.attempted |= other.attempted
        self.deferred |= other.deferred

    def as_dict(self) -> dict[str, int]:
        return {f"jev_{k}": getattr(self, k) for k in self.COUNTERS}


def eligible_prompt(kind: str) -> bool:
    return kind != "slash"


# ---------------------------------------------------------------- reads


async def load_existing_prompt_hashes(conn: Any, session_id: str) -> dict[int, tuple[str, str]]:
    rows = await conn.fetch(
        "SELECT prompt_index, question_set, input_hash FROM telemetry_fact_prompt_jev "
        "WHERE session_id = $1::uuid",
        session_id,
    )
    return {r["prompt_index"]: (r["question_set"], r["input_hash"]) for r in rows}


async def load_existing_outcome(
    conn: Any, session_id: str
) -> tuple[str, str, datetime | None] | None:
    """``(question_set, input_hash, session_last_event_at)`` of the stored outcome, if any."""
    row = await conn.fetchrow(
        "SELECT question_set, input_hash, session_last_event_at "
        "FROM telemetry_fact_session_outcomes WHERE session_id = $1::uuid",
        session_id,
    )
    return (row["question_set"], row["input_hash"], row["session_last_event_at"]) if row else None


async def load_idle(
    conn: Any, session_ids: Sequence[str], idle_after: timedelta = OUTCOME_IDLE
) -> dict[str, tuple[datetime | None, bool]]:
    rows = await conn.fetch(
        "SELECT id::text AS id, last_event_at, "
        "coalesce(last_event_at <= clock_timestamp() - $2::interval, false) AS idle "
        "FROM telemetry_sessions WHERE id = ANY($1::uuid[])",
        list(session_ids),
        idle_after,
    )
    return {r["id"]: (r["last_event_at"], bool(r["idle"])) for r in rows}


async def list_outcome_due(conn: Any, limit: int = OUTCOME_SWEEP_LIMIT) -> list[str]:
    """Steered sessions idle >= 2 h (within the sweep lookback) with no current outcome row."""
    rows = await conn.fetch(
        "SELECT q.session_id::text AS id FROM telemetry_prompt_quality_sessions q "
        "JOIN telemetry_sessions t ON t.id = q.session_id "
        "LEFT JOIN telemetry_fact_session_outcomes o ON o.session_id = q.session_id "
        "WHERE q.session_class = 'interactive' "
        "AND t.last_event_at <= clock_timestamp() - $1::interval "
        "AND t.last_event_at >= clock_timestamp() - $2::interval "
        "AND (o.session_id IS NULL OR o.question_set <> $3 "
        "     OR o.session_last_event_at IS DISTINCT FROM t.last_event_at) "
        "AND NOT EXISTS (SELECT 1 FROM telemetry_prompt_quality_jev_retry r "
        "                WHERE r.session_id = q.session_id) "
        "ORDER BY t.last_event_at DESC LIMIT $4",
        OUTCOME_IDLE,
        OUTCOME_SWEEP_LOOKBACK,
        SESSION_OUTCOME.key,
        limit,
    )
    return [r["id"] for r in rows]


async def list_jev_retries(conn: Any, limit: int = 2000) -> list[str]:
    rows = await conn.fetch(
        "SELECT session_id::text AS id FROM telemetry_prompt_quality_jev_retry "
        "WHERE attempts < $1 ORDER BY first_failed_at, session_id LIMIT $2",
        MAX_JEV_ATTEMPTS,
        limit,
    )
    return [r["id"] for r in rows]


async def count_jev_retries(conn: Any) -> int:
    return int(await conn.fetchval("SELECT count(*) FROM telemetry_prompt_quality_jev_retry") or 0)


async def list_jev_stale_page(conn: Any, *, after_id: str | None, limit: int) -> list[str]:
    """Keyset page of steered sessions whose last complete jev pass is missing or outdated."""
    rows = await conn.fetch(
        "SELECT session_id::text AS id FROM telemetry_prompt_quality_sessions "
        "WHERE session_class = 'interactive' AND ($1::uuid IS NULL OR session_id > $1::uuid) "
        "AND NOT (jev_question_sets @> $2::jsonb) ORDER BY session_id LIMIT $3",
        after_id,
        json.dumps(CURRENT_KEYS),
        limit,
    )
    return [r["id"] for r in rows]


# ---------------------------------------------------------------- writes

_UPSERT_PROMPT_SQL = f"""
INSERT INTO telemetry_fact_prompt_jev (
    session_id, prompt_index, question_set, input_hash, answers, spec_score, task_type,
    task_type_confidence, {", ".join(f"{f}_p" for f in PROMPT_BOOLEAN_FEATURES)},
    input_tokens, spec_criteria_probs, evaluated_at
) VALUES (
    $1::uuid, $2, $3, $4, $5::jsonb, $6, $7, $8,
    {", ".join(f"${i}" for i in range(9, 9 + len(PROMPT_BOOLEAN_FEATURES)))},
    ${9 + len(PROMPT_BOOLEAN_FEATURES)}, ${10 + len(PROMPT_BOOLEAN_FEATURES)}::jsonb, now()
)
ON CONFLICT (session_id, prompt_index) DO UPDATE SET
    question_set = EXCLUDED.question_set, input_hash = EXCLUDED.input_hash,
    answers = EXCLUDED.answers, spec_score = EXCLUDED.spec_score,
    task_type = EXCLUDED.task_type, task_type_confidence = EXCLUDED.task_type_confidence,
    {", ".join(f"{f}_p = EXCLUDED.{f}_p" for f in PROMPT_BOOLEAN_FEATURES)},
    input_tokens = EXCLUDED.input_tokens, spec_criteria_probs = EXCLUDED.spec_criteria_probs,
    evaluated_at = now()
"""

_UPDATE_MODE_SQL = """
UPDATE telemetry_fact_session_failure_modes SET
    jev_prob = $3, jev_question_set = $4, jev_input_hash = $5, jev_input_tokens = $6,
    jev_evaluated_at = now()
WHERE session_id = $1::uuid AND mode = $2
"""

_UPSERT_OUTCOME_SQL = """
INSERT INTO telemetry_fact_session_outcomes (
    session_id, question_set, input_hash, outcome, outcome_probs, outcome_confidence,
    beyond_ask_p, session_last_event_at, input_tokens, evaluated_at
) VALUES ($1::uuid, $2, $3, $4, $5::jsonb, $6, $7, $8, $9, now())
ON CONFLICT (session_id) DO UPDATE SET
    question_set = EXCLUDED.question_set, input_hash = EXCLUDED.input_hash,
    outcome = EXCLUDED.outcome, outcome_probs = EXCLUDED.outcome_probs,
    outcome_confidence = EXCLUDED.outcome_confidence, beyond_ask_p = EXCLUDED.beyond_ask_p,
    session_last_event_at = EXCLUDED.session_last_event_at,
    input_tokens = EXCLUDED.input_tokens, evaluated_at = now()
"""


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def prompt_row(sid: str, idx: int, digest: str, r: JevResult) -> tuple:
    task = r.answers.get("task_type") or {}
    return (
        sid,
        idx,
        PROMPT_SEMANTIC.key,
        digest,
        json.dumps(answer_summary(r.answers)),
        spec_score(r.answers),
        r.choice("task_type"),
        _num(task.get("confidence")),
        *(_num(r.probability(f)) for f in PROMPT_BOOLEAN_FEATURES),
        r.input_tokens,
        json.dumps(spec_probabilities(r.answers)),
    )


def outcome_row(sid: str, digest: str, last_event_at: datetime | None, r: JevResult) -> tuple:
    ans = r.answers.get("outcome") or {}
    choice = r.choice("outcome")
    if choice not in OUTCOMES:
        raise ValueError(f"jev outcome choice {choice!r} is not a known label")
    return (
        sid,
        SESSION_OUTCOME.key,
        digest,
        choice,
        json.dumps(ans.get("probabilities") or {}),
        _num(ans.get("confidence")),
        _num(r.probability("beyond_ask")),
        last_event_at,
        r.input_tokens,
    )


async def settle_jev_retries(
    conn: Any,
    succeeded: Iterable[str],
    failed: Mapping[str, str],
    deferred: Iterable[str] = (),
) -> None:
    """Clear completed sessions; queue failed ones (one attempt) and deferred ones (no attempt)."""
    later = set(deferred) - set(failed)
    ok = sorted(set(succeeded) - set(failed) - later)
    async with conn.transaction():
        if ok:
            await conn.execute(
                "DELETE FROM telemetry_prompt_quality_jev_retry WHERE session_id = ANY($1::uuid[])",
                ok,
            )
        for sid, err in sorted(failed.items()):
            await conn.execute(
                "INSERT INTO telemetry_prompt_quality_jev_retry (session_id, last_error) "
                "SELECT s.id, $2 FROM telemetry_sessions s WHERE s.id = $1::uuid "
                "ON CONFLICT (session_id) DO UPDATE SET "
                "attempts = telemetry_prompt_quality_jev_retry.attempts + 1, "
                "last_error = EXCLUDED.last_error, last_failed_at = now()",
                sid,
                err[:MAX_ERROR_CHARS],
            )
        for sid in sorted(later):
            await conn.execute(
                "INSERT INTO telemetry_prompt_quality_jev_retry (session_id, attempts, last_error) "
                "SELECT s.id, 0, $2 FROM telemetry_sessions s WHERE s.id = $1::uuid "
                "ON CONFLICT (session_id) DO UPDATE SET "
                "last_error = EXCLUDED.last_error, last_failed_at = now()",
                sid,
                DEFERRED_ERROR,
            )


# ---------------------------------------------------------------- scoring


async def score_session(
    conn: Any, jev: JevClient, s: SessionJevInput, budget: JevBudget | None = None
) -> JevStats:
    """Ask every missing / stale question for one session and write the answers.

    Requests run concurrently (the client bounds concurrency) and each answer is written the
    moment its request completes, so cancellation keeps what was already paid for. One failed
    request marks the session failed without discarding the others. Questions beyond ``budget``
    are not asked; the session is then *deferred* (not stamped complete) for the next run.
    """
    stats = JevStats(attempted={s.session_id})
    sid = s.session_id
    existing_prompts = await load_existing_prompt_hashes(conn, sid)
    jobs: list[tuple[str, Any, str, QuestionSet, str]] = []  # (kind, key, digest, qs, state)

    for idx, kind, text in s.prompts:
        if not eligible_prompt(kind):
            continue
        state = prompt_state(text)
        digest = input_hash(PROMPT_SEMANTIC.key, state)
        if existing_prompts.get(idx) == (PROMPT_SEMANTIC.key, digest):
            continue
        jobs.append(("prompt", idx, digest, PROMPT_SEMANTIC, state))
    for m in s.modes:
        if m.mode in CONFIRMABLE_MODES and m.jev_prob is None:
            jobs.append(("mode", m.mode, m.hash, failure_mode_set(m.mode), m.window))
    if s.idle and s.outcome_state:
        digest = input_hash(SESSION_OUTCOME.key, s.outcome_state)
        existing = await load_existing_outcome(conn, sid)
        if existing is None or existing[:2] != (SESSION_OUTCOME.key, digest):
            jobs.append(("outcome", None, digest, SESSION_OUTCOME, s.outcome_state))
        elif s.last_event_at is not None and existing[2] != s.last_event_at:
            # Cache hit: new events did not change the outcome state. Record that this activity
            # was observed, or :func:`list_outcome_due` re-selects the session every hour.
            await conn.execute(
                "UPDATE telemetry_fact_session_outcomes SET session_last_event_at = $2 "
                "WHERE session_id = $1::uuid",
                sid,
                s.last_event_at,
            )

    launched = jobs
    if budget is not None:
        launched = []
        for job in jobs:
            if not budget.take():
                break
            launched.append(job)
    stats.deferred_calls = len(jobs) - len(launched)

    errors: list[str] = []

    async def write(job: tuple[str, Any, str, QuestionSet, str], task: asyncio.Task) -> None:
        kind, key, digest, _qs, _state = job
        exc = task.exception()
        if exc is not None:
            errors.append(f"{kind}:{key}: {safe_error(exc)}")
            return
        res: JevResult = task.result()
        stats.calls += 1
        stats.tokens += res.input_tokens
        try:
            if kind == "prompt":
                await conn.execute(_UPSERT_PROMPT_SQL, *prompt_row(sid, key, digest, res))
                stats.prompts += 1
            elif kind == "mode":
                prob = _num(res.probability(key))
                if prob is None:
                    raise ValueError(f"jev returned no probability for {key}")
                await conn.execute(
                    _UPDATE_MODE_SQL,
                    sid,
                    key,
                    prob,
                    FAILURE_MODE_CONFIRM.key,
                    digest,
                    res.input_tokens,
                )
                stats.modes += 1
            else:
                await conn.execute(
                    _UPSERT_OUTCOME_SQL, *outcome_row(sid, digest, s.last_event_at, res)
                )
                stats.outcomes += 1
        except Exception as exc:  # malformed answer: keep the rest, retry the session
            errors.append(f"{kind}:{key}: {safe_error(exc)}")

    tasks = {asyncio.ensure_future(jev.evaluate(job[4], job[3])): job for job in launched}
    pending = set(tasks)
    try:
        while pending:
            finished, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in finished:
                await write(tasks[task], task)
    finally:
        for task in pending:
            task.cancel()

    if errors:
        stats.errors += len(errors)
        stats.failed[sid] = "; ".join(errors)
        logger.warning("prompt_quality.jev_failed", session_id=sid, errors=errors[:5])
        return stats
    if stats.deferred_calls:
        stats.deferred.add(sid)
        logger.info("prompt_quality.jev_deferred", session_id=sid, calls=stats.deferred_calls)
        return stats

    done = {
        PROMPT_SEMANTIC.name: PROMPT_SEMANTIC.key,
        FAILURE_MODE_CONFIRM.name: FAILURE_MODE_CONFIRM.key,
    }
    if s.idle and s.outcome_state:
        done[SESSION_OUTCOME.name] = SESSION_OUTCOME.key
    await conn.execute(
        "UPDATE telemetry_prompt_quality_sessions SET "
        "jev_question_sets = $2::jsonb, jev_evaluated_at = now(), "
        "jev_input_tokens = jev_input_tokens + $3 WHERE session_id = $1::uuid",
        sid,
        json.dumps(done),
        stats.tokens,
    )
    stats.succeeded.add(sid)
    return stats
