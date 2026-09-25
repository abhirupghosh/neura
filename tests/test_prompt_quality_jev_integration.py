"""Integration tests for jev ingestion scoring in the prompt-quality derivation (project 033).

Same opt-in as ``test_prompt_quality_derivation_integration.py``: set
``TELEMETRY_TEST_DATABASE_URL`` to a TimescaleDB with the telemetry tree at head (migration 021).
jev itself is respx-mocked; every request is checked for the ZDR provider option.
"""

from __future__ import annotations

import json
from datetime import timedelta

import respx

from neura.telemetry.jev import EVALUATE_URL, JevClient
from neura.telemetry.jev_questions import CURRENT_KEYS
from neura.telemetry.prompt_quality_derivation import (
    STATE_COMPUTED_THROUGH,
    STATE_JEV_LAST_RUN,
    run_backfill,
    run_incremental,
)
from tests.test_prompt_quality_derivation_integration import (  # noqa: F401  (pytestmark)
    _bash,
    _human,
    _result,
    _rows,
    _seed_claude,
    _seed_codex,
    _Seeder,
    m,
    pytestmark,
)
from tests.test_prompt_quality_derivation_integration import conn as _conn_fixture
from tests.test_telemetry_jev_scoring import jev_handler

conn = _conn_fixture  # same fixture: truncates the telemetry tables per test

_COUNTS = (
    "SELECT (SELECT count(*) FROM telemetry_fact_prompt_features), "
    "(SELECT count(*) FROM telemetry_fact_session_failure_modes), "
    "(SELECT count(*) FROM telemetry_fact_prompt_jev), "
    "(SELECT count(*) FROM telemetry_fact_session_outcomes), "
    "(SELECT count(*) FROM telemetry_fact_session_failure_modes WHERE jev_prob IS NOT NULL)"
)


async def _mode_rows(db) -> dict[tuple[str, str], dict]:
    rows = await _rows(
        db,
        "SELECT session_id::text AS sid, mode, rule_fired, jev_prob, jev_question_set, "
        "jev_input_hash, jev_prob >= 0.5 AS confirmed FROM telemetry_fact_session_failure_modes",
    )
    return {(r["sid"], r["mode"]): r for r in rows}


@respx.mock
async def test_backfill_with_jev_scores_prompts_modes_and_outcomes(conn):
    route = respx.post(EVALUATE_URL).mock(side_effect=jev_handler(tokens=100))
    seed = _Seeder(conn)
    claude, _ = await _seed_claude(seed)
    codex = await _seed_codex(seed)
    jev = JevClient("k")

    stats = await run_backfill(conn, jev=jev)
    assert stats["status"] == "completed" and stats["errors"] == 0 and stats["jev_errors"] == 0
    assert stats["jev_calls"] == route.call_count > 0
    assert stats["jev_tokens"] == 100 * route.call_count == jev.tokens_used

    prompts = await _rows(
        conn,
        "SELECT session_id::text AS sid, prompt_index, question_set, spec_score, task_type, "
        "vague_p, verification_p, input_tokens FROM telemetry_fact_prompt_jev "
        "ORDER BY session_id, prompt_index",
    )
    assert {(p["sid"], p["prompt_index"]) for p in prompts} == {
        (claude, 1),
        (claude, 2),
        (codex, 1),
    }
    p = prompts[0]
    assert p["question_set"] == "prompt_semantic.v2" and p["task_type"] == "bugfix"
    assert abs(p["spec_score"] - 0.8) < 1e-6 and abs(p["vague_p"] - 0.8) < 1e-6
    assert p["input_tokens"] == 100

    modes = await _mode_rows(conn)
    retry = modes[(claude, "retry_spiral")]
    assert retry["rule_fired"] and abs(retry["jev_prob"] - 0.8) < 1e-6 and retry["confirmed"]
    assert retry["jev_question_set"] == "failure_mode_confirm.v1"
    interruption = modes[(claude, "interruption")]
    assert interruption["jev_prob"] is None and interruption["confirmed"] is None

    outcomes = await _rows(
        conn,
        "SELECT session_id::text AS sid, outcome, beyond_ask_p, outcome_probs "
        "FROM telemetry_fact_session_outcomes",
    )
    assert {o["sid"] for o in outcomes} == {claude, codex}
    assert outcomes[0]["outcome"] == "partial"
    assert json.loads(outcomes[0]["outcome_probs"])["partial"] == 0.7

    stamps = await _rows(
        conn,
        "SELECT jev_question_sets, jev_input_tokens FROM telemetry_prompt_quality_sessions "
        "WHERE session_class = 'interactive'",
    )
    assert all(json.loads(s["jev_question_sets"]) == CURRENT_KEYS for s in stamps)
    assert sum(s["jev_input_tokens"] for s in stamps) == stats["jev_tokens"]

    effective = await _rows(
        conn,
        "SELECT effective_path_ref, effective_vague, spec_score, task_type "
        "FROM telemetry_prompt_quality_effective WHERE session_id = $1::uuid "
        "ORDER BY prompt_index",
        claude,
    )
    assert effective[0]["effective_path_ref"] is True and effective[0]["effective_vague"] is True
    eff_modes = {
        r["mode"]
        for r in await _rows(
            conn,
            "SELECT mode FROM telemetry_session_failure_modes_effective "
            "WHERE session_id = $1::uuid",
            claude,
        )
    }
    assert {"retry_spiral", "interruption"} <= eff_modes


@respx.mock
async def test_rerun_is_idempotent_and_asks_nothing_new(conn):
    route = respx.post(EVALUATE_URL).mock(side_effect=jev_handler())
    seed = _Seeder(conn)
    await _seed_claude(seed)
    await _seed_codex(seed)
    await run_backfill(conn, jev=JevClient("k"))
    calls, before = route.call_count, tuple(await conn.fetchrow(_COUNTS))

    await run_backfill(conn, jev=JevClient("k"), restart=True)
    stats = await run_incremental(conn, jev=JevClient("k"))
    assert route.call_count == calls and stats["jev_calls"] == 0
    assert tuple(await conn.fetchrow(_COUNTS)) == before

    # jev switched off: the deterministic re-derivation keeps every stored answer.
    await run_backfill(conn, restart=True)
    assert tuple(await conn.fetchrow(_COUNTS)) == before and route.call_count == calls


async def test_disabled_path_makes_no_requests_but_writes_candidates(conn):
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(sid, "user_message", m(0), _human("run pytest and fix what fails"))
    for i in range(2):  # two identical failures: below the strict rule, at the candidate one
        await seed.event(sid, "assistant_message", m(1 + i), _bash(f"toolu_{i:04d}", "pytest -x"))
        await seed.event(sid, "user_message", m(1.5 + i), _result(f"toolu_{i:04d}", "E", True))
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(EVALUATE_URL)
        stats = await run_backfill(conn)
        assert not route.called
    assert stats["jev_calls"] == 0 and stats["candidates"] == 1 and stats["jev_enabled"] is False
    row = (await _mode_rows(conn))[(sid, "retry_spiral")]
    assert row["rule_fired"] is False and row["jev_prob"] is None
    assert await conn.fetchval("SELECT count(*) FROM telemetry_fact_prompt_jev") == 0
    assert (
        await conn.fetchval("SELECT count(*) FROM telemetry_session_failure_modes_effective") == 0
    )


@respx.mock
async def test_jev_failure_does_not_block_facts_and_is_retried(conn):
    failing = respx.post(EVALUATE_URL).mock(
        side_effect=jev_handler(fail_names=frozenset({"retry_spiral"}))
    )
    seed = _Seeder(conn)
    claude, _ = await _seed_claude(seed)
    stats = await run_backfill(conn, jev=JevClient("k"))
    assert stats["errors"] == 0 and stats["jev_errors"] == 1 and stats["jev_pending_retry"] == 1
    assert await conn.fetchval("SELECT count(*) FROM telemetry_fact_prompt_features") == 2
    assert await conn.fetchval("SELECT count(*) FROM telemetry_fact_prompt_jev") == 2
    retry = await conn.fetchrow(
        "SELECT attempts, last_error FROM telemetry_prompt_quality_jev_retry"
    )
    assert retry["attempts"] == 1 and "retry_spiral" in retry["last_error"]
    assert (await _mode_rows(conn))[(claude, "retry_spiral")]["jev_prob"] is None
    stamp = await conn.fetchval("SELECT jev_question_sets FROM telemetry_prompt_quality_sessions")
    assert json.loads(stamp) == {}
    calls = failing.call_count

    respx.post(EVALUATE_URL).mock(side_effect=jev_handler())
    stats = await run_incremental(conn, lookback_hours=0, jev=JevClient("k"))
    assert stats["jev_retried_sessions"] == 1 and stats["jev_pending_retry"] == 0
    assert stats["jev_calls"] == 1  # only the failed question; prompts / outcome were kept
    assert (await _mode_rows(conn))[(claude, "retry_spiral")]["confirmed"] is True
    assert calls > 0


@respx.mock
async def test_jev_only_fills_already_derived_sessions_and_tracks_tokens(conn):
    route = respx.post(EVALUATE_URL).mock(side_effect=jev_handler(tokens=7))
    seed = _Seeder(conn)
    await _seed_claude(seed)
    await _seed_codex(seed)
    await run_backfill(conn)
    assert route.call_count == 0

    stats = await run_backfill(conn, jev=JevClient("k"), jev_only=True)
    assert stats["mode"] == "jev_only" and stats["interactive"] == 2
    assert stats["jev_tokens"] == 7 * route.call_count > 0
    saved = await conn.fetchval(
        "SELECT details FROM telemetry_productivity_state WHERE key = $1", STATE_JEV_LAST_RUN
    )
    assert json.loads(saved)["jev_tokens"] == stats["jev_tokens"]

    again = await run_backfill(conn, jev=JevClient("k"), jev_only=True)
    assert again["sessions"] == 0 and again["jev_calls"] == 0


@respx.mock
async def test_incremental_sweeps_idle_sessions_for_outcomes_and_records_tokens(conn):
    route = respx.post(EVALUATE_URL).mock(side_effect=jev_handler(tokens=3))
    seed = _Seeder(conn)
    sid = await _seed_codex(seed)
    await conn.execute(
        "UPDATE telemetry_sessions SET last_event_at = clock_timestamp() - interval '30 minutes' "
        "WHERE id = $1::uuid",
        sid,
    )
    await run_backfill(conn, jev=JevClient("k"))
    assert await conn.fetchval("SELECT count(*) FROM telemetry_fact_session_outcomes") == 0
    stamp = await conn.fetchval("SELECT jev_question_sets FROM telemetry_prompt_quality_sessions")
    assert "session_outcome" not in json.loads(stamp)

    await conn.execute(
        "UPDATE telemetry_sessions SET last_event_at = clock_timestamp() - $2::interval "
        "WHERE id = $1::uuid",
        sid,
        timedelta(hours=3),
    )
    calls = route.call_count
    stats = await run_incremental(conn, lookback_hours=0, jev=JevClient("k"))
    assert stats["jev_outcome_due"] == 1 and stats["jev_outcomes"] == 1
    assert route.call_count == calls + 1 and stats["jev_tokens"] == 3
    details = json.loads(
        await conn.fetchval(
            "SELECT details FROM telemetry_productivity_state WHERE key = $1",
            STATE_COMPUTED_THROUGH,
        )
    )
    assert details["jev_tokens"] == 3 and details["jev_enabled"] is True
    assert (await run_incremental(conn, lookback_hours=0, jev=JevClient("k")))[
        "jev_outcome_due"
    ] == 0
