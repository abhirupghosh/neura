"""Telemetry migration 021 (project 033 jev scoring): live-table DDL runs under a lock budget."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import pytest

_PATH = (
    Path(__file__).resolve().parents[1]
    / "src/neura/db/migrations_telemetry/versions/021_prompt_quality_jev.py"
)


@pytest.fixture
def migration(monkeypatch):
    spec = importlib.util.spec_from_file_location("telemetry_migration_021", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    recorder = MagicMock()
    recorder.get_bind.return_value.dialect.name = "postgresql"
    monkeypatch.setattr(module, "op", recorder)
    return module, recorder


def test_fk_and_alter_ddl_is_preceded_by_a_local_lock_timeout(migration):
    module, op = migration
    module.upgrade()
    calls = [(c[0], c.args) for c in op.method_calls]
    guarded = [i for i, (n, _) in enumerate(calls) if n in ("create_foreign_key", "add_column")]
    assert sum(1 for n, _ in calls if n == "create_foreign_key") == 3
    for pos in guarded:
        prior = [str(a[0]) for n, a in calls[:pos] if n == "execute" and a]
        assert any(s.startswith("SET LOCAL lock_timeout") for s in prior)
    views = [str(a[0]) for n, a in calls if n == "execute" and "CREATE VIEW" in str(a[0])]
    assert len(views) == 2
    assert "jev_p" not in views[0] and "j.vague_p >= 0.5" in views[0]
    assert "f.path_refs > 0 AS effective_path_ref" in views[0]


def test_down_revision_chain(migration):
    module, _ = migration
    assert (module.revision, module.down_revision) == ("021", "020")


def test_live_table_alters_are_catalog_only(migration):
    """No STORED generated column (full rewrite under ACCESS EXCLUSIVE) on the live table."""
    module, op = migration
    module.upgrade()
    added = [c.args[1] for c in op.method_calls if c[0] == "add_column"]
    names = [col.name for col in added]
    assert "confirmed" not in names
    for col in added:
        assert col.computed is None, col.name
        assert col.nullable or col.server_default is not None, col.name
    views = [str(c.args[0]) for c in op.method_calls if c[0] == "execute" and c.args]
    modes = next(v for v in views if "telemetry_session_failure_modes_effective" in v)
    assert "(jev_prob >= 0.5) AS confirmed" in modes and "WHERE jev_prob >= 0.5" in modes
