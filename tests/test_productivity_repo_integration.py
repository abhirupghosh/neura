"""Integration tests for the ``/api/productivity`` SQL (project 032).

Opt in with ``TELEMETRY_TEST_DATABASE_URL`` (Timescale, telemetry migrations
at head). Seeds the migration-018 fact tables directly and checks that the
SQL aggregates equal the Python reference math in
:mod:`neura.telemetry.productivity`.
"""

from __future__ import annotations

import os
import random
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import asyncpg
import pytest
import pytest_asyncio

from neura.db.connection import DatabasePool
from neura.db.repositories.productivity_repo import ProductivityRepository
from neura.telemetry.productivity import length_bucket, prompt_stats, question_stats

_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)

T0 = datetime(2026, 9, 1, tzinfo=UTC)
KOLKATA = ZoneInfo("Asia/Kolkata")


@pytest_asyncio.fixture
async def repo() -> AsyncIterator[ProductivityRepository]:
    assert _DSN is not None
    url = urlparse(_DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
    pool = DatabasePool(
        host=url.hostname or "localhost",
        port=url.port or 5432,
        user=url.username or "",
        password=url.password or "",
        db=url.path.lstrip("/"),
    )
    await pool.connect()
    assert pool.pool is not None
    async with pool.pool.acquire() as c:
        await c.execute("TRUNCATE telemetry_sessions, telemetry_devices CASCADE")
    try:
        yield ProductivityRepository(pool)
    finally:
        await pool.disconnect()


async def _session(
    c: asyncpg.Connection,
    user: str,
    *,
    first: datetime,
    last: datetime,
    minutes: list[int] | None = None,
    cls: str = "interactive",
    repo_label: str = "neura",
) -> str:
    sid = await c.fetchval(
        "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, started_at, "
        "last_event_at) VALUES ($1, 'claude', $2, $3, $4) RETURNING id::text",
        user,
        f"ext-{uuid.uuid4()}",
        first,
        last,
    )
    mins = minutes if minutes is not None else []
    await c.execute(
        "INSERT INTO telemetry_fact_productivity_sessions (session_id, user_id, tool, "
        "session_class, repo_label, first_active_at, last_active_at, active_minutes, "
        "active_minute_list, human_prompts, prompt_chars) "
        "VALUES ($1::uuid, $2, 'claude', $3, $4, $5, $6, $7, $8, 0, 0)",
        sid,
        user,
        cls,
        repo_label,
        first,
        last,
        len(mins),
        mins,
    )
    return sid


async def _prompt(c, sid: str, user: str, idx: int, at: datetime, **kw) -> dict:
    row = {
        "session_id": sid,
        "occurred_at": at,
        "kind": kw.get("kind", "human"),
        "chars": kw.get("chars", 10),
        "words": kw.get("words", 2),
        "agent_run_sec": kw.get("agent_run_sec", 60.0),
        "human_wait_sec": kw.get("human_wait_sec"),
    }
    await c.execute(
        "INSERT INTO telemetry_fact_prompts (session_id, prompt_index, user_id, occurred_at, "
        "tool, repo_label, kind, chars, words, length_bucket, agent_run_sec, human_wait_sec) "
        "VALUES ($1::uuid, $2, $3, $4, 'claude', 'neura', $5, $6, $7, $8, $9, $10)",
        sid,
        idx,
        user,
        at,
        row["kind"],
        row["chars"],
        row["words"],
        length_bucket(row["chars"]),
        row["agent_run_sec"],
        row["human_wait_sec"],
    )
    return row


async def test_summary_sql_aggregates_equal_the_reference_math(repo):
    rnd = random.Random(7)
    expected: dict[str, list[dict]] = {}
    questions: dict[str, list[dict]] = {}
    async with repo._db.pool.acquire() as c:
        for user in ("u-a", "u-b"):
            for _s in range(6):
                sid = await _session(c, user, first=T0, last=T0 + timedelta(days=20))
                for i in range(rnd.randint(1, 9)):
                    at = T0 + timedelta(minutes=rnd.randint(0, 20 * 24 * 60))
                    row = await _prompt(
                        c,
                        sid,
                        user,
                        i + 1,
                        at,
                        kind=rnd.choice(["human", "human", "slash"]),
                        chars=rnd.choice([3, 19, 20, 150, 499, 500, 2400]),
                        words=rnd.randint(1, 300),
                        agent_run_sec=rnd.random() * 900,
                        human_wait_sec=rnd.choice([None, rnd.random() * 1800]),
                    )
                    expected.setdefault(user, []).append(row)
                for j in range(rnd.randint(0, 3)):
                    q = {
                        "session_class": rnd.choice(["interactive", "headless_agent"]),
                        "is_plan_approval": rnd.random() < 0.3,
                        "answered": rnd.random() < 0.7,
                        "answer_latency_sec": rnd.choice([None, rnd.random() * 600]),
                        "picked_first_option": rnd.random() < 0.5,
                    }
                    await c.execute(
                        "INSERT INTO telemetry_fact_agent_questions (session_id, "
                        "source_event_id, user_id, occurred_at, tool, tool_name, "
                        "is_plan_approval, in_subagent, session_class, repo_label, questions, "
                        "options, answered, answer_latency_sec, rejected, answer_chars, "
                        "picked_first_option, custom_answer) VALUES ($1::uuid, $2::uuid, $3, "
                        "$4, 'claude', 'AskUserQuestion', $5, false, $6, 'neura', 1, 2, $7, "
                        "$8, false, 0, $9, false)",
                        sid,
                        str(uuid.uuid4()),
                        user,
                        T0 + timedelta(hours=j + 1),
                        q["is_plan_approval"],
                        q["session_class"],
                        q["answered"],
                        q["answer_latency_sec"],
                        q["picked_first_option"],
                    )
                    questions.setdefault(user, []).append(q)

    end = T0 + timedelta(days=30)
    got = {r["user_id"]: r for r in await repo.summary_prompt_stats(None, T0, end, "Asia/Kolkata")}
    for user, rows in expected.items():
        want = prompt_stats(rows, lambda d: d.astimezone(KOLKATA).date())
        have = {k: got[user][k] for k in want}
        assert have == pytest.approx(want), user
    got_q = {r["user_id"]: r for r in await repo.summary_question_stats(None, T0, end)}
    for user, rows in questions.items():
        want = question_stats(rows)
        assert {k: got_q[user][k] for k in want} == pytest.approx(want), user


async def test_session_breakdown_counts_only_activity_inside_the_window(repo):
    day1, day2 = T0, T0 + timedelta(days=1)
    minute = int(day1.timestamp() // 60)
    async with repo._db.pool.acquire() as c:
        # 120 active minutes on day 1, 30 on day 2; 3 prompts day 1, 1 on day 2.
        sid = await _session(
            c,
            "u-a",
            first=day1,
            last=day2 + timedelta(minutes=30),
            minutes=list(range(minute, minute + 120)) + list(range(minute + 1440, minute + 1470)),
        )
        for i in range(3):
            await _prompt(c, sid, "u-a", i + 1, day1 + timedelta(minutes=i), chars=100)
        await _prompt(c, sid, "u-a", 4, day2 + timedelta(minutes=5), chars=40)
    (row,) = await repo.session_breakdown(["u-a"], day2, day2 + timedelta(days=1), "repo_label")
    assert row["sessions"] == 1
    assert row["prompts"] == 1 and row["chars"] == 40
    assert float(row["agent_hours"]) == pytest.approx(0.5)


async def test_reads_run_under_a_statement_timeout(repo):
    (row,) = await repo._execute("SHOW statement_timeout")
    assert row["statement_timeout"] not in ("0", "0ms")


# ---------------------------------------------------------------- project 035


async def _root(
    c,
    user: str,
    *,
    parent: str | None = None,
    model: str = "claude-opus-4-8",
    tokens: int = 1_000_000,
    at: datetime = T0,
) -> str:
    sid = await c.fetchval(
        "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, started_at, "
        "lineage_root_id) VALUES ($1, 'claude', $2, $3, $4::uuid) RETURNING id::text",
        user,
        f"ext-{uuid.uuid4()}",
        at,
        parent,
    )
    await c.execute(
        "INSERT INTO telemetry_fact_sessions (session_id, user_id, provider, started_at, "
        "dominant_model, total_input_tokens, total_cache_read_tokens) "
        "VALUES ($1::uuid, $2, 'claude', $3, $4, $5, $6)",
        sid,
        user,
        at,
        model,
        tokens,
        tokens,
    )
    await _usage_event(c, sid, user, model, tokens, at=at)
    return sid


async def _usage_event(c, sid, user, model, tokens, *, at=T0, provider="claude") -> None:
    """One priced usage fact. ``model=None`` mimics a Codex ``token_usage`` line."""
    seq = await c.fetchval(
        "SELECT COALESCE(max(seq), -1) + 1 FROM telemetry_events WHERE session_id = $1::uuid", sid
    )
    event_id = await c.fetchval(
        "INSERT INTO telemetry_events (session_id, seq, idempotency_key, type, payload, "
        "occurred_at) VALUES ($1::uuid, $2, $3, 'assistant_message', '{}'::jsonb, $4) "
        "RETURNING id::text",
        sid,
        seq,
        str(uuid.uuid4()),
        at,
    )
    await c.execute(
        "INSERT INTO telemetry_fact_events (session_id, user_id, occurred_at, event_type, "
        "provider, source_event_id, gen_ai_response_model, input_tokens, cache_read_tokens) "
        "VALUES ($1::uuid, $2, $3, 'assistant_message', $4, $5::uuid, $6, $7, $8)",
        sid,
        user,
        at,
        provider,
        event_id,
        model,
        tokens,
        tokens,
    )


async def _digest(c, root: str, user: str, *, hours: float | None, useful: bool = True) -> None:
    await c.execute(
        "INSERT INTO telemetry_session_digests (family_root_session_id, user_id, tool, title, "
        "model, prompt_version, redaction_version, useful_work, complexity, human_equiv_hours, "
        "family_last_activity_at) VALUES ($1::uuid, $2, 'claude', 'Fix it', 'm', '3', 'r', "
        "$3, 'medium', $4, $5)",
        root,
        user,
        useful,
        hours,
        T0,
    )


async def test_agent_cost_rows_group_children_under_their_root(repo):
    async with repo._db.pool.acquire() as c:
        root = await _root(c, "u1")
        # A child started after the window still counts: the family is selected by
        # when its ROOT started, the same rule the hours use.
        child = await _root(
            c, "u1", parent=root, model="claude-haiku-4-5", tokens=10, at=T0 + timedelta(days=5)
        )
        # Per-event pricing: a second model inside the root session, and an event
        # with no model that falls back to the session's dominant model.
        await _usage_event(c, root, "u1", "claude-sonnet-4-6", 7)
        await _usage_event(c, child, "u1", None, 3)
        await _root(c, "u2")
    rows = await repo.agent_cost_rows(["u1"], T0 - timedelta(days=1), T0 + timedelta(days=1))
    assert {(r["root_id"], r["model"], r["sessions"], r["input_tokens"]) for r in rows} == {
        (root, "claude-opus-4-8", 2, 1_000_000),
        (root, "claude-sonnet-4-6", 2, 7),
        (root, "claude-haiku-4-5", 2, 13),
    }
    assert all(r["cache_read_tokens"] is not None for r in rows)


async def test_calibration_round_trip_and_candidates(repo):
    async with repo._db.pool.acquire() as c:
        root = await _root(c, "u1")
        child = await _root(c, "u1", parent=root)
        other = await _root(c, "u1")
        await _digest(c, root, "u1", hours=6.0)
        await _digest(c, other, "u1", hours=2.0)
    assert await repo.family_owner(root) == "u1"
    assert await repo.family_owner(child) is None  # not a family root
    assert {r["root_session_id"] for r in await repo.calibration_candidates("u1", 10)} == {
        root,
        other,
    }
    first = await repo.insert_calibration(root, "u1", 4.0, None)
    again = await repo.insert_calibration(root, "u1", 9.0, "re-thought")
    assert first["root_session_id"] == root and again is None  # write-once
    assert await repo.has_calibration(root) and not await repo.has_calibration(other)
    assert [r["root_session_id"] for r in await repo.calibration_candidates("u1", 10)] == [other]
    now = datetime.now(UTC)
    (pair,) = await repo.calibration_pairs(
        ["u1"], now - timedelta(hours=1), now + timedelta(hours=1)
    )
    assert (pair["self_reported_hours"], pair["human_equiv_hours"], pair["complexity"]) == (
        4.0,
        6.0,
        "medium",
    )


async def test_root_signals_fold_family_prs_digest_and_loops(repo):
    async with repo._db.pool.acquire() as c:
        root = await _root(c, "u1")
        child = await _root(c, "u1", parent=root)
        await c.execute(
            "UPDATE telemetry_fact_sessions SET stuck_loop_detected = true "
            "WHERE session_id = $1::uuid",
            child,
        )
        await _digest(c, root, "u1", hours=6.0)
        for sid, number, confidence in ((root, 7, "high"), (child, 8, "medium"), (child, 9, "low")):
            await c.execute(
                "INSERT INTO telemetry_session_prs (session_id, repo_owner, repo_name, pr_number, "
                "source, confidence, first_seen_at) VALUES ($1::uuid, 'abhirupghosh', 'neura', $2, "
                "'branch', $3, $4)",
                sid,
                number,
                confidence,
                T0,
            )
        lone = await _root(c, "u1")
    rows = await repo.root_signals(["u1"], T0 - timedelta(days=1), T0 + timedelta(days=1))
    by_root = {r["root_id"]: r for r in rows}
    assert set(by_root) == {root, lone}
    fam = by_root[root]
    assert (fam["useful_work"], fam["human_equiv_hours"], fam["prompt_version"]) == (True, 6.0, "3")
    assert fam["stuck"] is True and fam["dead_ends"] is False
    assert sorted(fam["prs"]) == ["abhirupghosh/neura#7", "abhirupghosh/neura#8"]  # low dropped
    assert by_root[lone]["prs"] is None and by_root[lone]["useful_work"] is None


async def test_active_days_count_engaged_utc_days(repo):
    async with repo._db.pool.acquire() as c:
        # The fixture's TRUNCATE doesn't reach this table.
        await c.execute("DELETE FROM telemetry_productivity_hourly WHERE user_id = 'u1'")
        for hour, minutes in (
            (T0, 5),
            (T0 + timedelta(hours=3), 9),
            (T0 + timedelta(days=1), 0),
            (T0 + timedelta(days=2), 1),
        ):
            await c.execute(
                "INSERT INTO telemetry_productivity_hourly (user_id, hour, engaged_minutes) "
                "VALUES ('u1', $1, $2)",
                hour,
                minutes,
            )
    assert await repo.active_days(["u1"], T0, T0 + timedelta(days=3)) == {"u1": 2}
