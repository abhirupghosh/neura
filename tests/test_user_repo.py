"""Tests for UserRepository (NEURA-388)."""

from __future__ import annotations

from datetime import datetime

import pytest

from neura.db.models.user import User
from neura.db.repositories.user_repo import UserRepository


class FakeDatabasePool:
    """In-memory fake for DatabasePool."""

    def __init__(self) -> None:
        self._rows: list[dict] = []
        self._queue: list[list[dict] | BaseException] = []
        self.calls: list[tuple[str, tuple]] = []
        self.last_query: str = ""
        self.last_args: tuple = ()
        self.pool = None

    def queue(self, rows: list[dict] | BaseException) -> None:
        self._queue.append(rows)

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.last_query = query
        self.last_args = args
        self.calls.append((query, args))
        if self._queue:
            item = self._queue.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item
        return self._rows


@pytest.fixture
def db() -> FakeDatabasePool:
    return FakeDatabasePool()


@pytest.fixture
def repo(db: FakeDatabasePool) -> UserRepository:
    return UserRepository(db=db)


def _sample_user_row() -> dict:
    return {
        "id": "user-123",
        "email": "agent@neura.local",
        "name": "Agent 1",
        "password_hash": "$2b$12$abcdef1234567890abcdef1234567890abcdef12345678",
        "api_token": "tok-abc",
        "role": "agent",
        "agent_slot": "agent-1",
        "is_active": True,
        "created_at": datetime(2026, 1, 1),
        "updated_at": datetime(2026, 1, 1),
    }


def _sample_user() -> User:
    return User(**_sample_user_row())


class TestUserRepositoryCreate:
    @pytest.mark.asyncio
    async def test_create_inserts_user(self, repo: UserRepository, db: FakeDatabasePool) -> None:
        user = _sample_user()
        result = await repo.create(user)
        assert result.id == "user-123"
        assert "INSERT INTO users" in db.last_query
        assert db.last_args[0] == "user-123"
        assert db.last_args[1] == "agent@neura.local"


class TestUserRepositoryGetByEmail:
    @pytest.mark.asyncio
    async def test_returns_user_when_found(
        self, repo: UserRepository, db: FakeDatabasePool
    ) -> None:
        db._rows = [_sample_user_row()]
        user = await repo.get_by_email("agent@neura.local")
        assert user is not None
        assert user.email == "agent@neura.local"
        assert "WHERE email = %s AND is_active = TRUE" in db.last_query

    @pytest.mark.asyncio
    async def test_returns_none_when_not_found(
        self, repo: UserRepository, db: FakeDatabasePool
    ) -> None:
        db._rows = []
        user = await repo.get_by_email("nobody@example.com")
        assert user is None


class TestUserRepositoryGetByApiToken:
    @pytest.mark.asyncio
    async def test_hashed_table_hit_returns_user(
        self, repo: UserRepository, db: FakeDatabasePool
    ) -> None:
        from neura.db.models.user_api_token import hash_api_token

        db.queue([{**_sample_user_row(), "token_revoked_at": None}])
        db.queue([])
        user = await repo.get_by_api_token("tok-abc")
        assert user is not None
        assert user.api_token == "tok-abc"
        select_sql, select_args = db.calls[0]
        assert "JOIN user_api_tokens" in select_sql
        assert "t.token_hash = %s" in select_sql
        assert "token_revoked_at" in select_sql
        assert "t.revoked_at IS NULL" not in select_sql
        assert select_args == (hash_api_token("tok-abc"),)
        touch_sql, _ = db.calls[1]
        assert "last_used_at = NOW()" in touch_sql
        assert "revoked_at IS NULL" in touch_sql

    @pytest.mark.asyncio
    async def test_revoked_hash_denies_even_with_legacy_column(
        self, repo: UserRepository, db: FakeDatabasePool
    ) -> None:
        db.queue(
            [
                {
                    **_sample_user_row(),
                    "token_revoked_at": datetime(2026, 8, 1),
                }
            ]
        )
        user = await repo.get_by_api_token("tok-abc")
        assert user is None
        assert len(db.calls) == 1
        assert "JOIN user_api_tokens" in db.calls[0][0]
        assert not any("WHERE api_token = %s" in sql for sql, _ in db.calls)

    @pytest.mark.asyncio
    async def test_inactive_user_with_valid_hash_is_denied(
        self, repo: UserRepository, db: FakeDatabasePool
    ) -> None:
        db.queue([{**_sample_user_row(), "is_active": False, "token_revoked_at": None}])
        user = await repo.get_by_api_token("tok-abc")
        assert user is None
        assert len(db.calls) == 1
        assert not any("WHERE api_token = %s" in sql for sql, _ in db.calls)

    @pytest.mark.asyncio
    async def test_last_used_update_failure_still_returns_user(
        self, repo: UserRepository, db: FakeDatabasePool
    ) -> None:
        db.queue([{**_sample_user_row(), "token_revoked_at": None}])
        db.queue(RuntimeError("connection lost"))
        user = await repo.get_by_api_token("tok-abc")
        assert user is not None
        assert user.id == "user-123"
        assert "last_used_at = NOW()" in db.calls[1][0]

    @pytest.mark.asyncio
    async def test_legacy_column_fallback(self, repo: UserRepository, db: FakeDatabasePool) -> None:
        db.queue([])
        db.queue([_sample_user_row()])
        user = await repo.get_by_api_token("tok-abc")
        assert user is not None
        assert user.api_token == "tok-abc"
        fallback_sql, fallback_args = db.calls[1]
        assert "WHERE api_token = %s AND is_active = TRUE" in fallback_sql
        assert fallback_args == ("tok-abc",)

    @pytest.mark.asyncio
    async def test_returns_none_when_not_found(
        self, repo: UserRepository, db: FakeDatabasePool
    ) -> None:
        db._rows = []
        user = await repo.get_by_api_token("nonexistent")
        assert user is None


class TestUserRepositoryGetById:
    @pytest.mark.asyncio
    async def test_returns_user(self, repo: UserRepository, db: FakeDatabasePool) -> None:
        db._rows = [_sample_user_row()]
        user = await repo.get_by_id("user-123")
        assert user is not None
        assert user.id == "user-123"


class TestUserRepositoryModelReasoningPrefs:
    @pytest.mark.asyncio
    async def test_model_reasoning_prefs(self, repo: UserRepository, db: FakeDatabasePool) -> None:
        db._rows = [
            {
                "model_reasoning_prefs": (
                    '{"default_model":"openai/gpt-5.5",'
                    '"reasoning_by_model":{"openai/gpt-5.5":"high"}}'
                )
            }
        ]

        prefs = await repo.get_model_reasoning_prefs("user-123")
        await repo.set_model_reasoning_prefs(
            "user-123",
            {
                "default_model": "anthropic/claude-sonnet-4.5",
                "reasoning_by_model": {"anthropic/claude-sonnet-4.5": "medium"},
            },
        )

        assert prefs["default_model"] == "openai/gpt-5.5"
        assert prefs["reasoning_by_model"]["openai/gpt-5.5"] == "high"
        assert "UPDATE users SET model_reasoning_prefs = %s" in db.last_query
        assert db.last_args[1] == "user-123"


class TestUserRepositoryGetByAgentSlot:
    @pytest.mark.asyncio
    async def test_returns_user(self, repo: UserRepository, db: FakeDatabasePool) -> None:
        db._rows = [_sample_user_row()]
        user = await repo.get_by_agent_slot("agent-1")
        assert user is not None
        assert user.agent_slot == "agent-1"
        assert "WHERE agent_slot = %s AND is_active = TRUE" in db.last_query


class TestUserRepositoryDeleteByAgentSlot:
    @pytest.mark.asyncio
    async def test_soft_deletes(self, repo: UserRepository, db: FakeDatabasePool) -> None:
        await repo.delete_by_agent_slot("agent-1")
        assert "UPDATE users SET is_active = FALSE" in db.last_query
        assert db.last_args == ("agent-1",)


class TestUserRepositoryListActive:
    @pytest.mark.asyncio
    async def test_returns_list(self, repo: UserRepository, db: FakeDatabasePool) -> None:
        db._rows = [_sample_user_row()]
        result = await repo.list_active()
        assert len(result) == 1
        assert "WHERE is_active = TRUE" in db.last_query


class TestUserRepositorySearchActive:
    @pytest.mark.asyncio
    async def test_escapes_like_metacharacters(
        self, repo: UserRepository, db: FakeDatabasePool
    ) -> None:
        db._rows = [_sample_user_row()]

        result = await repo.search_active(r" a%_\b ", limit=5)

        assert len(result) == 1
        assert "ESCAPE '\\\\'" in db.last_query
        assert db.last_args == (r"a%_\b", r"%a\%\_\\b%", r"%a\%\_\\b%", 5)

    @pytest.mark.asyncio
    async def test_blank_search_keeps_empty_guard(
        self, repo: UserRepository, db: FakeDatabasePool
    ) -> None:
        await repo.search_active("   ")

        assert db.last_args == ("", "%%", "%%", 20)
