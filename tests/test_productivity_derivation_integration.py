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
        user: str = USER,
    ) -> str:
        sid = await self.conn.fetchval(
            "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, started_at, "
            "last_event_at, originator, repo_name, cwd) "
            "VALUES ($1, $2, $3, $4, $5, $6, 'neura', '/code/neura') RETURNING id::text",
            user,
            tool,
            f"ext-{uuid.uuid4()}",
            T0,
            last,
            originator,
        )
        self.seq[sid] = 0
        return sid

    async def event(
        self,
        sid: str,
        typ: str,
        at: datetime,
        payload: dict,
        *,
        ingested_at: datetime | None = None,
    ) -> str:
        self.seq[sid] += 1
        return await self.conn.fetchval(
            "INSERT INTO telemetry_events (session_id, seq, idempotency_key, type, payload, "
            "occurred_at, ingested_at) VALUES ($1::uuid, $2, $3, $4, $5::jsonb, $6, "
            "coalesce($7, CURRENT_TIMESTAMP)) RETURNING id::text",
            sid,
            self.seq[sid],
            str(uuid.uuid4()),
            typ,
            json.dumps(payload),
            at,
            ingested_at,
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

    # Freshness is the ingest watermark: the DB clock when the walk began,
    # i.e. after every seeded event was ingested.
    state = await conn.fetchrow(
        "SELECT value_at FROM telemetry_productivity_state WHERE key = 'computed_through'"
    )
    newest = await conn.fetchval("SELECT max(ingested_at) FROM telemetry_events")
    assert state["value_at"] >= newest
    assert (
        await conn.fetchval(
            "SELECT count(*) FROM telemetry_productivity_state WHERE key = 'backfill_cursor'"
        )
        == 0
    )


async def test_rerun_is_idempotent_and_incremental_picks_recent_sessions(conn):
    await _seed_world(conn)
    await run_backfill(conn, now=T0 + timedelta(hours=1))
    before = await conn.fetchval("SELECT count(*) FROM telemetry_fact_prompts")
    stats = await run_incremental(conn, lookback_hours=3)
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


async def _hour(conn: asyncpg.Connection, user: str, hour: datetime) -> asyncpg.Record | None:
    return await conn.fetchrow(
        "SELECT * FROM telemetry_productivity_hourly WHERE user_id = $1 AND hour = $2", user, hour
    )


async def _age_everything(conn: asyncpg.Connection) -> None:
    """Pretend all seeded rows were ingested a day ago (only new rows are "changed")."""
    await conn.execute("UPDATE telemetry_sessions SET created_at = now() - interval '2 days'")
    await conn.execute("UPDATE telemetry_events SET ingested_at = now() - interval '2 days'")
    await conn.execute(
        "UPDATE telemetry_productivity_state SET value_at = now() - interval '1 day' "
        "WHERE key = 'computed_through'"
    )


async def test_incremental_picks_up_late_upload_of_old_events(conn):
    """A daemon catching up days later uploads events with old ``occurred_at``."""
    await _seed_world(conn)
    s = _Seeder(conn)
    old = T0 - timedelta(days=3)
    late = await s.session(last=old)
    await run_incremental(conn)
    await _age_everything(conn)
    await run_incremental(conn)
    # The session existed already; its events arrive now, days after they happened.
    await s.event(late, "user_message", old, _human("an old prompt uploaded late"))
    stats = await run_incremental(conn)
    assert stats["sessions"] >= 1
    assert (
        await conn.fetchval(
            "SELECT count(*) FROM telemetry_fact_prompts WHERE session_id = $1::uuid", late
        )
        == 1
    )
    h = await _hour(conn, USER, old)
    assert h is not None and h["human_prompts"] == 1


async def test_incremental_covers_everything_ingested_while_the_cron_was_down(conn):
    s = _Seeder(conn)
    await conn.execute(
        "INSERT INTO telemetry_productivity_state (key, value_at) "
        "VALUES ('computed_through', now() - interval '10 hours')"
    )
    sid = await s.session()
    await conn.execute("UPDATE telemetry_sessions SET created_at = now() - interval '6 hours'")
    await s.event(
        sid,
        "user_message",
        T0,
        _human("ingested while the worker was down"),
        ingested_at=datetime.now(UTC) - timedelta(hours=6),
    )
    before = datetime.now(UTC)
    stats = await run_incremental(conn, lookback_hours=3)
    assert stats["sessions"] == 1
    assert await conn.fetchval("SELECT count(*) FROM telemetry_fact_prompts") == 1
    through = await conn.fetchval(
        "SELECT value_at FROM telemetry_productivity_state WHERE key = 'computed_through'"
    )
    assert through >= before - timedelta(seconds=5)


async def test_session_user_change_clears_the_previous_owners_hours(conn):
    ids = await _seed_world(conn)
    await run_backfill(conn)
    assert (await _hour(conn, USER, T0))["human_prompts"] == 2
    await _age_everything(conn)
    await conn.execute(
        "UPDATE telemetry_sessions SET user_id = 'user-prod-2' WHERE id = $1::uuid",
        ids["steered"],
    )
    s = _Seeder(conn)
    s.seq[ids["steered"]] = 50
    await s.event(ids["steered"], "assistant_message", T0 + timedelta(minutes=14), {"x": 1})
    await run_incremental(conn)
    old_owner = await _hour(conn, USER, T0)
    assert old_owner is None or old_owner["human_prompts"] == 0
    assert (await _hour(conn, "user-prod-2", T0))["human_prompts"] == 2


async def test_rebuild_covers_the_old_span_when_a_prompt_disappears(conn):
    s = _Seeder(conn)
    sid = await s.session()
    early = await s.event(sid, "user_message", T0 - timedelta(hours=5), _human("early prompt"))
    await s.event(sid, "user_message", T0, _human("later prompt"))
    await run_backfill(conn)
    assert (await _hour(conn, USER, T0 - timedelta(hours=5)))["human_prompts"] == 1
    await _age_everything(conn)
    await conn.execute("DELETE FROM telemetry_events WHERE id = $1::uuid", early)
    await s.event(sid, "assistant_message", T0 + timedelta(minutes=1), {"type": "assistant"})
    await run_incremental(conn)
    stale = await _hour(conn, USER, T0 - timedelta(hours=5))
    assert stale is None or stale["human_prompts"] == 0


async def test_rebuild_reaches_back_for_engaged_blocks_extended_into_the_previous_hour(conn):
    s = _Seeder(conn)
    a = await s.session()
    await s.event(a, "user_message", T0 - timedelta(minutes=10), _human("before the hour"))
    await run_backfill(conn)
    assert (await _hour(conn, USER, T0 - timedelta(hours=1)))["engaged_minutes"] == 5
    await _age_everything(conn)
    # A new prompt at 10:02 (another session) joins the 09:50 prompt into one
    # block 09:50-10:07, so hour 09 grows to 10 min although nothing new
    # happened in it: the rebuild must reach back past 10:00.
    b = await s.session()
    await s.event(b, "user_message", T0 + timedelta(minutes=2), _human("after the hour"))
    await run_incremental(conn)
    assert (await _hour(conn, USER, T0 - timedelta(hours=1)))["engaged_minutes"] == 10
    assert (await _hour(conn, USER, T0))["engaged_minutes"] == 7


async def test_interrupted_full_backfill_resumes_from_its_cursor(conn, monkeypatch):
    from neura.telemetry import productivity_derivation as pd

    await _seed_world(conn)
    real = pd.derive_session_batch
    calls: list[list[str]] = []

    async def failing(c, page):
        calls.append(list(page))
        if len(calls) == 2:
            raise TimeoutError("job cancelled")
        return await real(c, page)

    monkeypatch.setattr(pd, "derive_session_batch", failing)
    with pytest.raises(TimeoutError):
        await run_backfill(conn, batch_size=1)
    saved = await conn.fetchval(
        "SELECT details->>'after' FROM telemetry_productivity_state WHERE key = 'backfill_cursor'"
    )
    assert saved == calls[0][0]

    monkeypatch.setattr(pd, "derive_session_batch", real)
    seen: list[list[str]] = []

    async def recording(c, page):
        seen.append(list(page))
        return await real(c, page)

    monkeypatch.setattr(pd, "derive_session_batch", recording)
    stats = await run_backfill(conn, batch_size=1)
    assert stats["resumed"] is True and stats["status"] == "completed"
    assert calls[0] not in seen  # the finished page is not redone
    assert stats["sessions"] == 3
    assert (
        await conn.fetchval(
            "SELECT count(*) FROM telemetry_productivity_state WHERE key = 'backfill_cursor'"
        )
        == 0
    )
    assert (await _hour(conn, USER, T0))["human_prompts"] == 2


async def test_codex_and_grok_prompts_survive_the_tool_result_filter(conn):
    """The SQL tool-result filter must not drop payloads without ``message.content``.

    Codex nests the prompt under ``payload.message`` (a string) and Grok puts
    it in top-level ``content``; ``payload->'message'->'content'`` is NULL for
    both, and ``NOT (NULL ...)`` is NULL, which WHERE treats as false.
    """
    s = _Seeder(conn)
    codex = await s.session(tool="codex", originator="codex_cli_rs")
    await s.event(
        codex,
        "user_message",
        T0,
        {"type": "event_msg", "payload": {"type": "user_message", "message": "Refactor parser"}},
    )
    grok = await s.session(tool="grok")
    await s.event(
        grok,
        "user_message",
        T0 + timedelta(minutes=1),
        {"type": "user", "content": "<user_query>\nship the fix\n</user_query>"},
    )
    await run_backfill(conn)
    rows = await conn.fetch(
        "SELECT session_id::text AS sid, kind FROM telemetry_fact_prompts ORDER BY occurred_at"
    )
    assert [r["sid"] for r in rows] == [codex, grok]
    classes = dict(
        await conn.fetch(
            "SELECT session_id::text, session_class FROM telemetry_fact_productivity_sessions"
        )
    )
    assert classes == {codex: "interactive", grok: "interactive"}
