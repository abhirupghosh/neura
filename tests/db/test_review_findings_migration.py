"""Static checks for migration ``087_review_findings`` (review shadow seam).

CI applies the Alembic tree to Postgres only after the test step, so the
shape that the repository binds against is locked here: the idempotency key,
the fingerprint key, the append-only trigger and forced RLS on every table.
The live round trip is exercised by ``tests/test_review_repo_integration.py``
when ``REVIEW_TEST_DATABASE_URL`` is set.
"""

from __future__ import annotations

import importlib
import re
from types import SimpleNamespace

import pytest


class _Recorder:
    def __init__(self, dialect: str = "postgresql") -> None:
        self._dialect = dialect
        self.statements: list[str] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect))

    def execute(self, statement: object) -> None:
        self.statements.append(" ".join(str(statement).split()))


def _migration():
    return importlib.import_module("neura.db.migrations.versions.087_review_findings")


def _run(
    monkeypatch: pytest.MonkeyPatch, *, dialect: str = "postgresql", direction: str = "upgrade"
):
    migration = _migration()
    recorder = _Recorder(dialect)
    monkeypatch.setattr(migration, "op", recorder)
    getattr(migration, direction)()
    return recorder


def _create_table(recorder: _Recorder, table: str) -> str:
    matches = [s for s in recorder.statements if s.startswith(f"CREATE TABLE {table} (")]
    assert len(matches) == 1, f"expected one CREATE TABLE for {table}"
    return matches[0]


def test_revision_chain() -> None:
    migration = _migration()
    assert migration.revision == "087_review_findings"
    assert migration.down_revision == "086_native_finalize_admission"


def test_non_postgres_is_a_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(monkeypatch, dialect="sqlite").statements == []
    assert _run(monkeypatch, dialect="sqlite", direction="downgrade").statements == []


def test_runs_are_unique_on_the_ingest_idempotency_key(monkeypatch: pytest.MonkeyPatch) -> None:
    ddl = _create_table(_run(monkeypatch), "review_runs")
    assert "UNIQUE (tenant_id, repo, pr_number, head_sha, runner, attempt)" in ddl
    assert "review_sha256 TEXT NOT NULL" in ddl
    assert "review_doc JSONB NOT NULL" in ddl
    assert "runner IN ('claude', 'codex', 'grok')" in ddl
    assert "tenant_id VARCHAR(64) NOT NULL DEFAULT 'platform'" in ddl


def test_findings_are_unique_on_the_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    ddl = _create_table(_run(monkeypatch), "review_findings")
    assert "UNIQUE (tenant_id, repo, pr_number, fingerprint)" in ddl
    assert "fingerprint ~ '^[0-9a-f]{16}$'" in ddl
    assert "status TEXT NOT NULL DEFAULT 'open'" in ddl
    assert "CHECK (end_line >= start_line)" in ddl
    assert "first_run_id UUID REFERENCES review_runs(id) ON DELETE SET NULL" in ddl
    assert "last_run_id UUID REFERENCES review_runs(id) ON DELETE SET NULL" in ddl


def test_events_have_a_unique_monotonic_seq(monkeypatch: pytest.MonkeyPatch) -> None:
    ddl = _create_table(_run(monkeypatch), "review_finding_events")
    assert "seq INTEGER NOT NULL CHECK (seq >= 0)" in ddl
    assert "UNIQUE (finding_id, seq)" in ddl
    assert "REFERENCES review_findings(id) ON DELETE CASCADE" in ddl


def test_events_reject_updates_except_run_retention(monkeypatch: pytest.MonkeyPatch) -> None:
    statements = _run(monkeypatch).statements
    trigger = [s for s in statements if s.startswith("CREATE TRIGGER")]
    assert trigger == [
        "CREATE TRIGGER trg_review_finding_events_append_only BEFORE UPDATE ON "
        "review_finding_events FOR EACH ROW EXECUTE FUNCTION "
        "review_finding_events_reject_update()"
    ]
    function = next(s for s in statements if s.startswith("CREATE FUNCTION"))
    assert "RAISE EXCEPTION 'review_finding_events is append-only'" in function
    assert "IF OLD.run_id IS NOT NULL AND NEW.run_id IS NULL" in function


@pytest.mark.parametrize("table", ["review_runs", "review_findings", "review_finding_events"])
def test_every_table_has_forced_tenant_rls(monkeypatch: pytest.MonkeyPatch, table: str) -> None:
    statements = _run(monkeypatch).statements
    assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in statements
    assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in statements
    clause = "tenant_id = current_setting('app.current_tenant_id', true)"
    assert (
        f"CREATE POLICY rls_{table}_tenant_isolation ON {table} "
        f"USING ({clause}) WITH CHECK ({clause})"
    ) in statements


def test_downgrade_drops_children_before_parents(monkeypatch: pytest.MonkeyPatch) -> None:
    drops = [
        re.sub(r"^DROP (TABLE|FUNCTION) IF EXISTS ", "", s)
        for s in _run(monkeypatch, direction="downgrade").statements
        if s.startswith("DROP")
    ]
    assert drops == [
        "review_finding_events",
        "review_finding_events_reject_update()",
        "review_findings",
        "review_runs",
    ]
