"""Integration tests for the parallelism compute service (NEURA-651).

Opt in by exporting ``TELEMETRY_TEST_DATABASE_URL`` to a live
TimescaleDB instance with migration ``006_parallelism_transitions``
applied. Mirrors the env-var contract of ``test_telemetry_agg_repo.py``
so a single ``alembic upgrade head`` + env var covers all three Phase
4 / Phase 5 integration suites.

Fixture shape per test:

1. ``TRUNCATE telemetry_sessions, telemetry_devices CASCADE`` —
   start clean (cascades into fact_events / fact_sessions /
   fact_transitions / fact_parallelism).
2. Seed one or more (device, session) rows for the target user/day
   with hand-computed overlaps.
3. Call :func:`compute_user_parallelism` and assert the returned
   counters match the ground truth.

The hand-computed test cases below are kept short and explicit so a
future change to the SQL is easy to verify against.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio

from neura.telemetry.parallelism import (
    ParallelismRow,
    compute_user_parallelism,
    upsert_parallelism,
)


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

pytestmark = pytest.mark.skipif(
    _DSN is None,
    reason=(
        "parallelism integration tests require a TimescaleDB DSN with "
        "migration 006 applied. Set TELEMETRY_TEST_DATABASE_URL to opt in."
    ),
)


def _normalise(dsn: str) -> str:
    return dsn.replace("postgresql+asyncpg://", "postgresql://", 1)


@pytest_asyncio.fixture
async def conn() -> AsyncIterator[asyncpg.Connection]:
    assert _DSN is not None
    c = await asyncpg.connect(_normalise(_DSN))
    try:
        await c.execute(
            "TRUNCATE telemetry_sessions, telemetry_devices, telemetry_fact_parallelism CASCADE"
        )
        yield c
    finally:
        await c.close()


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


async def _seed_device(conn: asyncpg.Connection, user_id: str = "user-p") -> str:
    return await conn.fetchval(
        "INSERT INTO telemetry_devices (user_id, hostname, first_seen_at, last_seen_at) "
        "VALUES ($1, $2, NOW(), NOW()) RETURNING id",
        user_id,
        f"host-{uuid.uuid4().hex[:6]}",
    )


async def _seed_session(
    conn: asyncpg.Connection,
    *,
    user_id: str = "user-p",
    device_id: str,
    started_at: datetime,
    last_event_at: datetime | None,
) -> str:
    sid = await conn.fetchval(
        "INSERT INTO telemetry_sessions "
        "(user_id, device_id, tool, external_session_id, started_at, last_event_at, created_at) "
        "VALUES ($1, $2, 'claude', $3, $4, $5, NOW()) RETURNING id",
        user_id,
        device_id,
        f"ext-{uuid.uuid4()}",
        started_at,
        last_event_at,
    )
    return str(sid)


# ---------------------------------------------------------------------------
# Test cases
# ---------------------------------------------------------------------------


_DAY = date(2026, 5, 30)
_BASE = datetime(2026, 5, 30, 10, 0, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_parallelism_no_sessions_returns_zeros(conn: asyncpg.Connection) -> None:
    row = await compute_user_parallelism(conn, "user-p", _DAY)
    assert row.user_id == "user-p"
    assert row.day == _DAY
    assert row.peak_concurrent_sessions == 0
    assert row.total_overlap_minutes == 0
    assert row.longest_overlap_minutes == 0
    assert row.sessions_with_overlap == 0
    assert row.sessions_total == 0


@pytest.mark.asyncio
async def test_parallelism_single_session_no_overlap(conn: asyncpg.Connection) -> None:
    """One session → peak=1, sessions_total=1, overlap=0."""
    device_id = await _seed_device(conn)
    await _seed_session(
        conn,
        device_id=device_id,
        started_at=_BASE,
        last_event_at=_BASE + timedelta(minutes=30),
    )
    row = await compute_user_parallelism(conn, "user-p", _DAY)
    assert row.peak_concurrent_sessions == 1
    assert row.sessions_total == 1
    assert row.total_overlap_minutes == 0
    assert row.longest_overlap_minutes == 0
    assert row.sessions_with_overlap == 0


@pytest.mark.asyncio
async def test_parallelism_two_disjoint_sessions(conn: asyncpg.Connection) -> None:
    """Two sessions back-to-back, no overlap → peak=1, overlap=0."""
    device_id = await _seed_device(conn)
    await _seed_session(
        conn,
        device_id=device_id,
        started_at=_BASE,
        last_event_at=_BASE + timedelta(minutes=10),
    )
    await _seed_session(
        conn,
        device_id=device_id,
        started_at=_BASE + timedelta(minutes=30),
        last_event_at=_BASE + timedelta(minutes=40),
    )
    row = await compute_user_parallelism(conn, "user-p", _DAY)
    assert row.peak_concurrent_sessions == 1
    assert row.sessions_total == 2
    assert row.total_overlap_minutes == 0
    assert row.longest_overlap_minutes == 0
    assert row.sessions_with_overlap == 0


@pytest.mark.asyncio
async def test_parallelism_two_nested_overlap(conn: asyncpg.Connection) -> None:
    """One session fully contains the other → peak=2, overlap=inner duration."""
    device_id = await _seed_device(conn)
    # Outer: 10:00 -> 11:00 (60m).
    await _seed_session(
        conn,
        device_id=device_id,
        started_at=_BASE,
        last_event_at=_BASE + timedelta(minutes=60),
    )
    # Inner: 10:15 -> 10:45 (30m).
    await _seed_session(
        conn,
        device_id=device_id,
        started_at=_BASE + timedelta(minutes=15),
        last_event_at=_BASE + timedelta(minutes=45),
    )
    row = await compute_user_parallelism(conn, "user-p", _DAY)
    assert row.peak_concurrent_sessions == 2
    assert row.sessions_total == 2
    assert row.total_overlap_minutes == 30
    assert row.longest_overlap_minutes == 30
    assert row.sessions_with_overlap == 2


@pytest.mark.asyncio
async def test_parallelism_three_staggered_overlap(conn: asyncpg.Connection) -> None:
    """Three sessions with staggered overlap → peak=3 at one point.

    S1: 10:00 -> 10:30 (30m)
    S2: 10:10 -> 10:40 (30m), overlaps S1 by 20m, S3 by 20m
    S3: 10:20 -> 10:50 (30m), overlaps S1 by 10m, S2 by 20m
    Peak = 3 (between 10:20 and 10:30 all three overlap).
    Pair overlaps: (S1,S2)=20m, (S1,S3)=10m, (S2,S3)=20m. total=50m, longest=20m.
    sessions_with_overlap=3 (every session overlaps at least one sibling).
    """
    device_id = await _seed_device(conn)
    for start_min, dur_min in [(0, 30), (10, 30), (20, 30)]:
        await _seed_session(
            conn,
            device_id=device_id,
            started_at=_BASE + timedelta(minutes=start_min),
            last_event_at=_BASE + timedelta(minutes=start_min + dur_min),
        )
    row = await compute_user_parallelism(conn, "user-p", _DAY)
    assert row.peak_concurrent_sessions == 3
    assert row.sessions_total == 3
    assert row.total_overlap_minutes == 50
    assert row.longest_overlap_minutes == 20
    assert row.sessions_with_overlap == 3


@pytest.mark.asyncio
async def test_parallelism_session_without_last_event_at(conn: asyncpg.Connection) -> None:
    """A session whose last_event_at is NULL collapses to a point.

    The SQL's ``COALESCE(last_event_at, started_at)`` keeps the window
    well-defined; the session contributes to sessions_total but
    overlaps nothing.
    """
    device_id = await _seed_device(conn)
    await _seed_session(
        conn,
        device_id=device_id,
        started_at=_BASE,
        last_event_at=None,
    )
    await _seed_session(
        conn,
        device_id=device_id,
        started_at=_BASE + timedelta(minutes=10),
        last_event_at=_BASE + timedelta(minutes=20),
    )
    row = await compute_user_parallelism(conn, "user-p", _DAY)
    assert row.sessions_total == 2
    assert row.peak_concurrent_sessions == 1
    assert row.total_overlap_minutes == 0


@pytest.mark.asyncio
async def test_parallelism_scopes_to_user_id(conn: asyncpg.Connection) -> None:
    """A different user's sessions on the same day are not pulled in."""
    device_a = await _seed_device(conn, "user-A")
    device_b = await _seed_device(conn, "user-B")
    # User A: two overlapping sessions.
    await _seed_session(
        conn,
        user_id="user-A",
        device_id=device_a,
        started_at=_BASE,
        last_event_at=_BASE + timedelta(minutes=30),
    )
    await _seed_session(
        conn,
        user_id="user-A",
        device_id=device_a,
        started_at=_BASE + timedelta(minutes=10),
        last_event_at=_BASE + timedelta(minutes=20),
    )
    # User B: one session.
    await _seed_session(
        conn,
        user_id="user-B",
        device_id=device_b,
        started_at=_BASE,
        last_event_at=_BASE + timedelta(minutes=30),
    )

    row_a = await compute_user_parallelism(conn, "user-A", _DAY)
    assert row_a.sessions_total == 2
    assert row_a.peak_concurrent_sessions == 2
    row_b = await compute_user_parallelism(conn, "user-B", _DAY)
    assert row_b.sessions_total == 1
    assert row_b.peak_concurrent_sessions == 1


@pytest.mark.asyncio
async def test_parallelism_scopes_to_day(conn: asyncpg.Connection) -> None:
    """A session started on a different day is not pulled in."""
    device_id = await _seed_device(conn)
    # Day 1.
    await _seed_session(
        conn,
        device_id=device_id,
        started_at=_BASE,
        last_event_at=_BASE + timedelta(minutes=30),
    )
    # Day 2.
    await _seed_session(
        conn,
        device_id=device_id,
        started_at=_BASE + timedelta(days=1),
        last_event_at=_BASE + timedelta(days=1, minutes=30),
    )
    row = await compute_user_parallelism(conn, "user-p", _DAY)
    assert row.sessions_total == 1


@pytest.mark.asyncio
async def test_upsert_parallelism_is_idempotent(conn: asyncpg.Connection) -> None:
    """UPSERT twice → 1 row with the last-written values."""
    row = ParallelismRow(
        user_id="user-p",
        day=_DAY,
        peak_concurrent_sessions=3,
        total_overlap_minutes=42,
        longest_overlap_minutes=20,
        sessions_with_overlap=2,
        sessions_total=4,
    )
    await upsert_parallelism(conn, row)
    # UPSERT again with different values to verify the UPDATE branch.
    row2 = ParallelismRow(
        user_id="user-p",
        day=_DAY,
        peak_concurrent_sessions=5,
        total_overlap_minutes=99,
        longest_overlap_minutes=33,
        sessions_with_overlap=4,
        sessions_total=6,
    )
    await upsert_parallelism(conn, row2)
    fetched = await conn.fetchrow(
        "SELECT peak_concurrent_sessions, total_overlap_minutes, longest_overlap_minutes, "
        "sessions_with_overlap, sessions_total "
        "FROM telemetry_fact_parallelism WHERE user_id=$1 AND day=$2",
        "user-p",
        _DAY,
    )
    assert fetched is not None
    assert fetched["peak_concurrent_sessions"] == 5
    assert fetched["total_overlap_minutes"] == 99
    assert fetched["longest_overlap_minutes"] == 33
    assert fetched["sessions_with_overlap"] == 4
    assert fetched["sessions_total"] == 6
