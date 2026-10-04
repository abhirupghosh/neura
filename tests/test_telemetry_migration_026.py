"""Telemetry migration 026: the digest job's L1 indexes, built CONCURRENTLY, bounded, non-fatal."""

from __future__ import annotations

import importlib.util
import logging
import os
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

_PATH = (
    Path(__file__).resolve().parents[1]
    / "src/neura/db/migrations_telemetry/versions/026_session_digest_indexes.py"
)
_NAMES = ("ix_telemetry_session_text_state_family", "ix_telemetry_session_text_family_human")
#: The container CMD runs the telemetry tree under ``timeout 90``.
_BOOT_BUDGET_SECONDS = 90


class _Recorder:
    """A fake ``op``: records statements and whether each ran inside ``autocommit_block``."""

    def __init__(self, validity: dict[str, bool | None], fail_on: set[str] | None = None) -> None:
        self.validity = dict(validity)
        self.fail_on = fail_on or set()
        self.in_autocommit = False
        self.statements: list[tuple[str, bool]] = []
        bind = MagicMock()
        bind.dialect.name = "postgresql"
        bind.exec_driver_sql.side_effect = self._validity
        self._bind = bind
        context = MagicMock()
        context.autocommit_block.side_effect = self._autocommit
        self._context = context

    def get_bind(self) -> Any:
        return self._bind

    def get_context(self) -> Any:
        return self._context

    @contextmanager
    def _autocommit(self):
        self.in_autocommit = True
        try:
            yield
        finally:
            self.in_autocommit = False

    def _validity(self, sql: str) -> Any:
        name = re.search(r"relname = '([^']+)'", sql).group(1)  # type: ignore[union-attr]
        result = MagicMock()
        result.scalar.return_value = self.validity.get(name)
        return result

    def execute(self, statement: Any) -> None:
        text = str(statement)
        self.statements.append((text, self.in_autocommit))
        for name in self.fail_on:
            if text.startswith("CREATE INDEX CONCURRENTLY") and name in text:
                # An aborted CONCURRENTLY build leaves an INVALID index behind.
                self.validity[name] = False
                raise RuntimeError("canceling statement due to statement timeout")
        for name in _NAMES:
            if text.startswith("CREATE INDEX CONCURRENTLY") and name in text:
                self.validity[name] = True
            if text.startswith("DROP INDEX CONCURRENTLY") and name in text:
                self.validity[name] = None

    def texts(self) -> list[str]:
        return [s for s, _ in self.statements]


def _load(recorder: _Recorder | None = None) -> Any:
    spec = importlib.util.spec_from_file_location("telemetry_migration_026", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if recorder is not None:
        module.op = recorder
    return module


def _seconds(value: str) -> float:
    match = re.fullmatch(r"(\d+)(ms|s|min)", value)
    assert match, value
    n, unit = int(match.group(1)), match.group(2)
    return n / 1000 if unit == "ms" else n * (60 if unit == "min" else 1)


def test_down_revision_chain() -> None:
    module = _load()
    assert (module.revision, module.down_revision) == (
        "026_session_digest_indexes",
        "025_session_digests",
    )


def test_both_builds_fit_the_boot_budget() -> None:
    """Two builds (plus sweeps) must end server-side before ``timeout 90`` kills the client."""
    module = _load()
    per_build = _seconds(module._DDL_STATEMENT_TIMEOUT) + _seconds(module._DDL_LOCK_TIMEOUT)
    assert per_build * len(module.INDEXES) < _BOOT_BUDGET_SECONDS * 0.75


def test_builds_run_inside_autocommit_with_server_side_timeouts() -> None:
    op = _Recorder({})
    module = _load(op)
    module.upgrade()
    creates = [(s, ac) for s, ac in op.statements if s.startswith("CREATE INDEX CONCURRENTLY")]
    assert [s for s, _ in creates] == list(module.INDEXES.values())
    assert all(ac for _, ac in creates), "CONCURRENTLY must run inside autocommit_block"
    texts = op.texts()
    first_create = texts.index(creates[0][0])
    assert texts.index(f"SET statement_timeout = '{module._DDL_STATEMENT_TIMEOUT}'") < first_create
    assert texts.index(f"SET lock_timeout = '{module._DDL_LOCK_TIMEOUT}'") < first_create
    assert texts[-2:] == ["SET lock_timeout = DEFAULT", "SET statement_timeout = DEFAULT"]
    assert "WHERE speaker = 'human'" in module.INDEXES["ix_telemetry_session_text_family_human"]


def test_a_valid_index_is_left_alone() -> None:
    op = _Recorder({name: True for name in _NAMES})
    module = _load(op)
    module.upgrade()
    assert not any("INDEX CONCURRENTLY" in s for s in op.texts())


def test_an_invalid_leftover_is_dropped_before_the_rebuild() -> None:
    name = "ix_telemetry_session_text_family_human"
    op = _Recorder({name: False})
    module = _load(op)
    module.upgrade()
    texts = op.texts()
    drop = texts.index(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
    assert drop < texts.index(module.INDEXES[name])
    assert op.validity[name] is True


def test_a_failed_build_is_logged_and_swept_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    name = "ix_telemetry_session_text_state_family"
    op = _Recorder({}, fail_on={name})
    module = _load(op)
    with caplog.at_level(logging.WARNING, logger="alembic.runtime.migration"):
        module.upgrade()
    # The INVALID leftover of the aborted build is swept, so the next try rebuilds.
    assert op.validity[name] is None
    assert op.texts().count(f"DROP INDEX CONCURRENTLY IF EXISTS {name}") == 1
    # The other index still gets built and the timeouts are still reset.
    assert op.validity["ix_telemetry_session_text_family_human"] is True
    assert op.texts()[-1] == "SET statement_timeout = DEFAULT"
    assert any("could not build" in r.message and name in r.message for r in caplog.records)
    assert any("still missing" in r.message for r in caplog.records)


def test_downgrade_drops_both_under_a_lock_timeout() -> None:
    op = _Recorder({})
    module = _load(op)
    module.downgrade()
    # A rollback must not queue an ACCESS EXCLUSIVE lock on the live L1
    # tables behind a long reader: the timeout comes first.
    assert op.texts() == [
        f"SET LOCAL lock_timeout = '{module._DDL_LOCK_TIMEOUT}'",
        *(f"DROP INDEX IF EXISTS {name}" for name in module.INDEXES),
    ]


_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")


@pytest.mark.skipif(_DSN is None, reason="Set TELEMETRY_TEST_DATABASE_URL (migrations at head).")
async def test_head_database_has_both_indexes_valid() -> None:
    import asyncpg

    assert _DSN is not None
    conn = await asyncpg.connect(_DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        rows = await conn.fetch(
            "SELECT c.relname, i.indisvalid FROM pg_index i "
            "JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = ANY($1::text[])",
            list(_NAMES),
        )
    finally:
        await conn.close()
    assert {r["relname"]: r["indisvalid"] for r in rows} == dict.fromkeys(_NAMES, True)
