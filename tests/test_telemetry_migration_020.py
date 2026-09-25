"""Telemetry migration 020 (project 033): FK DDL runs under a transaction-local lock budget.

Adding a FOREIGN KEY takes SHARE ROW EXCLUSIVE on the live, continuously
ingested ``telemetry_sessions``. Without a ``lock_timeout`` the ALTER queues
behind any in-flight ingest transaction and every later ingest query queues
behind the ALTER until the container's boot budget kills the deploy. No DB
needed: ``op`` is replaced with a recorder.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import pytest

_PATH = (
    Path(__file__).resolve().parents[1]
    / "src/neura/db/migrations_telemetry/versions/020_prompt_quality_facts.py"
)


@pytest.fixture
def migration(monkeypatch):
    spec = importlib.util.spec_from_file_location("telemetry_migration_020", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    recorder = MagicMock()
    recorder.get_bind.return_value.dialect.name = "postgresql"
    monkeypatch.setattr(module, "op", recorder)
    return module, recorder


def test_every_session_fk_is_preceded_by_a_local_lock_timeout(migration):
    module, op = migration
    module.upgrade()
    calls = [(c[0], c.args) for c in op.method_calls]
    fk_positions = [i for i, (name, _) in enumerate(calls) if name == "create_foreign_key"]
    assert len(fk_positions) == 4
    for pos in fk_positions:
        prior_sql = [str(args[0]) for name, args in calls[:pos] if name == "execute" and args]
        assert any(s.startswith("SET LOCAL lock_timeout") for s in prior_sql), (
            "FK DDL must run under SET LOCAL lock_timeout"
        )
    assert module._DDL_LOCK_TIMEOUT == "5s"
