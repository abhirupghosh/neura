"""Unit tests for :class:`AutomationRunRepository`."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from neura.db.repositories.automation_run_repo import AutomationRunRepository


@pytest.fixture
def mock_db() -> AsyncMock:
    db = AsyncMock()
    db.execute = AsyncMock(return_value=[])
    db.pool = AsyncMock()
    db.dialect = "postgres"
    return db


def _make_run_row(**overrides) -> dict:
    base = {
        "id": "run-1",
        "automation_id": "auto-1",
        "parent_run_id": None,
        "fan_out_key": "",
        "scheduled_for": datetime(2026, 5, 27, 9, 0, tzinfo=UTC),
        "started_at": None,
        "finished_at": None,
        "status": "queued",
        "chat_id": None,
        "langfuse_trace_id": None,
        "inputs_resolved": {"repos": ["a/b"]},
        "fan_out_context": None,
        "cost_usd": Decimal("0"),
        "tokens_in": 0,
        "tokens_out": 0,
        "error": None,
    }
    base.update(overrides)
    return base


class TestCreate:
    async def test_returns_row_on_first_insert(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        mock_db.execute.return_value = [_make_run_row()]
        row = await repo.create(
            automation_id="auto-1",
            scheduled_for=datetime(2026, 5, 27, 9, 0, tzinfo=UTC),
        )
        assert row is not None
        assert row["id"] == "run-1"
        sql = mock_db.execute.call_args.args[0]
        assert "INSERT INTO automation_runs" in sql
        assert "ON CONFLICT" in sql
        assert "DO NOTHING" in sql
        assert "RETURNING *" in sql

    async def test_returns_none_on_conflict(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        # ON CONFLICT DO NOTHING → no row returned by RETURNING.
        mock_db.execute.return_value = []
        row = await repo.create(
            automation_id="auto-1",
            scheduled_for=datetime(2026, 5, 27, 9, 0, tzinfo=UTC),
        )
        assert row is None

    async def test_fan_out_key_defaults_to_empty_string(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        mock_db.execute.return_value = [_make_run_row()]
        await repo.create(
            automation_id="auto-1",
            scheduled_for=datetime(2026, 5, 27, 9, 0, tzinfo=UTC),
        )
        args = mock_db.execute.call_args.args[1]
        assert "" in args  # empty string for the leaf fan_out_key

    async def test_passes_parent_and_context(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        mock_db.execute.return_value = [_make_run_row()]
        await repo.create(
            automation_id="auto-1",
            scheduled_for=datetime(2026, 5, 27, 9, 0, tzinfo=UTC),
            parent_run_id="parent-run",
            fan_out_key="person-1",
            fan_out_context={"person_id": "person-1"},
            inputs_resolved={"x": 1},
        )
        args = mock_db.execute.call_args.args[1]
        assert "parent-run" in args
        assert "person-1" in args
        # Both JSON args are serialised.
        json_strs = [a for a in args if isinstance(a, str) and a.startswith("{")]
        assert any("person_id" in a for a in json_strs)
        assert any('"x"' in a for a in json_strs)


class TestGet:
    async def test_returns_decoded_row(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        mock_db.execute.return_value = [_make_run_row()]
        row = await repo.get("run-1")
        assert row is not None
        assert row["id"] == "run-1"

    async def test_returns_none_when_missing(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        mock_db.execute.return_value = []
        assert await repo.get("nope") is None

    async def test_decodes_json_string_columns(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        mock_db.execute.return_value = [_make_run_row(error=json.dumps({"type": "x"}))]
        row = await repo.get("run-1")
        assert row["error"] == {"type": "x"}


class TestListForAutomation:
    async def test_orders_reverse_chronological(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        mock_db.execute.return_value = [_make_run_row()]
        await repo.list_for_automation("auto-1", limit=10)
        sql = mock_db.execute.call_args.args[0]
        assert "ORDER BY scheduled_for DESC" in sql
        assert "LIMIT" in sql

    async def test_passes_args(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_for_automation("auto-99", limit=25)
        args = mock_db.execute.call_args.args[1]
        assert args == ("auto-99", 25)


class TestListRecentActivity:
    async def test_selects_lifecycle_metadata_only(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        mock_db.execute.return_value = [
            _make_run_row(
                automation_name="Daily source refresh",
                kind="notion_daily_digest",
                scope="org",
            )
        ]

        rows = await repo.list_recent_activity(owner_user_id="user-1", limit=10)

        assert rows[0]["automation_name"] == "Daily source refresh"
        sql, args = mock_db.execute.call_args.args
        assert "JOIN automations" in sql
        assert "a.scope = 'org'" in sql
        assert "a.owner_user_id = %s" in sql
        assert "ORDER BY" in sql
        assert args == ("user-1", 10)
        forbidden_columns = (
            "inputs_resolved",
            "fan_out_context",
            "error",
            "langfuse_trace_id",
            "model_config",
            "tool_grants",
            "cost_usd",
            "tokens_in",
            "tokens_out",
        )
        for column in forbidden_columns:
            assert column not in sql

    async def test_without_owner_returns_org_activity_only(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        mock_db.execute.return_value = []

        rows = await repo.list_recent_activity(limit=5)

        assert rows == []
        sql, args = mock_db.execute.call_args.args
        assert "WHERE a.scope = 'org'" in sql
        assert "a.owner_user_id" not in sql
        assert args == (5,)

    async def test_limit_zero_short_circuits(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)

        assert await repo.list_recent_activity(limit=0) == []
        mock_db.execute.assert_not_called()


class TestUpdateStatus:
    async def test_minimal_status_only(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        await repo.update_status("run-1", status="running")
        sql, args = mock_db.execute.call_args.args
        assert "UPDATE automation_runs" in sql
        assert "status = %s" in sql
        # Only the status update + WHERE binding (so only 2 args).
        assert args == ("running", "run-1")

    async def test_writes_started_finished_separately(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        started = datetime(2026, 5, 27, 9, 0, tzinfo=UTC)
        finished = datetime(2026, 5, 27, 9, 5, tzinfo=UTC)
        await repo.update_status(
            "run-1",
            status="succeeded",
            started_at=started,
            finished_at=finished,
        )
        sql, args = mock_db.execute.call_args.args
        assert "started_at = %s" in sql
        assert "finished_at = %s" in sql
        assert started in args
        assert finished in args

    async def test_writes_cost_tokens_trace_chat(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        await repo.update_status(
            "run-1",
            status="succeeded",
            cost_usd=Decimal("0.123456"),
            tokens_in=100,
            tokens_out=50,
            langfuse_trace_id="trace-abc",
            chat_id=42,
        )
        sql, args = mock_db.execute.call_args.args
        assert "cost_usd = %s" in sql
        assert "tokens_in = %s" in sql
        assert "tokens_out = %s" in sql
        assert "langfuse_trace_id = %s" in sql
        assert "chat_id = %s" in sql
        assert Decimal("0.123456") in args
        assert 100 in args
        assert 50 in args
        assert "trace-abc" in args
        assert 42 in args

    async def test_encodes_error_as_json(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        await repo.update_status(
            "run-1",
            status="failed",
            error={"type": "kind_exception", "detail": "boom"},
        )
        args = mock_db.execute.call_args.args[1]
        json_args = [a for a in args if isinstance(a, str) and "kind_exception" in a]
        assert json_args, "error must be serialised as JSON"

    async def test_skips_columns_set_to_none(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        await repo.update_status("run-1", status="running")
        sql = mock_db.execute.call_args.args[0]
        # None-valued kwargs should NOT add a SET clause.
        assert "started_at" not in sql
        assert "finished_at" not in sql
        assert "error" not in sql


class TestLinkChat:
    async def test_sets_chat_id(self, mock_db: AsyncMock) -> None:
        repo = AutomationRunRepository(mock_db)
        await repo.link_chat("run-1", 42)
        sql, args = mock_db.execute.call_args.args
        assert "UPDATE automation_runs" in sql
        assert "chat_id = %s" in sql
        assert args == (42, "run-1")
