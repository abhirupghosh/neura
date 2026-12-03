"""Integration tests for ``TelemetryAggregateRepository`` (NEURA-649).

Opt in by exporting ``TELEMETRY_TEST_DATABASE_URL`` to a live
TimescaleDB instance migrated to head (a fresh
``timescale/timescaledb:latest-pg17`` container with
``alembic -c alembic_telemetry.ini upgrade head`` does the job).
Head matters, not just ``005_continuous_aggregates``:
``test_hook_blocking_error_counts_as_a_hook_block`` fails on anything
older than ``013_fix_hook_blocks_vocabulary``, which is the point of
it.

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
from datetime import UTC, date, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio

from neura.db.repositories.telemetry_agg_repo import TelemetryAggregateRepository
from neura.db.repositories.telemetry_parallelism_repo import (
    TelemetryParallelismRepository,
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

# Applied per-test rather than as a module-level ``pytestmark`` so the
# SQL-construction tests at the bottom of this file (which need no DB
# at all) still run in the default suite.
_requires_dsn = pytest.mark.skipif(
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


async def _seed_session(
    pool: asyncpg.Pool, *, user_id: str, repo_name: str, tool: str = "claude"
) -> str:
    """Insert a session row + return its UUID."""
    sid = str(uuid.uuid4())
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO telemetry_sessions "
            "(id, user_id, tool, external_session_id, started_at, last_event_at, repo_name) "
            "VALUES ($1, $2, $7, $3, $4, $5, $6)",
            sid,
            user_id,
            f"ext-{sid[:8]}",
            datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
            datetime(2026, 5, 29, 14, 0, tzinfo=UTC),
            repo_name,
            tool,
        )
    return sid


async def _seed_raw_event(
    pool: asyncpg.Pool,
    *,
    session_id: str,
    occurred_at: datetime,
    ingested_at: datetime | None = None,
    payload: dict | None = None,
    event_type: str = "event_msg",
) -> str:
    """Insert one raw ``telemetry_events`` row (no fact row).

    The drift scan reads ``telemetry_events`` alone, so these rows
    deliberately have no ``telemetry_fact_events`` counterpart — that
    also matches reality for an unknown-shaped event the derivation
    step could not project.

    ``occurred_at`` is the client's timestamp and ``ingested_at`` the
    server's; the drift scan windows on the latter, so the two are
    settable independently here. ``None`` leaves the column's
    ``DEFAULT CURRENT_TIMESTAMP`` in place, i.e. "arrived now".
    """
    ev_id = str(uuid.uuid4())
    seq = (int(occurred_at.timestamp() * 1000) + int(ev_id[:4], 16)) % 2_000_000_000
    async with pool.acquire() as conn:
        if ingested_at is None:
            await conn.execute(
                "INSERT INTO telemetry_events "
                "(id, session_id, seq, idempotency_key, type, occurred_at, payload) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7)",
                ev_id,
                session_id,
                seq,
                f"k-{ev_id}",
                event_type,
                occurred_at,
                payload or {},
            )
        else:
            await conn.execute(
                "INSERT INTO telemetry_events "
                "(id, session_id, seq, idempotency_key, type, occurred_at, payload, ingested_at) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
                ev_id,
                session_id,
                seq,
                f"k-{ev_id}",
                event_type,
                occurred_at,
                payload or {},
                ingested_at,
            )
    return ev_id


async def _clear_drift_window(pool: asyncpg.Pool, *, user_ids: tuple[str, ...]) -> None:
    """Drop this test's own in-window sessions before it seeds.

    Deleting the owning session cascades to its events
    (``fk_telemetry_events_session ON DELETE CASCADE``).

    ``user_ids`` is mandatory, and that is the whole point. This used to
    issue an unfiltered ``DELETE FROM telemetry_sessions`` for anything
    carrying an in-window event, so it reached across into rows another
    module's fixtures had just written to the same database — surfacing
    as load-dependent failures attributed to the wrong test. Drift
    assertions are deltas against a baseline read instead, so no test
    needs the window globally empty.
    """
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM telemetry_sessions s "
            "WHERE s.user_id = ANY($1) AND EXISTS ("
            "  SELECT 1 FROM telemetry_events e "
            "  WHERE e.session_id = s.id "
            "    AND e.ingested_at >= now() - INTERVAL '24 hours'"
            ")",
            list(user_ids),
        )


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
    hook_outcome: str | None = None,
) -> None:
    """Insert one telemetry_event + matching fact_event row."""
    ev_id = str(uuid.uuid4())
    # ``seq`` is unique per (session, event). Two events in the same
    # millisecond would collide on the session's seq uniqueness, so mix
    # in a slice of the event UUID.
    seq = (int(occurred_at.timestamp() * 1000) + int(ev_id[:4], 16)) % 2_000_000_000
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
            " gen_ai_request_model, hook_outcome, source_event_id) "
            "VALUES (gen_random_uuid(), $1, $2, $3, $4, $5, 'claude', $6, $7, $8, $9, $10, "
            " $11, $12)",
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
            hook_outcome,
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


@_requires_dsn
@pytest.mark.asyncio
async def test_sessions_rollup_hour_to_day(
    pool: asyncpg.Pool,
    repo: TelemetryAggregateRepository,
) -> None:
    """Two hourly buckets in one day should roll up to one daily row."""
    user_id = f"itest-user-{uuid.uuid4().hex[:8]}"
    try:
        # A catalog repository: the repo dimension projects the catalog name.
        sid = await _seed_session(pool, user_id=user_id, repo_name="repobox")
        # Two events in distinct hours of the same day.
        await _seed_event(
            pool,
            session_id=sid,
            user_id=user_id,
            repo_name="repobox",
            occurred_at=datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
            event_type="user_message",
        )
        await _seed_event(
            pool,
            session_id=sid,
            user_id=user_id,
            repo_name="repobox",
            occurred_at=datetime(2026, 5, 29, 11, 0, tzinfo=UTC),
            event_type="user_message",
        )
        await _refresh_all(pool)

        rows, truncated = await repo.query(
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
        assert truncated is False
        assert len(rows) == 1
        assert rows[0]["sessions"] == 2
        assert rows[0]["user_id"] == user_id
        assert rows[0]["repo_name"] == "repobox"
    finally:
        await _cleanup_user(pool, user_id)


@_requires_dsn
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

        rows, truncated = await repo.query(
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
        assert truncated is False
        assert len(rows) == 2
        by_tool = {r["tool_name_canonical"]: r["tool_calls"] for r in rows}
        assert by_tool == {"Bash": 2, "Read": 1}
    finally:
        await _cleanup_user(pool, user_id)


@_requires_dsn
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

        rows, truncated = await repo.query(
            kind="tokens",
            bucket="day",
            from_=datetime(2026, 5, 29, 0, 0, tzinfo=UTC),
            to=datetime(2026, 5, 30, 0, 0, tzinfo=UTC),
            user_id=user_id,
            repo_name=None,
            group_by=None,
            limit=100,
        )
        assert truncated is False
        assert len(rows) == 1
        # Decimal / int — either is acceptable. The route layer coerces.
        assert int(rows[0]["input_tokens"]) == 3000
        assert int(rows[0]["output_tokens"]) == 1250
        assert rows[0]["gen_ai_request_model"] == "claude-opus-4-7"
    finally:
        await _cleanup_user(pool, user_id)


@_requires_dsn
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

        rows, truncated = await repo.query(
            kind="failures",
            bucket="hour",
            from_=t0,
            to=t0 + timedelta(hours=1),
            user_id=user_id,
            repo_name=None,
            group_by=None,
            limit=100,
        )
        assert truncated is False
        assert len(rows) == 1
        assert rows[0]["tool_denials"] == 1
        assert rows[0]["interruptions"] == 2
        assert rows[0]["tool_errors"] == 1
        assert rows[0]["hook_blocks"] == 0
    finally:
        await _cleanup_user(pool, user_id)


@_requires_dsn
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

        a_rows, a_truncated = await repo.query(
            kind="sessions",
            bucket="hour",
            from_=t0,
            to=t0 + timedelta(hours=1),
            user_id=a_user,
            repo_name=None,
            group_by=None,
            limit=100,
        )
        assert a_truncated is False
        assert len(a_rows) == 1
        assert a_rows[0]["user_id"] == a_user
        # No B-user rows leaked across the filter.
        assert all(r["user_id"] == a_user for r in a_rows)

        # The mirror image: B's own read sees B and only B. Asserting
        # one direction alone would pass a filter that always returned
        # the *first* seeded user.
        b_rows, b_truncated = await repo.query(
            kind="sessions",
            bucket="hour",
            from_=t0,
            to=t0 + timedelta(hours=1),
            user_id=b_user,
            repo_name=None,
            group_by=None,
            limit=100,
        )
        assert b_truncated is False
        assert [r["user_id"] for r in b_rows] == [b_user]
    finally:
        await _cleanup_user(pool, a_user)
        await _cleanup_user(pool, b_user)


@_requires_dsn
@pytest.mark.asyncio
async def test_org_scope_returns_every_user(
    pool: asyncpg.Pool,
    repo: TelemetryAggregateRepository,
) -> None:
    """``user_id=None`` is the org-wide read: no user predicate at all.

    The filter-free branch is the one that leaks if it is wrong, so it
    is asserted against a live CAGG and not only against the captured
    SQL string. The read is pinned to a per-run ``repo_name`` so a
    stale row from another test cannot make it pass by accident.
    """
    a_user = f"itest-org-A-{uuid.uuid4().hex[:8]}"
    b_user = f"itest-org-B-{uuid.uuid4().hex[:8]}"
    repo_name = f"repo-org-{uuid.uuid4().hex[:8]}"
    try:
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        for user in (a_user, b_user):
            sid = await _seed_session(pool, user_id=user, repo_name=repo_name)
            await _seed_event(
                pool,
                session_id=sid,
                user_id=user,
                repo_name=repo_name,
                occurred_at=t0,
                event_type="user_message",
            )
        await _refresh_all(pool)

        rows, truncated = await repo.query(
            kind="sessions",
            bucket="hour",
            from_=t0,
            to=t0 + timedelta(hours=1),
            user_id=None,
            repo_name=repo_name,
            group_by="user",
            limit=100,
        )
        assert truncated is False
        assert {r["user_id"] for r in rows} == {a_user, b_user}
        assert all(int(r["sessions"]) == 1 for r in rows)
    finally:
        await _cleanup_user(pool, a_user)
        await _cleanup_user(pool, b_user)


@_requires_dsn
@pytest.mark.asyncio
async def test_catalog_repo_filter_counts_every_spelling(
    pool: asyncpg.Pool,
    repo: TelemetryAggregateRepository,
) -> None:
    """Review finding: ``/repos`` offers the catalog name, facts keep ingest's spelling.

    ``platform`` must count facts stamped ``platform-worktrees`` / ``pepper``;
    a key outside the catalog stays an exact match.
    """
    user_id = f"itest-catalog-{uuid.uuid4().hex[:8]}"
    t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
    try:
        for name in ("platform", "platform-worktrees", "pepper", "workspace"):
            sid = await _seed_session(pool, user_id=user_id, repo_name=name)
            await _seed_event(
                pool,
                session_id=sid,
                user_id=user_id,
                repo_name=name,
                occurred_at=t0,
                event_type="user_message",
            )
        await _refresh_all(pool)

        async def sessions(key: str) -> int:
            rows, _ = await repo.query(
                kind="sessions",
                bucket="hour",
                from_=t0,
                to=t0 + timedelta(hours=1),
                user_id=user_id,
                repo_name=key,
                group_by="none",
                limit=100,
            )
            return sum(int(r["sessions"]) for r in rows)

        assert await sessions("platform") == 3
        assert await sessions("workspace") == 1

        # Review finding: the repo dimension uses the same catalog key as the
        # filter — one ``platform`` series, and ``workspace`` is unattributed.
        rows, _ = await repo.query(
            kind="sessions",
            bucket="hour",
            from_=t0,
            to=t0 + timedelta(hours=1),
            user_id=user_id,
            repo_name=None,
            group_by="repo",
            limit=100,
        )
        assert {r["repo_name"]: int(r["sessions"]) for r in rows} == {"platform": 3, None: 1}
        rows, _ = await repo.query(
            kind="sessions",
            bucket="hour",
            from_=t0,
            to=t0 + timedelta(hours=1),
            user_id=user_id,
            repo_name="platform",
            group_by=None,
            limit=100,
        )
        assert [(r["repo_name"], int(r["sessions"])) for r in rows] == [("platform", 3)]
    finally:
        await _cleanup_user(pool, user_id)


@_requires_dsn
@pytest.mark.asyncio
async def test_truncation_boundary_keeps_the_newest_buckets(
    pool: asyncpg.Pool,
    repo: TelemetryAggregateRepository,
) -> None:
    """Over the limit → flagged, and the rows dropped are the oldest.

    Three hourly buckets, read three ways: under the limit, exactly at
    it, and one short. Only the third is truncated, and what survives
    is the right-hand edge of the chart — hours 11 and 12, not 10.
    """
    user_id = f"itest-trunc-{uuid.uuid4().hex[:8]}"
    try:
        sid = await _seed_session(pool, user_id=user_id, repo_name="repo-F")
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        for hour_offset in (0, 1, 2):
            await _seed_event(
                pool,
                session_id=sid,
                user_id=user_id,
                repo_name="repo-F",
                occurred_at=t0 + timedelta(hours=hour_offset),
                event_type="user_message",
            )
        await _refresh_all(pool)

        kwargs = {
            "kind": "sessions",
            "bucket": "hour",
            "from_": t0,
            "to": t0 + timedelta(hours=3),
            "user_id": user_id,
            "repo_name": None,
            "group_by": "none",
        }

        # Room to spare — the probe row never comes back.
        rows, truncated = await repo.query(limit=10, **kwargs)  # type: ignore[arg-type]
        assert truncated is False
        assert [r["bucket"].hour for r in rows] == [10, 11, 12]

        # Exactly at the limit: a full page is not a truncated one.
        rows, truncated = await repo.query(limit=3, **kwargs)  # type: ignore[arg-type]
        assert truncated is False
        assert [r["bucket"].hour for r in rows] == [10, 11, 12]

        # One short: flagged, and hour 10 — the oldest — is what falls off.
        rows, truncated = await repo.query(limit=2, **kwargs)  # type: ignore[arg-type]
        assert truncated is True
        assert [r["bucket"].hour for r in rows] == [11, 12]
    finally:
        await _cleanup_user(pool, user_id)


@_requires_dsn
@pytest.mark.asyncio
async def test_hook_blocking_error_counts_as_a_hook_block(
    pool: asyncpg.Pool,
    repo: TelemetryAggregateRepository,
) -> None:
    """Migration 013, end to end: a real blocking hook increments hook_blocks.

    005 filtered on ``hook_outcome = 'blocking_error'`` while the
    derivation writes ``'hook_blocking_error'``, so the counter was
    structurally always 0. ``test_telemetry_hook_vocabulary.py`` pins
    the two literals together as strings; this is the assertion that
    the recreated CAGG actually counts the row. It fails against the
    pre-013 view.
    """
    from neura.telemetry.derivation.event import HOOK_OUTCOME_BLOCKING_ERROR

    user_id = f"itest-hook-{uuid.uuid4().hex[:8]}"
    try:
        sid = await _seed_session(pool, user_id=user_id, repo_name="repo-G")
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        await _seed_event(
            pool,
            session_id=sid,
            user_id=user_id,
            repo_name="repo-G",
            occurred_at=t0,
            event_type="hook_event",
            hook_outcome=HOOK_OUTCOME_BLOCKING_ERROR,
        )
        # A non-blocking hook in the same bucket: the filter has to
        # discriminate, not just count every hook_event.
        await _seed_event(
            pool,
            session_id=sid,
            user_id=user_id,
            repo_name="repo-G",
            occurred_at=t0 + timedelta(minutes=5),
            event_type="hook_event",
            hook_outcome="hook_success",
        )
        await _refresh_all(pool)

        rows, truncated = await repo.query(
            kind="failures",
            bucket="hour",
            from_=t0,
            to=t0 + timedelta(hours=1),
            user_id=user_id,
            repo_name=None,
            group_by=None,
            limit=100,
        )
        assert truncated is False
        assert len(rows) == 1
        assert int(rows[0]["hook_blocks"]) >= 1
        # Exactly the blocking one — the successful hook must not count.
        assert int(rows[0]["hook_blocks"]) == 1
        assert int(rows[0]["hook_non_blocking_errors"]) == 0
        assert int(rows[0]["tool_denials"]) == 0
        assert int(rows[0]["interruptions"]) == 0
    finally:
        await _cleanup_user(pool, user_id)


@_requires_dsn
@pytest.mark.asyncio
async def test_blocking_and_non_blocking_hooks_land_in_separate_counters(
    pool: asyncpg.Pool,
    repo: TelemetryAggregateRepository,
) -> None:
    """Migration 014, end to end: the two hook counters are disjoint.

    013 counted only ``'hook_blocking_error'`` and dropped
    ``'hook_non_blocking_error'`` on the floor. 014 gives the latter its
    own column. Both literals are seeded into the *same* bucket so a
    filter that matched too widely would show up as a double-count.
    """
    from neura.telemetry.derivation.event import (
        HOOK_OUTCOME_BLOCKING_ERROR,
        HOOK_OUTCOME_NON_BLOCKING_ERROR,
    )

    user_id = f"itest-hook2-{uuid.uuid4().hex[:8]}"
    try:
        sid = await _seed_session(pool, user_id=user_id, repo_name="repo-H")
        t0 = datetime(2026, 5, 29, 14, 0, tzinfo=UTC)
        for offset, outcome in (
            (0, HOOK_OUTCOME_BLOCKING_ERROR),
            (5, HOOK_OUTCOME_NON_BLOCKING_ERROR),
            # A third, healthy hook: neither counter may pick it up.
            (10, "hook_success"),
        ):
            await _seed_event(
                pool,
                session_id=sid,
                user_id=user_id,
                repo_name="repo-H",
                occurred_at=t0 + timedelta(minutes=offset),
                event_type="hook_event",
                hook_outcome=outcome,
            )
        await _refresh_all(pool)

        rows, truncated = await repo.query(
            kind="failures",
            bucket="hour",
            from_=t0,
            to=t0 + timedelta(hours=1),
            user_id=user_id,
            repo_name=None,
            group_by=None,
            limit=100,
        )
        assert truncated is False
        assert len(rows) == 1
        assert int(rows[0]["hook_blocks"]) == 1
        assert int(rows[0]["hook_non_blocking_errors"]) == 1
        # The non-blocking hook writes ``error_type`` too, but with the
        # hook literal — it must not leak into the tool_errors counter.
        assert int(rows[0]["tool_errors"]) == 0
        assert int(rows[0]["tool_denials"]) == 0
        assert int(rows[0]["interruptions"]) == 0
    finally:
        await _cleanup_user(pool, user_id)


# ---------------------------------------------------------------------------
# SQL construction — no DB required
# ---------------------------------------------------------------------------
#
# The integration tests above need a live Timescale. The scope contract
# (``user_id=None`` → org-wide, no ``user_id`` predicate) is a pure
# string-assembly property, so it is asserted here against a capturing
# fake pool and runs in the default suite.


class _CapturingPool:
    """``_DBPoolAdapter``-shaped fake that records (sql, args) and returns rows.

    ``rows`` defaults to empty; pass a list to drive the repo's
    truncation arithmetic without a live Timescale.
    """

    dialect = "postgres"

    def __init__(self, rows: list[dict] | None = None) -> None:
        self.pool = self  # base-repo checks ``self._db.pool``
        self.calls: list[tuple[str, tuple]] = []
        self.rows = rows or []

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.calls.append((query, args))
        return self.rows


@_requires_dsn
@pytest.mark.asyncio
async def test_substrate_health_reports_vendor_drift(
    pool: asyncpg.Pool,
    repo: TelemetryAggregateRepository,
) -> None:
    """Drift count / rate / breakdown over the trailing 24h.

    Seeds two providers, a mix of marked (``_neura_original_type``) and
    unmarked events inside the window, plus a marked event *outside*
    it that must not be counted.

    Assertions are deltas against a baseline read, and the marker
    strings are salted per run. ``get_substrate_health`` is an org-wide
    probe with no user filter, so pinning absolute totals would mean
    emptying the whole table first — which is what made these tests
    reach across into a neighbouring module's rows.
    """
    user_id = f"itest-drift-{uuid.uuid4().hex[:8]}"
    salt = uuid.uuid4().hex[:8]
    await _clear_drift_window(pool, user_ids=(user_id,))
    try:
        before = await repo.get_substrate_health(include_type_breakdown=True)
        assert before["unknown_scan"] == "ok"

        claude_sid = await _seed_session(pool, user_id=user_id, repo_name="repo-D", tool="claude")
        codex_sid = await _seed_session(pool, user_id=user_id, repo_name="repo-D", tool="codex")
        recent = datetime.now(UTC) - timedelta(hours=2)
        stale = datetime.now(UTC) - timedelta(hours=30)

        # 3 claude:widget_open + 1 claude:other + 2 codex:turn_diff
        # marked, 4 unmarked → 6 unknown of 10 in-window rows.
        for i in range(3):
            await _seed_raw_event(
                pool,
                session_id=claude_sid,
                occurred_at=recent + timedelta(seconds=i),
                payload={"_neura_original_type": f"widget_open_{salt}"},
            )
        await _seed_raw_event(
            pool,
            session_id=claude_sid,
            occurred_at=recent + timedelta(seconds=10),
            payload={"_neura_original_type": f"other_class_{salt}"},
        )
        for i in range(2):
            await _seed_raw_event(
                pool,
                session_id=codex_sid,
                occurred_at=recent + timedelta(seconds=20 + i),
                payload={"_neura_original_type": f"turn_diff_{salt}"},
            )
        for i in range(4):
            await _seed_raw_event(
                pool,
                session_id=claude_sid,
                occurred_at=recent + timedelta(seconds=30 + i),
                payload={"note": "known shape"},
                event_type="user_message",
            )
        # Ingested outside the window — marked, but must not be counted.
        await _seed_raw_event(
            pool,
            session_id=codex_sid,
            occurred_at=stale,
            ingested_at=stale,
            payload={"_neura_original_type": f"ancient_class_{salt}"},
        )

        health = await repo.get_substrate_health(include_type_breakdown=True)

        assert health["unknown_scan"] == "ok"
        assert (health["unknown_event_count_24h"] - before["unknown_event_count_24h"]) == 6
        # 6 unknown of 10 new rows, so the rate has to sit strictly
        # between the empty-window undefined case and 1.0.
        assert 0.0 < health["unknown_event_rate_24h"] <= 1.0
        breakdown = health["unknown_event_types_24h"]
        assert breakdown[f"claude:widget_open_{salt}"] == 3
        assert breakdown[f"codex:turn_diff_{salt}"] == 2
        assert breakdown[f"claude:other_class_{salt}"] == 1
        # The breakdown is bounded by the LIMIT 20 in the query.
        assert len(breakdown) <= 20
        assert f"ancient_class_{salt}" not in " ".join(breakdown)
    finally:
        await _cleanup_user(pool, user_id)


@_requires_dsn
@pytest.mark.asyncio
async def test_drift_window_follows_ingested_at_not_occurred_at(
    pool: asyncpg.Pool,
    repo: TelemetryAggregateRepository,
) -> None:
    """A replayed backlog is drift that arrived *today*.

    ``occurred_at`` is client-supplied and validated nowhere, so it
    breaks the probe in both directions. A laptop that was offline for
    three days replays its JSONL from byte 0 and the brand-new vendor
    event class lands stamped three days ago — windowing on
    ``occurred_at`` reports "no drift" on the exact day the vendor
    drifted. And a clock-skewed client stamping 2030 would sit inside
    ``>= now() - 24h`` forever, permanently inflating the denominator
    for everyone.
    """
    user_id = f"itest-drift-win-{uuid.uuid4().hex[:8]}"
    salt = uuid.uuid4().hex[:8]
    await _clear_drift_window(pool, user_ids=(user_id,))
    try:
        before = await repo.get_substrate_health(include_type_breakdown=True)
        sid = await _seed_session(pool, user_id=user_id, repo_name="repo-W", tool="claude")

        # Replayed backlog: old client timestamp, ingested just now.
        await _seed_raw_event(
            pool,
            session_id=sid,
            occurred_at=datetime.now(UTC) - timedelta(days=3),
            payload={"_neura_original_type": f"replayed_{salt}"},
        )
        # Forged future timestamp, ingested long ago — must NOT count.
        await _seed_raw_event(
            pool,
            session_id=sid,
            occurred_at=datetime(2030, 1, 1, tzinfo=UTC),
            ingested_at=datetime.now(UTC) - timedelta(days=5),
            payload={"_neura_original_type": f"forged_{salt}"},
        )

        health = await repo.get_substrate_health(include_type_breakdown=True)

        assert (health["unknown_event_count_24h"] - before["unknown_event_count_24h"]) == 1
        breakdown = health["unknown_event_types_24h"]
        assert breakdown[f"claude:replayed_{salt}"] == 1
        assert f"claude:forged_{salt}" not in breakdown
    finally:
        await _cleanup_user(pool, user_id)


@_requires_dsn
@pytest.mark.asyncio
async def test_substrate_health_drift_rate_is_none_on_an_empty_window(
    pool: asyncpg.Pool,
) -> None:
    """Zero in-window rows → rate ``None``, count 0, no ZeroDivisionError.

    ``None`` rather than ``0.0`` on purpose: a rate over zero events is
    undefined, and 0.0 would read as "verified no drift" on a substrate
    that ingested nothing at all.

    The empty window is simulated at the query boundary rather than by
    truncating the shared table: this module is not the only one writing
    to this database, and an unfiltered delete to satisfy one assertion
    is how a neighbouring module's test starts failing under load.
    """
    empty_repo = TelemetryAggregateRepository(_DBPoolAdapter(pool))  # type: ignore[arg-type]
    original = TelemetryAggregateRepository._execute_timed

    async def _empty(self, query: str, args: tuple = (), *, timeout_ms: int) -> list[dict]:
        if "_neura_original_type" not in query:
            return await original(self, query, args, timeout_ms=timeout_ms)
        if "total_24h" in query:
            return [{"total_24h": 0, "unknown_24h": 0}]
        return []

    empty_repo._execute_timed = _empty.__get__(empty_repo)  # type: ignore[attr-defined]

    health = await empty_repo.get_substrate_health(include_type_breakdown=True)

    assert health["unknown_scan"] == "ok"
    assert health["unknown_event_count_24h"] == 0
    assert health["unknown_event_rate_24h"] is None
    assert health["unknown_event_types_24h"] == {}


@_requires_dsn
@pytest.mark.asyncio
async def test_substrate_health_degrades_when_the_drift_scan_times_out(
    pool: asyncpg.Pool,
) -> None:
    """A canceled drift scan yields ``timed_out`` + nulls, never a 500.

    Forced with a real 1 ms statement timeout over a ``pg_sleep`` so
    Postgres cancels the statement the same way it would cancel an
    unindexed 24h scan over a large ``telemetry_events``.
    """
    import neura.db.repositories.telemetry_agg_repo as agg_module

    slow_repo = TelemetryAggregateRepository(_DBPoolAdapter(pool))  # type: ignore[arg-type]
    original = TelemetryAggregateRepository._execute_timed

    async def _slow(self, query: str, args: tuple = (), *, timeout_ms: int) -> list[dict]:
        if "_neura_original_type" in query:
            return await original(
                self,
                # Unconditional sleep rather than a predicate over
                # telemetry_events: that table may legitimately be
                # empty, in which case pg_sleep would never evaluate
                # and the "timeout" would be silently fictional.
                "SELECT count(*) AS total_24h FROM (SELECT pg_sleep(1)) s",
                (),
                timeout_ms=1,
            )
        return await original(self, query, args, timeout_ms=timeout_ms)

    assert agg_module.DRIFT_SCAN_TIMEOUT_MS == 3_000
    slow_repo._execute_timed = _slow.__get__(slow_repo)  # type: ignore[method-assign]

    health = await slow_repo.get_substrate_health(include_type_breakdown=True)

    assert health["unknown_scan"] == "timed_out"
    assert health["unknown_event_count_24h"] == 0
    assert health["unknown_event_rate_24h"] is None
    assert health["unknown_event_types_24h"] is None
    # The non-drift reads are unaffected — /health still answers.
    assert isinstance(health["events_count"], int)
    assert set(health["caggs"]) >= {"agg_sessions_hourly"}


class TestQueryUserScopeSql:
    @pytest.mark.asyncio
    async def test_user_id_none_omits_the_user_predicate(self) -> None:
        """Org-wide scope emits no ``user_id = %s`` and binds one fewer arg."""
        db = _CapturingPool()
        repo = TelemetryAggregateRepository(db)  # type: ignore[arg-type]
        await repo.query(
            kind="sessions",
            bucket="day",
            from_=datetime(2026, 5, 29, tzinfo=UTC),
            to=datetime(2026, 5, 30, tzinfo=UTC),
            user_id=None,
            repo_name=None,
            group_by=None,
            limit=10,
        )
        sql, args = db.calls[0]
        assert "user_id = " not in sql
        # ``user_id`` still projects as a GROUP BY dimension — it is the
        # filter that is gone, not the column.
        assert "SELECT" in sql and "user_id" in sql
        # from, to, limit + 1 (the truncation probe row) — no user arg.
        assert args == (
            datetime(2026, 5, 29, tzinfo=UTC),
            datetime(2026, 5, 30, tzinfo=UTC),
            11,
        )

    @pytest.mark.asyncio
    async def test_user_id_set_keeps_the_user_predicate(self) -> None:
        db = _CapturingPool()
        repo = TelemetryAggregateRepository(db)  # type: ignore[arg-type]
        await repo.query(
            kind="sessions",
            bucket="day",
            from_=datetime(2026, 5, 29, tzinfo=UTC),
            to=datetime(2026, 5, 30, tzinfo=UTC),
            user_id="u",
            repo_name=None,
            group_by=None,
            limit=10,
        )
        sql, args = db.calls[0]
        assert "user_id = %s" in sql
        assert args == (
            datetime(2026, 5, 29, tzinfo=UTC),
            datetime(2026, 5, 30, tzinfo=UTC),
            "u",
            11,
        )

    @pytest.mark.asyncio
    async def test_org_scope_still_applies_the_repo_name_filter(self) -> None:
        """Dropping the user predicate must not drop the others."""
        db = _CapturingPool()
        repo = TelemetryAggregateRepository(db)  # type: ignore[arg-type]
        await repo.query(
            kind="tools",
            bucket="day",
            from_=datetime(2026, 5, 29, tzinfo=UTC),
            to=datetime(2026, 5, 30, tzinfo=UTC),
            user_id=None,
            repo_name="side-project",
            group_by="user",
            limit=5,
        )
        sql, args = db.calls[0]
        assert "user_id = " not in sql
        assert "repo_name = %s" in sql
        assert "bucket >= %s" in sql and "bucket < %s" in sql
        assert args[2] == "side-project"


class TestQueryTruncation:
    """``scope=org`` makes ``limit`` reachable — the envelope must say so.

    Two properties, both regressions of a silent failure: the rows that
    fall off the end are the *oldest* (the chart's left edge, not its
    right), and hitting the cap is reported rather than inferred.
    """

    _KWARGS = {
        "kind": "sessions",
        "bucket": "day",
        "from_": datetime(2026, 5, 1, tzinfo=UTC),
        "to": datetime(2026, 5, 30, tzinfo=UTC),
        "user_id": None,
        "repo_name": None,
        "group_by": "user",
    }

    @staticmethod
    def _row(day: int) -> dict:
        return {"bucket": datetime(2026, 5, day, tzinfo=UTC), "user_id": f"u{day}"}

    @pytest.mark.asyncio
    async def test_orders_newest_first_so_truncation_costs_the_oldest(self) -> None:
        db = _CapturingPool()
        repo = TelemetryAggregateRepository(db)  # type: ignore[arg-type]
        await repo.query(limit=10, **self._KWARGS)  # type: ignore[arg-type]
        sql, _ = db.calls[0]
        assert "ORDER BY bucket DESC" in sql
        assert "ORDER BY bucket ASC" not in sql

    @pytest.mark.asyncio
    async def test_under_limit_is_not_truncated_and_reads_oldest_first(self) -> None:
        # DB order is DESC; the repo hands back ASC.
        db = _CapturingPool([self._row(3), self._row(2), self._row(1)])
        repo = TelemetryAggregateRepository(db)  # type: ignore[arg-type]
        rows, truncated = await repo.query(limit=10, **self._KWARGS)  # type: ignore[arg-type]
        assert truncated is False
        assert [r["bucket"].day for r in rows] == [1, 2, 3]

    @pytest.mark.asyncio
    async def test_over_limit_flags_truncation_and_keeps_the_newest(self) -> None:
        """limit=2 with 3 rows available: drop day 1, keep 2 and 3, say so."""
        db = _CapturingPool([self._row(3), self._row(2), self._row(1)])
        repo = TelemetryAggregateRepository(db)  # type: ignore[arg-type]
        rows, truncated = await repo.query(limit=2, **self._KWARGS)  # type: ignore[arg-type]
        assert truncated is True
        assert len(rows) == 2
        assert [r["bucket"].day for r in rows] == [2, 3]

    @pytest.mark.asyncio
    async def test_exactly_at_limit_is_not_truncated(self) -> None:
        """The probe row is what distinguishes "full" from "cut off"."""
        db = _CapturingPool([self._row(3), self._row(2)])
        repo = TelemetryAggregateRepository(db)  # type: ignore[arg-type]
        rows, truncated = await repo.query(limit=2, **self._KWARGS)  # type: ignore[arg-type]
        assert truncated is False
        assert len(rows) == 2

    @pytest.mark.asyncio
    async def test_binds_limit_plus_one_as_the_probe(self) -> None:
        db = _CapturingPool()
        repo = TelemetryAggregateRepository(db)  # type: ignore[arg-type]
        await repo.query(limit=1000, **self._KWARGS)  # type: ignore[arg-type]
        _, args = db.calls[0]
        assert args[-1] == 1001


class TestQueryTruncationIsBucketAligned:
    """The cut must land *between* buckets, never inside one.

    ``LIMIT`` counts rows and row cardinality is buckets × dimensions,
    so on any multi-dimension ``group_by`` the naive cut leaves the
    oldest surviving bucket holding an arbitrary subset of its rows.
    That bucket's totals are then understated while ``truncated=True``
    claims only that *older* buckets are gone — the chart's left-most
    column plots a fraction of the org and the rest of the users
    flatline at zero for that day. Same class of silent falsehood as
    the flat-zero P50 ghost; these tests pin the alignment instead.
    """

    _KWARGS = {
        "kind": "sessions",
        "bucket": "day",
        "from_": datetime(2026, 5, 1, tzinfo=UTC),
        "to": datetime(2026, 5, 30, tzinfo=UTC),
        "user_id": None,
        "repo_name": None,
        "group_by": "user",
    }

    @staticmethod
    def _row(day: int, user: str) -> dict:
        return {"bucket": datetime(2026, 5, day, tzinfo=UTC), "user_id": user}

    def _pool(self) -> _CapturingPool:
        # DB order: bucket DESC. Two users active on each of days 3/2/1.
        return _CapturingPool(
            [
                self._row(3, "a"),
                self._row(3, "b"),
                self._row(2, "a"),
                self._row(2, "b"),
                self._row(1, "a"),
                self._row(1, "b"),
            ]
        )

    @pytest.mark.asyncio
    async def test_a_half_filled_bucket_is_dropped_whole(self) -> None:
        """limit=3 cuts inside day 2 — so day 2 goes, not just day 1."""
        repo = TelemetryAggregateRepository(self._pool())  # type: ignore[arg-type]
        rows, truncated = await repo.query(limit=3, **self._KWARGS)  # type: ignore[arg-type]
        assert truncated is True
        # Pre-fix this returned [(day2,'a'), (day3,'b'), (day3,'a')] —
        # day 2 carrying one of its two users. Rows come back bucket-ASC;
        # intra-bucket order is the DB's, reversed.
        assert [r["bucket"].day for r in rows] == [3, 3]
        assert {r["user_id"] for r in rows} == {"a", "b"}

    @pytest.mark.asyncio
    async def test_a_cut_already_on_a_boundary_keeps_every_whole_bucket(self) -> None:
        """limit=4 lands exactly between day 2 and day 1 — nothing extra drops."""
        repo = TelemetryAggregateRepository(self._pool())  # type: ignore[arg-type]
        rows, truncated = await repo.query(limit=4, **self._KWARGS)  # type: ignore[arg-type]
        assert truncated is True
        assert [r["bucket"].day for r in rows] == [2, 2, 3, 3]
        assert {(r["bucket"].day, r["user_id"]) for r in rows} == {
            (2, "a"),
            (2, "b"),
            (3, "a"),
            (3, "b"),
        }

    @pytest.mark.asyncio
    async def test_every_returned_bucket_carries_every_dimension(self) -> None:
        """The invariant, stated directly, across every interesting limit."""
        for limit in (1, 2, 3, 4, 5):
            repo = TelemetryAggregateRepository(self._pool())  # type: ignore[arg-type]
            rows, _ = await repo.query(limit=limit, **self._KWARGS)  # type: ignore[arg-type]
            per_bucket: dict[int, set[str]] = {}
            for r in rows:
                per_bucket.setdefault(r["bucket"].day, set()).add(r["user_id"])
            assert all(v == {"a", "b"} for v in per_bucket.values()), (limit, per_bucket)

    @pytest.mark.asyncio
    async def test_a_limit_below_one_bucket_returns_nothing_rather_than_a_lie(
        self,
    ) -> None:
        """No complete bucket fits → an empty flagged response.

        Honest and useless beats populated and wrong: the alternative
        is a single user's column presented as the whole org's day.
        """
        repo = TelemetryAggregateRepository(self._pool())  # type: ignore[arg-type]
        rows, truncated = await repo.query(limit=1, **self._KWARGS)  # type: ignore[arg-type]
        assert truncated is True
        assert rows == []

    @pytest.mark.asyncio
    async def test_group_by_none_is_unaffected(self) -> None:
        """One row per bucket → the cut is always already aligned."""
        db = _CapturingPool([{"bucket": datetime(2026, 5, d, tzinfo=UTC)} for d in (3, 2, 1)])
        repo = TelemetryAggregateRepository(db)  # type: ignore[arg-type]
        kwargs = {**self._KWARGS, "group_by": "none"}
        rows, truncated = await repo.query(limit=2, **kwargs)  # type: ignore[arg-type]
        assert truncated is True
        assert [r["bucket"].day for r in rows] == [2, 3]


class TestParallelismTruncation:
    """``/parallelism`` gets the same contract, because it has the same hole.

    Org-wide cardinality is days × users, and the caller could not tell
    a capped response from a complete one: "top parallel days" ranked
    whatever survived the cut and presented it as the whole window.
    """

    _KWARGS = {"user_id": None, "from_day": None, "to_day": None}

    @staticmethod
    def _row(day: int, user: str) -> dict:
        return {"day": date(2026, 5, day), "user_id": user}

    def _pool(self) -> _CapturingPool:
        # DB order: day DESC, user_id ASC.
        return _CapturingPool(
            [
                self._row(3, "a"),
                self._row(3, "b"),
                self._row(2, "a"),
                self._row(2, "b"),
                self._row(1, "a"),
            ]
        )

    @pytest.mark.asyncio
    async def test_under_the_cap_is_not_truncated(self) -> None:
        repo = TelemetryParallelismRepository(self._pool())  # type: ignore[arg-type]
        rows, truncated = await repo.list_parallelism(limit=10, **self._KWARGS)  # type: ignore[arg-type]
        assert truncated is False
        assert len(rows) == 5

    @pytest.mark.asyncio
    async def test_over_the_cap_is_flagged_and_keeps_the_newest_days(self) -> None:
        repo = TelemetryParallelismRepository(self._pool())  # type: ignore[arg-type]
        rows, truncated = await repo.list_parallelism(limit=4, **self._KWARGS)  # type: ignore[arg-type]
        assert truncated is True
        assert [(r["day"].day, r["user_id"]) for r in rows] == [
            (3, "a"),
            (3, "b"),
            (2, "a"),
            (2, "b"),
        ]

    @pytest.mark.asyncio
    async def test_a_half_filled_day_is_dropped_whole(self) -> None:
        """limit=3 cuts between day 2's two users — day 2 goes entirely."""
        repo = TelemetryParallelismRepository(self._pool())  # type: ignore[arg-type]
        rows, truncated = await repo.list_parallelism(limit=3, **self._KWARGS)  # type: ignore[arg-type]
        assert truncated is True
        assert [(r["day"].day, r["user_id"]) for r in rows] == [(3, "a"), (3, "b")]

    @pytest.mark.asyncio
    async def test_exactly_at_the_cap_is_not_truncated(self) -> None:
        """The probe row is what distinguishes "full" from "cut off"."""
        repo = TelemetryParallelismRepository(self._pool())  # type: ignore[arg-type]
        rows, truncated = await repo.list_parallelism(limit=5, **self._KWARGS)  # type: ignore[arg-type]
        assert truncated is False
        assert len(rows) == 5


class TestParallelismScopeSql:
    @pytest.mark.asyncio
    async def test_list_parallelism_org_scope_emits_no_where_clause(self) -> None:
        """No user + no day bounds → the WHERE keyword is omitted entirely.

        The LIMIT is what keeps that predicate-free read bounded, so it
        is asserted in the same breath.
        """
        from neura.db.repositories.telemetry_parallelism_repo import (
            TelemetryParallelismRepository,
        )

        db = _CapturingPool()
        repo = TelemetryParallelismRepository(db)  # type: ignore[arg-type]
        await repo.list_parallelism(user_id=None, from_day=None, to_day=None, limit=500)
        sql, args = db.calls[0]
        assert "WHERE" not in sql
        assert sql.endswith("LIMIT %s")
        # limit + 1: the probe row that answers "was this truncated?".
        assert args == (501,)

    @pytest.mark.asyncio
    async def test_list_parallelism_org_scope_keeps_day_bounds(self) -> None:
        from datetime import date

        from neura.db.repositories.telemetry_parallelism_repo import (
            TelemetryParallelismRepository,
        )

        db = _CapturingPool()
        repo = TelemetryParallelismRepository(db)  # type: ignore[arg-type]
        await repo.list_parallelism(
            user_id=None,
            from_day=date(2026, 5, 29),
            to_day=date(2026, 5, 30),
            limit=10,
        )
        sql, args = db.calls[0]
        assert "user_id = %s" not in sql
        assert "WHERE day >= %s AND day <= %s" in sql
        assert args == (date(2026, 5, 29), date(2026, 5, 30), 11)

    @pytest.mark.asyncio
    async def test_list_parallelism_self_scope_keeps_user_predicate(self) -> None:
        from neura.db.repositories.telemetry_parallelism_repo import (
            TelemetryParallelismRepository,
        )

        db = _CapturingPool()
        repo = TelemetryParallelismRepository(db)  # type: ignore[arg-type]
        await repo.list_parallelism(user_id="u", from_day=None, to_day=None, limit=10)
        sql, args = db.calls[0]
        assert "WHERE user_id = %s" in sql
        assert args == ("u", 11)

    @pytest.mark.asyncio
    async def test_list_parallelism_limit_is_always_emitted(self) -> None:
        """Every shape of the query carries a LIMIT — none of them can run away."""
        from datetime import date

        from neura.db.repositories.telemetry_parallelism_repo import (
            TelemetryParallelismRepository,
        )

        shapes = [
            {"user_id": None, "from_day": None, "to_day": None},
            {"user_id": "u", "from_day": None, "to_day": None},
            {"user_id": None, "from_day": date(2026, 5, 1), "to_day": None},
            {"user_id": "u", "from_day": date(2026, 5, 1), "to_day": date(2026, 5, 2)},
        ]
        for shape in shapes:
            db = _CapturingPool()
            repo = TelemetryParallelismRepository(db)  # type: ignore[arg-type]
            await repo.list_parallelism(limit=42, **shape)  # type: ignore[arg-type]
            sql, args = db.calls[0]
            assert sql.endswith("LIMIT %s"), shape
            assert args[-1] == 43, shape  # limit + 1 probe

    @pytest.mark.asyncio
    async def test_aggregate_transitions_org_scope_drops_only_the_user_predicate(
        self,
    ) -> None:
        from neura.db.repositories.telemetry_parallelism_repo import (
            TelemetryParallelismRepository,
        )

        db = _CapturingPool()
        repo = TelemetryParallelismRepository(db)  # type: ignore[arg-type]
        await repo.aggregate_transitions(
            user_id=None,
            from_node="Read",
            to_node=None,
            from_ts=None,
            to_ts=None,
            limit=7,
        )
        sql, args = db.calls[0]
        assert "fe.user_id = %s" not in sql
        assert "JOIN telemetry_fact_events fe" in sql
        assert "WHERE t.from_node = %s" in sql
        assert args == ("Read", 7)

    @pytest.mark.asyncio
    async def test_aggregate_transitions_org_scope_with_no_filters_has_no_where(
        self,
    ) -> None:
        from neura.db.repositories.telemetry_parallelism_repo import (
            TelemetryParallelismRepository,
        )

        db = _CapturingPool()
        repo = TelemetryParallelismRepository(db)  # type: ignore[arg-type]
        await repo.aggregate_transitions(
            user_id=None,
            from_node=None,
            to_node=None,
            from_ts=None,
            to_ts=None,
            limit=3,
        )
        sql, args = db.calls[0]
        # The only WHERE left is the aggregate's ``FILTER (WHERE ...)``
        # inside the SELECT list; the clause slot between the JOIN and
        # the GROUP BY is empty, so no bare ``WHERE`` was emitted.
        assert "ON fe.event_id = t.to_event_id GROUP BY " in sql
        assert sql.count("WHERE") == 1
        assert "FILTER (WHERE t.is_identical_repeat = true)" in sql
        assert args == (3,)

    @pytest.mark.asyncio
    async def test_aggregate_transitions_self_scope_keeps_user_predicate(self) -> None:
        from neura.db.repositories.telemetry_parallelism_repo import (
            TelemetryParallelismRepository,
        )

        db = _CapturingPool()
        repo = TelemetryParallelismRepository(db)  # type: ignore[arg-type]
        await repo.aggregate_transitions(
            user_id="u",
            from_node=None,
            to_node=None,
            from_ts=None,
            to_ts=None,
            limit=3,
        )
        sql, args = db.calls[0]
        assert "WHERE fe.user_id = %s" in sql
        assert args == ("u", 3)


@_requires_dsn
@pytest.mark.asyncio
async def test_substrate_health_skips_the_breakdown_scan_for_non_admins(
    pool: asyncpg.Pool,
) -> None:
    """The admin gate has to skip the WORK, not just the field.

    ``/health`` is documented as reachable by an external uptime monitor
    holding only the shared ``API_AUTH_TOKEN``. That caller is never an
    org admin, so ``unknown_event_types_24h`` is always ``None`` for it —
    but the breakdown query behind that field is the expensive half of
    the drift scan (a ``JOIN telemetry_sessions`` + ``GROUP BY`` that
    detoasts every JSONB payload in the 24h window). Running it on every
    30s poll for a value the caller is never shown is pure waste, and
    it lands on the hot ingest table.
    """
    probe_repo = TelemetryAggregateRepository(_DBPoolAdapter(pool))  # type: ignore[arg-type]
    original = TelemetryAggregateRepository._execute_timed
    seen: list[str] = []

    async def _record(self, query: str, args: tuple = (), *, timeout_ms: int) -> list[dict]:
        seen.append(query)
        return await original(self, query, args, timeout_ms=timeout_ms)

    probe_repo._execute_timed = _record.__get__(probe_repo)  # type: ignore[method-assign]

    health = await probe_repo.get_substrate_health()

    assert health["unknown_scan"] == "ok"
    # The cheap totals query still runs — it carries no tenant strings.
    assert any("total_24h" in q for q in seen)
    # The breakdown does not.
    assert not any("JOIN telemetry_sessions" in q for q in seen)
    assert health["unknown_event_types_24h"] is None
    assert isinstance(health["unknown_event_count_24h"], int)
