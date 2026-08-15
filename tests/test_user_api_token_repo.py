"""Tests for UserApiTokenRepository."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from neura.db.models.user_api_token import (
    MAX_ACTIVE_API_TOKENS,
    ApiTokenCapExceededError,
    fingerprint_api_token,
    hash_api_token,
    normalize_token_name,
)
from neura.db.repositories.user_api_token_repo import UserApiTokenRepository


class FakeDatabasePool:
    """In-memory fake for DatabasePool."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []
        self._queue: list[list[dict]] = []
        self._rows: list[dict] = []
        self.last_query: str = ""
        self.last_args: tuple = ()
        self.pool = None

    def queue(self, rows: list[dict]) -> None:
        self._queue.append(rows)

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.last_query = query
        self.last_args = args
        self.calls.append((query, args))
        if self._queue:
            return self._queue.pop(0)
        return list(self._rows)


@pytest.fixture
def db() -> FakeDatabasePool:
    return FakeDatabasePool()


@pytest.fixture
def repo(db: FakeDatabasePool) -> UserApiTokenRepository:
    return UserApiTokenRepository(db=db)


def _token_row(**overrides: object) -> dict:
    now = datetime(2026, 8, 14, tzinfo=UTC)
    raw = "a" * 64
    row = {
        "id": "tok-1",
        "user_id": "user-1",
        "name": "Laptop",
        "token_hash": hash_api_token(raw),
        "fingerprint": fingerprint_api_token(raw),
        "issued_at": now,
        "last_used_at": None,
        "revoked_at": None,
        "created_at": now,
    }
    row.update(overrides)
    return row


class TestNormalizeName:
    def test_blank_becomes_untitled(self) -> None:
        assert normalize_token_name(None) == "Untitled token"
        assert normalize_token_name("   ") == "Untitled token"

    def test_trims_and_caps(self) -> None:
        assert normalize_token_name("  Claude  ") == "Claude"
        assert len(normalize_token_name("x" * 80)) == 64


class TestCountAndList:
    @pytest.mark.asyncio
    async def test_count_active(self, repo: UserApiTokenRepository, db: FakeDatabasePool) -> None:
        db._rows = [{"n": 3}]
        assert await repo.count_active("user-1") == 3
        assert "revoked_at IS NULL" in db.last_query
        assert db.last_args == ("user-1",)

    @pytest.mark.asyncio
    async def test_list_active_maps_rows(
        self, repo: UserApiTokenRepository, db: FakeDatabasePool
    ) -> None:
        db._rows = [_token_row()]
        tokens = await repo.list_active("user-1")
        assert len(tokens) == 1
        assert tokens[0].name == "Laptop"
        assert tokens[0].fingerprint == fingerprint_api_token("a" * 64)
        assert "ORDER BY issued_at DESC" in db.last_query


class TestCreate:
    @pytest.mark.asyncio
    async def test_create_inserts_hashed_token(
        self, repo: UserApiTokenRepository, db: FakeDatabasePool
    ) -> None:
        raw = "b" * 64
        created = _token_row(name="Untitled token")
        db.queue([{"n": 0}])
        db.queue([created])

        result = await repo.create(user_id="user-1", raw_token=raw, name="  ")

        assert result.name == "Untitled token"
        insert_sql, insert_args = db.calls[1]
        assert "INSERT INTO user_api_tokens" in insert_sql
        assert insert_args[1] == "user-1"
        assert insert_args[2] == "Untitled token"
        assert insert_args[3] == hash_api_token(raw)
        assert insert_args[4] == fingerprint_api_token(raw)

    @pytest.mark.asyncio
    async def test_create_raises_at_cap(
        self, repo: UserApiTokenRepository, db: FakeDatabasePool
    ) -> None:
        db._rows = [{"n": MAX_ACTIVE_API_TOKENS}]
        with pytest.raises(ApiTokenCapExceededError) as exc:
            await repo.create(user_id="user-1", raw_token="c" * 64)
        assert exc.value.limit == MAX_ACTIVE_API_TOKENS
        assert not any("INSERT" in sql for sql, _ in db.calls)


class TestRevoke:
    @pytest.mark.asyncio
    async def test_revoke_missing_returns_none(
        self, repo: UserApiTokenRepository, db: FakeDatabasePool
    ) -> None:
        db._rows = []
        assert await repo.revoke("missing", "user-1") is None

    @pytest.mark.asyncio
    async def test_revoke_already_revoked_is_idempotent(
        self, repo: UserApiTokenRepository, db: FakeDatabasePool
    ) -> None:
        db._rows = [_token_row(revoked_at=datetime(2026, 8, 1, tzinfo=UTC))]
        assert await repo.revoke("tok-1", "user-1") is True
        assert not any("UPDATE" in sql for sql, _ in db.calls)

    @pytest.mark.asyncio
    async def test_revoke_active_issues_update(
        self, repo: UserApiTokenRepository, db: FakeDatabasePool
    ) -> None:
        db.queue([_token_row()])
        db.queue([])
        assert await repo.revoke("tok-1", "user-1") is True
        update_sql, update_args = db.calls[1]
        assert "SET revoked_at = NOW()" in update_sql
        assert update_args == ("tok-1", "user-1")

    @pytest.mark.asyncio
    async def test_revoke_all_returns_count(
        self, repo: UserApiTokenRepository, db: FakeDatabasePool
    ) -> None:
        db._rows = [{"id": "a"}, {"id": "b"}]
        assert await repo.revoke_all("user-1") == 2
        assert "WHERE user_id = %s AND revoked_at IS NULL" in db.last_query


class TestTouchLastUsed:
    @pytest.mark.asyncio
    async def test_throttled_update(
        self, repo: UserApiTokenRepository, db: FakeDatabasePool
    ) -> None:
        digest = hash_api_token("d" * 64)
        await repo.touch_last_used(digest)
        assert "last_used_at = NOW()" in db.last_query
        assert "INTERVAL '5 minutes'" in db.last_query
        assert db.last_args == (digest,)
