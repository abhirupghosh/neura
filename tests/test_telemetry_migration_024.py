"""Telemetry migration 024 (L1 session text): DDL shape and the live-table lock budget."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from neura.telemetry.session_text import SPEAKERS

_PATH = (
    Path(__file__).resolve().parents[1]
    / "src/neura/db/migrations_telemetry/versions/024_session_text.py"
)


@pytest.fixture
def migration(monkeypatch):
    spec = importlib.util.spec_from_file_location("telemetry_migration_024", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    recorder = MagicMock()
    recorder.get_bind.return_value.dialect.name = "postgresql"
    monkeypatch.setattr(module, "op", recorder)
    return module, recorder


def test_down_revision_chain(migration):
    module, _ = migration
    assert (module.revision, module.down_revision) == ("024_session_text", "023_commits")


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


def test_session_text_table_shape(migration):
    module, op = migration
    module.upgrade()
    tables = {c.args[0]: c.args[1:] for c in op.method_calls if c[0] == "create_table"}
    assert set(tables) == {"telemetry_session_text", "telemetry_session_text_state"}
    cols = {c.name: c for c in tables["telemetry_session_text"] if hasattr(c, "name")}
    for name in (
        "session_id",
        "family_root_session_id",
        "seq",
        "unit_index",
        "speaker",
        "occurred_at",
        "user_id",
        "tool",
        "repo_owner",
        "repo_name",
        "branch",
        "text",
        "redaction_hits",
        "visibility",
        "tsv",
    ):
        assert name in cols, name
    assert cols["tsv"].computed is not None and cols["tsv"].computed.persisted
    assert "to_tsvector('english', text)" in str(cols["tsv"].computed.sqltext)
    assert str(cols["visibility"].server_default.arg) == "'team'"
    assert module.SPEAKERS == SPEAKERS
    indexes = {c.args[0]: c for c in op.method_calls if c[0] == "create_index"}
    assert indexes["ix_telemetry_session_text_tsv"].kwargs["postgresql_using"] == "gin"
    assert {
        "ix_telemetry_session_text_user_time",
        "ix_telemetry_session_text_family",
        "ix_telemetry_session_text_repo_time",
    } <= set(indexes)


def test_state_table_records_rule_version_and_context(migration):
    module, op = migration
    module.upgrade()
    tables = {c.args[0]: c.args[1:] for c in op.method_calls if c[0] == "create_table"}
    cols = {c.name: c for c in tables["telemetry_session_text_state"] if hasattr(c, "name")}
    assert {"rule_version", "context_key", "projected_seq", "last_error", "attempts"} <= set(cols)
    assert cols["context_key"].nullable is False
    # The repo the rows were stamped with: a re-attributed session is found by it.
    assert cols["repo_owner"].nullable is True and cols["repo_name"].nullable is True


def test_downgrade_drops_both_tables(migration):
    module, op = migration
    module.downgrade()
    dropped = [c.args[0] for c in op.method_calls if c[0] == "drop_table"]
    assert dropped == ["telemetry_session_text_state", "telemetry_session_text"]


def test_downgrade_clears_state_keys_under_a_lock_timeout(migration):
    module, op = migration
    module.downgrade()
    calls = [(c[0], c.args) for c in op.method_calls]
    executed = [str(a[0]) for n, a in calls if n == "execute"]
    first_drop = next(i for i, (n, _) in enumerate(calls) if n == "drop_table")
    before_drop = [str(a[0]) for n, a in calls[:first_drop] if n == "execute"]
    assert any(s.startswith("SET LOCAL lock_timeout") for s in before_drop)
    deletes = [s for s in before_drop if s.startswith("DELETE FROM telemetry_productivity_state")]
    assert deletes == ["DELETE FROM telemetry_productivity_state WHERE key LIKE 'session_text.%'"]
    assert executed.index(deletes[0]) > 0, "the timeout is set first"


def test_state_key_pattern_covers_the_projection_keys(migration):
    from neura.telemetry.session_text_derivation import (
        STATE_BACKFILL_CURSOR,
        STATE_COMPUTED_THROUGH,
    )

    module, _ = migration
    prefix = module._STATE_KEY_PATTERN.rstrip("%")
    assert STATE_COMPUTED_THROUGH.startswith(prefix)
    assert STATE_BACKFILL_CURSOR.startswith(prefix)
