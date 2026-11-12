"""Static checks for migration ``092_launcher_prune_payload``; live behaviour
is in ``tests/reviews/test_launcher_api_integration.py`` (needs ``REVIEW_TEST_DATABASE_URL``)."""

from __future__ import annotations

import importlib
import json
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from neura.db.repositories import review_launcher_repo


class _Recorder:
    def __init__(self, dialect: str = "postgresql") -> None:
        self._dialect = dialect
        self.statements: list[object] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect))

    def execute(self, statement: object) -> None:
        self.statements.append(statement)


def _migration():
    return importlib.import_module("neura.db.migrations.versions.092_launcher_prune_payload")


def _run(monkeypatch: pytest.MonkeyPatch, direction: str, dialect: str = "postgresql"):
    migration = _migration()
    recorder = _Recorder(dialect)
    monkeypatch.setattr(migration, "op", recorder)
    getattr(migration, direction)()
    return recorder.statements


def _sql(statement: object) -> str:
    if isinstance(statement, str):
        return statement
    compiled = statement.compile(  # type: ignore[attr-defined]
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    return " ".join(str(compiled).split())


def test_revision_chain() -> None:
    m = _migration()
    assert (m.revision, m.down_revision) == (
        "092_launcher_prune_payload",
        "091_outreach_leads",
    )


def test_marker_matches_the_repository() -> None:
    m = _migration()
    assert m.PRUNED_PAYLOAD == review_launcher_repo.PRUNED_PAYLOAD
    assert set(m.TERMINAL) == set(review_launcher_repo.TERMINAL)
    assert all(json.loads(p) == {"pruned": True} for p in m.ALREADY_PRUNED)


def test_non_postgres_is_a_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(monkeypatch, "upgrade", "sqlite") == []
    assert _run(monkeypatch, "downgrade") == []


def test_upgrade_blanks_terminal_rows_only(monkeypatch: pytest.MonkeyPatch) -> None:
    statements = [_sql(s) for s in _run(monkeypatch, "upgrade")]
    assert "SELECT set_config('app.current_tenant_id', 'platform', true)" in statements
    [update] = [s for s in statements if s.startswith("UPDATE")]
    assert update == (
        "UPDATE review_launcher_requests SET payload = '{\"pruned\": true}' "
        "WHERE status IN ('succeeded', 'failed', 'cancelled') "
        "AND payload NOT IN ('{\"pruned\": true}', '{\"pruned\":true}')"
    )
    assert not any("VACUUM" in s.upper() for s in statements)


def test_revision_id_fits_alembic_version_column() -> None:
    assert len(_migration().revision) <= 32  # alembic_version.version_num is VARCHAR(32)
