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
        self.last_query: str = ""
        self.last_args: tuple = ()
        self.pool = None

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.last_query = query
        self.last_args = args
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
    async def test_returns_user_when_found(
        self, repo: UserRepository, db: FakeDatabasePool
    ) -> None:
        db._rows = [_sample_user_row()]
        user = await repo.get_by_api_token("tok-abc")
        assert user is not None
        assert user.api_token == "tok-abc"
        assert "WHERE api_token = %s AND is_active = TRUE" in db.last_query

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
