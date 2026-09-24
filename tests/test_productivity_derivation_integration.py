"""Integration tests for the productivity derivation (project 032).

Opt in with ``TELEMETRY_TEST_DATABASE_URL`` pointing at a TimescaleDB with the
telemetry Alembic tree at head (migration 018). Seeds raw sessions / events /
fact-event rows, runs :func:`run_backfill` / :func:`run_incremental`, and
checks the derived rows against hand-computed values.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio

from neura.telemetry.productivity_derivation import run_backfill, run_incremental

_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)

T0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
USER = "user-prod-1"


@pytest_asyncio.fixture
async def conn() -> AsyncIterator[asyncpg.Connection]:
    assert _DSN is not None
    c = await asyncpg.connect(_DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        await c.execute(
            "TRUNCATE telemetry_sessions, telemetry_devices, telemetry_productivity_hourly, "
            "telemetry_productivity_state CASCADE"
        )
        yield c
    finally:
        await c.close()


class _Seeder:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self.conn = conn
        self.seq: dict[str, int] = {}

    async def session(
        self,
        *,
        tool: str = "claude",
        originator: str | None = None,
        last: datetime = T0 + timedelta(minutes=14),
    ) -> str:
        sid = await self.conn.fetchval(
            "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, started_at, "
            "last_event_at, originator, repo_name, cwd) "
            "VALUES ($1, $2, $3, $4, $5, $6, 'neura', '/code/neura') RETURNING id::text",
            USER,
            tool,
            f"ext-{uuid.uuid4()}",
            T0,
            last,
            originator,
        )
        self.seq[sid] = 0
        return sid

    async def event(self, sid: str, typ: str, at: datetime, payload: dict) -> str:
        self.seq[sid] += 1
        return await self.conn.fetchval(
            "INSERT INTO telemetry_events (session_id, seq, idempotency_key, type, payload, "
            "occurred_at) VALUES ($1::uuid, $2, $3, $4, $5::jsonb, $6) RETURNING id::text",
            sid,
            self.seq[sid],
            str(uuid.uuid4()),
            typ,
            json.dumps(payload),
            at,
        )


def _human(text: str) -> dict:
    return {"type": "user", "userType": "external", "message": {"role": "user", "content": text}}


def _tool_result(cid: str, text: str) -> dict:
    return {
        "type": "user",
        "userType": "external",
        "message": {"content": [{"type": "tool_result", "tool_use_id": cid, "content": text}]},
    }


async def _seed_world(conn: asyncpg.Connection) -> dict[str, str]:
    s = _Seeder(conn)
    m = lambda n: T0 + timedelta(minutes=n)  # noqa: E731
    steered = await s.session()
    await s.event(steered, "user_message", m(0), _human("Fix the bug in foo please"))
    await s.event(steered, "assistant_message", m(0.5), {"type": "assistant"})
    await s.event(steered, "user_message", m(1), _tool_result("toolu_x", "ok"))
    await s.event(steered, "assistant_message", m(3), {"type": "assistant"})
    await s.event(steered, "user_message", m(10), _human("/commit"))
    call = {
        "type": "assistant",
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_q",
                    "name": "AskUserQuestion",
                    "input": {
                        "questions": [
                            {
                                "question": "Which approach?",
                                "options": [{"label": "Option A"}, {"label": "Option B"}],
                            }
                        ]
                    },
                }
            ]
        },
    }
    call_id = await s.event(steered, "tool_call", m(11), call)
    await conn.execute(
        "INSERT INTO telemetry_fact_events (session_id, user_id, occurred_at, event_type, "
        "provider, tool_call_id, tool_name_raw, is_sidechain, source_event_id) "
        "VALUES ($1::uuid, $2, $3, 'tool_call', 'claude', 'toolu_q', 'AskUserQuestion', false, "
        "$4::uuid)",
        steered,
        USER,
        m(11),
        call_id,
    )
    await s.event(
        steered,
        "user_message",
        m(13),
        _tool_result("toolu_q", 'User has answered your questions: "Which approach?"="Option A"'),
    )
    headless = await s.session(tool="codex", originator="codex_exec")
    await s.event(
        headless,
        "event_msg",
        m(2),
        {"type": "event_msg", "payload": {"type": "user_message", "message": "do it"}},
    )
    await s.event(headless, "event_msg", m(5), {"type": "event_msg"})
    sub = await s.session()
    await s.event(sub, "user_message", m(4), {**_human("You are a helper"), "isSidechain": True})
    return {"steered": steered, "headless": headless, "sub": sub}


async def test_backfill_derives_sessions_prompts_questions_and_hourly(conn):
    ids = await _seed_world(conn)
    stats = await run_backfill(conn, now=T0 + timedelta(hours=1))
    assert stats["status"] == "completed" and stats["errors"] == 0
    assert stats["sessions"] == 3

    classes = {
        r["session_id"]: r["session_class"]
        for r in await conn.fetch(
            "SELECT session_id::text, session_class FROM telemetry_fact_productivity_sessions"
        )
    }
    assert classes == {
        ids["steered"]: "interactive",
        ids["headless"]: "headless_agent",
        ids["sub"]: "claude_subagent_transcript",
    }

    prompts = await conn.fetch(
        "SELECT prompt_index, kind, chars, agent_run_sec, human_wait_sec, repo_label "
        "FROM telemetry_fact_prompts ORDER BY prompt_index"
    )
    assert [(p["kind"], p["chars"]) for p in prompts] == [("human", 25), ("slash", 7)]
    # Prompt 1: last activity before prompt 2 is minute 3 -> run 4 min, wait 6 min.
    assert prompts[0]["agent_run_sec"] == 240 and prompts[0]["human_wait_sec"] == 360
    # Prompt 2: activity through minute 13 -> run 4 min, no next prompt.
    assert prompts[1]["agent_run_sec"] == 240 and prompts[1]["human_wait_sec"] is None
    assert prompts[0]["repo_label"] == "neura"

    q = await conn.fetchrow("SELECT * FROM telemetry_fact_agent_questions")
    assert q["answered"] is True
    assert q["answer_latency_sec"] == 120
    assert q["picked_first_option"] is True
    assert q["options"] == 2 and q["questions"] == 1
    assert q["question_preview"] == "Which approach?"

    h = await conn.fetchrow(
        "SELECT * FROM telemetry_productivity_hourly WHERE user_id = $1 AND hour = $2", USER, T0
    )
    assert h["human_prompts"] == 2 and h["slash_commands"] == 1
    assert h["engaged_minutes"] == 15  # one block 10:00-10:10, +5 min tail
    assert h["agent_minutes_steered"] == 6  # minutes 0,1,3,10,11,13
    assert h["agent_minutes_background"] == 3  # headless 2,5 + subagent 4
    assert h["subagent_runs"] == 1 and h["headless_runs"] == 1
    assert h["sessions_started_steered"] == 1 and h["distinct_sessions_steered"] == 1
    assert h["agent_questions_asked"] == 1 and h["agent_questions_answered"] == 1
    assert h["question_answer_minutes"] == pytest.approx(2.0)
    assert h["agent_run_minutes_after_prompts"] == pytest.approx(8.0)
    assert h["human_wait_minutes"] == pytest.approx(6.0)
    assert h["peak_concurrent_steered"] == 1

    state = await conn.fetchrow("SELECT value_at FROM telemetry_productivity_state")
    assert state["value_at"] == T0 + timedelta(hours=1)


async def test_rerun_is_idempotent_and_incremental_picks_recent_sessions(conn):
    await _seed_world(conn)
    await run_backfill(conn, now=T0 + timedelta(hours=1))
    before = await conn.fetchval("SELECT count(*) FROM telemetry_fact_prompts")
    stats = await run_incremental(conn, lookback_hours=3, now=T0 + timedelta(hours=1))
    assert stats["sessions"] == 3
    assert await conn.fetchval("SELECT count(*) FROM telemetry_fact_prompts") == before
    assert await conn.fetchval("SELECT count(*) FROM telemetry_productivity_hourly") == 1


async def test_concurrent_run_is_locked_out(conn):
    assert _DSN is not None
    other = await asyncpg.connect(_DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        await other.execute("SELECT pg_advisory_lock(hashtext('neura.productivity_rollup'))")
        assert (await run_incremental(conn))["status"] == "locked"
    finally:
        await other.close()
