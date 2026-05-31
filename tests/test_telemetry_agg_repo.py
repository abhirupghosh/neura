"""Integration tests for ``TelemetryAggregateRepository`` (NEURA-649).

Opt in by exporting ``TELEMETRY_TEST_DATABASE_URL`` to a live
TimescaleDB instance that has migration ``005_continuous_aggregates``
applied (a fresh ``timescale/timescaledb:latest-pg17`` container with
``alembic -c alembic_telemetry.ini upgrade head`` does the job).

These tests verify the *SQL contract* the repo produces — the route
layer uses AsyncMock-backed unit tests (``test_api_telemetry_agg.py``)
for shape assertions, but the actual ``time_bucket`` rollup +
``SUM(...)`` over the CAGG is only meaningful against a live Timescale
because hypertable behaviour can't be faked.

Each test seeds a clean (session, events, fact_events) chain, refreshes
the CAGGs via ``CALL refresh_continuous_aggregate``, queries the repo,
and asserts the rollup matches hand-computed expectations.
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

from neura.db.repositories.telemetry_agg_repo import TelemetryAggregateRepository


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
        "telemetry aggregate integration tests require a TimescaleDB DSN with "
        "migration 005 applied. Set TELEMETRY_TEST_DATABASE_URL to opt in."
    ),
)


# Minimal asyncpg DB-pool facade for the repo. Matches the contract
# used by the production ``DatabasePool`` — ``execute(sql, args)``
# returns ``list[dict]``. We don't need the full
# ``DatabasePool.connect()`` machinery for these tests.
class _DBPoolAdapter:
    dialect = "postgres"

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool
        self.pool = pool  # base-repo checks ``self._db.pool``

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        from neura.db.connection import translate_placeholders

        pg_query = translate_placeholders(query, len(args))
        async with self._pool.acquire() as conn:
            records = await conn.fetch(pg_query, *args)
            return [dict(r) for r in records]


def _normalise(dsn: str) -> str:
    return dsn.replace("postgresql+asyncpg://", "postgresql://", 1)


@pytest_asyncio.fixture
async def pool() -> AsyncIterator[asyncpg.Pool]:
    """Yield a live asyncpg pool with JSON codecs registered."""
    assert _DSN is not None

    async def _init(conn: asyncpg.Connection) -> None:
        await conn.set_type_codec(
            "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
        )

    p = await asyncpg.create_pool(_normalise(_DSN), min_size=1, max_size=3, init=_init)
    try:
        yield p
    finally:
        await p.close()


@pytest_asyncio.fixture
async def repo(pool: asyncpg.Pool) -> TelemetryAggregateRepository:
    return TelemetryAggregateRepository(_DBPoolAdapter(pool))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


async def _seed_session(pool: asyncpg.Pool, *, user_id: str, repo_name: str) -> str:
    """Insert a session row + return its UUID."""
    sid = str(uuid.uuid4())
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO telemetry_sessions "
            "(id, user_id, tool, external_session_id, started_at, last_event_at, repo_name) "
            "VALUES ($1, $2, 'claude', $3, $4, $5, $6)",
            sid,
            user_id,
            f"ext-{sid[:8]}",
            datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
            datetime(2026, 5, 29, 14, 0, tzinfo=UTC),
            repo_name,
        )
    return sid


async def _seed_event(
    pool: asyncpg.Pool,
    *,
    session_id: str,
    user_id: str,
    repo_name: str,
    occurred_at: datetime,
    event_type: str,
    tool_name: str | None = None,
    error_type: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    model: str | None = None,
) -> None:
    """Insert one telemetry_event + matching fact_event row."""
    ev_id = str(uuid.uuid4())
    seq = int(occurred_at.timestamp() * 1000) % 2_000_000_000
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO telemetry_events "
            "(id, session_id, seq, idempotency_key, type, occurred_at) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            ev_id,
            session_id,
            seq,
            f"k-{ev_id}",
            event_type,
            occurred_at,
        )
        await conn.execute(
            "INSERT INTO telemetry_fact_events "
            "(event_id, session_id, user_id, repo_name, occurred_at, event_type, "
            " provider, tool_name_canonical, error_type, input_tokens, output_tokens, "
            " gen_ai_request_model, source_event_id) "
            "VALUES (gen_random_uuid(), $1, $2, $3, $4, $5, 'claude', $6, $7, $8, $9, $10, $11)",
            session_id,
            user_id,
            repo_name,
            occurred_at,
            event_type,
            tool_name,
            error_type,
            input_tokens,
            output_tokens,
            model,
            ev_id,
        )


async def _refresh_all(pool: asyncpg.Pool) -> None:
    """Refresh every CAGG; bypasses the transaction wrapper.

    ``CALL refresh_continuous_aggregate`` must run outside a
    transaction block, so we acquire a connection and execute without
    any explicit BEGIN/COMMIT.
    """
    for name in (
        "agg_sessions_hourly",
        "agg_tool_calls_hourly",
        "agg_skill_invocations_hourly",
        "agg_tokens_hourly",
        "agg_failures_hourly",
    ):
        async with pool.acquire() as conn:
            await conn.execute(f"CALL refresh_continuous_aggregate('{name}', NULL, NULL)")


async def _cleanup_user(pool: asyncpg.Pool, user_id: str) -> None:
    """Delete every session + event + fact_event for the test user."""
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM telemetry_sessions WHERE user_id = $1", user_id)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sessions_rollup_hour_to_day(
    pool: asyncpg.Pool,
    repo: TelemetryAggregateRepository,
) -> None:
    """Two hourly buckets in one day should roll up to one daily row."""
    user_id = f"itest-user-{uuid.uuid4().hex[:8]}"
    try:
        sid = await _seed_session(pool, user_id=user_id, repo_name="repo-A")
        # Two events in distinct hours of the same day.
        await _seed_event(
            pool,
            session_id=sid,
            user_id=user_id,
            repo_name="repo-A",
            occurred_at=datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
            event_type="user_message",
        )
        await _seed_event(
            pool,
            session_id=sid,
            user_id=user_id,
            repo_name="repo-A",
            occurred_at=datetime(2026, 5, 29, 11, 0, tzinfo=UTC),
            event_type="user_message",
        )
        await _refresh_all(pool)

        rows = await repo.query(
            kind="sessions",
            bucket="day",
            from_=datetime(2026, 5, 29, 0, 0, tzinfo=UTC),
            to=datetime(2026, 5, 30, 0, 0, tzinfo=UTC),
            user_id=user_id,
            repo_name=None,
            group_by=None,
            limit=100,
        )
        # One day-bucket, summing the two hourly session-rows. Same
        # session counted twice across hours — that's the "active
        # session-hours" semantic documented in the repo.
        assert len(rows) == 1
        assert rows[0]["sessions"] == 2
        assert rows[0]["user_id"] == user_id
        assert rows[0]["repo_name"] == "repo-A"
    finally:
        await _cleanup_user(pool, user_id)


@pytest.mark.asyncio
async def test_tool_calls_group_by_tool(
    pool: asyncpg.Pool,
    repo: TelemetryAggregateRepository,
) -> None:
    """tool_calls metric per (tool_name_canonical) at hour grain."""
    user_id = f"itest-user-{uuid.uuid4().hex[:8]}"
    try:
        sid = await _seed_session(pool, user_id=user_id, repo_name="repo-B")
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        for offset_min, tool in [(0, "Bash"), (15, "Read"), (30, "Bash")]:
            await _seed_event(
                pool,
                session_id=sid,
                user_id=user_id,
                repo_name="repo-B",
                occurred_at=t0 + timedelta(minutes=offset_min),
                event_type="tool_call",
                tool_name=tool,
            )
        await _refresh_all(pool)

        rows = await repo.query(
            kind="tools",
            bucket="hour",
            from_=t0,
            to=t0 + timedelta(hours=1),
            user_id=user_id,
            repo_name=None,
            group_by="tool",
            limit=100,
        )
        # Two tools in one hour → two rows.
        assert len(rows) == 2
        by_tool = {r["tool_name_canonical"]: r["tool_calls"] for r in rows}
        assert by_tool == {"Bash": 2, "Read": 1}
    finally:
        await _cleanup_user(pool, user_id)


@pytest.mark.asyncio
async def test_tokens_sums_aggregate_at_day_grain(
    pool: asyncpg.Pool,
    repo: TelemetryAggregateRepository,
) -> None:
    """SUM(input_tokens) at day-grain matches hand-computed total."""
    user_id = f"itest-user-{uuid.uuid4().hex[:8]}"
    try:
        sid = await _seed_session(pool, user_id=user_id, repo_name="repo-C")
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        await _seed_event(
            pool,
            session_id=sid,
            user_id=user_id,
            repo_name="repo-C",
            occurred_at=t0,
            event_type="assistant_message",
            input_tokens=1000,
            output_tokens=500,
            model="claude-opus-4-7",
        )
        await _seed_event(
            pool,
            session_id=sid,
            user_id=user_id,
            repo_name="repo-C",
            occurred_at=t0 + timedelta(hours=2),
            event_type="assistant_message",
            input_tokens=2000,
            output_tokens=750,
            model="claude-opus-4-7",
        )
        await _refresh_all(pool)

        rows = await repo.query(
            kind="tokens",
            bucket="day",
            from_=datetime(2026, 5, 29, 0, 0, tzinfo=UTC),
            to=datetime(2026, 5, 30, 0, 0, tzinfo=UTC),
            user_id=user_id,
            repo_name=None,
            group_by=None,
            limit=100,
        )
        assert len(rows) == 1
        # Decimal / int — either is acceptable. The route layer coerces.
        assert int(rows[0]["input_tokens"]) == 3000
        assert int(rows[0]["output_tokens"]) == 1250
        assert rows[0]["gen_ai_request_model"] == "claude-opus-4-7"
    finally:
        await _cleanup_user(pool, user_id)


@pytest.mark.asyncio
async def test_failures_filter_isolates_kinds(
    pool: asyncpg.Pool,
    repo: TelemetryAggregateRepository,
) -> None:
    """Each failure column counts only the matching event class."""
    user_id = f"itest-user-{uuid.uuid4().hex[:8]}"
    try:
        sid = await _seed_session(pool, user_id=user_id, repo_name="repo-D")
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        # 1 tool_denial + 2 interruptions + 1 tool_error (via error_type).
        await _seed_event(
            pool,
            session_id=sid,
            user_id=user_id,
            repo_name="repo-D",
            occurred_at=t0,
            event_type="tool_denial",
        )
        await _seed_event(
            pool,
            session_id=sid,
            user_id=user_id,
            repo_name="repo-D",
            occurred_at=t0 + timedelta(minutes=10),
            event_type="interruption",
        )
        await _seed_event(
            pool,
            session_id=sid,
            user_id=user_id,
            repo_name="repo-D",
            occurred_at=t0 + timedelta(minutes=15),
            event_type="interruption",
        )
        await _seed_event(
            pool,
            session_id=sid,
            user_id=user_id,
            repo_name="repo-D",
            occurred_at=t0 + timedelta(minutes=20),
            event_type="tool_call",
            tool_name="Bash",
            error_type="tool_error",
        )
        await _refresh_all(pool)

        rows = await repo.query(
            kind="failures",
            bucket="hour",
            from_=t0,
            to=t0 + timedelta(hours=1),
            user_id=user_id,
            repo_name=None,
            group_by=None,
            limit=100,
        )
        assert len(rows) == 1
        assert rows[0]["tool_denials"] == 1
        assert rows[0]["interruptions"] == 2
        assert rows[0]["tool_errors"] == 1
        assert rows[0]["hook_blocks"] == 0
    finally:
        await _cleanup_user(pool, user_id)


@pytest.mark.asyncio
async def test_user_id_filter_excludes_other_users(
    pool: asyncpg.Pool,
    repo: TelemetryAggregateRepository,
) -> None:
    """A query for user A must not surface user B's rows."""
    a_user = f"itest-user-A-{uuid.uuid4().hex[:8]}"
    b_user = f"itest-user-B-{uuid.uuid4().hex[:8]}"
    try:
        a_sid = await _seed_session(pool, user_id=a_user, repo_name="repo-E")
        b_sid = await _seed_session(pool, user_id=b_user, repo_name="repo-E")
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        await _seed_event(
            pool,
            session_id=a_sid,
            user_id=a_user,
            repo_name="repo-E",
            occurred_at=t0,
            event_type="user_message",
        )
        await _seed_event(
            pool,
            session_id=b_sid,
            user_id=b_user,
            repo_name="repo-E",
            occurred_at=t0,
            event_type="user_message",
        )
        await _refresh_all(pool)

        a_rows = await repo.query(
            kind="sessions",
            bucket="hour",
            from_=t0,
            to=t0 + timedelta(hours=1),
            user_id=a_user,
            repo_name=None,
            group_by=None,
            limit=100,
        )
        assert len(a_rows) == 1
        assert a_rows[0]["user_id"] == a_user
        # No B-user rows leaked across the filter.
        assert all(r["user_id"] == a_user for r in a_rows)
    finally:
        await _cleanup_user(pool, a_user)
        await _cleanup_user(pool, b_user)
