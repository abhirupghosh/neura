"""Pin the ``hook_outcome`` vocabulary across derivation and SQL (Project 031).

Telemetry migration 005 shipped ``agg_failures_hourly.hook_blocks`` as
``COUNT(*) FILTER (WHERE hook_outcome = 'blocking_error')``, but the
only writer of that column —
:func:`neura.telemetry.derivation.event._extract_claude_hook` — copies
Claude's ``attachment.type`` verbatim, and the blocking value there is
``'hook_blocking_error'``. The counter was structurally always 0.
Migration 013 recreates the CAGG with the right literal, and migration
015 splits the counter in two: ``hook_blocks`` keeps the blocking
literal while ``hook_non_blocking_errors`` picks up
``'hook_non_blocking_error'``, the other half of the vocabulary the
derivation has always written.

This module is the guard that stops the two sides drifting apart
again: it derives real hook facts through the production entry point,
renders the SQL migrations 013 and 015 would actually execute, and
asserts they agree. Pure Python — no database, no alembic runner.
"""

from __future__ import annotations

import importlib.util
import re
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from neura.telemetry.derivation import TaxonomyEntry, derive
from neura.telemetry.derivation import event as event_module

_REPO_ROOT = Path(__file__).resolve().parents[1]
_VERSIONS_DIR = _REPO_ROOT / "src" / "neura" / "db" / "migrations_telemetry" / "versions"
_MIGRATION_013 = _VERSIONS_DIR / "013_fix_hook_blocks_vocabulary.py"
_MIGRATION_015 = _VERSIONS_DIR / "015_split_hook_blocks.py"
_MIGRATION_005 = _VERSIONS_DIR / "005_continuous_aggregates.py"

# ``'blocking_error'`` as a *standalone* SQL value — the leading
# boundary stops it matching the tail of ``'hook_blocking_error'``.
_LEGACY_LITERAL_RE = re.compile(r"(?<![\w])'blocking_error'")


def _load_migration(path: Path, name: str) -> ModuleType:
    """Import a migration file by path.

    ``versions/`` is a package, but the filenames start with digits and
    alembic never imports them as modules — loading by path sidesteps
    both problems.
    """
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeOp:
    """Records ``op.execute`` SQL instead of talking to a database."""

    def __init__(self, dialect: str) -> None:
        self._dialect = dialect
        self.statements: list[str] = []

    def get_bind(self) -> Any:
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect))

    def execute(self, sql: str) -> None:
        self.statements.append(str(sql))


@pytest.fixture
def migration_013() -> ModuleType:
    return _load_migration(_MIGRATION_013, "telemetry_migration_013")


@pytest.fixture
def migration_015() -> ModuleType:
    return _load_migration(_MIGRATION_015, "telemetry_migration_015")


def _render(module: ModuleType, direction: str, dialect: str = "postgresql") -> list[str]:
    """Run ``upgrade``/``downgrade`` against a recording fake ``op``."""
    fake = _FakeOp(dialect)
    real_op = module.op
    module.op = fake
    try:
        getattr(module, direction)()
    finally:
        module.op = real_op
    return fake.statements


class TestMigrationIdentity:
    def test_sits_on_top_of_012(self, migration_013):
        assert migration_013.revision == "013"
        assert migration_013.down_revision == "012"
        assert migration_013.branch_labels is None
        assert migration_013.depends_on is None

    def test_blocking_constant_matches_derivation(self, migration_013):
        assert migration_013._HOOK_BLOCKING_OUTCOME == event_module.HOOK_OUTCOME_BLOCKING_ERROR


class TestRenderedSql:
    """The SQL 013 would actually execute, with no DB in the loop."""

    def test_upgrade_filters_on_the_derivation_literal(self, migration_013):
        sql = "\n".join(_render(migration_013, "upgrade"))
        assert f"hook_outcome = '{event_module.HOOK_OUTCOME_BLOCKING_ERROR}'" in sql
        assert not _LEGACY_LITERAL_RE.search(sql)

    def test_upgrade_drops_and_recreates_with_005s_column_set(self, migration_013):
        statements = _render(migration_013, "upgrade")
        sql = "\n".join(statements)
        assert "DROP MATERIALIZED VIEW IF EXISTS agg_failures_hourly CASCADE" in statements[0]
        assert "CREATE MATERIALIZED VIEW agg_failures_hourly" in sql
        assert "WITH (timescaledb.continuous)" in sql
        assert "WITH NO DATA" in sql
        assert "GROUP BY bucket, user_id, repo_name" in sql
        for column in ("hook_blocks", "tool_denials", "interruptions", "tool_errors"):
            assert f"AS {column}" in sql

    def test_upgrade_readds_both_refresh_policies(self, migration_013):
        sql = "\n".join(_render(migration_013, "upgrade"))
        assert sql.count("add_continuous_aggregate_policy") == 2
        assert "schedule_interval => INTERVAL '1 minute'" in sql
        assert "schedule_interval => INTERVAL '1 day'" in sql
        assert "start_offset => NULL" in sql
        assert sql.count("if_not_exists => TRUE") == 2

    def test_downgrade_restores_the_legacy_literal_and_policies(self, migration_013):
        sql = "\n".join(_render(migration_013, "downgrade"))
        assert _LEGACY_LITERAL_RE.search(sql)
        assert f"hook_outcome = '{event_module.HOOK_OUTCOME_BLOCKING_ERROR}'" not in sql
        assert sql.count("add_continuous_aggregate_policy") == 2

    @pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
    def test_noop_on_non_postgres(self, migration_013, direction):
        assert _render(migration_013, direction, dialect="sqlite") == []


class TestMigration015Identity:
    def test_sits_on_top_of_1cs_014(self, migration_015):
        assert migration_015.revision == "015"
        assert migration_015.down_revision == "014"
        assert migration_015.branch_labels is None
        assert migration_015.depends_on is None

    def test_both_constants_match_derivation(self, migration_015):
        assert migration_015._HOOK_BLOCKING_OUTCOME == event_module.HOOK_OUTCOME_BLOCKING_ERROR
        assert (
            migration_015._HOOK_NON_BLOCKING_OUTCOME == event_module.HOOK_OUTCOME_NON_BLOCKING_ERROR
        )


class TestMigration015RenderedSql:
    """The SQL 015 would actually execute, with no DB in the loop."""

    def test_upgrade_filters_on_both_derivation_literals(self, migration_015):
        sql = "\n".join(_render(migration_015, "upgrade"))
        assert f"hook_outcome = '{event_module.HOOK_OUTCOME_BLOCKING_ERROR}'" in sql
        assert f"hook_outcome = '{event_module.HOOK_OUTCOME_NON_BLOCKING_ERROR}'" in sql
        assert not _LEGACY_LITERAL_RE.search(sql)

    def test_upgrade_recreates_with_five_metric_columns(self, migration_015):
        statements = _render(migration_015, "upgrade")
        sql = "\n".join(statements)
        assert "DROP MATERIALIZED VIEW IF EXISTS agg_failures_hourly CASCADE" in statements[0]
        assert "CREATE MATERIALIZED VIEW agg_failures_hourly" in sql
        assert "WITH (timescaledb.continuous)" in sql
        assert "WITH NO DATA" in sql
        assert "GROUP BY bucket, user_id, repo_name" in sql
        for column in (
            "hook_blocks",
            "hook_non_blocking_errors",
            "tool_denials",
            "interruptions",
            "tool_errors",
        ):
            assert f"AS {column}" in sql

    def test_upgrade_readds_both_refresh_policies(self, migration_015):
        """``CASCADE`` on the drop takes both policies down — 015 must re-add them."""
        sql = "\n".join(_render(migration_015, "upgrade"))
        assert sql.count("add_continuous_aggregate_policy") == 2
        assert "schedule_interval => INTERVAL '1 minute'" in sql
        assert "schedule_interval => INTERVAL '1 day'" in sql
        assert "start_offset => NULL" in sql
        assert sql.count("if_not_exists => TRUE") == 2

    def test_downgrade_restores_013s_four_column_view(self, migration_015):
        sql = "\n".join(_render(migration_015, "downgrade"))
        assert f"hook_outcome = '{event_module.HOOK_OUTCOME_BLOCKING_ERROR}'" in sql
        assert "hook_non_blocking_errors" not in sql
        assert f"'{event_module.HOOK_OUTCOME_NON_BLOCKING_ERROR}'" not in sql
        for column in ("hook_blocks", "tool_denials", "interruptions", "tool_errors"):
            assert f"AS {column}" in sql
        assert sql.count("add_continuous_aggregate_policy") == 2

    @pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
    def test_noop_on_non_postgres(self, migration_015, direction):
        assert _render(migration_015, direction, dialect="sqlite") == []


class TestDerivationParity:
    """The other half of the pin: what the extractor actually writes."""

    def test_claude_blocking_hook_writes_the_migrations_literal(self, migration_013):
        fact = derive(
            event_id="00000000-0000-0000-0000-000000000bbb",
            session_id="00000000-0000-0000-0000-000000000aaa",
            user_id="user-x",
            repo_name="neura",
            branch="feat/x",
            occurred_at=datetime(2026, 5, 30, 12, 0, 0, tzinfo=UTC),
            event_type="hook_event",
            provider="claude",
            payload={
                "attachment": {
                    "type": "hook_blocking_error",
                    "hookName": "PreToolUse:Edit",
                    "stderr": "Refusing to edit on main branch",
                    "stdout": "",
                },
            },
            taxonomy={("claude", "Edit"): TaxonomyEntry("file_edit", "filesystem")},
        )
        # If either side is renamed alone, this is the assertion that trips.
        assert fact.hook_outcome == migration_013._HOOK_BLOCKING_OUTCOME
        assert fact.error_type == event_module.HOOK_OUTCOME_BLOCKING_ERROR

    def test_claude_non_blocking_hook_writes_015s_literal(self, migration_015):
        """The half 013 left unaggregated — 015 is what finally counts it."""
        fact = derive(
            event_id="00000000-0000-0000-0000-000000000ccc",
            session_id="00000000-0000-0000-0000-000000000aaa",
            user_id="user-x",
            repo_name="neura",
            branch="feat/x",
            occurred_at=datetime(2026, 5, 30, 12, 5, 0, tzinfo=UTC),
            event_type="hook_event",
            provider="claude",
            payload={
                "attachment": {
                    "type": "hook_non_blocking_error",
                    "hookName": "PostToolUse:Edit",
                    "stderr": "ruff warned but let it through",
                    "stdout": "",
                },
            },
            taxonomy={("claude", "Edit"): TaxonomyEntry("file_edit", "filesystem")},
        )
        assert fact.hook_outcome == migration_015._HOOK_NON_BLOCKING_OUTCOME
        assert fact.error_type == event_module.HOOK_OUTCOME_NON_BLOCKING_ERROR
        # Non-blocking hooks carry no block reason — only the blocking
        # branch of ``_extract_claude_hook`` fills ``denied_reason``.
        assert fact.denied_reason is None


class TestOtherWritersOfTheSameVocabulary:
    """A rename has to touch every file listed here — this test says so."""

    def test_005_still_carries_the_old_literal(self):
        """005 is applied in prod: fix it forward with 013, never in place."""
        source = _MIGRATION_005.read_text(encoding="utf-8")
        assert _LEGACY_LITERAL_RE.search(source), (
            "005_continuous_aggregates.py was edited in place — it is already "
            "applied in prod, so an in-place edit is a silent no-op. Ship a new "
            "migration instead."
        )

    def test_013_was_not_widened_in_place(self):
        """013 is applied too: the split ships as 015, never as an edit to 013."""
        source = _MIGRATION_013.read_text(encoding="utf-8")
        assert "AS hook_non_blocking_errors" not in source, (
            "013_fix_hook_blocks_vocabulary.py was edited in place — it is "
            "already applied, so an in-place edit is a silent no-op. The "
            "split ships as 015_split_hook_blocks.py."
        )

    @pytest.mark.parametrize(
        "relative_path",
        [
            "scripts/backfill_fact_sessions.py",
            "src/neura/telemetry/session_shape.py",
        ],
    )
    def test_sql_and_python_readers_use_the_full_literal(self, relative_path):
        source = (_REPO_ROOT / relative_path).read_text(encoding="utf-8")
        assert event_module.HOOK_OUTCOME_BLOCKING_ERROR in source
