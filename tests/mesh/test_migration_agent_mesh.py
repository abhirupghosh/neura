"""Upgrade SQL for migration 101_agent_mesh.

The workbench migration tests assert a schema that their conftest already
bootstraps. These tables are new, so this checks the SQL upgrade() emits:
five tables, forced row-level security, and one tenant policy each.
"""

from __future__ import annotations

import importlib
from types import SimpleNamespace

import pytest

_TABLES = (
    "agent_mesh_hosts",
    "agent_mesh_sessions",
    "agent_mesh_messages",
    "agent_mesh_deliveries",
    "agent_mesh_prefs",
)


class _Recorder:
    def __init__(self, dialect: str = "postgresql") -> None:
        self._dialect = dialect
        self.statements: list[str] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect))

    def execute(self, statement: str) -> None:
        self.statements.append(" ".join(statement.split()))


def _migration():
    return importlib.import_module("neura.db.migrations.versions.101_agent_mesh")


def _run(monkeypatch: pytest.MonkeyPatch, direction: str, dialect: str = "postgresql") -> list[str]:
    migration = _migration()
    recorder = _Recorder(dialect)
    monkeypatch.setattr(migration, "op", recorder)
    getattr(migration, direction)()
    return recorder.statements


def test_revision_chain() -> None:
    migration = _migration()
    assert (migration.revision, migration.down_revision) == (
        "101_agent_mesh",
        "100_review_narratives",
    )
    assert len(migration.revision) <= 32


def test_upgrade_creates_tables_and_forces_rls(monkeypatch: pytest.MonkeyPatch) -> None:
    statements = _run(monkeypatch, "upgrade")
    assert statements[0] == "SET LOCAL lock_timeout = '5s'"
    sql = "\n".join(statements)
    assert "CHECK (char_length(body) BETWEEN 1 AND 8000)" in sql
    assert "UNIQUE (tenant_id, user_id, hostname)" in sql
    assert "UNIQUE (host_id, tool, external_session_id)" in sql
    assert "WHERE state <> 'gone'" in sql
    for table in _TABLES:
        assert f"CREATE TABLE {table}" in sql
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in sql
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in sql
        assert (
            f"CREATE POLICY rls_{table}_tenant_isolation ON {table} "
            "USING (tenant_id = current_setting('app.current_tenant_id', true)) "
            "WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true))"
        ) in sql


def test_downgrade_drops_tables_in_reverse_order(monkeypatch: pytest.MonkeyPatch) -> None:
    drops = [statement for statement in _run(monkeypatch, "downgrade") if "DROP TABLE" in statement]
    assert drops == [f"DROP TABLE IF EXISTS {table}" for table in reversed(_TABLES)]


def test_non_postgres_is_a_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(monkeypatch, "upgrade", "sqlite") == []
    assert _run(monkeypatch, "downgrade", "sqlite") == []


def test_102_antigravity_tool_migration(monkeypatch: pytest.MonkeyPatch) -> None:
    m102 = importlib.import_module("neura.db.migrations.versions.102_agent_mesh_antigravity")
    assert (m102.revision, m102.down_revision) == ("102_agent_mesh_antigravity", "101_agent_mesh")
    assert len(m102.revision) <= 32
    rec_up = _Recorder("postgresql")
    monkeypatch.setattr(m102, "op", rec_up)
    m102.upgrade()
    assert rec_up.statements[0] == "SET LOCAL lock_timeout = '5s'"
    assert "'antigravity'" in "\n".join(rec_up.statements)
    rec_down = _Recorder("postgresql")
    monkeypatch.setattr(m102, "op", rec_down)
    m102.downgrade()
    assert "'antigravity'" not in "\n".join(rec_down.statements)
    rec_sqlite = _Recorder("sqlite")
    monkeypatch.setattr(m102, "op", rec_sqlite)
    m102.upgrade()
    assert rec_sqlite.statements == []
