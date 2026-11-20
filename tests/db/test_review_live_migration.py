"""Static checks for migration ``089_review_live``; live behaviour is in
``tests/reviews/test_jobs_repo_integration.py`` (needs ``REVIEW_TEST_DATABASE_URL``)."""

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
        self.statements.append(" ".join(str(statement).split()))


def _migration():
    return importlib.import_module("neura.db.migrations.versions.089_review_live")


def _run(monkeypatch: pytest.MonkeyPatch, direction: str, dialect: str = "postgresql"):
    migration = _migration()
    recorder = _Recorder(dialect)
    monkeypatch.setattr(migration, "op", recorder)
    getattr(migration, direction)()
    return recorder.statements


def test_revision_chain() -> None:
    m = _migration()
    assert (m.revision, m.down_revision) == ("089_review_live", "088_review_run_intake")


def test_non_postgres_is_a_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(monkeypatch, "upgrade", "sqlite") == []
    assert _run(monkeypatch, "downgrade", "sqlite") == []


def test_literals_match_check_lists() -> None:
    m = _migration()
    # 100_review_narratives adds "narrate" (LIVE-CONTRACT A7.1) to 089's kinds.
    narratives = importlib.import_module("neura.db.migrations.versions.100_review_narratives")
    assert narratives.OLD_KINDS == m.JOB_KINDS
    assert set(get_args(models.ReviewJobKind)) == set(narratives.KINDS)
    assert set(get_args(models.ReviewJobStatus)) == set(m.JOB_STATUSES)
    assert set(models.LIVE_JOB_STATUSES) == set(m.LIVE_JOB_STATUSES)
    assert set(get_args(models.InboxKind)) == set(m.INBOX_KINDS)
    assert set(get_args(models.InboxConsumer)) == set(m.INBOX_CONSUMERS)
    assert set(get_args(models.SessionStatus)) == set(m.SESSION_STATUSES)
    assert set(get_args(models.SessionReviewer)) == set(m.SESSION_REVIEWERS)
    assert set(get_args(models.ApiTokenKind)) == set(m.TOKEN_KINDS)
    assert set(get_args(models.FindingEventKind)) == set(m.EVENT_KINDS_087)
    assert set(get_args(models.LiveFindingEventKind)) == set(m.LIVE_EVENT_KINDS)
    assert set(m.JOB_STATUSES) == models.LIVE_JOB_STATUSES | models.TERMINAL_JOB_STATUSES


def test_upgrade_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    sql = "\n".join(_run(monkeypatch, "upgrade"))
    for table in ("review_repo_settings", "review_inbox", "review_jobs", "review_sessions"):
        assert f"CREATE TABLE {table}" in sql
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in sql
    assert (
        "CREATE UNIQUE INDEX review_jobs_live_dedupe ON review_jobs (tenant_id, dedupe_key) "
        "WHERE status IN ('pending', 'claimed', 'running')"
    ) in sql
    assert "review_sessions_active" in sql and "WHERE status = 'active'" in sql
    assert "posting_enabled BOOLEAN NOT NULL DEFAULT TRUE" in sql
    assert "disputed_by_human BOOLEAN NOT NULL DEFAULT FALSE" in sql
    assert "ck_user_api_tokens_kind" in sql


def test_downgrade_drops_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    sql = "\n".join(_run(monkeypatch, "downgrade"))
    for table in ("review_repo_settings", "review_inbox", "review_jobs", "review_sessions"):
        assert f"DROP TABLE IF EXISTS {table}" in sql
    assert "ALTER COLUMN user_id SET NOT NULL" in sql


def test_settings_defaults_match_ddl() -> None:
    d = models.ReviewRepoSettings.defaults("A/B")
    assert d.repo == "a/b" and d.posting_enabled and d.max_changed_lines == 3000
    assert d.debounce_seconds == 600 and d.max_changed_files == 150
