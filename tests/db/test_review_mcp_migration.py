"""Static checks for migration ``098_review_mcp``; live behaviour is in
``tests/test_reviews_mcp_pg.py`` (needs ``REVIEW_TEST_DATABASE_URL``)."""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from typing import get_args

import pytest

from neura.db.models import review as models


class _Recorder:
    def __init__(self, dialect: str = "postgresql") -> None:
        self._dialect = dialect
        self.statements: list[str] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect))

    def execute(self, statement: object) -> None:
        self.statements.append(str(statement))


def _migration():
    return importlib.import_module("neura.db.migrations.versions.098_review_mcp")


def _run(monkeypatch: pytest.MonkeyPatch, direction: str, dialect: str = "postgresql"):
    m = _migration()
    recorder = _Recorder(dialect)
    monkeypatch.setattr(m, "op", recorder)
    getattr(m, direction)()
    return recorder.statements


def test_revision_chain() -> None:
    m = _migration()
    # PR #501 adds 097_user_github_tokens off 096 too; the second to merge rebases.
    assert (m.revision, m.down_revision) == ("098_review_mcp", "096_review_launcher_presence")


def test_event_kinds_extend_089() -> None:
    m = _migration()
    live = importlib.import_module("neura.db.migrations.versions.089_review_live")
    assert m.EVENT_KINDS_089 == live.EVENT_KINDS
    assert set(m.EVENT_KINDS) == set(live.EVENT_KINDS) | set(m.MCP_EVENT_KINDS)
    assert set(get_args(models.ReviewMcpFindingEventKind)) == set(m.MCP_EVENT_KINDS)


def test_tool_and_rating_vocab_match_the_code() -> None:
    from neura.reviews_mcp.server import AUDITED_TOOLS
    from neura.reviews_mcp.service import FEEDBACK_SEVERITIES, RATING_REACTIONS

    m = _migration()
    assert set(m.AUDIT_TOOLS) == set(AUDITED_TOOLS)
    assert set(m.RATINGS) == set(RATING_REACTIONS)
    assert set(m.SEVERITIES) == set(FEEDBACK_SEVERITIES)


def test_non_postgres_is_a_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(monkeypatch, "upgrade", "sqlite") == []
    assert _run(monkeypatch, "downgrade", "sqlite") == []


def test_upgrade_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    sql = "\n".join(_run(monkeypatch, "upgrade"))
    for table in ("review_mcp_audit_log", "review_mcp_feedback"):
        assert f"CREATE TABLE {table}" in sql
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in sql
        assert f"CREATE POLICY rls_{table}_tenant_isolation" in sql
    assert "'fix_claimed', 'rereview_requested', 'reaction'" in sql
    assert "DROP CONSTRAINT review_finding_events_event_check" in sql


def test_downgrade_restores_the_089_check(monkeypatch: pytest.MonkeyPatch) -> None:
    sql = _run(monkeypatch, "downgrade")
    drops = [s for s in sql if s.startswith("DROP TABLE")]
    assert drops == [
        "DROP TABLE IF EXISTS review_mcp_feedback",
        "DROP TABLE IF EXISTS review_mcp_audit_log",
    ]
    [delete] = [s for s in sql if s.startswith("DELETE")]
    assert "'fix_claimed', 'rereview_requested', 'reaction'" in delete
    assert "'reaction'" not in sql[-1] and "'recheck_failed'" in sql[-1]
