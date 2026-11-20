"""Static checks for migration ``100_review_narratives`` (LIVE-CONTRACT A7.1)."""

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
        self.statements.append(" ".join(statement.split()))


def _migration():
    return importlib.import_module("neura.db.migrations.versions.100_review_narratives")


def _run(monkeypatch: pytest.MonkeyPatch, direction: str, dialect: str = "postgresql") -> list[str]:
    migration = _migration()
    recorder = _Recorder(dialect)
    monkeypatch.setattr(migration, "op", recorder)
    getattr(migration, direction)()
    return recorder.statements


def test_revision_chain() -> None:
    m = _migration()
    assert (m.revision, m.down_revision) == ("100_review_narratives", "099_review_run_pack_inputs")
    assert len(m.revision) <= 32  # alembic_version.version_num is VARCHAR(32)


def test_kinds_extend_089_and_090() -> None:
    m = _migration()
    live = importlib.import_module("neura.db.migrations.versions.089_review_live")
    launcher = importlib.import_module("neura.db.migrations.versions.090_review_launcher")
    assert m.OLD_KINDS == live.JOB_KINDS == launcher.KINDS
    assert (*m.OLD_KINDS, "narrate") == m.KINDS


def test_upgrade_swaps_both_kind_checks_and_creates_the_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statements = _run(monkeypatch, "upgrade")
    assert statements[0] == "SET LOCAL lock_timeout = '5s'"
    for table, check in (
        ("review_jobs", "review_jobs_kind_check"),
        ("review_launcher_requests", "review_launcher_requests_kind_check"),
    ):
        assert f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {check}" in statements
        assert (
            f"ALTER TABLE {table} ADD CONSTRAINT {check} CHECK (kind IN "
            "('review', 'reply', 'recheck', 'narrate'))"
        ) in statements
    create = next(s for s in statements if s.startswith("CREATE TABLE review_narratives"))
    assert "run_id UUID NOT NULL UNIQUE REFERENCES review_runs(id) ON DELETE CASCADE" in create
    assert "status TEXT NOT NULL CHECK (status IN ('completed', 'partial'))" in create
    assert "doc JSONB NOT NULL" in create
    assert "ALTER TABLE review_narratives FORCE ROW LEVEL SECURITY" in statements
    assert any(
        s.startswith("CREATE POLICY rls_review_narratives_tenant_isolation") for s in statements
    )


def test_downgrade_deletes_narrate_rows_before_restoring_the_old_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statements = _run(monkeypatch, "downgrade")
    assert "DROP TABLE IF EXISTS review_narratives" in statements
    deletes = [i for i, s in enumerate(statements) if s.startswith("DELETE FROM")]
    restores = [i for i, s in enumerate(statements) if "ADD CONSTRAINT" in s]
    assert len(deletes) == 2 and max(deletes) < min(restores)
    assert all("('review', 'reply', 'recheck'))" in statements[i] for i in restores)


def test_non_postgres_is_a_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(monkeypatch, "upgrade", "sqlite") == []
    assert _run(monkeypatch, "downgrade", "sqlite") == []
