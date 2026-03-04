"""Shared task tracking for agent collaboration."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field
from redis.asyncio import Redis


class TaskItem(BaseModel):
    """A collaborative task tracked on the board."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    title: str
    description: str = ""
    assigned_to: str = ""
    status: str = "pending"
    result: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


def _task_key(task_id: str) -> str:
    from neura.redis_keys import taskboard_task_key

    return taskboard_task_key(task_id)


def _agent_tasks_key(agent_name: str) -> str:
    from neura.redis_keys import taskboard_agent_key

    return taskboard_agent_key(agent_name)


class TaskBoard:
    """Redis-backed shared task board for agent collaboration.

    Uses Redis hashes for task storage and sets for per-agent task indices.
    """

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def create_task(
        self,
        title: str,
        description: str = "",
        assigned_to: str = "",
    ) -> str:
        """Create a new task on the board.

        Args:
            title: Short task title.
            description: Detailed description.
            assigned_to: Agent name to assign the task to.

        Returns:
            The generated task ID.
        """
        task = TaskItem(title=title, description=description, assigned_to=assigned_to)
        await self._redis.hset(_task_key(task.id), mapping={"data": task.model_dump_json()})
        if assigned_to:
            await self._redis.sadd(_agent_tasks_key(assigned_to), task.id)
        return task.id

    async def update_task(
        self,
        task_id: str,
        *,
        status: str | None = None,
        result: str | None = None,
    ) -> None:
        """Update a task's status and/or result.

        Args:
            task_id: ID of the task to update.
            status: New status value.
            result: Result string to attach.

        Raises:
            KeyError: If the task does not exist.
        """
        task = await self.get_task(task_id)
        if status is not None:
            task.status = status
        if result is not None:
            task.result = result
        task.updated_at = datetime.now(UTC)
        await self._redis.hset(_task_key(task_id), mapping={"data": task.model_dump_json()})

    async def get_task(self, task_id: str) -> TaskItem:
        """Get a task by its ID.

        Args:
            task_id: The task ID.

        Returns:
            The TaskItem.

        Raises:
            KeyError: If the task does not exist.
        """
        raw = await self._redis.hget(_task_key(task_id), "data")
        if raw is None:
            raise KeyError(f"Task '{task_id}' not found")
        return TaskItem.model_validate_json(raw)

    async def get_tasks_for_agent(self, agent_name: str) -> list[TaskItem]:
        """Get all tasks assigned to a specific agent.

        Args:
            agent_name: The agent name.

        Returns:
            List of TaskItem instances assigned to the agent.
        """
        task_ids = await self._redis.smembers(_agent_tasks_key(agent_name))
        tasks: list[TaskItem] = []
        for task_id in task_ids:
            try:
                tid = task_id if isinstance(task_id, str) else task_id.decode()
                task = await self.get_task(tid)
                tasks.append(task)
            except KeyError:
                continue
        return tasks
