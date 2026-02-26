"""Tests for TaskBoard."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from runners.agents.comms.taskboard import TaskBoard, TaskItem, _agent_tasks_key, _task_key


class TestTaskItem:
    def test_defaults(self) -> None:
        t = TaskItem(title="Do thing")
        assert t.id
        assert t.title == "Do thing"
        assert t.status == "pending"
        assert t.result is None
        assert t.assigned_to == ""
        assert t.created_at is not None
        assert t.updated_at is not None

    def test_roundtrip_json(self) -> None:
        t = TaskItem(title="Do thing", description="details", assigned_to="agent-a")
        raw = t.model_dump_json()
        restored = TaskItem.model_validate_json(raw)
        assert restored.id == t.id
        assert restored.title == t.title
        assert restored.assigned_to == t.assigned_to


class TestTaskBoard:
    @pytest.fixture
    def redis(self) -> AsyncMock:
        return AsyncMock()

    @pytest.fixture
    def board(self, redis: AsyncMock) -> TaskBoard:
        return TaskBoard(redis)

    async def test_create_task_stores_and_returns_id(
        self, board: TaskBoard, redis: AsyncMock
    ) -> None:
        task_id = await board.create_task(
            "Review PR", description="Check code", assigned_to="reviewer"
        )
        assert isinstance(task_id, str)
        assert len(task_id) == 32
        redis.hset.assert_awaited_once()
        redis.sadd.assert_awaited_once_with(_agent_tasks_key("reviewer"), task_id)

    async def test_create_task_no_assignment_skips_sadd(
        self, board: TaskBoard, redis: AsyncMock
    ) -> None:
        await board.create_task("Unassigned task")
        redis.sadd.assert_not_awaited()

    async def test_get_task(self, board: TaskBoard, redis: AsyncMock) -> None:
        task = TaskItem(title="Test task", assigned_to="agent-a")
        redis.hget.return_value = task.model_dump_json().encode()

        result = await board.get_task(task.id)
        assert result.title == "Test task"
        assert result.id == task.id
        redis.hget.assert_awaited_once_with(_task_key(task.id), "data")

    async def test_get_task_not_found(self, board: TaskBoard, redis: AsyncMock) -> None:
        redis.hget.return_value = None
        with pytest.raises(KeyError, match="not found"):
            await board.get_task("nonexistent")

    async def test_update_task_status(self, board: TaskBoard, redis: AsyncMock) -> None:
        task = TaskItem(title="T", status="pending")
        redis.hget.return_value = task.model_dump_json().encode()

        await board.update_task(task.id, status="complete", result="done")
        assert redis.hset.await_count == 1
        call_kwargs = redis.hset.call_args
        stored = TaskItem.model_validate_json(call_kwargs[1]["mapping"]["data"])
        assert stored.status == "complete"
        assert stored.result == "done"

    async def test_update_task_not_found(self, board: TaskBoard, redis: AsyncMock) -> None:
        redis.hget.return_value = None
        with pytest.raises(KeyError):
            await board.update_task("missing", status="done")

    async def test_get_tasks_for_agent(self, board: TaskBoard, redis: AsyncMock) -> None:
        t1 = TaskItem(title="Task 1", assigned_to="agent-a")
        t2 = TaskItem(title="Task 2", assigned_to="agent-a")
        redis.smembers.return_value = {t1.id, t2.id}
        redis.hget.side_effect = [
            t1.model_dump_json().encode(),
            t2.model_dump_json().encode(),
        ]

        tasks = await board.get_tasks_for_agent("agent-a")
        assert len(tasks) == 2
        titles = {t.title for t in tasks}
        assert titles == {"Task 1", "Task 2"}

    async def test_get_tasks_for_agent_skips_missing(
        self, board: TaskBoard, redis: AsyncMock
    ) -> None:
        redis.smembers.return_value = {"id1", "id2"}
        redis.hget.side_effect = [None, TaskItem(title="Only one").model_dump_json().encode()]

        tasks = await board.get_tasks_for_agent("agent-a")
        assert len(tasks) == 1
        assert tasks[0].title == "Only one"
