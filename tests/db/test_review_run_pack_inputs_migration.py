"""Static checks for migration ``093_review_run_pack_inputs``; the column round trip is in
``tests/test_review_repo_integration.py`` (needs a scratch Postgres)."""

from __future__ import annotations

import importlib
from types import SimpleNamespace

import pytest


class _Recorder:
    def __init__(self, dialect: str = "postgresql") -> None:
        self._dialect = dialect
        self.statements: list[str] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect))

    def execute(self, statement: str) -> None:
        self.statements.append(statement)


def _migration():
    return importlib.import_module("neura.db.migrations.versions.093_review_run_pack_inputs")


def _run(monkeypatch: pytest.MonkeyPatch, direction: str, dialect: str = "postgresql"):
    migration = _migration()
    recorder = _Recorder(dialect)
    monkeypatch.setattr(migration, "op", recorder)
    getattr(migration, direction)()
    return recorder.statements


def test_revision_chain() -> None:
    m = _migration()
    assert (m.revision, m.down_revision) == (
        "093_review_run_pack_inputs",
        "092_launcher_prune_payload",
    )
    assert len(m.revision) <= 32  # alembic_version.version_num is VARCHAR(32)


def test_upgrade_adds_a_nullable_column_without_a_rewrite(monkeypatch) -> None:
    statements = _run(monkeypatch, "upgrade")
    assert statements == [
        "SET LOCAL lock_timeout = '5s'",
        "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS pack_inputs JSONB",
    ]
    assert not any("DEFAULT" in s or "NOT NULL" in s for s in statements)


def test_downgrade_drops_the_column(monkeypatch) -> None:
    assert _run(monkeypatch, "downgrade") == [
        "ALTER TABLE review_runs DROP COLUMN IF EXISTS pack_inputs"
    ]


def test_non_postgres_is_a_no_op(monkeypatch) -> None:
    assert _run(monkeypatch, "upgrade", "sqlite") == []
    assert _run(monkeypatch, "downgrade", "sqlite") == []
