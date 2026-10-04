"""Telemetry migration 027 (digest export feed): statement order, triggers, the lock budget.

Behaviour against a real database — stamps, tombstones, the round trip — is in
``tests/test_telemetry_digest_export_integration.py``.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import pytest

_PATH = (
    Path(__file__).resolve().parents[1]
    / "src/neura/db/migrations_telemetry/versions/027_digest_export_feed.py"
)


@pytest.fixture
def migration(monkeypatch):
    spec = importlib.util.spec_from_file_location("telemetry_migration_027", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    recorder = MagicMock()
    recorder.get_bind.return_value.dialect.name = "postgresql"
    monkeypatch.setattr(module, "op", recorder)
    return module, recorder


def _sql(op: MagicMock) -> list[tuple[str, str]]:
    """``(method, statement-or-first-arg)`` in call order."""
    out = []
    for call in op.method_calls:
        name, args = call[0], call.args
        if name == "get_bind":
            continue
        out.append((name, str(args[0]) if args else ""))
    return out


def test_down_revision_chain(migration) -> None:
    module, _ = migration
    assert (module.revision, module.down_revision) == (
        "027_digest_export_feed",
        "026_session_digest_indexes",
    )


def test_upgrade_order(migration) -> None:
    module, op = migration
    module.upgrade()
    calls = _sql(op)
    # The lock budget comes first: everything after it may queue on the digest table.
    assert calls[0] == ("execute", "SET LOCAL lock_timeout = '5s'")
    names = [n for n, _ in calls]
    add = names.index("add_column")
    backfill = next(i for i, (n, s) in enumerate(calls) if s.startswith("UPDATE "))
    first_trigger = next(i for i, (_, s) in enumerate(calls) if s.startswith("CREATE TRIGGER"))
    # The backfill runs before the triggers exist, so it is not itself a change.
    assert add < backfill < first_trigger
    assert "SET changed_at = generated_at" in calls[backfill][1]
    triggers = [s for _, s in calls if s.startswith("CREATE TRIGGER")]
    assert len(triggers) == 3
    assert all("ON telemetry_session_digests FOR EACH ROW" in s for s in triggers)
    assert any("BEFORE INSERT OR UPDATE" in s for s in triggers)
    assert any("AFTER DELETE" in s for s in triggers)
    assert any(" AFTER INSERT " in s for s in triggers)


def test_the_feed_keysets_are_indexed(migration) -> None:
    module, op = migration
    module.upgrade()
    indexes = {c.args[0]: c.args[1:] for c in op.method_calls if c[0] == "create_index"}
    assert indexes["ix_telemetry_session_digests_changed"] == (
        "telemetry_session_digests",
        ["changed_at", "family_root_session_id"],
    )
    assert indexes["ix_telemetry_session_digest_tombstones_deleted"] == (
        "telemetry_session_digest_tombstones",
        ["deleted_at", "family_root_session_id"],
    )


def test_tombstones_carry_no_foreign_key(migration) -> None:
    """A tombstone must outlive the session it names."""
    module, op = migration
    module.upgrade()
    assert not [c for c in op.method_calls if c[0] == "create_foreign_key"]
    (table,) = [c for c in op.method_calls if c[0] == "create_table"]
    assert table.args[0] == "telemetry_session_digest_tombstones"
    assert not any(type(a).__name__ == "ForeignKeyConstraint" for a in table.args)


def test_stamps_use_the_statement_clock(migration) -> None:
    module, _ = migration
    bodies = "".join(module.FUNCTIONS.values())
    assert bodies.count("clock_timestamp()") == 2
    assert "now()" not in bodies


def test_downgrade_drops_everything_it_made(migration) -> None:
    module, op = migration
    module.downgrade()
    calls = _sql(op)
    assert calls[0] == ("execute", "SET LOCAL lock_timeout = '5s'")
    statements = " ".join(s for _, s in calls)
    for name in module.TRIGGERS:
        assert f"DROP TRIGGER IF EXISTS {name} ON telemetry_session_digests" in statements
    for name in module.FUNCTIONS:
        assert f"DROP FUNCTION IF EXISTS {name}()" in statements
    assert ("drop_table", "telemetry_session_digest_tombstones") in calls
    assert ("drop_index", "ix_telemetry_session_digests_changed") in calls
    assert ("drop_column", "telemetry_session_digests") in calls


def test_not_postgres_is_a_no_op(migration) -> None:
    module, op = migration
    op.get_bind.return_value.dialect.name = "sqlite"
    module.upgrade()
    module.downgrade()
    assert _sql(op) == []
