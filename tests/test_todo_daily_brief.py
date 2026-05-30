"""Tests for :class:`TodoDailyBrief` (project 016 to-do brief automation kind).

The kind reads the owner's to-dos through the owner-scoped
:class:`~neura.db.repositories.todo_repo.TodoRepository`. These tests inject a
fake repo via ``RunContext.db_pool`` (the kind honours any object exposing
``list_todos`` directly) so the fixture to-dos map to deterministic Brief
blocks without a live Postgres pool. ``respx`` is imported per the component
contract; the kind's data path is the DB repo, so there is no outbound HTTP to
intercept and the deterministic surface is the fake repo.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
import respx  # noqa: F401 - contract: respx available for the deterministic harness
from pydantic import ValidationError

from neura.automations.base import ModelConfig, ToolGrants
from neura.automations.kinds.todo_daily_brief import (
    TODO_MCP_SERVER,
    TodoBriefSummaryBlock,
    TodoCapturedTodayBlock,
    TodoDailyBrief,
    TodoDailyBriefInputs,
    TodoOpenListBlock,
    TodoOverdueBlock,
)
from neura.automations.observability import AutomationTraceHandle, AutomationTraceTags
from neura.automations.types import RunContext

# Side-effect import: rebuilds RunContext forward refs so it can be
# instantiated in tests. Must precede RunContext construction.
from tests._automation_helpers import rebuild_run_context

OWNER = "11111111-1111-4111-8111-111111111111"
OTHER_OWNER = "22222222-2222-4222-8222-222222222222"


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class _RecordingChatHandle:
    """ChatHandle stub that records every call."""

    def __init__(self) -> None:
        self.tool_uses: list[dict[str, Any]] = []
        self.tool_results: list[dict[str, Any]] = []
        self.assistants: list[dict[str, Any]] = []
        self.briefs: list[Any] = []
        self.systems: list[str] = []

    async def write_tool_use(self, *, call_id: str, tool_name: str, arguments: dict) -> None:
        self.tool_uses.append({"call_id": call_id, "tool_name": tool_name, "arguments": arguments})

    async def write_tool_result(
        self,
        *,
        call_id: str,
        result: Any,
        error: dict[str, Any] | None = None,
    ) -> None:
        self.tool_results.append({"call_id": call_id, "result": result, "error": error})

    async def write_assistant(
        self,
        *,
        content: str,
        model: str | None = None,
        finish_reason: str | None = None,
    ) -> None:
        self.assistants.append({"content": content, "model": model, "finish_reason": finish_reason})

    async def write_structured_brief(self, *, brief: Any, model: str | None = None) -> int:
        self.briefs.append(brief)
        return 1

    async def write_system(self, *, content: str) -> None:
        self.systems.append(content)


class _NullKVStore:
    async def get(self, key: str) -> str | None:
        return None

    async def set(self, key: str, value: str, *, ttl_seconds: int | None = None) -> None:
        return None

    async def delete(self, key: str) -> None:
        return None


class _FakeTodoRepo:
    """In-memory stand-in for TodoRepository.list_todos, owner-scoped.

    Returns only rows whose ``owner_user_id`` matches the requested owner —
    so the kind's owner-scoping is exercised end-to-end, not just trusted.
    """

    def __init__(self, rows_by_owner: dict[str, list[dict[str, Any]]]) -> None:
        self._rows = rows_by_owner
        self.calls: list[str] = []

    async def list_todos(
        self,
        *,
        owner_user_id: str,
        status: str | None = None,
        include_terminal: bool = False,
    ) -> list[dict[str, Any]]:
        self.calls.append(owner_user_id)
        return [dict(r) for r in self._rows.get(owner_user_id, [])]


class _RaisingTodoRepo:
    async def list_todos(self, *, owner_user_id: str, **_: Any) -> list[dict[str, Any]]:
        raise RuntimeError("db exploded")


def _make_ctx(
    inputs: TodoDailyBriefInputs,
    *,
    owner_user_id: str | None = OWNER,
    db_pool: Any = None,
    fan_out_context: dict[str, Any] | None = None,
) -> RunContext:
    rebuild_run_context()
    tags = AutomationTraceTags(
        automation_id="auto-1",
        automation_kind="todo_daily_brief",
        kind_version=1,
        automation_run_id="run-1",
        scope="user",
        owner_user_id=owner_user_id or OWNER,
        fan_out_person_id=None,
    )
    trace = AutomationTraceHandle(tags=tags, observation=None)
    return RunContext(
        automation_id="auto-1",
        automation_run_id="run-1",
        inputs=inputs,
        model=ModelConfig(),
        tool_grants=ToolGrants(mcp_servers=[TODO_MCP_SERVER], dollar_cap=0.5),
        chat=_RecordingChatHandle(),
        state=_NullKVStore(),
        trace=trace,
        fan_out_context=fan_out_context,
        owner_user_id=owner_user_id,
        db_pool=db_pool,
    )


def _todo(
    *,
    todo_id: str,
    title: str,
    status: str = "active",
    owner_user_id: str = OWNER,
    due_at: datetime | None = None,
    due_is_inferred: bool = False,
    priority_score: Decimal | None = None,
    created_at: datetime | None = None,
) -> dict[str, Any]:
    return {
        "id": todo_id,
        "owner_user_id": owner_user_id,
        "title": title,
        "status": status,
        "due_at": due_at,
        "due_is_inferred": due_is_inferred,
        "priority_score": priority_score,
        "created_at": created_at or datetime.now(UTC),
    }


# ---------------------------------------------------------------------------
# Inputs validation
# ---------------------------------------------------------------------------


class TestTodoDailyBriefInputs:
    def test_window_non_positive_rejected(self) -> None:
        with pytest.raises(ValidationError):
            TodoDailyBriefInputs(captured_window_hours=0)

    def test_window_capped_at_one_week(self) -> None:
        assert TodoDailyBriefInputs(captured_window_hours=24 * 7).captured_window_hours == 24 * 7
        with pytest.raises(ValidationError):
            TodoDailyBriefInputs(captured_window_hours=24 * 7 + 1)

    def test_defaults(self) -> None:
        inputs = TodoDailyBriefInputs()
        assert inputs.captured_window_hours == 24
        assert inputs.include_suggested is False

    def test_inputs_schema_surfaces_fields(self) -> None:
        schema = TodoDailyBrief.inputs_schema.model_json_schema()
        assert "captured_window_hours" in schema["properties"]
        assert "include_suggested" in schema["properties"]


# ---------------------------------------------------------------------------
# Happy path: fixture to-dos -> deterministic Brief blocks
# ---------------------------------------------------------------------------


class TestTodoDailyBriefRun:
    async def test_builds_summary_and_three_lists(self) -> None:
        now = datetime.now(UTC)
        rows = {
            OWNER: [
                _todo(
                    todo_id="t-overdue",
                    title="Ship the thing",
                    due_at=now - timedelta(hours=3),
                    priority_score=Decimal("5.0"),
                    created_at=now - timedelta(days=2),
                ),
                _todo(
                    todo_id="t-fresh",
                    title="Reply to Bob",
                    due_at=now + timedelta(days=1),
                    priority_score=Decimal("2.0"),
                    created_at=now - timedelta(hours=1),
                ),
                _todo(
                    todo_id="t-nodate",
                    title="Think about Q3",
                    due_at=None,
                    priority_score=None,
                    created_at=now - timedelta(days=5),
                ),
            ]
        }
        repo = _FakeTodoRepo(rows)
        ctx = _make_ctx(TodoDailyBriefInputs(captured_window_hours=24), db_pool=repo)

        brief = await TodoDailyBrief().run(ctx)

        block_types = [type(b).__name__ for b in brief.blocks]
        assert block_types == [
            "TodoBriefSummaryBlock",
            "TodoOpenListBlock",
            "TodoOverdueBlock",
            "TodoCapturedTodayBlock",
        ]

        summary = brief.blocks[0]
        assert isinstance(summary, TodoBriefSummaryBlock)
        assert summary.open_count == 3
        assert summary.overdue_count == 1
        assert summary.captured_today_count == 1
        assert summary.window_hours == 24

        open_block = brief.blocks[1]
        assert isinstance(open_block, TodoOpenListBlock)
        assert [i.todo_id for i in open_block.items] == ["t-overdue", "t-fresh", "t-nodate"]
        # 1-based ordinals the user references in reply-to-act.
        assert [i.ordinal for i in open_block.items] == [1, 2, 3]

        overdue_block = brief.blocks[2]
        assert isinstance(overdue_block, TodoOverdueBlock)
        assert [i.todo_id for i in overdue_block.items] == ["t-overdue"]

        captured_block = brief.blocks[3]
        assert isinstance(captured_block, TodoCapturedTodayBlock)
        assert [i.todo_id for i in captured_block.items] == ["t-fresh"]

    async def test_priority_then_due_ordering_is_deterministic(self) -> None:
        rows = {
            OWNER: [
                _todo(todo_id="low", title="low", priority_score=Decimal("1.0")),
                _todo(todo_id="high", title="high", priority_score=Decimal("9.0")),
                _todo(todo_id="mid", title="mid", priority_score=Decimal("5.0")),
            ]
        }
        ctx = _make_ctx(TodoDailyBriefInputs(), db_pool=_FakeTodoRepo(rows))
        brief = await TodoDailyBrief().run(ctx)
        open_block = brief.blocks[1]
        assert [i.todo_id for i in open_block.items] == ["high", "mid", "low"]

    async def test_decimal_priority_serializes_to_float(self) -> None:
        rows = {OWNER: [_todo(todo_id="t1", title="x", priority_score=Decimal("3.5"))]}
        ctx = _make_ctx(TodoDailyBriefInputs(), db_pool=_FakeTodoRepo(rows))
        brief = await TodoDailyBrief().run(ctx)
        item = brief.blocks[1].items[0]
        assert item.priority_score == 3.5
        assert isinstance(item.priority_score, float)

    async def test_suggested_excluded_by_default(self) -> None:
        rows = {
            OWNER: [
                _todo(todo_id="active", title="active", status="active"),
                _todo(todo_id="sugg", title="suggested", status="suggested"),
            ]
        }
        ctx = _make_ctx(TodoDailyBriefInputs(), db_pool=_FakeTodoRepo(rows))
        brief = await TodoDailyBrief().run(ctx)
        ids = [i.todo_id for i in brief.blocks[1].items]
        assert ids == ["active"]
        assert brief.blocks[0].open_count == 1

    async def test_suggested_included_when_opted_in(self) -> None:
        rows = {
            OWNER: [
                _todo(todo_id="active", title="active", status="active"),
                _todo(todo_id="sugg", title="suggested", status="suggested"),
            ]
        }
        ctx = _make_ctx(TodoDailyBriefInputs(include_suggested=True), db_pool=_FakeTodoRepo(rows))
        brief = await TodoDailyBrief().run(ctx)
        ids = {i.todo_id for i in brief.blocks[1].items}
        assert ids == {"active", "sugg"}

    async def test_empty_backlog_is_all_clear(self) -> None:
        ctx = _make_ctx(TodoDailyBriefInputs(), db_pool=_FakeTodoRepo({OWNER: []}))
        brief = await TodoDailyBrief().run(ctx)
        summary = brief.blocks[0]
        assert summary.open_count == 0
        assert "all clear" in summary.headline.lower()
        assert brief.blocks[1].items == []


# ---------------------------------------------------------------------------
# Owner scoping (spec premise #5)
# ---------------------------------------------------------------------------


class TestOwnerScoping:
    async def test_reads_only_owner_rows(self) -> None:
        rows = {
            OWNER: [_todo(todo_id="mine", title="mine")],
            OTHER_OWNER: [_todo(todo_id="theirs", title="theirs", owner_user_id=OTHER_OWNER)],
        }
        repo = _FakeTodoRepo(rows)
        ctx = _make_ctx(TodoDailyBriefInputs(), owner_user_id=OWNER, db_pool=repo)
        brief = await TodoDailyBrief().run(ctx)
        ids = [i.todo_id for i in brief.blocks[1].items]
        assert ids == ["mine"]
        # The repo was queried with the resolved owner, never the other user.
        assert repo.calls == [OWNER]

    async def test_missing_owner_raises(self) -> None:
        ctx = _make_ctx(
            TodoDailyBriefInputs(), owner_user_id=None, db_pool=_FakeTodoRepo({OWNER: []})
        )
        with pytest.raises(RuntimeError, match="owner_user_id"):
            await TodoDailyBrief().run(ctx)

    async def test_fan_out_user_overrides_owner(self) -> None:
        """Org-rollout hook: a fan-out child reads the per-person user_id."""
        rows = {OTHER_OWNER: [_todo(todo_id="fanned", title="x", owner_user_id=OTHER_OWNER)]}
        repo = _FakeTodoRepo(rows)
        ctx = _make_ctx(
            TodoDailyBriefInputs(),
            owner_user_id=OWNER,
            db_pool=repo,
            fan_out_context={"user_id": OTHER_OWNER, "person_id": "p-9"},
        )
        brief = await TodoDailyBrief().run(ctx)
        assert repo.calls == [OTHER_OWNER]
        assert [i.todo_id for i in brief.blocks[1].items] == ["fanned"]


# ---------------------------------------------------------------------------
# Degraded paths
# ---------------------------------------------------------------------------


class TestDegradedPaths:
    async def test_no_db_pool_emits_single_summary(self) -> None:
        ctx = _make_ctx(TodoDailyBriefInputs(), db_pool=None)
        brief = await TodoDailyBrief().run(ctx)
        assert len(brief.blocks) == 1
        assert isinstance(brief.blocks[0], TodoBriefSummaryBlock)
        assert brief.blocks[0].open_count == 0
        chat: _RecordingChatHandle = ctx.chat  # type: ignore[assignment]
        assert any((r["error"] or {}).get("type") == "db_pool_missing" for r in chat.tool_results)

    async def test_repo_error_degrades_to_empty_brief(self) -> None:
        ctx = _make_ctx(TodoDailyBriefInputs(), db_pool=_RaisingTodoRepo())
        brief = await TodoDailyBrief().run(ctx)
        # Still a 4-block brief, just empty lists.
        assert [type(b).__name__ for b in brief.blocks] == [
            "TodoBriefSummaryBlock",
            "TodoOpenListBlock",
            "TodoOverdueBlock",
            "TodoCapturedTodayBlock",
        ]
        assert brief.blocks[0].open_count == 0
        chat: _RecordingChatHandle = ctx.chat  # type: ignore[assignment]
        assert any((r["error"] or {}).get("type") == "todo_list_failed" for r in chat.tool_results)


# ---------------------------------------------------------------------------
# Schedule tz hook + tool grants + registration
# ---------------------------------------------------------------------------


class TestScheduleAndGrants:
    def test_default_schedule_is_daily(self) -> None:
        assert TodoDailyBrief.default_schedule_cron == "9 7 * * *"

    def test_schedule_tz_prefers_owner_slack_tz(self) -> None:
        assert TodoDailyBrief._default_schedule_tz_for_owner("America/New_York") == (
            "America/New_York"
        )

    def test_schedule_tz_falls_back_to_default(self) -> None:
        assert TodoDailyBrief._default_schedule_tz_for_owner(None) == "UTC"
        assert TodoDailyBrief._default_schedule_tz_for_owner("  ") == "UTC"

    def test_grants_the_todo_mcp_server(self) -> None:
        assert TodoDailyBrief.default_tool_grants.mcp_servers == [TODO_MCP_SERVER]

    def test_kind_is_registered(self) -> None:
        from neura.automations.registry import resolve

        assert resolve("todo_daily_brief", 1) is TodoDailyBrief


class TestTruncation:
    async def test_open_list_truncates_and_flags(self) -> None:
        rows = {
            OWNER: [
                _todo(todo_id=f"t-{i}", title=f"todo {i}", priority_score=Decimal(str(60 - i)))
                for i in range(60)
            ]
        }
        ctx = _make_ctx(TodoDailyBriefInputs(), db_pool=_FakeTodoRepo(rows))
        brief = await TodoDailyBrief().run(ctx)
        open_block = brief.blocks[1]
        assert isinstance(open_block, TodoOpenListBlock)
        assert len(open_block.items) == 50
        assert open_block.truncated is True
        # Summary still reflects the true total.
        assert brief.blocks[0].open_count == 60
