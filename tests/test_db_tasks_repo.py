"""Tests for TaskRepository with mocked DatabasePool (NEURA-272)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.db.repositories.tasks import TaskRepository


@pytest.fixture
def mock_db() -> AsyncMock:
    """Mock DatabasePool that returns empty results by default."""
    db = AsyncMock()
    db.execute = AsyncMock(return_value=[])
    return db


@pytest.fixture
def repo(mock_db: AsyncMock) -> TaskRepository:
    """Return a TaskRepository with a mocked database pool."""
    return TaskRepository(db=mock_db)


class TestTaskRepositoryCreate:
    async def test_create_executes_insert(self, repo: TaskRepository, mock_db: AsyncMock) -> None:
        """create() executes an INSERT statement."""
        await repo.create("task-001", status="pending")
        mock_db.execute.assert_awaited_once()
        sql, args = mock_db.execute.call_args[0]
        assert "INSERT INTO tasks" in sql
        assert "task-001" in args

    async def test_create_returns_dict_with_id(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """create() returns a dict containing the task id."""
        result = await repo.create("task-002", status="pending")
        assert result["id"] == "task-002"
        assert result["status"] == "pending"

    async def test_create_includes_kwargs_in_columns(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """create() includes all kwargs as columns."""
        await repo.create(
            "task-003",
            status="pending",
            repo_owner="acme",
            repo_name="myapp",
            priority=1,
        )
        sql, _ = mock_db.execute.call_args[0]
        assert "repo_owner" in sql
        assert "repo_name" in sql
        assert "priority" in sql

    async def test_create_with_no_extra_kwargs(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """create() works with just a task id and no extra kwargs."""
        result = await repo.create("task-minimal")
        assert result["id"] == "task-minimal"


class TestTaskRepositoryGet:
    async def test_get_returns_row_when_found(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """get() returns the first matching row."""
        row = {"id": "task-001", "status": "pending"}
        mock_db.execute.return_value = [row]
        result = await repo.get("task-001")
        assert result == row

    async def test_get_returns_none_when_not_found(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """get() returns None when no task is found."""
        mock_db.execute.return_value = []
        result = await repo.get("nonexistent")
        assert result is None

    async def test_get_queries_by_id(self, repo: TaskRepository, mock_db: AsyncMock) -> None:
        """get() passes the task id as query argument."""
        mock_db.execute.return_value = []
        await repo.get("task-xyz")
        sql, args = mock_db.execute.call_args[0]
        assert "WHERE id = %s" in sql
        assert "task-xyz" in args


class TestTaskRepositoryUpdateStatus:
    async def test_update_status_executes_update(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """update_status() executes an UPDATE statement."""
        await repo.update_status("task-001", "completed")
        mock_db.execute.assert_awaited_once()
        sql, args = mock_db.execute.call_args[0]
        assert "UPDATE tasks" in sql
        assert "SET status = %s" in sql
        assert "completed" in args
        assert "task-001" in args

    async def test_update_status_passes_correct_arg_order(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """update_status() passes status before task_id in args."""
        await repo.update_status("task-999", "failed")
        _, args = mock_db.execute.call_args[0]
        assert args[0] == "failed"
        assert args[1] == "task-999"


class TestTaskRepositoryListByRepo:
    async def test_list_by_repo_returns_rows(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """list_by_repo() returns matching task rows."""
        rows = [{"id": "t1"}, {"id": "t2"}]
        mock_db.execute.return_value = rows
        result = await repo.list_by_repo("acme", "myapp")
        assert result == rows

    async def test_list_by_repo_queries_correct_fields(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """list_by_repo() passes repo_owner and repo_name as args."""
        mock_db.execute.return_value = []
        await repo.list_by_repo("acme", "myapp")
        sql, args = mock_db.execute.call_args[0]
        assert "repo_owner = %s" in sql
        assert "repo_name = %s" in sql
        assert "acme" in args
        assert "myapp" in args

    async def test_list_by_repo_orders_desc(self, repo: TaskRepository, mock_db: AsyncMock) -> None:
        """list_by_repo() orders results by created_at DESC."""
        mock_db.execute.return_value = []
        await repo.list_by_repo("owner", "repo")
        sql, _ = mock_db.execute.call_args[0]
        assert "ORDER BY created_at DESC" in sql

    async def test_list_by_repo_returns_empty_when_none(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """list_by_repo() returns empty list when no tasks found."""
        mock_db.execute.return_value = []
        result = await repo.list_by_repo("nobody", "nothing")
        assert result == []


class TestTaskRepositoryListPending:
    async def test_list_pending_returns_pending_tasks(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """list_pending() returns tasks with 'pending' status."""
        rows = [{"id": "t1", "status": "pending"}]
        mock_db.execute.return_value = rows
        result = await repo.list_pending()
        assert result == rows

    async def test_list_pending_filters_by_status(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """list_pending() queries WHERE status = 'pending'."""
        mock_db.execute.return_value = []
        await repo.list_pending()
        sql = mock_db.execute.call_args[0][0]
        assert "status = 'pending'" in sql

    async def test_list_pending_orders_by_priority_and_created_at(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """list_pending() orders by priority ASC then created_at ASC."""
        mock_db.execute.return_value = []
        await repo.list_pending()
        sql = mock_db.execute.call_args[0][0]
        assert "priority ASC" in sql
        assert "created_at ASC" in sql

    async def test_list_pending_returns_empty_when_none(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """list_pending() returns empty list when no pending tasks."""
        mock_db.execute.return_value = []
        result = await repo.list_pending()
        assert result == []


class TestTaskRepositoryProjectSummaries:
    async def test_list_summaries_by_project_projects_card_columns(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """summary list selects card fields instead of full task rows."""
        mock_db.execute.side_effect = [
            [{"c": 1}],
            [{"id": "t-1", "title": "Task", "labels_json": "[]"}],
        ]
        rows, total = await repo.list_summaries_by_project(
            "p-1",
            status="pending",
            page=2,
            per_page=25,
        )
        assert total == 1
        assert rows == [{"id": "t-1", "title": "Task", "labels_json": "[]"}]
        list_sql, list_args = mock_db.execute.call_args_list[1].args
        assert "SELECT *" not in list_sql
        assert "id, title, description, status, assignee, updated_at" in list_sql
        assert "project_id = %s" in list_sql
        assert "status = %s" in list_sql
        assert list_args == ("p-1", "pending", 25, 25)

    async def test_list_summaries_by_project_accepts_exact_offset(
        self, repo: TaskRepository, mock_db: AsyncMock
    ) -> None:
        """summary cursor callers can use an arbitrary offset token."""
        mock_db.execute.side_effect = [
            [{"c": 10}],
            [{"id": "t-4", "title": "Task", "labels_json": "[]"}],
        ]
        rows, total = await repo.list_summaries_by_project(
            "p-1",
            status="pending",
            page=2,
            per_page=2,
            offset=3,
        )
        assert total == 10
        assert rows == [{"id": "t-4", "title": "Task", "labels_json": "[]"}]
        _list_sql, list_args = mock_db.execute.call_args_list[1].args
        assert list_args == ("p-1", "pending", 2, 3)
