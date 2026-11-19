"""SQL-shape tests for the token repo, the audit repo and migration ``097``.

Against an ``AsyncMock`` db (style of :mod:`tests.test_user_identity_link_repo`).
The live-Postgres behaviour is in :mod:`tests.github_user.test_postgres_integration`.
"""

from __future__ import annotations

import importlib
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.db.repositories.github_user_action_audit_repo import GitHubUserActionAuditRepository
from neura.db.repositories.user_github_token_repo import UserGitHubTokenRepository


@pytest.fixture
def db() -> AsyncMock:
    mock = AsyncMock()
    mock.execute = AsyncMock(return_value=[])
    mock.dialect = "postgres"
    return mock


async def test_upsert_resets_status_and_returns_row(db: AsyncMock) -> None:
    db.execute.return_value = [{"user_id": "u1"}]
    row = await UserGitHubTokenRepository(db).upsert(
        user_id="u1",
        github_user_id=42,
        github_login="octocat",
        client_id="Iv1.x",
        access_token_encrypted="enc-a",
        access_token_expires_at=None,
        refresh_token_encrypted=None,
        refresh_token_expires_at=None,
    )
    sql, args = db.execute.call_args.args
    assert row == {"user_id": "u1"}
    assert "INSERT INTO user_github_tokens" in sql
    assert "ON CONFLICT (user_id) DO UPDATE" in sql
    assert "status = 'active'" in sql
    assert "created_at = CURRENT_TIMESTAMP" in sql  # each connect is a new connection
    assert args[:5] == ("u1", 42, "octocat", "Iv1.x", "enc-a")
    assert "WHERE" not in sql.split("DO UPDATE")[1]


async def test_upsert_guarded_by_flow_start(db: AsyncMock) -> None:
    from datetime import UTC, datetime

    started = datetime(2026, 11, 19, tzinfo=UTC)
    db.execute.return_value = []
    row = await UserGitHubTokenRepository(db).upsert(
        user_id="u1",
        github_user_id=42,
        github_login="octocat",
        client_id="Iv1.x",
        access_token_encrypted="enc-a",
        access_token_expires_at=None,
        refresh_token_encrypted=None,
        refresh_token_expires_at=None,
        replace_if_created_before=started,
    )
    sql, args = db.execute.call_args.args
    assert row == {}
    assert "WHERE user_github_tokens.created_at <= %s" in sql
    assert args[-1] == started


async def test_get_for_update_locks_row(db: AsyncMock) -> None:
    await UserGitHubTokenRepository(db).get_for_update("u1")
    sql, args = db.execute.call_args.args
    assert sql.endswith("FOR UPDATE")
    assert args == ("u1",)


async def test_update_tokens_and_mark_and_delete(db: AsyncMock) -> None:
    repo = UserGitHubTokenRepository(db)
    db.execute.return_value = []
    assert (
        await repo.update_tokens(
            user_id="u1",
            access_token_encrypted="a",
            access_token_expires_at=None,
            refresh_token_encrypted="r",
            refresh_token_expires_at=None,
            refreshed_at=None,  # type: ignore[arg-type]
        )
        is None
    )
    assert "UPDATE user_github_tokens SET access_token_encrypted" in db.execute.call_args.args[0]
    await repo.mark_reconnect_required("u1", "refresh_rejected")
    sql, args = db.execute.call_args.args
    assert "status = 'reconnect_required'" in sql
    assert args == ("refresh_rejected", "u1")
    assert "access_token_encrypted" not in sql
    db.execute.return_value = []
    assert await repo.mark_reconnect_required("u1", "token_rejected", ciphertext="enc-a") is False
    sql, args = db.execute.call_args.args
    assert "AND access_token_encrypted = %s" in sql
    assert args == ("token_rejected", "u1", "enc-a")
    db.execute.return_value = [{"user_id": "u1"}]
    assert await repo.delete("u1") is True
    assert db.execute.call_args.args[0].startswith("DELETE FROM user_github_tokens")
    assert "access_token_encrypted" not in db.execute.call_args.args[0]
    db.execute.return_value = []
    assert await repo.delete("u1", ciphertext="enc-a") is False
    sql, args = db.execute.call_args.args
    assert "AND access_token_encrypted = %s" in sql
    assert args == ("u1", "enc-a")


async def test_audit_record_serializes_detail(db: AsyncMock) -> None:
    await GitHubUserActionAuditRepository(db).record(
        user_id="u1",
        github_login="octocat",
        action="merge",
        repo="o/r",
        pr_number=7,
        target=None,
        outcome="ok",
        status_code=200,
        detail={"merge_sha": "abc"},
    )
    sql, args = db.execute.call_args.args
    assert "INSERT INTO github_user_action_audit" in sql
    assert "%s::jsonb" in sql
    assert json.loads(args[-1]) == {"merge_sha": "abc"}


class _Recorder:
    def __init__(self, dialect: str = "postgresql") -> None:
        self._dialect = dialect
        self.tables: dict[str, tuple[Any, ...]] = {}
        self.indexes: dict[str, tuple[str, tuple[str, ...]]] = {}
        self.dropped: list[str] = []
        self.executed: list[str] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect))

    def create_table(self, name: str, *items: Any, **kwargs: Any) -> None:
        self.tables[name] = items

    def create_index(self, name: str, table: str, columns: list[str], **kwargs: Any) -> None:
        self.indexes[name] = (table, tuple(columns))

    def drop_table(self, name: str) -> None:
        self.dropped.append(name)

    def drop_index(self, name: str, table_name: str | None = None) -> None:
        self.dropped.append(name)

    def execute(self, statement: str) -> None:
        self.executed.append(statement)


def _migration():
    return importlib.import_module("neura.db.migrations.versions.097_user_github_tokens")


def _columns(items: tuple[Any, ...]) -> dict[str, Any]:
    import sqlalchemy as sa

    return {item.name: item for item in items if isinstance(item, sa.Column)}


def test_migration_chain() -> None:
    migration = _migration()
    assert migration.revision == "097_user_github_tokens"
    assert migration.down_revision == "096_review_launcher_presence"


def test_migration_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlalchemy as sa

    migration = _migration()
    recorder = _Recorder()
    monkeypatch.setattr(migration, "op", recorder)
    migration.upgrade()
    tokens = _columns(recorder.tables["user_github_tokens"])
    assert tokens["user_id"].primary_key
    assert not tokens["access_token_encrypted"].nullable
    assert tokens["refresh_token_encrypted"].nullable
    assert "access_token" not in tokens  # ciphertext only
    constraints = [i for i in recorder.tables["user_github_tokens"] if not isinstance(i, sa.Column)]
    names = {getattr(c, "name", None) for c in constraints}
    assert {"uq_user_github_tokens_github_user", "fk_user_github_tokens_user"} <= names
    audit = _columns(recorder.tables["github_user_action_audit"])
    assert {"user_id", "action", "repo", "pr_number", "outcome", "detail"} <= set(audit)
    assert recorder.indexes["ix_github_user_action_audit_pr_time"][0] == "github_user_action_audit"

    migration.downgrade()
    assert recorder.dropped[-2:] == ["github_user_action_audit", "user_github_tokens"]


def test_migration_is_postgres_only(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = _migration()
    recorder = _Recorder("sqlite")
    monkeypatch.setattr(migration, "op", recorder)
    migration.upgrade()
    assert recorder.tables == {}
