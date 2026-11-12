"""Telemetry migration 034: fact compression, two index drops, slower CAGG refresh.

There is no TimescaleDB in CI or on the dev VM, so the pure tests pin the SQL
034 generates and the order it runs in, by running ``upgrade()`` /
``downgrade()`` against a recording stand-in for ``alembic.op``. The
DB-backed test needs ``TELEMETRY_TEST_DATABASE_URL`` (a TimescaleDB migrated
to head with ``alembic -c alembic_telemetry.ini``) and skips otherwise.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import re
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
VERSIONS = REPO_ROOT / "src/neura/db/migrations_telemetry/versions"
_MIGRATION = VERSIONS / "034_fact_compression_and_index_trim.py"
_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")


def _load(path: Path = _MIGRATION, name: str = "telemetry_migration_034") -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Bind:
    def __init__(self, op: _RecordingOp) -> None:
        self.op = op
        self.dialect = type("D", (), {"name": "postgresql"})()

    def exec_driver_sql(self, sql: str) -> Any:
        self.op.log.append(("query", sql, self.op.autocommit))
        if "compression_enabled" in sql:
            value: Any = self.op.compression_enabled
        else:
            value = self.op.index_valid
        rows = [(None,)] * self.op.jobs_matched
        return type("R", (), {"scalar": lambda _self: value, "fetchall": lambda _self: rows})()


class _RecordingOp:
    def __init__(self, *, fail_drop: bool = False) -> None:
        self.log: list[tuple[str, str, bool]] = []
        self.autocommit = False
        self.fail_drop = fail_drop
        self.index_valid: bool | None = None
        self.compression_enabled = True
        self.jobs_matched = 5

    def get_bind(self) -> _Bind:
        return _Bind(self)

    def execute(self, sql: Any) -> None:
        text = str(sql)
        if self.fail_drop and text.startswith("DROP INDEX"):
            raise RuntimeError("canceling statement due to lock timeout")
        self.log.append(("exec", text, self.autocommit))

    def get_context(self) -> Any:
        outer = self

        class _Ctx:
            @contextmanager
            def autocommit_block(self):  # type: ignore[no-untyped-def]
                outer.autocommit = True
                try:
                    yield
                finally:
                    outer.autocommit = False

        return _Ctx()


def _run(direction: str, **kw: Any) -> tuple[ModuleType, _RecordingOp]:
    module = _load()
    rec = _RecordingOp(**kw)
    module.op = rec
    getattr(module, direction)()
    return module, rec


def _execs(rec: _RecordingOp) -> list[tuple[str, bool]]:
    return [(sql, auto) for kind, sql, auto in rec.log if kind == "exec"]


def _queries(rec: _RecordingOp) -> list[tuple[str, bool]]:
    return [(sql, auto) for kind, sql, auto in rec.log if kind == "query"]


# ------------------------------------------------------------------ chain


def test_revises_the_current_head() -> None:
    module = _load()
    assert module.down_revision == "033_efficiency_inputs"
    revisions = {}
    for path in VERSIONS.glob("0*.py"):
        tree = ast.parse(path.read_text())
        for node in tree.body:
            if isinstance(node, ast.Assign) and node.targets[0].id == "down_revision":  # type: ignore[attr-defined]
                revisions[path.stem] = node.value.value  # type: ignore[attr-defined]
    children = [stem for stem, down in revisions.items() if down == "033_efficiency_inputs"]
    assert children == ["034_fact_compression_and_index_trim"]


def test_every_revision_id_fits_alembic_version() -> None:
    """``alembic_version.version_num`` is ``varchar(32)`` in production.

    A longer id applies the whole revision and then fails the version stamp,
    so every boot retries it and the deploy never comes up.
    """
    for path in VERSIONS.glob("0*.py"):
        tree = ast.parse(path.read_text())
        for node in tree.body:
            if isinstance(node, ast.Assign) and node.targets[0].id == "revision":  # type: ignore[attr-defined]
                assert len(node.value.value) <= 32, path.name  # type: ignore[attr-defined]


def test_live_jobs_are_found_by_the_cagg_view_name() -> None:
    """``jobs.hypertable_name`` names the CAGG view for a refresh policy (2.27.1)."""
    sql = _load().live_policy_sql(from_interval="1 minute", to_interval="10 minutes")
    assert "ON c.view_schema = j.hypertable_schema  AND c.view_name = j.hypertable_name" in sql
    assert "materialization_hypertable" not in sql


def test_cagg_names_match_005() -> None:
    m005 = _load(VERSIONS / "005_continuous_aggregates.py", "telemetry_migration_005")
    assert _load().CAGG_NAMES == m005._CAGG_NAMES


def test_dropped_index_definitions_match_their_creators() -> None:
    """The downgrade rebuilds exactly what 001 and 006 created."""
    src_001 = (VERSIONS / "001_initial.py").read_text()
    src_006 = (VERSIONS / "006_parallelism_transitions.py").read_text()
    assert re.search(
        r'"ix_telemetry_events_session_seq",\s*"telemetry_events",\s*\["session_id", "seq"\]',
        src_001,
    )
    assert re.search(
        r'"ix_telemetry_fact_transitions_node_pair_time",\s*"telemetry_fact_transitions",\s*'
        r'\["from_node", "to_node", sa\.text\("occurred_at DESC"\)\]',
        src_006,
    )
    creates = dict(_load().DROPPED_INDEXES)
    assert creates["ix_telemetry_events_session_seq"].endswith(
        "ON telemetry_events (session_id, seq)"
    )
    assert creates["ix_telemetry_fact_transitions_node_pair_time"].endswith(
        "ON telemetry_fact_transitions (from_node, to_node, occurred_at DESC)"
    )


def test_the_dropped_session_seq_index_is_covered_by_the_unique_constraint() -> None:
    src_001 = (VERSIONS / "001_initial.py").read_text()
    assert re.search(
        r'sa\.UniqueConstraint\(\s*"session_id",\s*"seq",\s*name="uq_telemetry_events_seq"',
        src_001,
    )
    later = "".join(p.read_text() for p in VERSIONS.glob("0*.py") if p.stem > "001")
    assert "DROP CONSTRAINT uq_telemetry_events_seq" not in later
    assert 'drop_constraint(\n        "uq_telemetry_events_seq"' not in later


# ---------------------------------------------------------------- upgrade


def test_upgrade_sql() -> None:
    _module, rec = _run("upgrade")
    execs = _execs(rec)
    statements = [sql for sql, _ in execs]
    assert statements[0] == "SET lock_timeout = '5s'"
    compress = statements[1]
    assert compress == (
        "ALTER TABLE telemetry_fact_events SET (timescaledb.compress, "
        "timescaledb.compress_segmentby = 'session_id', "
        "timescaledb.compress_orderby = 'occurred_at DESC, source_event_id')"
    )
    assert statements[2] == (
        "SELECT add_compression_policy('telemetry_fact_events', "
        "compress_after => INTERVAL '30 days', if_not_exists => TRUE, "
        "schedule_interval => INTERVAL '1 day', "
        "initial_start => date_trunc('day', now() - INTERVAL '4 hours', 'UTC') "
        "+ INTERVAL '1 day 4 hours')"
    )
    assert statements[3] == "SET lock_timeout = DEFAULT"
    (live, in_autocommit) = _queries(rec)[0]
    assert not in_autocommit
    assert live.startswith("SELECT alter_job(j.job_id, schedule_interval => INTERVAL '10 minutes')")
    assert "j.proc_name = 'policy_refresh_continuous_aggregate'" in live
    for name in _module.CAGG_NAMES:
        assert f"'{name}'" in live


def test_the_retime_runs_under_the_lock_timeout() -> None:
    _module, rec = _run("upgrade")
    order = [sql for _kind, sql, _auto in rec.log]
    retime = next(i for i, sql in enumerate(order) if sql.startswith("SELECT alter_job"))
    assert (
        order.index("SET lock_timeout = '5s'") < retime < order.index("SET lock_timeout = DEFAULT")
    )


def test_upgrade_runs_catalog_changes_in_the_transaction_and_drops_in_autocommit() -> None:
    _module, rec = _run("upgrade")
    execs = _execs(rec)
    transactional = [sql for sql, auto in execs if not auto]
    autocommit = [sql for sql, auto in execs if auto]
    assert any("timescaledb.compress" in s for s in transactional)
    assert not any("DROP INDEX" in s for s in transactional)
    drops = [s for s in autocommit if s.startswith("DROP INDEX")]
    assert drops == [
        "DROP INDEX CONCURRENTLY IF EXISTS ix_telemetry_events_session_seq",
        "DROP INDEX CONCURRENTLY IF EXISTS ix_telemetry_fact_transitions_node_pair_time",
    ]
    assert autocommit[:2] == ["SET lock_timeout = '5s'", "SET statement_timeout = '20s'"]
    assert autocommit[-2:] == ["SET lock_timeout = DEFAULT", "SET statement_timeout = DEFAULT"]


def test_a_drop_that_times_out_is_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING", logger="alembic.runtime.migration"):
        _run("upgrade", fail_drop=True)
    messages = [r.getMessage() for r in caplog.records]
    assert sum("could not drop" in m for m in messages) == 2


def test_upgrade_does_not_touch_rows_or_build_indexes() -> None:
    _module, rec = _run("upgrade")
    joined = "\n".join(sql for sql, _ in _execs(rec)).upper()
    for forbidden in ("UPDATE TELEMETRY", "DELETE FROM", "CREATE INDEX", "COMPRESS_CHUNK("):
        assert forbidden not in joined


def test_only_the_one_minute_live_jobs_are_matched() -> None:
    """The WHERE pins the current cadence, so the 1 day historical jobs never match."""
    sql = _load().live_policy_sql(from_interval="1 minute", to_interval="10 minutes")
    where = sql.split("WHERE", 1)[1]
    assert where.strip().endswith("AND j.schedule_interval = INTERVAL '1 minute'")
    assert "1 day" not in sql


@pytest.mark.parametrize("matched", [0, 3, 10])
def test_an_unexpected_job_count_is_logged(matched: int, caplog: pytest.LogCaptureFixture) -> None:
    module = _load()
    rec = _RecordingOp()
    rec.jobs_matched = matched
    module.op = rec
    with caplog.at_level("WARNING", logger="alembic.runtime.migration"):
        module.upgrade()
    assert any(f"re-timed {matched} live CAGG" in r.getMessage() for r in caplog.records)


def test_five_jobs_log_nothing(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING", logger="alembic.runtime.migration"):
        _run("upgrade")
    assert not caplog.records


# -------------------------------------------------------------- downgrade


def test_downgrade_reverses_everything() -> None:
    _module, rec = _run("downgrade")
    execs = _execs(rec)
    transactional = [sql for sql, auto in execs if not auto]
    retime = _queries(rec)[0][0]
    assert retime.startswith("SELECT alter_job(j.job_id, schedule_interval => INTERVAL '1 minute')")
    assert "j.schedule_interval = INTERVAL '10 minutes'" in retime
    assert transactional == [
        "SELECT remove_compression_policy('telemetry_fact_events', if_exists => TRUE)",
        "SELECT decompress_chunk(c, if_compressed => TRUE) "
        "FROM show_chunks('telemetry_fact_events') c",
        "ALTER TABLE telemetry_fact_events SET (timescaledb.compress = false)",
    ]
    creates = [sql for sql, auto in execs if auto and sql.startswith("CREATE INDEX")]
    assert creates == [create for _name, create in _module.DROPPED_INDEXES]
    assert all("CONCURRENTLY IF NOT EXISTS" in c for c in creates)
    autocommit = [sql for sql, auto in execs if auto]
    assert autocommit[:2] == ["SET lock_timeout = 0", "SET statement_timeout = 0"]


def test_downgrade_reruns_after_a_partial_downgrade() -> None:
    module = _load()
    rec = _RecordingOp()
    rec.compression_enabled = False
    rec.jobs_matched = 0
    module.op = rec
    module.downgrade()
    statements = [sql for sql, _ in _execs(rec)]
    assert not any("compress" in s for s in statements)
    assert sum(s.startswith("CREATE INDEX") for s in statements) == 2


def test_downgrade_sweeps_an_invalid_leftover_first() -> None:
    module = _load()
    rec = _RecordingOp()
    rec.index_valid = False
    module.op = rec
    module.downgrade()
    autocommit = [sql for sql, auto in _execs(rec) if auto]
    first_create = next(i for i, s in enumerate(autocommit) if s.startswith("CREATE INDEX"))
    assert autocommit[first_create - 1] == (
        "DROP INDEX CONCURRENTLY IF EXISTS ix_telemetry_events_session_seq"
    )


# -------------------------------------------------------------- live DB


@pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)
def test_against_timescale() -> None:  # pragma: no cover - needs a Timescale DB
    import asyncio

    import asyncpg

    async def check() -> None:
        conn = await asyncpg.connect(_DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
        try:
            version = await conn.fetchval("SELECT version_num FROM alembic_version")
            if version != "034_fact_compression":
                pytest.skip(f"database at {version}, not 034")
            enabled = await conn.fetchval(
                "SELECT compression_enabled FROM timescaledb_information.hypertables "
                "WHERE hypertable_name = 'telemetry_fact_events'"
            )
            assert enabled is True
            policy = await conn.fetchval(
                "SELECT config->>'compress_after' FROM timescaledb_information.jobs "
                "WHERE proc_name = 'policy_compression' "
                "AND hypertable_name = 'telemetry_fact_events'"
            )
            assert policy is not None
            intervals = await conn.fetch(
                "SELECT c.view_name, j.schedule_interval FROM timescaledb_information.jobs j "
                "JOIN timescaledb_information.continuous_aggregates c "
                "ON c.view_schema = j.hypertable_schema "
                "AND c.view_name = j.hypertable_name "
                "WHERE j.proc_name = 'policy_refresh_continuous_aggregate'"
            )
            by_view: dict[str, list[str]] = {}
            for row in intervals:
                by_view.setdefault(row["view_name"], []).append(str(row["schedule_interval"]))
            assert {v: sorted(i) for v, i in by_view.items()} == {
                name: ["0:10:00", "1 day, 0:00:00"] for name in _load().CAGG_NAMES
            }
            for name in (
                "ix_telemetry_events_session_seq",
                "ix_telemetry_fact_transitions_node_pair_time",
            ):
                assert await conn.fetchval(f"SELECT to_regclass('public.{name}')") is None
        finally:
            await conn.close()

    asyncio.run(check())
