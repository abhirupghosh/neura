"""Static checks for migration ``088_review_run_intake`` (queued review runs).

The live behaviour (constraint, partial unique index, intake dedup) is covered by
``tests/test_review_repo_integration.py`` when ``REVIEW_TEST_DATABASE_URL`` is set.
"""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from typing import get_args

import pytest

from neura.db.models import review as models
from neura.db.repositories import review_repo


class _Recorder:
    def __init__(self, dialect: str = "postgresql") -> None:
        self._dialect = dialect
        self.statements: list[str] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect))

    def execute(self, statement: object) -> None:
        self.statements.append(" ".join(str(statement).split()))


def _migration():
    return importlib.import_module("neura.db.migrations.versions.088_review_run_intake")


def _run(monkeypatch: pytest.MonkeyPatch, direction: str, dialect: str = "postgresql"):
    migration = _migration()
    recorder = _Recorder(dialect)
    monkeypatch.setattr(migration, "op", recorder)
    getattr(migration, direction)()
    return recorder.statements


def test_revision_chain() -> None:
    migration = _migration()
    assert migration.revision == "088_review_run_intake"
    assert migration.down_revision == "087_review_findings"


def test_non_postgres_is_a_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(monkeypatch, "upgrade", "sqlite") == []
    assert _run(monkeypatch, "downgrade", "sqlite") == []


def test_upgrade_relaxes_every_document_column_and_ties_them_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statements = _run(monkeypatch, "upgrade")
    migration = _migration()
    for column in migration.DOCUMENT_COLUMNS:
        assert f"ALTER TABLE review_runs ALTER COLUMN {column} DROP NOT NULL" in statements
    [check] = [s for s in statements if "ck_review_runs_document" in s]
    for column in migration.DOCUMENT_COLUMNS:
        assert f"{column} IS NULL" in check and f"{column} IS NOT NULL" in check
    assert "'completed'" not in check and "'degraded'" not in check
    [index] = [s for s in statements if "uq_review_runs_pending_head" in s]
    assert index.startswith("CREATE UNIQUE INDEX")
    assert "(tenant_id, repo, pr_number, head_sha)" in index


def test_repository_conflict_target_repeats_the_index_predicate() -> None:
    migration = _migration()
    expected = (
        "review_doc IS NULL AND status IN "
        f"({', '.join(repr(s) for s in migration.PENDING_STATUSES)})"
    )
    assert expected == review_repo._PENDING_PREDICATE


def test_status_lists_are_real_run_statuses() -> None:
    migration = _migration()
    statuses = set(get_args(models.ReviewRunStatus))
    assert set(migration.DOCUMENTLESS_STATUSES) <= statuses
    assert set(migration.PENDING_STATUSES) == models.PENDING_RUN_STATUSES


def test_downgrade_removes_documentless_rows_before_restoring_not_null(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statements = _run(monkeypatch, "downgrade")
    delete = statements.index("DELETE FROM review_runs WHERE review_doc IS NULL")
    first_not_null = next(i for i, s in enumerate(statements) if s.endswith("SET NOT NULL"))
    assert delete < first_not_null
