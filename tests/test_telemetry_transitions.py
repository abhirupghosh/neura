"""Unit + integration tests for the transitions compute service (NEURA-651).

Two layers:

* **Pure unit tests** for ``_resolve_node`` (skill > tool > event_type
  precedence) and ``_is_identical_repeat`` (the tool+input hash gate).
  No DB needed.

* **Integration tests** for :func:`compute_session_transitions` and
  :func:`replace_session_transitions` against a live TimescaleDB.
  Opted-in via ``TELEMETRY_TEST_DATABASE_URL`` per the existing
  ``test_telemetry_agg_repo.py`` pattern.

The integration tests seed a (session, raw events, fact events) chain,
walk it through the compute service, and assert the rows match the
expected (prev → curr) edges with correct ``is_identical_repeat``
flags and ``from_node`` / ``to_node`` resolution.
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

from neura.telemetry.transitions import (
    _is_identical_repeat,
    _resolve_node,
    compute_session_transitions,
    replace_session_transitions,
)

# ---------------------------------------------------------------------------
# Pure unit tests — _resolve_node precedence
# ---------------------------------------------------------------------------


def test_node_precedence_skill_wins_over_tool() -> None:
    """A row with both skill_name and tool_name resolves to the skill."""
    node_type, node = _resolve_node(
        skill_name="plan",
        skill_source="slash",
        tool_name_canonical="Bash",
        event_type="tool_call",
    )
    assert node_type == "skill"
    assert node == "plan"


def test_node_precedence_tool_when_no_skill() -> None:
    """No skill → tool fallback."""
    node_type, node = _resolve_node(
        skill_name=None,
        skill_source=None,
        tool_name_canonical="search",
        event_type="tool_call",
    )
    assert node_type == "tool"
    assert node == "search"


def test_node_precedence_event_type_fallback() -> None:
    """Neither skill nor tool → event_type fallback."""
    node_type, node = _resolve_node(
        skill_name=None,
        skill_source=None,
        tool_name_canonical=None,
        event_type="user_message",
    )
    assert node_type == "event_type"
    assert node == "user_message"


def test_node_precedence_skill_name_without_source_falls_through() -> None:
    """skill_name set but skill_source=None means we don't trust it as a skill.

    The derivation pipeline only sets skill_name when it can attribute
    a source ('tool' / 'slash' / 'preload'); a row with skill_name and
    no source is malformed. We fall through to the tool layer rather
    than emit a "skill" with no provenance.
    """
    node_type, node = _resolve_node(
        skill_name="plan",
        skill_source=None,
        tool_name_canonical="Bash",
        event_type="tool_call",
    )
    assert node_type == "tool"
    assert node == "Bash"


# ---------------------------------------------------------------------------
# Pure unit tests — _is_identical_repeat
# ---------------------------------------------------------------------------


def test_identical_repeat_true_when_tool_and_hash_match() -> None:
    prev = {"tool_name_canonical": "Bash", "tool_call_input_hash": "abc12345"}
    curr = {"tool_name_canonical": "Bash", "tool_call_input_hash": "abc12345"}
    assert _is_identical_repeat(prev, curr) is True


def test_identical_repeat_false_when_input_hash_differs() -> None:
    prev = {"tool_name_canonical": "Bash", "tool_call_input_hash": "abc12345"}
    curr = {"tool_name_canonical": "Bash", "tool_call_input_hash": "different"}
    assert _is_identical_repeat(prev, curr) is False


def test_identical_repeat_false_when_tool_differs() -> None:
    prev = {"tool_name_canonical": "Bash", "tool_call_input_hash": "abc12345"}
    curr = {"tool_name_canonical": "Read", "tool_call_input_hash": "abc12345"}
    assert _is_identical_repeat(prev, curr) is False


def test_identical_repeat_false_when_tool_none() -> None:
    """A non-tool event can't be a repeat — no canonical to compare against."""
    prev = {"tool_name_canonical": None, "tool_call_input_hash": None}
    curr = {"tool_name_canonical": None, "tool_call_input_hash": None}
    assert _is_identical_repeat(prev, curr) is False


def test_identical_repeat_false_when_hash_missing() -> None:
    """Matching tools but missing input hashes never counts as a repeat."""
    prev = {"tool_name_canonical": "Bash", "tool_call_input_hash": None}
    curr = {"tool_name_canonical": "Bash", "tool_call_input_hash": None}
    assert _is_identical_repeat(prev, curr) is False


# ---------------------------------------------------------------------------
# Integration tests — live Timescale required
# ---------------------------------------------------------------------------


def _resolve_test_dsn() -> str | None:
    for key in (
        "TELEMETRY_TEST_DATABASE_URL",
        "AGENT_WORKBENCH_TEST_DATABASE_URL",
        "AGENT_WORKBENCH_DATABASE_URL",
    ):
        v = os.environ.get(key)
        if v:
            return v
    return None


_DSN = _resolve_test_dsn()


def _normalise(dsn: str) -> str:
    return dsn.replace("postgresql+asyncpg://", "postgresql://", 1)


integration = pytest.mark.skipif(
    _DSN is None,
    reason=(
        "transitions integration tests require a TimescaleDB DSN with "
        "migration 006 applied. Set TELEMETRY_TEST_DATABASE_URL to opt in."
    ),
)


@pytest_asyncio.fixture
async def conn() -> AsyncIterator[asyncpg.Connection]:
    assert _DSN is not None
    c = await asyncpg.connect(_normalise(_DSN))
    try:
        # Register the jsonb codec — required by the raw events insert.
        await c.set_type_codec(
            "jsonb",
            encoder=json.dumps,
            decoder=json.loads,
            schema="pg_catalog",
        )
        # Clean slate per test — CASCADE blows away fact_events,
        # fact_sessions, fact_transitions and the parent device row.
        await c.execute(
            "TRUNCATE telemetry_sessions, telemetry_devices, telemetry_fact_parallelism CASCADE"
        )
        yield c
    finally:
        await c.close()


async def _seed_session(
    conn: asyncpg.Connection,
    *,
    user_id: str = "user-tx",
    started_at: datetime | None = None,
) -> str:
    device_id = await conn.fetchval(
        "INSERT INTO telemetry_devices (user_id, hostname, first_seen_at, last_seen_at) "
        "VALUES ($1, $2, NOW(), NOW()) RETURNING id",
        user_id,
        "host-tx",
    )
    sid = await conn.fetchval(
        "INSERT INTO telemetry_sessions "
        "(user_id, device_id, tool, external_session_id, started_at, last_event_at, created_at) "
        "VALUES ($1, $2, 'claude', $3, $4, $5, NOW()) RETURNING id",
        user_id,
        device_id,
        f"ext-{uuid.uuid4()}",
        started_at or datetime(2026, 5, 30, 10, 0, tzinfo=UTC),
        started_at or datetime(2026, 5, 30, 10, 5, tzinfo=UTC),
    )
    return str(sid)


async def _seed_fact_event(
    conn: asyncpg.Connection,
    *,
    session_id: str,
    user_id: str,
    occurred_at: datetime,
    seq: int,
    event_type: str = "tool_call",
    tool_name_canonical: str | None = None,
    tool_call_input_hash: str | None = None,
    skill_name: str | None = None,
    skill_source: str | None = None,
) -> str:
    """Seed one raw event + one matching fact event. Returns the event_id."""
    raw_id = await conn.fetchval(
        "INSERT INTO telemetry_events "
        "(session_id, seq, type, payload, idempotency_key, occurred_at) "
        "VALUES ($1, $2, $3, $4::jsonb, $5, $6) RETURNING id",
        session_id,
        seq,
        event_type,
        {},
        f"k{uuid.uuid4().hex}",
        occurred_at,
    )
    await conn.execute(
        "INSERT INTO telemetry_fact_events "
        "(session_id, user_id, occurred_at, event_type, provider, "
        " tool_name_canonical, tool_call_input_hash, skill_name, skill_source, "
        " source_event_id) "
        "VALUES ($1, $2, $3, $4, 'claude', $5, $6, $7, $8, $9)",
        session_id,
        user_id,
        occurred_at,
        event_type,
        tool_name_canonical,
        tool_call_input_hash,
        skill_name,
        skill_source,
        raw_id,
    )
    return str(raw_id)


# ---------------------------------------------------------------------------
# Test cases
# ---------------------------------------------------------------------------


@integration
@pytest.mark.asyncio
async def test_transitions_empty_session_returns_no_rows(conn: asyncpg.Connection) -> None:
    sid = await _seed_session(conn)
    transitions = await compute_session_transitions(conn, sid)
    assert transitions == []


@integration
@pytest.mark.asyncio
async def test_transitions_single_event_returns_no_rows(conn: asyncpg.Connection) -> None:
    sid = await _seed_session(conn)
    await _seed_fact_event(
        conn,
        session_id=sid,
        user_id="user-tx",
        occurred_at=datetime(2026, 5, 30, 10, 0, tzinfo=UTC),
        seq=0,
        tool_name_canonical="Bash",
        tool_call_input_hash="aaa00001",
    )
    transitions = await compute_session_transitions(conn, sid)
    assert transitions == []


@integration
@pytest.mark.asyncio
async def test_transitions_different_tools_no_repeat(conn: asyncpg.Connection) -> None:
    """Tool A → Tool B with different canonicals → is_identical_repeat=False."""
    sid = await _seed_session(conn)
    base = datetime(2026, 5, 30, 10, 0, tzinfo=UTC)
    await _seed_fact_event(
        conn,
        session_id=sid,
        user_id="user-tx",
        occurred_at=base,
        seq=0,
        tool_name_canonical="Bash",
        tool_call_input_hash="aaa00001",
    )
    await _seed_fact_event(
        conn,
        session_id=sid,
        user_id="user-tx",
        occurred_at=base + timedelta(seconds=10),
        seq=1,
        tool_name_canonical="Read",
        tool_call_input_hash="bbb00002",
    )
    transitions = await compute_session_transitions(conn, sid)
    assert len(transitions) == 1
    t = transitions[0]
    assert t.from_node_type == "tool"
    assert t.from_node == "Bash"
    assert t.to_node_type == "tool"
    assert t.to_node == "Read"
    assert t.gap_seconds == 10
    assert t.is_identical_repeat is False


@integration
@pytest.mark.asyncio
async def test_transitions_identical_input_marks_repeat(conn: asyncpg.Connection) -> None:
    """Same tool + same input hash → is_identical_repeat=True."""
    sid = await _seed_session(conn)
    base = datetime(2026, 5, 30, 10, 0, tzinfo=UTC)
    await _seed_fact_event(
        conn,
        session_id=sid,
        user_id="user-tx",
        occurred_at=base,
        seq=0,
        tool_name_canonical="Bash",
        tool_call_input_hash="aaa00001",
    )
    await _seed_fact_event(
        conn,
        session_id=sid,
        user_id="user-tx",
        occurred_at=base + timedelta(seconds=30),
        seq=1,
        tool_name_canonical="Bash",
        tool_call_input_hash="aaa00001",
    )
    transitions = await compute_session_transitions(conn, sid)
    assert len(transitions) == 1
    assert transitions[0].is_identical_repeat is True
    assert transitions[0].gap_seconds == 30


@integration
@pytest.mark.asyncio
async def test_transitions_same_tool_different_input_no_repeat(
    conn: asyncpg.Connection,
) -> None:
    """Same tool but different input hash → False (different work)."""
    sid = await _seed_session(conn)
    base = datetime(2026, 5, 30, 10, 0, tzinfo=UTC)
    await _seed_fact_event(
        conn,
        session_id=sid,
        user_id="user-tx",
        occurred_at=base,
        seq=0,
        tool_name_canonical="Bash",
        tool_call_input_hash="aaa00001",
    )
    await _seed_fact_event(
        conn,
        session_id=sid,
        user_id="user-tx",
        occurred_at=base + timedelta(seconds=10),
        seq=1,
        tool_name_canonical="Bash",
        tool_call_input_hash="bbb99999",
    )
    transitions = await compute_session_transitions(conn, sid)
    assert len(transitions) == 1
    assert transitions[0].is_identical_repeat is False


@integration
@pytest.mark.asyncio
async def test_transitions_skill_takes_precedence_over_tool(conn: asyncpg.Connection) -> None:
    """A row with skill_name + skill_source resolves to the skill node."""
    sid = await _seed_session(conn)
    base = datetime(2026, 5, 30, 10, 0, tzinfo=UTC)
    await _seed_fact_event(
        conn,
        session_id=sid,
        user_id="user-tx",
        occurred_at=base,
        seq=0,
        tool_name_canonical="Bash",  # would resolve to "tool:Bash"
        skill_name="plan",
        skill_source="slash",  # but skill wins
    )
    await _seed_fact_event(
        conn,
        session_id=sid,
        user_id="user-tx",
        occurred_at=base + timedelta(seconds=5),
        seq=1,
        tool_name_canonical="Read",
    )
    transitions = await compute_session_transitions(conn, sid)
    assert len(transitions) == 1
    t = transitions[0]
    assert t.from_node_type == "skill"
    assert t.from_node == "plan"
    assert t.to_node_type == "tool"
    assert t.to_node == "Read"


@integration
@pytest.mark.asyncio
async def test_transitions_three_event_sequence(conn: asyncpg.Connection) -> None:
    """Three events → two transitions, in correct order."""
    sid = await _seed_session(conn)
    base = datetime(2026, 5, 30, 10, 0, tzinfo=UTC)
    for i, (tool, h) in enumerate(
        [("Bash", "aaa11111"), ("Bash", "aaa11111"), ("Read", "ccc33333")]
    ):
        await _seed_fact_event(
            conn,
            session_id=sid,
            user_id="user-tx",
            occurred_at=base + timedelta(seconds=10 * i),
            seq=i,
            tool_name_canonical=tool,
            tool_call_input_hash=h,
        )
    transitions = await compute_session_transitions(conn, sid)
    assert len(transitions) == 2
    assert transitions[0].is_identical_repeat is True
    assert transitions[0].from_node == "Bash" and transitions[0].to_node == "Bash"
    assert transitions[1].is_identical_repeat is False
    assert transitions[1].from_node == "Bash" and transitions[1].to_node == "Read"
    # occurred_at ordering — transitions[0] precedes transitions[1].
    assert transitions[0].occurred_at < transitions[1].occurred_at


@integration
@pytest.mark.asyncio
async def test_replace_session_transitions_is_idempotent(conn: asyncpg.Connection) -> None:
    """Running replace_session_transitions twice yields the same row count.

    First call: 2 rows inserted.
    Second call: DELETE first → INSERT 2 more → 2 rows again.
    """
    sid = await _seed_session(conn)
    base = datetime(2026, 5, 30, 10, 0, tzinfo=UTC)
    for i, tool in enumerate(["Bash", "Read", "Write"]):
        await _seed_fact_event(
            conn,
            session_id=sid,
            user_id="user-tx",
            occurred_at=base + timedelta(seconds=10 * i),
            seq=i,
            tool_name_canonical=tool,
        )
    transitions = await compute_session_transitions(conn, sid)
    assert len(transitions) == 2

    async with conn.transaction():
        await replace_session_transitions(conn, sid, transitions)
    count = await conn.fetchval(
        "SELECT COUNT(*) FROM telemetry_fact_transitions WHERE session_id = $1",
        sid,
    )
    assert count == 2

    # Re-run.
    async with conn.transaction():
        await replace_session_transitions(conn, sid, transitions)
    count = await conn.fetchval(
        "SELECT COUNT(*) FROM telemetry_fact_transitions WHERE session_id = $1",
        sid,
    )
    assert count == 2
