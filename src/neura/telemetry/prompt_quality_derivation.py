"""Write prompt features + session failure modes (project 033 §2-3).

The rules live in :mod:`neura.telemetry.prompt_features` and
:mod:`neura.telemetry.session_failure_modes`; this module only moves rows.
Every function takes an ``asyncpg`` connection on the telemetry pool, same
contract as :mod:`neura.telemetry.session_pr_derivation` (whose watermark /
retry / resumable-backfill shape it copies, with its own lock, state keys and
retry table).

Per batch of sessions:

1. Classify each session and pick its human prompts with
   :func:`neura.telemetry.productivity.derive_session` — the exact function
   that writes ``telemetry_fact_prompts`` — so ``prompt_index`` lines up with
   that table row for row.
2. For ``interactive`` sessions only, stream the raw events **one session at
   a time** (the cursor is ordered by session) and run
   :func:`~neura.telemetry.session_failure_modes.detect_failure_modes` as
   each session's events complete, so memory holds one session's payloads,
   never a whole batch. File writes come from ``telemetry_fact_file_access``,
   agent questions from ``telemetry_fact_agent_questions`` and the existing
   shape signals from ``telemetry_fact_sessions``.
3. Replace the session's rows in one transaction (DELETE + INSERT), then
   upsert its ``telemetry_prompt_quality_sessions`` stamp. Non-interactive
   sessions get the stamp only (and lose any rows from an earlier class).

Failures are never dropped: a session whose derivation fails is written to
``telemetry_prompt_quality_retry`` before any watermark or cursor moves past
it; every incremental run re-derives the pending ones first.

Drivers: :func:`run_incremental` (the hourly cron at :27, behind
``TELEMETRY_ROLLUPS_ENABLED``) and :func:`run_backfill`
(``scripts/backfill_prompt_quality.py``, resumable keyset walk).

jev scoring (migration 021). Every interactive session also gets widened-threshold failure-mode
candidates (:func:`~neura.telemetry.session_failure_modes.detect_failure_mode_candidates`,
written with ``rule_fired = false``). When a :class:`~neura.telemetry.jev.JevClient` is passed
(``client_from_settings`` returns one only with ``JEV_ENABLED`` and a key), each committed session
is then scored by :func:`neura.telemetry.jev_scoring.score_session`: prompts, failure-mode windows
and, once idle for two hours, the outcome. jev runs after the deterministic transaction, so its
failures only queue the session in ``telemetry_prompt_quality_jev_retry``. A re-derivation keeps a
row's jev answer while the window it judged is unchanged (``jev_input_hash``), and keeps it
unconditionally when jev is off, so disabling jev never erases answers.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from neura.config import get_settings
from neura.telemetry.jev import JevClient, safe_error
from neura.telemetry.jev_questions import CONFIRMABLE_MODES, FAILURE_MODE_CONFIRM
from neura.telemetry.jev_scoring import (
    JevBudget,
    JevStats,
    ModeCandidate,
    SessionJevInput,
    count_jev_retries,
    eligible_prompt,
    list_jev_retries,
    list_jev_stale_page,
    list_outcome_due,
    load_idle,
    score_session,
    settle_jev_retries,
)
from neura.telemetry.jev_windows import failure_window, input_hash, outcome_state
from neura.telemetry.productivity import STEERED_CLASS, SessionFacts, derive_session
from neura.telemetry.productivity_derivation import (
    WATERMARK_MARGIN,
    db_now,
    delete_state,
    get_state,
    list_changed_sessions,
    list_session_page,
    load_sessions,
    load_user_lines,
    put_state,
)
from neura.telemetry.prompt_features import RULE_VERSION as FEATURE_RULE_VERSION
from neura.telemetry.prompt_features import PromptFeatures, extract_prompt_features
from neura.telemetry.session_failure_modes import (
    RULE_VERSIONS,
    AgentQuestion,
    ChangedFile,
    Detection,
    PromptRef,
    RawEvent,
    SessionSignals,
    build_steps,
    detect_failure_mode_candidates,
    detect_failure_modes,
)

logger = structlog.get_logger(__name__)

LOCK_KEY = "neura.prompt_quality"
STATE_COMPUTED_THROUGH = "prompt_quality.computed_through"
STATE_BACKFILL_CURSOR = "prompt_quality.backfill_cursor"
STATE_JEV_CURSOR = "prompt_quality.jev_backfill_cursor"
STATE_JEV_LAST_RUN = "prompt_quality.jev_backfill_last_run"
DEFAULT_LOOKBACK_HOURS = 3
DEFAULT_BATCH_SIZE = 50
MAX_RETRIES_PER_RUN = 2000
#: File-access kinds that change a file (``telemetry_fact_file_access.access``).
WRITE_ACCESS = ("edit", "write", "patch")


def _dt(epoch: float | None) -> datetime | None:
    return datetime.fromtimestamp(epoch, UTC) if epoch is not None else None


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else (value or {})


# ---------------------------------------------------------------- locking


async def try_lock(conn: Any) -> bool:
    return bool(await conn.fetchval("SELECT pg_try_advisory_lock(hashtext($1))", LOCK_KEY))


async def unlock(conn: Any) -> None:
    await conn.execute("SELECT pg_advisory_unlock(hashtext($1))", LOCK_KEY)


# ---------------------------------------------------------------- reads


async def load_changed_files(conn: Any, session_ids: Sequence[str]) -> dict[str, list[ChangedFile]]:
    rows = await conn.fetch(
        "SELECT session_id::text AS sid, path_rel, source_event_id::text AS eid, "
        "extract(epoch FROM occurred_at)::float8 AS ts "
        "FROM telemetry_fact_file_access "
        "WHERE session_id = ANY($1::uuid[]) AND access = ANY($2::text[])",
        list(session_ids),
        list(WRITE_ACCESS),
    )
    out: dict[str, list[ChangedFile]] = defaultdict(list)
    for r in rows:
        out[r["sid"]].append(ChangedFile(r["path_rel"], r["eid"], float(r["ts"])))
    return out


async def load_agent_questions(
    conn: Any, session_ids: Sequence[str]
) -> dict[str, list[AgentQuestion]]:
    rows = await conn.fetch(
        "SELECT session_id::text AS sid, source_event_id::text AS eid, "
        "extract(epoch FROM occurred_at)::float8 AS ts, question_preview, answer_preview, "
        "answered, rejected, is_plan_approval, in_subagent "
        "FROM telemetry_fact_agent_questions WHERE session_id = ANY($1::uuid[])",
        list(session_ids),
    )
    out: dict[str, list[AgentQuestion]] = defaultdict(list)
    for r in rows:
        out[r["sid"]].append(
            AgentQuestion(
                event_id=r["eid"],
                ts=float(r["ts"]),
                question=r["question_preview"] or "",
                answer=r["answer_preview"] or "",
                answered=bool(r["answered"]),
                rejected=bool(r["rejected"]),
                is_plan_approval=bool(r["is_plan_approval"]),
                in_subagent=bool(r["in_subagent"]),
            )
        )
    return out


async def load_signals(conn: Any, session_ids: Sequence[str]) -> dict[str, SessionSignals]:
    rows = await conn.fetch(
        "SELECT session_id::text AS sid, interruption_count, tool_denial_count, "
        "stuck_loop_detected, stuck_loop_tool, session_outcome "
        "FROM telemetry_fact_sessions WHERE session_id = ANY($1::uuid[])",
        list(session_ids),
    )
    return {
        r["sid"]: SessionSignals(
            interruption_count=int(r["interruption_count"] or 0),
            tool_denial_count=int(r["tool_denial_count"] or 0),
            stuck_loop_detected=bool(r["stuck_loop_detected"]),
            stuck_loop_tool=r["stuck_loop_tool"],
            session_outcome=r["session_outcome"],
        )
        for r in rows
    }


_EVENTS_SQL = (
    "SELECT session_id::text AS sid, id::text AS id, type, seq, "
    "extract(epoch FROM occurred_at)::float8 AS ts, payload "
    "FROM telemetry_events WHERE session_id = ANY($1::uuid[]) "
    "ORDER BY session_id, occurred_at, seq"
)


async def stream_session_events(
    conn: Any,
    session_ids: Sequence[str],
    tools: dict[str, str],
    on_session: Callable[[str, list[RawEvent]], None],
) -> set[str]:
    """Call ``on_session(sid, events)`` once per session, in session order.

    Only one session's events are in memory at a time. Returns the ids seen
    (a session with no events is not called back).
    """
    seen: set[str] = set()
    current: str | None = None
    buf: list[RawEvent] = []
    async with conn.transaction():
        async for r in conn.cursor(_EVENTS_SQL, list(session_ids), prefetch=500):
            sid = r["sid"]
            if sid != current:
                if current is not None:
                    on_session(current, buf)
                current, buf = sid, []
                seen.add(sid)
            payload = _json(r["payload"])
            if not isinstance(payload, dict):
                continue
            buf.append(
                RawEvent(
                    id=r["id"],
                    provider=tools.get(sid) or "claude",
                    event_type=r["type"],
                    payload=payload,
                    ts=float(r["ts"]),
                    seq=int(r["seq"]),
                )
            )
    if current is not None:
        on_session(current, buf)
    return seen


# ---------------------------------------------------------------- writes

_FEATURE_COLUMNS = (
    "session_id",
    "prompt_index",
    "user_id",
    "occurred_at",
    "tool",
    "repo_label",
    "kind",
    "rule_version",
    "chars",
    "words",
    "length_bin",
    "mood",
    "path_refs",
    "identifier_refs",
    "has_error_trace",
    "acceptance_criteria",
    "verification",
    "constraints",
    "code_fences",
    "example_markers",
    "has_repro_steps",
    "link_refs",
    "vague_hits",
    "asks",
    "specificity_score",
    "matches",
)
_INSERT_FEATURES_SQL = (
    f"INSERT INTO telemetry_fact_prompt_features ({', '.join(_FEATURE_COLUMNS)}) VALUES ("
    + ", ".join(
        "$1::uuid" if i == 1 else f"${i}::jsonb" if c == "matches" else f"${i}"
        for i, c in enumerate(_FEATURE_COLUMNS, start=1)
    )
    + ")"
)
_INSERT_MODE_SQL = """
INSERT INTO telemetry_fact_session_failure_modes (
    session_id, mode, rule_version, user_id, tool, repo_label, count, first_at,
    evidence_event_ids, details, rule_fired, jev_prob, jev_question_set, jev_input_hash,
    jev_input_tokens, jev_evaluated_at
) VALUES (
    $1::uuid, $2, $3, $4, $5, $6, $7, $8, $9::uuid[], $10::jsonb, $11, $12, $13, $14, $15, $16
)
"""
_EXISTING_JEV_SQL = """
SELECT mode, jev_prob, jev_question_set, jev_input_hash, jev_input_tokens, jev_evaluated_at
FROM telemetry_fact_session_failure_modes
WHERE session_id = $1::uuid AND jev_prob IS NOT NULL
FOR UPDATE
"""
_UPSERT_STAMP_SQL = """
INSERT INTO telemetry_prompt_quality_sessions (
    session_id, user_id, tool, session_class, prompts, detections, feature_rule_version,
    mode_rule_versions, computed_at
) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8::jsonb, now())
ON CONFLICT (session_id) DO UPDATE SET
    user_id = EXCLUDED.user_id, tool = EXCLUDED.tool, session_class = EXCLUDED.session_class,
    prompts = EXCLUDED.prompts, detections = EXCLUDED.detections,
    feature_rule_version = EXCLUDED.feature_rule_version,
    mode_rule_versions = EXCLUDED.mode_rule_versions, computed_at = now()
"""


@dataclass
class SessionQuality:
    """Everything derived for one session, ready to write."""

    facts: SessionFacts
    features: list[tuple[int, float, str, PromptFeatures]] = field(default_factory=list)
    detections: list[Detection] = field(default_factory=list)
    #: Widened-threshold detections whose mode the strict rules did not fire.
    candidates: list[Detection] = field(default_factory=list)
    #: mode -> jev window; ``None`` when jev is off (answers are then carried as they are).
    windows: dict[str, str] | None = None
    outcome_state: str | None = None


def _feature_row(s: SessionFacts, idx: int, ts: float, kind: str, f: PromptFeatures) -> tuple:
    values = {
        "session_id": s.session.id,
        "prompt_index": idx,
        "user_id": s.session.user_id,
        "occurred_at": _dt(ts),
        "tool": s.session.tool,
        "repo_label": s.repo_label,
        "kind": kind,
        "rule_version": f.rule_version,
        "chars": f.chars,
        "words": f.words,
        "length_bin": f.length_bin,
        "mood": f.mood,
        "path_refs": f.path_refs,
        "identifier_refs": f.identifier_refs,
        "has_error_trace": f.has_error_trace,
        "acceptance_criteria": f.acceptance_criteria,
        "verification": f.verification,
        "constraints": f.constraints,
        "code_fences": f.code_fences,
        "example_markers": f.example_markers,
        "has_repro_steps": f.has_repro_steps,
        "link_refs": f.link_refs,
        "vague_hits": f.vague_hits,
        "asks": f.asks,
        "specificity_score": f.specificity_score,
        "matches": json.dumps(f.matches),
    }
    return tuple(values[c] for c in _FEATURE_COLUMNS)


def _carried_jev(q: SessionQuality, existing: dict[str, Any]) -> dict[str, Any]:
    """Existing jev answers that still apply: same window hash, or any when jev is off."""
    out: dict[str, Any] = {}
    for mode, row in existing.items():
        if q.windows is None:
            out[mode] = row
            continue
        window = q.windows.get(mode)
        if window is not None and row["jev_input_hash"] == input_hash(
            FAILURE_MODE_CONFIRM.key, window
        ):
            out[mode] = row
    return out


async def write_session_quality(conn: Any, q: SessionQuality) -> dict[str, float]:
    """Replace one session's feature / mode rows and stamp it, atomically.

    Returns ``mode -> jev_prob`` for the answers carried over from the previous rows.
    """
    s = q.facts
    sid = s.session.id
    steered = s.session_class == STEERED_CLASS
    async with conn.transaction():
        existing = {r["mode"]: r for r in await conn.fetch(_EXISTING_JEV_SQL, sid)}
        carried = _carried_jev(q, existing)
        await conn.execute(
            "DELETE FROM telemetry_fact_prompt_features WHERE session_id = $1::uuid", sid
        )
        await conn.execute(
            "DELETE FROM telemetry_fact_session_failure_modes WHERE session_id = $1::uuid", sid
        )
        # jev prompt / outcome rows outlive re-derivation (keyed by input hash); drop only the
        # ones whose prompt is gone, or all of them when the session is no longer steered.
        await conn.execute(
            "DELETE FROM telemetry_fact_prompt_jev WHERE session_id = $1::uuid "
            "AND NOT (prompt_index = ANY($2::int[]))",
            sid,
            [idx for idx, _, _, _ in q.features] if steered else [],
        )
        if not steered:
            await conn.execute(
                "DELETE FROM telemetry_fact_session_outcomes WHERE session_id = $1::uuid", sid
            )
        if q.features:
            await conn.executemany(
                _INSERT_FEATURES_SQL,
                [_feature_row(s, idx, ts, kind, f) for idx, ts, kind, f in q.features],
            )
        rows = [(d, True) for d in q.detections] + [(d, False) for d in q.candidates]
        if rows:
            await conn.executemany(
                _INSERT_MODE_SQL,
                [
                    (
                        sid,
                        d.mode,
                        d.rule_version,
                        s.session.user_id,
                        s.session.tool,
                        s.repo_label,
                        d.count,
                        _dt(d.first_ts),
                        d.evidence,
                        json.dumps(d.details, default=str),
                        fired,
                        *_jev_columns(carried.get(d.mode)),
                    )
                    for d, fired in rows
                ],
            )
        await conn.execute(
            _UPSERT_STAMP_SQL,
            sid,
            s.session.user_id,
            s.session.tool,
            s.session_class,
            len(q.features),
            len(q.detections),
            FEATURE_RULE_VERSION,
            json.dumps(RULE_VERSIONS),
        )
    return {mode: float(r["jev_prob"]) for mode, r in carried.items()}


def _jev_columns(row: Any) -> tuple:
    if row is None:
        return (None, None, None, None, None)
    return (
        row["jev_prob"],
        row["jev_question_set"],
        row["jev_input_hash"],
        row["jev_input_tokens"],
        row["jev_evaluated_at"],
    )


# ---------------------------------------------------------------- retry queue


async def list_pending_retries(conn: Any, limit: int = MAX_RETRIES_PER_RUN) -> list[str]:
    rows = await conn.fetch(
        "SELECT session_id::text AS id FROM telemetry_prompt_quality_retry "
        "ORDER BY first_failed_at, session_id LIMIT $1",
        limit,
    )
    return [r["id"] for r in rows]


async def count_pending_retries(conn: Any) -> int:
    return int(await conn.fetchval("SELECT count(*) FROM telemetry_prompt_quality_retry") or 0)


async def settle_retries(conn: Any, succeeded: Iterable[str], failed: Iterable[str]) -> None:
    failed_ids = sorted(set(failed))
    ok_ids = sorted(set(succeeded) - set(failed_ids))
    async with conn.transaction():
        if ok_ids:
            await conn.execute(
                "DELETE FROM telemetry_prompt_quality_retry WHERE session_id = ANY($1::uuid[])",
                ok_ids,
            )
        if failed_ids:
            await conn.execute(
                "INSERT INTO telemetry_prompt_quality_retry (session_id) "
                "SELECT s.id FROM telemetry_sessions s WHERE s.id = ANY($1::uuid[]) "
                "ON CONFLICT (session_id) DO UPDATE SET "
                "attempts = telemetry_prompt_quality_retry.attempts + 1, last_failed_at = now()",
                failed_ids,
            )


# ---------------------------------------------------------------- batch


@dataclass
class BatchResult:
    sessions: int = 0
    interactive: int = 0
    prompts: int = 0
    detections: int = 0
    candidates: int = 0
    errors: int = 0
    jev_calls: int = 0
    jev_tokens: int = 0
    jev_errors: int = 0
    jev_prompts: int = 0
    jev_modes: int = 0
    jev_outcomes: int = 0
    jev_deferred_calls: int = 0
    failed: set[str] = field(default_factory=set)
    attempted: set[str] = field(default_factory=set)
    by_mode: dict[str, int] = field(default_factory=dict)

    _COUNTERS = (
        "sessions",
        "interactive",
        "prompts",
        "detections",
        "candidates",
        "errors",
        "jev_calls",
        "jev_tokens",
        "jev_errors",
        "jev_prompts",
        "jev_modes",
        "jev_outcomes",
        "jev_deferred_calls",
    )

    def add_jev(self, j: JevStats) -> None:
        for k in JevStats.COUNTERS:
            name = f"jev_{k}"
            setattr(self, name, getattr(self, name) + getattr(j, k))

    def merge(self, other: BatchResult) -> None:
        for k in self._COUNTERS:
            setattr(self, k, getattr(self, k) + getattr(other, k))
        self.failed |= other.failed
        self.attempted |= other.attempted
        for mode, n in other.by_mode.items():
            self.by_mode[mode] = self.by_mode.get(mode, 0) + n

    def as_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self._COUNTERS} | {"by_mode": dict(self.by_mode)}


def _features_for(facts: SessionFacts) -> list[tuple[int, float, str, PromptFeatures]]:
    return [(p.prompt_index, p.ts, p.kind, extract_prompt_features(p.text)) for p in facts.prompts]


async def derive_session_batch(
    conn: Any,
    session_ids: Sequence[str],
    jev: JevClient | None = None,
    *,
    budget: JevBudget | None = None,
) -> BatchResult:
    """Derive and write prompt features + failure modes for a batch of sessions.

    With ``jev``, every committed interactive session is then scored (module doc).
    """
    result = BatchResult()
    if not session_ids:
        return result
    sessions = await load_sessions(conn, session_ids)
    result.attempted |= {s.id for s in sessions}
    lines = await load_user_lines(conn, session_ids)
    derived: dict[str, SessionQuality] = {}
    for s in sessions:
        try:
            facts = derive_session(s, lines.get(s.id, ()), ())
            q = SessionQuality(facts)
            if facts.session_class == STEERED_CLASS:
                q.features = _features_for(facts)
            derived[s.id] = q
        except Exception:
            result.errors += 1
            result.failed.add(s.id)
            logger.warning("prompt_quality.classify_failed", session_id=s.id, exc_info=True)
    lines.clear()

    interactive = sorted(
        sid for sid, q in derived.items() if q.facts.session_class == STEERED_CLASS
    )
    if interactive:
        changed = await load_changed_files(conn, interactive)
        questions = await load_agent_questions(conn, interactive)
        signals = await load_signals(conn, interactive)
        tools = {sid: derived[sid].facts.session.tool for sid in interactive}

        def on_session(sid: str, events: list[RawEvent]) -> None:
            q = derived.get(sid)
            if q is None or sid in result.failed:
                return
            try:
                refs = [PromptRef(p.prompt_index, p.ts, p.text, p.kind) for p in q.facts.prompts]
                files = changed.get(sid, ())
                steps = build_steps(events, refs)
                q.detections = detect_failure_modes(
                    events=events,
                    prompts=refs,
                    changed_files=files,
                    questions=questions.get(sid, ()),
                    signals=signals.get(sid),
                    steps=steps,
                )
                fired = {d.mode for d in q.detections}
                q.candidates = [
                    d
                    for d in detect_failure_mode_candidates(steps, refs, files)
                    if d.mode not in fired
                ]
                if jev is not None:
                    q.windows = {
                        d.mode: failure_window(steps, d)
                        for d in (*q.detections, *q.candidates)
                        if d.mode in CONFIRMABLE_MODES
                    }
                    q.outcome_state = outcome_state(steps, (c.path for c in files))
            except Exception:
                result.errors += 1
                result.failed.add(sid)
                logger.warning("prompt_quality.detect_failed", session_id=sid, exc_info=True)

        await stream_session_events(conn, interactive, tools, on_session)

    carried: dict[str, dict[str, float]] = {}
    for sid, q in derived.items():
        if sid in result.failed:
            continue
        try:
            carried[sid] = await write_session_quality(conn, q)
        except Exception:
            result.errors += 1
            result.failed.add(sid)
            logger.warning("prompt_quality.write_failed", session_id=sid, exc_info=True)
            continue
        result.sessions += 1
        if q.facts.session_class == STEERED_CLASS:
            result.interactive += 1
        result.prompts += len(q.features)
        result.detections += len(q.detections)
        result.candidates += len(q.candidates)
        for d in q.detections:
            result.by_mode[d.mode] = result.by_mode.get(d.mode, 0) + 1
    if jev is not None:
        await _score_batch(conn, jev, derived, carried, result, budget)
    return result


async def _score_batch(
    conn: Any,
    jev: JevClient,
    derived: dict[str, SessionQuality],
    carried: dict[str, dict[str, float]],
    result: BatchResult,
    budget: JevBudget | None = None,
) -> None:
    """jev pass over the batch's committed interactive sessions (one at a time: one conn)."""
    steered = sorted(
        sid
        for sid, q in derived.items()
        if sid in carried and q.facts.session_class == STEERED_CLASS and q.windows is not None
    )
    if not steered:
        return
    idle = await load_idle(conn, steered)
    total = JevStats()
    for sid in steered:
        q = derived[sid]
        last_event_at, is_idle = idle.get(sid, (None, False))
        inp = SessionJevInput(
            session_id=sid,
            prompts=[
                (p.prompt_index, p.kind, p.text) for p in q.facts.prompts if eligible_prompt(p.kind)
            ],
            modes=[
                ModeCandidate(mode, window, carried[sid].get(mode))
                for mode, window in (q.windows or {}).items()
            ],
            outcome_state=q.outcome_state,
            last_event_at=last_event_at,
            idle=is_idle,
        )
        try:
            total.merge(await score_session(conn, jev, inp, budget))
        except Exception as exc:  # DB error mid-pass: retry the whole jev pass later
            total.attempted.add(sid)
            total.errors += 1
            total.failed[sid] = safe_error(exc)
            logger.warning("prompt_quality.jev_session_failed", session_id=sid, exc_info=True)
    await settle_jev_retries(conn, total.succeeded, total.failed, total.deferred)
    result.add_jev(total)


async def _derive_and_settle(
    conn: Any,
    session_ids: Sequence[str],
    jev: JevClient | None = None,
    *,
    budget: JevBudget | None = None,
) -> BatchResult:
    try:
        result = await derive_session_batch(conn, session_ids, jev, budget=budget)
    except Exception:
        await settle_retries(conn, (), session_ids)
        raise
    await settle_retries(conn, result.attempted, result.failed)
    return result


def _chunks(items: Sequence[str], size: int) -> list[Sequence[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


# ---------------------------------------------------------------- drivers


async def run_incremental(
    conn: Any,
    *,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    batch_size: int = DEFAULT_BATCH_SIZE,
    jev: JevClient | None = None,
    jev_budget: JevBudget | None = None,
) -> dict[str, Any]:
    """Pending retries + sessions ingested since the watermark (see module doc).

    jev work is bounded by ``jev_budget`` (default: ``JEV_RUN_MAX_CALLS`` /
    ``JEV_RUN_MAX_SECONDS`` from settings); sessions over budget are deferred to the jev retry
    queue and continue on the next tick.

    With ``jev``, also re-derives the pending jev retries and the sessions whose outcome is due
    (idle >= 2 h, no current outcome row), and records the run's jev token use in the state row.

    The scan window reaches back at least ``lookback_hours`` so a session is
    re-derived on the ticks after the productivity job (:17) has written its
    agent-question facts.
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
        jev_retries: list[str] = []
        outcome_due: list[str] = []
        if jev is not None:
            jev_retries = await list_jev_retries(conn)
            outcome_due = await list_outcome_due(conn)
        changed = sorted(
            set(await list_changed_sessions(conn, since, until))
            | set(retries)
            | set(jev_retries)
            | set(outcome_due)
        )
        if jev is not None and jev_budget is None:
            jev_budget = JevBudget.from_settings(get_settings())
        total = BatchResult()
        for chunk in _chunks(changed, batch_size):
            total.merge(await _derive_and_settle(conn, chunk, jev, budget=jev_budget))
        stats = {
            "status": "completed",
            **total.as_dict(),
            "retried_sessions": len(retries),
            "pending_retry": await count_pending_retries(conn),
            "scanned_from": since.isoformat(),
            "feature_rule_version": FEATURE_RULE_VERSION,
            "jev_enabled": jev is not None,
        }
        if jev is not None:
            stats |= {
                "jev_retried_sessions": len(jev_retries),
                "jev_outcome_due": len(outcome_due),
                "jev_pending_retry": await count_jev_retries(conn),
                **(jev_budget.as_dict() if jev_budget is not None else {}),
            }
        await put_state(conn, STATE_COMPUTED_THROUGH, until, stats)
        logger.info("prompt_quality.incremental.done", **stats)
        return stats
    finally:
        await unlock(conn)


async def run_backfill(
    conn: Any,
    *,
    since: datetime | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    progress: Callable[[BatchResult], None] | None = None,
    restart: bool = False,
    jev: JevClient | None = None,
    jev_only: bool = False,
    jev_budget: JevBudget | None = None,
) -> dict[str, Any]:
    """Walk every session (optionally ``last_event_at >= since``) by keyset.

    ``jev`` scores each interactive session as it is derived. ``jev_only`` (requires ``jev``)
    walks only the already-derived steered sessions whose last complete jev pass is missing or
    stale (:func:`~neura.telemetry.jev_scoring.list_jev_stale_page`), under its own cursor
    (:data:`STATE_JEV_CURSOR`); their deterministic rows are re-derived identically on the way.

    An unfiltered run saves ``{after, counters}`` under
    :data:`STATE_BACKFILL_CURSOR` after every page and resumes from it next
    time (``restart=True`` discards it). Failed sessions are queued in
    ``telemetry_prompt_quality_retry`` before the cursor moves past them.
    """
    if jev_only and jev is None:
        raise ValueError("jev_only needs a jev client")
    if not await try_lock(conn):
        return {"status": "locked"}
    try:
        resumable = since is None or jev_only
        cursor_key = STATE_JEV_CURSOR if jev_only else STATE_BACKFILL_CURSOR
        saved = await get_state(conn, cursor_key) if resumable else None
        if saved is not None and restart:
            await delete_state(conn, cursor_key)
            saved = None
        total = BatchResult()
        after: str | None = None
        if saved is not None and saved[0] is not None:
            snapshot, details = saved
            after = details.get("after")
            for k in BatchResult._COUNTERS:
                setattr(total, k, int(details.get(k) or 0))
            total.by_mode = {k: int(v) for k, v in (details.get("by_mode") or {}).items()}
            resumed = True
        else:
            snapshot = await db_now(conn)
            resumed = False
        while True:
            if jev_only:
                page = await list_jev_stale_page(conn, after_id=after, limit=batch_size)
            else:
                page = await list_session_page(conn, after_id=after, limit=batch_size, since=since)
            if not page:
                break
            total.merge(await _derive_and_settle(conn, page, jev, budget=jev_budget))
            after = page[-1]
            if resumable:
                await put_state(conn, cursor_key, snapshot, {"after": after, **total.as_dict()})
            if progress is not None:
                progress(total)
        stats = {
            "status": "completed",
            **total.as_dict(),
            "mode": "jev_only" if jev_only else "backfill",
            "resumed": resumed,
            "pending_retry": await count_pending_retries(conn),
            "feature_rule_version": FEATURE_RULE_VERSION,
            "jev_enabled": jev is not None,
        }
        if jev is not None:
            stats["jev_pending_retry"] = await count_jev_retries(conn)
        if jev_only:
            await put_state(conn, STATE_JEV_LAST_RUN, snapshot, stats)
            await delete_state(conn, STATE_JEV_CURSOR)
        elif resumable:
            await put_state(conn, STATE_COMPUTED_THROUGH, snapshot, stats)
            await delete_state(conn, STATE_BACKFILL_CURSOR)
        logger.info("prompt_quality.backfill.done", **stats)
        return stats
    finally:
        await unlock(conn)
