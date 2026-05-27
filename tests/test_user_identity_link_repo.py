"""Unit tests for :class:`UserIdentityLinkRepository`.

Mirrors the style of :mod:`tests.test_automation_repo` — exercises the
SQL shape and return contract against an ``AsyncMock`` ``db``
stand-in without booting a real Postgres instance. The unique
constraints are exercised separately by the API tests where the
upsert behaviour matters; here we focus on the per-method SQL.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from neura.db.repositories.user_identity_link_repo import UserIdentityLinkRepository


@pytest.fixture
def mock_db() -> AsyncMock:
    db = AsyncMock()
    db.execute = AsyncMock(return_value=[])
    db.pool = AsyncMock()
    db.dialect = "postgres"
    return db


def _make_row(**overrides) -> dict:
    base = {
        "id": "link-1",
        "user_id": "user-1",
        "provider": "notion",
        "external_id": "notion-person-uuid-1",
        "external_email": "abhirup@abhirupghosh.com",
        "verified_at": datetime(2026, 5, 27, 17, 0, tzinfo=UTC),
        "created_at": datetime(2026, 5, 27, 17, 0, tzinfo=UTC),
    }
    base.update(overrides)
    return base


class TestLink:
    async def test_inserts_with_verified_at_set_to_now(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        mock_db.execute.return_value = [_make_row()]

        result = await repo.link(
            user_id="user-1",
            provider="notion",
            external_id="notion-person-uuid-1",
            external_email="abhirup@abhirupghosh.com",
        )

        assert result["id"] == "link-1"
        sql = mock_db.execute.call_args.args[0]
        assert "INSERT INTO user_identity_links" in sql
        # Single-shot verify: row lands with verified_at set to NOW().
        assert "verified_at" in sql
        assert "CURRENT_TIMESTAMP" in sql
        assert "RETURNING *" in sql
        # Upsert: re-link for the same (user_id, provider) refreshes.
        assert "ON CONFLICT (user_id, provider) DO UPDATE" in sql

    async def test_upsert_refreshes_external_id_and_email(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        mock_db.execute.return_value = [_make_row(external_id="new-uuid")]

        await repo.link(
            user_id="user-1",
            provider="notion",
            external_id="new-uuid",
            external_email="abhirup@abhirupghosh.com",
        )

        sql = mock_db.execute.call_args.args[0]
        assert "external_id = EXCLUDED.external_id" in sql
        assert "external_email = EXCLUDED.external_email" in sql

    async def test_returns_empty_dict_when_db_returns_nothing(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        mock_db.execute.return_value = []
        result = await repo.link(
            user_id="user-1",
            provider="notion",
            external_id="x",
        )
        assert result == {}

    async def test_external_email_optional(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        mock_db.execute.return_value = [_make_row(external_email=None)]
        await repo.link(user_id="user-1", provider="notion", external_id="x")
        args = mock_db.execute.call_args.args[1]
        # 4 positional args (user_id, provider, external_id, external_email).
        assert args == ("user-1", "notion", "x", None)


class TestGetForUser:
    async def test_returns_row(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        mock_db.execute.return_value = [_make_row()]
        row = await repo.get_for_user("user-1", "notion")
        assert row is not None
        assert row["external_id"] == "notion-person-uuid-1"
        sql = mock_db.execute.call_args.args[0]
        assert "WHERE user_id = %s AND provider = %s" in sql

    async def test_none_when_missing(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        mock_db.execute.return_value = []
        assert await repo.get_for_user("user-1", "notion") is None


class TestListForUser:
    async def test_returns_rows_newest_first(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        mock_db.execute.return_value = [_make_row(), _make_row(id="link-2")]
        rows = await repo.list_for_user("user-1")
        assert len(rows) == 2
        sql = mock_db.execute.call_args.args[0]
        assert "ORDER BY created_at DESC" in sql


class TestLookupByExternal:
    async def test_finds_row(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        mock_db.execute.return_value = [_make_row()]
        row = await repo.lookup_by_external("notion", "notion-person-uuid-1")
        assert row is not None
        assert row["user_id"] == "user-1"
        sql = mock_db.execute.call_args.args[0]
        assert "WHERE provider = %s AND external_id = %s" in sql

    async def test_none_when_missing(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        mock_db.execute.return_value = []
        assert await repo.lookup_by_external("notion", "missing") is None


class TestListForProvider:
    async def test_caps_limit_to_500(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_for_provider("notion", limit=10_000)
        args = mock_db.execute.call_args.args[1]
        # ("notion", capped_limit)
        assert args[0] == "notion"
        assert args[1] == 500

    async def test_lower_bound_is_one(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_for_provider("notion", limit=0)
        args = mock_db.execute.call_args.args[1]
        assert args[1] == 1

    async def test_honours_provider_filter(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        mock_db.execute.return_value = [_make_row()]
        await repo.list_for_provider("notion", limit=50)
        sql = mock_db.execute.call_args.args[0]
        assert "WHERE provider = %s" in sql
        assert "ORDER BY created_at DESC" in sql


class TestVerify:
    async def test_stamps_now(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        await repo.verify("link-1")
        sql = mock_db.execute.call_args.args[0]
        assert "UPDATE user_identity_links" in sql
        assert "verified_at = CURRENT_TIMESTAMP" in sql
        assert mock_db.execute.call_args.args[1] == ("link-1",)


class TestUnlink:
    async def test_deletes_row(self, mock_db: AsyncMock) -> None:
        repo = UserIdentityLinkRepository(mock_db)
        await repo.unlink("user-1", "notion")
        sql = mock_db.execute.call_args.args[0]
        assert "DELETE FROM user_identity_links" in sql
        assert "WHERE user_id = %s AND provider = %s" in sql
        assert mock_db.execute.call_args.args[1] == ("user-1", "notion")
