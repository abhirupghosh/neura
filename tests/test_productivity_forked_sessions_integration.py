"""Forked / branched Claude transcripts must not double-count productivity facts.

Forking a Claude Code conversation writes a new transcript whose first lines
are the parent's, copied verbatim: same ``uuid``, same ``sessionId`` (the
parent's), same timestamps. Prod example: telemetry session ``7b8948a5-…``
(external id ``9d1acb31-…``) holds 420 ``user_message`` rows whose payload
``sessionId`` is ``c9488991-…`` — the external id of session ``72641f75-…``,
which holds the same ``uuid``s.

Opt in with ``TELEMETRY_TEST_DATABASE_URL`` (Timescale, telemetry migrations
at head), like ``test_productivity_derivation_integration.py``.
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

from neura.telemetry.productivity_derivation import (
    run_backfill,
    run_incremental,
    run_rederive_forks,
)

_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)

T0 = datetime(2026, 9, 20, 22, 56, tzinfo=UTC)
USER = "a0000000-0000-0000-0000-000000000001"
ORIG_EXT = "c9488991-b2b9-4d01-82f7-9f0601c27eb5"
FORK_EXT = "9d1acb31-0cb2-4a40-85eb-131bbcfec18c"


def m(n: float) -> datetime:
    return T0 + timedelta(minutes=n)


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

    async def session(self, ext: str, *, kind: str = "human_root") -> str:
        sid = await self.conn.fetchval(
            "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, started_at, "
            "last_event_at, repo_name, cwd, kind) "
            "VALUES ($1, 'claude', $2, $3, $4, 'neura', '/code/neura', $5) "
            "RETURNING id::text",
            USER,
            ext,
            T0,
            m(60),
            kind,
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


def _line(kind: str, session_ext: str, at: datetime, message: dict, **extra) -> dict:
    """A Claude Code transcript line as the daemon uploads it."""
    return {
        "type": kind,
        "uuid": str(uuid.uuid4()),
        "parentUuid": None,
        "sessionId": session_ext,
        "timestamp": at.isoformat().replace("+00:00", "Z"),
        "cwd": "/code/neura",
        "gitBranch": "main",
        "isSidechain": False,
        "userType": "external",
        "message": message,
        **extra,
    }


def _prompt(session_ext: str, at: datetime, text: str) -> dict:
    return _line("user", session_ext, at, {"role": "user", "content": text})


def _assistant(session_ext: str, at: datetime) -> dict:
    return _line("assistant", session_ext, at, {"role": "assistant", "content": []})


def _ask(session_ext: str, at: datetime, call_id: str) -> dict:
    return _line(
        "assistant",
        session_ext,
        at,
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": call_id,
                    "name": "AskUserQuestion",
                    "input": {
                        "questions": [{"question": "Which approach?", "options": [{"label": "A"}]}]
                    },
                }
            ],
        },
    )


def _answer(session_ext: str, at: datetime, call_id: str) -> dict:
    return _line(
        "user",
        session_ext,
        at,
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": call_id,
                    "content": 'User has answered your questions: "Which approach?"="A"',
                }
            ],
        },
    )


async def _history(s: _Seeder, sid: str) -> list[tuple[str, datetime, dict]]:
    """The original conversation: 2 prompts, an answered question, activity."""
    lines = [
        ("user_message", m(0), _prompt(ORIG_EXT, m(0), "Fix the flaky derivation test")),
        ("assistant_message", m(1), _assistant(ORIG_EXT, m(1))),
        ("tool_call", m(2), _ask(ORIG_EXT, m(2), "toolu_fork_q")),
        ("user_message", m(3), _answer(ORIG_EXT, m(3), "toolu_fork_q")),
        ("assistant_message", m(4), _assistant(ORIG_EXT, m(4))),
        ("user_message", m(10), _prompt(ORIG_EXT, m(10), "Now open the PR please")),
        ("assistant_message", m(12), _assistant(ORIG_EXT, m(12))),
    ]
    for typ, at, payload in lines:
        eid = await s.event(sid, typ, at, payload)
        if typ == "tool_call":
            await _fact_question(s.conn, sid, at, eid)
    return lines


async def _fact_question(conn: asyncpg.Connection, sid: str, at: datetime, eid: str) -> None:
    await conn.execute(
        "INSERT INTO telemetry_fact_events (session_id, user_id, occurred_at, event_type, "
        "provider, tool_call_id, tool_name_raw, is_sidechain, source_event_id) "
        "VALUES ($1::uuid, $2, $3, 'tool_call', 'claude', 'toolu_fork_q', 'AskUserQuestion', "
        "false, $4::uuid)",
        sid,
        USER,
        at,
        eid,
    )


async def _copy_into_fork(s: _Seeder, fork: str, lines: list[tuple[str, datetime, dict]]) -> None:
    """The fork file: the parent's lines verbatim, then its own continuation."""
    for typ, at, payload in lines:
        eid = await s.event(fork, typ, at, payload)
        if typ == "tool_call":
            await _fact_question(s.conn, fork, at, eid)
    await s.event(fork, "user_message", m(30), _prompt(FORK_EXT, m(30), "Try approach B"))
    await s.event(fork, "assistant_message", m(32), _assistant(FORK_EXT, m(32)))


async def _counts(conn: asyncpg.Connection, sid: str) -> tuple[int, int, str, int]:
    prompts = await conn.fetchval(
        "SELECT count(*) FROM telemetry_fact_prompts WHERE session_id = $1::uuid", sid
    )
    questions = await conn.fetchval(
        "SELECT count(*) FROM telemetry_fact_agent_questions WHERE session_id = $1::uuid", sid
    )
    row = await conn.fetchrow(
        "SELECT session_class, active_minutes FROM telemetry_fact_productivity_sessions "
        "WHERE session_id = $1::uuid",
        sid,
    )
    return prompts, questions, row["session_class"], row["active_minutes"]


async def _hour_total(conn: asyncpg.Connection, metric: str) -> int:
    return await conn.fetchval(
        f"SELECT coalesce(sum({metric}), 0) FROM telemetry_productivity_hourly WHERE user_id = $1",
        USER,
    )


async def test_fork_copies_are_not_counted_twice(conn):
    s = _Seeder(conn)
    orig = await s.session(ORIG_EXT)
    lines = await _history(s, orig)
    fork = await s.session(FORK_EXT)
    await _copy_into_fork(s, fork, lines)

    stats = await run_backfill(conn, now=m(120))
    assert stats["errors"] == 0

    assert await _counts(conn, orig) == (2, 1, "interactive", 7)
    # Only the fork's own prompt; the copied question and minutes belong to the original.
    assert await _counts(conn, fork) == (1, 0, "interactive", 2)
    assert await _hour_total(conn, "human_prompts") == 3
    assert await _hour_total(conn, "agent_questions_asked") == 1
    assert await _hour_total(conn, "agent_minutes_steered") == 9
    # Copied minutes do not make the two sessions look parallel.
    assert await _hour_total(conn, "parallel_minutes_2plus") == 0


async def test_uuidless_and_truncated_copies_do_not_add_fork_minutes(conn):
    s = _Seeder(conn)
    orig = await s.session(ORIG_EXT)
    lines = await _history(s, orig)
    big = _assistant(ORIG_EXT, m(20))
    await s.event(orig, "assistant_message", m(20), big)
    fork = await s.session(FORK_EXT)
    await _copy_into_fork(s, fork, lines)
    # The daemon truncates oversized lines: ``uuid`` survives, ``sessionId`` does not.
    truncated = {k: big[k] for k in ("type", "uuid", "cwd", "isSidechain")}
    await s.event(fork, "assistant_message", m(20), truncated | {"_neura_truncated": True})
    # Bookkeeping lines have no ``uuid`` but keep the parent's ``sessionId``.
    queue_op = {"type": "queue-operation", "operation": "dequeue", "sessionId": ORIG_EXT}
    await s.event(fork, "raw_event", m(40), queue_op)

    await run_backfill(conn, now=m(120))
    assert await _counts(conn, fork) == (1, 0, "interactive", 2)
    assert await _hour_total(conn, "agent_minutes_steered") == 10


async def test_fork_with_only_copied_lines_is_not_steered(conn):
    s = _Seeder(conn)
    orig = await s.session(ORIG_EXT)
    lines = await _history(s, orig)
    fork = await s.session(FORK_EXT)
    for typ, at, payload in lines:
        await s.event(fork, typ, at, payload)

    await run_backfill(conn, now=m(120))
    prompts, questions, cls, minutes = await _counts(conn, fork)
    assert (prompts, questions, minutes) == (0, 0, 0)
    assert cls != "interactive"
    assert await _hour_total(conn, "human_prompts") == 2


async def test_subagent_lines_carrying_the_parent_session_id_are_kept(conn):
    """Subagent transcripts carry the parent's ``sessionId`` but their own ``uuid``s."""
    s = _Seeder(conn)
    parent = await s.session(ORIG_EXT)
    await _history(s, parent)
    sub = await s.session("agent-a1b2c3", kind="spawned_subagent")
    await s.event(
        sub,
        "user_message",
        m(5),
        _prompt(ORIG_EXT, m(5), "You are a helper") | {"isSidechain": True},
    )
    await s.event(sub, "assistant_message", m(6), _assistant(ORIG_EXT, m(6)))
    stats = await run_backfill(conn, now=m(120))
    assert stats["errors"] == 0
    row = await conn.fetchrow(
        "SELECT active_minutes FROM telemetry_fact_productivity_sessions "
        "WHERE session_id = $1::uuid",
        sub,
    )
    assert row["active_minutes"] == 2


async def test_rederiving_either_side_keeps_counts_stable(conn):
    s = _Seeder(conn)
    orig = await s.session(ORIG_EXT)
    lines = await _history(s, orig)
    fork = await s.session(FORK_EXT)
    await _copy_into_fork(s, fork, lines)
    await run_backfill(conn, now=m(120))

    # New activity on the fork only: the original's facts must survive.
    s.seq[fork] = 100
    await s.event(fork, "assistant_message", m(33), _assistant(FORK_EXT, m(33)))
    await run_incremental(conn, lookback_hours=3)
    assert (await _counts(conn, orig))[:2] == (2, 1)
    assert (await _counts(conn, fork))[:2] == (1, 0)

    # New activity on the original: the fork must not regain the copies.
    s.seq[orig] = 100
    await s.event(orig, "assistant_message", m(13), _assistant(ORIG_EXT, m(13)))
    await run_incremental(conn, lookback_hours=3)
    assert (await _counts(conn, orig))[:2] == (2, 1)
    assert (await _counts(conn, fork))[:2] == (1, 0)
    assert await _hour_total(conn, "human_prompts") == 3


async def test_fork_uploaded_before_its_original_is_fixed_when_the_original_arrives(conn):
    s = _Seeder(conn)
    fork = await s.session(FORK_EXT)
    # Build the history in a throwaway session, then move it: the fork's copy
    # lands first, the original arrives in a later incremental tick.
    staging = await s.session("staging")
    lines = await _history(s, staging)
    await conn.execute("DELETE FROM telemetry_sessions WHERE id = $1::uuid", staging)
    await _copy_into_fork(s, fork, lines)
    await run_incremental(conn, lookback_hours=3)
    # Owner unknown: nothing is provably a copy yet.
    assert (await _counts(conn, fork))[:2] == (3, 1)

    await conn.execute("UPDATE telemetry_events SET ingested_at = now() - interval '2 days'")
    await conn.execute("UPDATE telemetry_sessions SET created_at = now() - interval '2 days'")
    await conn.execute(
        "UPDATE telemetry_productivity_state SET value_at = now() - interval '1 day'"
    )
    orig = await s.session(ORIG_EXT)
    for typ, at, payload in lines:
        eid = await s.event(orig, typ, at, payload)
        if typ == "tool_call":
            await _fact_question(conn, orig, at, eid)
    await run_incremental(conn, lookback_hours=3)
    assert (await _counts(conn, orig))[:2] == (2, 1)
    assert (await _counts(conn, fork))[:2] == (1, 0)
    assert await _hour_total(conn, "human_prompts") == 3


async def test_rederive_forks_repairs_previously_duplicated_facts(conn, monkeypatch):
    from neura.telemetry import productivity_derivation as pd

    s = _Seeder(conn)
    orig = await s.session(ORIG_EXT)
    lines = await _history(s, orig)
    fork = await s.session(FORK_EXT)
    await _copy_into_fork(s, fork, lines)

    # Simulate the facts the old code wrote: no copy detection at all.
    async def no_copies(_conn, _ids):
        return []

    monkeypatch.setattr(pd, "load_copied_event_ids", no_copies)
    await run_backfill(conn, now=m(120))
    assert await _hour_total(conn, "human_prompts") == 5
    monkeypatch.undo()

    stats = await run_rederive_forks(conn)
    assert stats["status"] == "completed" and stats["errors"] == 0
    assert stats["sessions"] == 2 and stats["copied_lines"] > 0
    assert (await _counts(conn, fork))[:2] == (1, 0)
    assert await _hour_total(conn, "human_prompts") == 3
    assert await _hour_total(conn, "agent_questions_asked") == 1


# ---- copies whose ``sessionId`` was rewritten to the new session's own id
# Prod: user 9Y786wb7…, sessions 11cf6786-… and 6598923d-… share 490 prompt
# uuids at identical timestamps; each copy carries its *own* sessionId.


def _rewritten(payload: dict, ext: str) -> dict:
    return {**payload, "sessionId": ext}


async def _resumed_pair(conn: asyncpg.Connection, s: _Seeder) -> tuple[str, str]:
    first = await s.session(ORIG_EXT)
    lines = await _history(s, first)
    # Uploaded earlier: ``created_at`` orders the two lookalike holders.
    await conn.execute("UPDATE telemetry_sessions SET created_at = now() - interval '1 hour'")
    second = await s.session(FORK_EXT)
    for typ, at, payload in lines:
        eid = await s.event(second, typ, at, _rewritten(payload, FORK_EXT))
        if typ == "tool_call":
            await _fact_question(conn, second, at, eid)
    await s.event(second, "user_message", m(30), _prompt(FORK_EXT, m(30), "Carry on"))
    await s.event(second, "assistant_message", m(32), _assistant(FORK_EXT, m(32)))
    return first, second


async def test_rewritten_session_id_copies_count_once(conn):
    s = _Seeder(conn)
    first, second = await _resumed_pair(conn, s)
    stats = await run_backfill(conn, now=m(120))
    assert stats["errors"] == 0
    assert await _counts(conn, first) == (2, 1, "interactive", 7)
    assert await _counts(conn, second) == (1, 0, "interactive", 2)
    assert await _hour_total(conn, "human_prompts") == 3
    assert await _hour_total(conn, "agent_questions_asked") == 1


async def test_rewritten_copies_stay_split_across_incremental_runs(conn):
    s = _Seeder(conn)
    first, second = await _resumed_pair(conn, s)
    await run_incremental(conn, lookback_hours=3)
    assert await _hour_total(conn, "human_prompts") == 3
    s.seq[first] = 100
    await s.event(first, "assistant_message", m(13), _assistant(ORIG_EXT, m(13)))
    await run_incremental(conn, lookback_hours=3)
    assert (await _counts(conn, first))[:2] == (2, 1)
    assert (await _counts(conn, second))[:2] == (1, 0)


async def test_same_uuid_at_a_different_time_is_not_a_copy(conn):
    s = _Seeder(conn)
    a = await s.session(ORIG_EXT)
    b = await s.session(FORK_EXT)
    p = _prompt(ORIG_EXT, m(0), "Same uuid, different moment")
    await s.event(a, "user_message", m(0), p)
    await s.event(b, "user_message", m(5), _rewritten(p, FORK_EXT))
    await run_backfill(conn, now=m(120))
    assert (await _counts(conn, a))[0] == 1 and (await _counts(conn, b))[0] == 1


async def test_identical_text_and_time_with_different_uuids_is_not_a_copy(conn):
    s = _Seeder(conn)
    a = await s.session(ORIG_EXT)
    b = await s.session(FORK_EXT)
    await s.event(a, "user_message", m(0), _prompt(ORIG_EXT, m(0), "run the tests"))
    await s.event(b, "user_message", m(0), _prompt(FORK_EXT, m(0), "run the tests"))
    await run_backfill(conn, now=m(120))
    assert await _hour_total(conn, "human_prompts") == 2


async def test_rederive_forks_finds_duplicates_regardless_of_started_at(conn, monkeypatch):
    from neura.telemetry import productivity_derivation as pd

    s = _Seeder(conn)
    first, _second = await _resumed_pair(conn, s)
    await conn.execute(
        "UPDATE telemetry_sessions SET started_at = 'epoch' WHERE id = $1::uuid", first
    )

    async def no_copies(_conn, _ids):
        return []

    monkeypatch.setattr(pd, "load_copied_event_ids", no_copies)
    await run_backfill(conn, now=m(120))
    assert await _hour_total(conn, "human_prompts") == 5
    monkeypatch.undo()

    stats = await run_rederive_forks(conn)
    assert stats["errors"] == 0 and stats["copied_lines"] > 0
    assert await _hour_total(conn, "human_prompts") == 3
