"""Unit tests for :class:`AutomationRepository`.

Mirrors :mod:`tests.test_github_pr_repo` — exercises the SQL shape and
return contract against an ``AsyncMock`` ``db`` stand-in without booting
a real Postgres instance.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from neura.db.repositories.automation_repo import AutomationRepository, _decode_row


@pytest.fixture
def mock_db() -> AsyncMock:
    db = AsyncMock()
    db.execute = AsyncMock(return_value=[])
    db.pool = AsyncMock()
    db.dialect = "postgres"
    return db


def _make_row(**overrides) -> dict:
    base = {
        "id": "auto-1",
        "kind": "github_ship_brief",
        "kind_version": 1,
        "scope": "org",
        "owner_user_id": "user-1",
        "name": "Daily ship brief",
        "description": None,
        "schedule_cron": "0 9 * * *",
        "schedule_tz": "UTC",
        "next_run_at": datetime(2026, 5, 28, 9, 0, tzinfo=UTC),
        "paused": False,
        "inputs": {"repos": ["a/b"]},
        "model_config": {"provider": "deepseek"},
        "tool_grants": {"mcp_servers": ["github"], "dollar_cap": 1.0},
        "fan_out": None,
        "created_at": datetime(2026, 5, 27, 12, 0, tzinfo=UTC),
        "updated_at": datetime(2026, 5, 27, 12, 0, tzinfo=UTC),
        "deleted_at": None,
    }
    base.update(overrides)
    return base


class TestCreate:
    async def test_inserts_all_columns(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        row = _make_row()
        mock_db.execute.return_value = [row]

        result = await repo.create(
            kind="github_ship_brief",
            kind_version=1,
            scope="org",
            owner_user_id="user-1",
            name="Daily ship brief",
            schedule_cron="0 9 * * *",
            next_run_at=row["next_run_at"],
            model_config={"provider": "deepseek"},
            tool_grants={"mcp_servers": ["github"], "dollar_cap": 1.0},
            inputs={"repos": ["a/b"]},
        )

        assert result["id"] == "auto-1"
        sql = mock_db.execute.call_args.args[0]
        assert "INSERT INTO automations" in sql
        assert "RETURNING *" in sql

        # JSON columns must be serialized into the bound args.
        args = mock_db.execute.call_args.args[1]
        # `inputs` is one of the JSON columns; locate it by value-shape.
        serialised_json_args = [a for a in args if isinstance(a, str) and a.startswith("{")]
        assert any("repos" in a for a in serialised_json_args)
        assert any("mcp_servers" in a for a in serialised_json_args)

    async def test_returns_empty_dict_when_db_returns_nothing(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        mock_db.execute.return_value = []
        result = await repo.create(
            kind="x",
            kind_version=1,
            scope="org",
            owner_user_id="u",
            name="n",
            schedule_cron="* * * * *",
            next_run_at=datetime.now(UTC),
            model_config={},
            tool_grants={},
        )
        assert result == {}

    async def test_fan_out_none_serialises_to_none(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        mock_db.execute.return_value = [_make_row()]
        await repo.create(
            kind="x",
            kind_version=1,
            scope="org",
            owner_user_id="u",
            name="n",
            schedule_cron="* * * * *",
            next_run_at=datetime.now(UTC),
            model_config={},
            tool_grants={},
            fan_out=None,
        )
        args = mock_db.execute.call_args.args[1]
        # ``fan_out`` is None → must not be JSON-encoded.
        assert None in args


class TestGet:
    async def test_returns_decoded_row(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        mock_db.execute.return_value = [_make_row()]
        row = await repo.get("auto-1")
        assert row is not None
        assert row["id"] == "auto-1"

    async def test_returns_none_when_missing(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        mock_db.execute.return_value = []
        assert await repo.get("nope") is None

    async def test_json_string_round_trip(self, mock_db: AsyncMock) -> None:
        """A fake-pool returning a JSON-string column is normalised to dict."""
        repo = AutomationRepository(mock_db)
        row = _make_row(inputs=json.dumps({"repos": ["a/b"]}))
        mock_db.execute.return_value = [row]
        got = await repo.get("auto-1")
        assert isinstance(got["inputs"], dict)
        assert got["inputs"] == {"repos": ["a/b"]}


class TestList:
    async def test_no_filters_returns_all_visible(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        mock_db.execute.return_value = [_make_row(), _make_row(id="auto-2")]
        rows = await repo.list()
        assert len(rows) == 2
        sql = mock_db.execute.call_args.args[0]
        assert "deleted_at IS NULL" in sql
        assert "ORDER BY created_at DESC" in sql

    async def test_scope_filter_adds_clause(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list(scope="org")
        sql, args = mock_db.execute.call_args.args
        assert "scope = %s" in sql
        assert "org" in args

    async def test_owner_filter_adds_clause(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list(owner_user_id="user-9")
        sql, args = mock_db.execute.call_args.args
        assert "owner_user_id = %s" in sql
        assert "user-9" in args

    async def test_paused_filter_adds_clause(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list(paused=True)
        sql, args = mock_db.execute.call_args.args
        assert "paused = %s" in sql
        assert True in args


class TestUpdate:
    async def test_no_fields_routes_to_get(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        mock_db.execute.return_value = [_make_row()]
        result = await repo.update("auto-1")
        assert result is not None
        sql = mock_db.execute.call_args.args[0]
        assert sql.startswith("SELECT")

    async def test_updates_simple_field(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        # One call to UPDATE, then one call to SELECT (get)
        mock_db.execute.side_effect = [[], [_make_row(paused=True)]]
        result = await repo.update("auto-1", paused=True)
        assert result["paused"] is True
        update_sql = mock_db.execute.call_args_list[0].args[0]
        assert "UPDATE automations" in update_sql
        assert "paused = %s" in update_sql

    async def test_encodes_json_field(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        mock_db.execute.side_effect = [[], [_make_row()]]
        await repo.update("auto-1", inputs={"repos": ["x/y"]})
        update_args = mock_db.execute.call_args_list[0].args[1]
        # The JSON-encoded form should be present in the bound args.
        encoded = [a for a in update_args if isinstance(a, str) and "repos" in a]
        assert encoded, "inputs must be serialized as JSON before binding"

    async def test_rejects_unsafe_column(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        with pytest.raises(ValueError):
            await repo.update("auto-1", **{"name; DROP TABLE": "x"})


class TestSelectDue:
    """``select_due`` is now plain SELECT (no row lock).

    The concurrency-safe path is :meth:`AutomationRepository.claim_due_and_advance`
    which runs the SELECT FOR UPDATE SKIP LOCKED + UPDATE next_run_at in one
    transaction.
    """

    async def test_excludes_paused_and_deleted(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.select_due(datetime(2026, 5, 27, 9, 0, tzinfo=UTC))
        sql = mock_db.execute.call_args.args[0]
        assert "NOT paused" in sql
        assert "deleted_at IS NULL" in sql

    async def test_orders_by_next_run_at(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.select_due(datetime(2026, 5, 27, 9, 0, tzinfo=UTC))
        sql = mock_db.execute.call_args.args[0]
        assert "ORDER BY next_run_at" in sql

    async def test_now_arg_passed_through(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        mock_db.execute.return_value = []
        now = datetime(2026, 5, 27, 9, 0, tzinfo=UTC)
        await repo.select_due(now, limit=5)
        args = mock_db.execute.call_args.args[1]
        assert now in args
        assert 5 in args

    async def test_no_for_update_clause(self, mock_db: AsyncMock) -> None:
        """select_due is read-only; the lock-holding path is claim_due_and_advance."""
        repo = AutomationRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.select_due(datetime(2026, 5, 27, 9, 0, tzinfo=UTC))
        sql = mock_db.execute.call_args.args[0]
        assert "FOR UPDATE" not in sql


class TestAdvanceNextRunAt:
    async def test_updates_only_named_row(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        next_at = datetime(2026, 5, 28, 9, 0, tzinfo=UTC)
        await repo.advance_next_run_at("auto-1", next_at)
        sql, args = mock_db.execute.call_args.args
        assert "UPDATE automations" in sql
        assert "next_run_at = %s WHERE id = %s" in sql
        assert args == (next_at, "auto-1")


class TestSoftDelete:
    async def test_stamps_deleted_at(self, mock_db: AsyncMock) -> None:
        repo = AutomationRepository(mock_db)
        await repo.soft_delete("auto-1")
        sql, args = mock_db.execute.call_args.args
        assert "UPDATE automations" in sql
        assert "deleted_at = CURRENT_TIMESTAMP" in sql
        assert args == ("auto-1",)


class TestDecodeRow:
    def test_passes_through_non_json_columns(self) -> None:
        row = {"id": "x", "name": "y"}
        assert _decode_row(row) == row

    def test_decodes_string_json_columns(self) -> None:
        row = {"inputs": json.dumps({"repos": ["a/b"]}), "id": "x"}
        decoded = _decode_row(row)
        assert decoded["inputs"] == {"repos": ["a/b"]}

    def test_leaves_dict_columns_alone(self) -> None:
        row = {"inputs": {"already": "decoded"}, "id": "x"}
        assert _decode_row(row)["inputs"] == {"already": "decoded"}

    def test_tolerates_malformed_json(self) -> None:
        row = {"inputs": "not valid json {", "id": "x"}
        # contextlib.suppress swallows the JSONDecodeError → original kept.
        assert _decode_row(row)["inputs"] == "not valid json {"
