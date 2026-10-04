"""Telemetry migration 025 (session digests): DDL shape and the live-table lock budget."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from neura.telemetry.session_digest import OUTCOMES

_PATH = (
    Path(__file__).resolve().parents[1]
    / "src/neura/db/migrations_telemetry/versions/025_session_digests.py"
)


@pytest.fixture
def migration(monkeypatch):
    spec = importlib.util.spec_from_file_location("telemetry_migration_025", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    recorder = MagicMock()
    recorder.get_bind.return_value.dialect.name = "postgresql"
    monkeypatch.setattr(module, "op", recorder)
    return module, recorder


def test_down_revision_chain(migration):
    module, _ = migration
    assert (module.revision, module.down_revision) == ("025_session_digests", "024_session_text")


def test_outcomes_match_the_digest_module(migration):
    module, _ = migration
    assert module.OUTCOMES == OUTCOMES


def test_foreign_keys_are_preceded_by_a_local_lock_timeout(migration):
    module, op = migration
    module.upgrade()
    calls = [(c[0], c.args) for c in op.method_calls]
    fks = [i for i, (n, _) in enumerate(calls) if n == "create_foreign_key"]
    assert len(fks) == 2
    for pos in fks:
        prior = [str(a[0]) for n, a in calls[:pos] if n == "execute" and a]
        assert any(s.startswith("SET LOCAL lock_timeout") for s in prior)
        assert calls[pos][1][2] == "telemetry_sessions"


def test_digest_table_shape(migration):
    module, op = migration
    module.upgrade()
    tables = {c.args[0]: c.args[1:] for c in op.method_calls if c[0] == "create_table"}
    assert set(tables) == {"telemetry_session_digests", "telemetry_session_digest_state"}
    cols = {c.name: c for c in tables["telemetry_session_digests"] if hasattr(c, "name")}
    for name in (
        "family_root_session_id",
        "title",
        "goal",
        "outcome",
        "decisions",
        "dead_ends",
        "gotchas",
        "artifacts",
        "follow_ups",
        "summary_md",
        "model",
        "input_tokens",
        "output_tokens",
        "source_watermark",
        "source_read_at",
        "generated_at",
        "visibility",
        "tsv",
    ):
        assert name in cols, name
    assert "'team'" in str(cols["visibility"].server_default.arg)
    assert cols["tsv"].computed is not None and cols["tsv"].computed.persisted
    indexes = {c.args[0]: c for c in op.method_calls if c[0] == "create_index"}
    assert indexes["ix_telemetry_session_digests_tsv"].kwargs["postgresql_using"] == "gin"
    assert "ix_telemetry_session_digests_generated" in indexes
    statements = [str(c.args[0]) for c in op.method_calls if c[0] == "execute" and c.args]
    concurrent = [s for s in statements if s.startswith("CREATE INDEX CONCURRENTLY")]
    assert concurrent == [
        "CREATE INDEX CONCURRENTLY ix_telemetry_session_text_state_family "
        "ON telemetry_session_text_state (family_root_session_id)",
        "CREATE INDEX CONCURRENTLY ix_telemetry_session_text_family_human "
        "ON telemetry_session_text (family_root_session_id) WHERE speaker = 'human'",
    ]
    # Each build is preceded by dropping a half-built (INVALID) leftover.
    for name in (
        "ix_telemetry_session_text_state_family",
        "ix_telemetry_session_text_family_human",
    ):
        drop = statements.index(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
        assert drop < statements.index(next(s for s in concurrent if name in s))


def test_downgrade_drops_tables_and_state_keys(migration):
    module, op = migration
    module.downgrade()
    statements = [str(c.args[0]) for c in op.method_calls if c[0] == "execute"]
    assert any("session_digest.%" in s for s in statements)
    assert "DROP INDEX IF EXISTS ix_telemetry_session_text_family_human" in statements
    dropped = [c.args[0] for c in op.method_calls if c[0] == "drop_table"]
    assert dropped == ["telemetry_session_digest_state", "telemetry_session_digests"]
