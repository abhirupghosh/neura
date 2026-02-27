"""Tests for SessionManager (NEURA-284)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.agents.providers.base import CodingTask, SessionHandle, SessionStatus
from neura.agents.session_manager import SessionManager


@pytest.fixture
def mock_provider() -> AsyncMock:
    provider = AsyncMock()
    provider.name = "claude-sdk"
    return provider


@pytest.fixture
def mock_session_repo() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def mock_redis() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def task() -> CodingTask:
    return CodingTask(task_id="t-1", title="Fix bug", repo_owner="org", repo_name="repo")


class TestCreateSession:
    async def test_returns_handle(self, mock_provider: AsyncMock, task: CodingTask) -> None:
        handle = SessionHandle(
            session_id="t-1",
            provider="claude-sdk",
            status=SessionStatus.COMPLETED,
        )
        mock_provider.start_session.return_value = handle
        mgr = SessionManager()
        result = await mgr.create_session(mock_provider, task, "/tmp")
        assert result.session_id == "t-1"
        mock_provider.start_session.assert_called_once()

    async def test_persists_to_db(
        self, mock_provider: AsyncMock, mock_session_repo: AsyncMock, task: CodingTask
    ) -> None:
        handle = SessionHandle(
            session_id="t-1",
            provider="claude-sdk",
            status=SessionStatus.COMPLETED,
        )
        mock_provider.start_session.return_value = handle
        mgr = SessionManager(session_repo=mock_session_repo)
        await mgr.create_session(mock_provider, task, "/tmp")
        mock_session_repo.create.assert_called_once()

    async def test_caches_in_redis(
        self, mock_provider: AsyncMock, mock_redis: AsyncMock, task: CodingTask
    ) -> None:
        handle = SessionHandle(
            session_id="t-1",
            provider="claude-sdk",
            status=SessionStatus.COMPLETED,
        )
        mock_provider.start_session.return_value = handle
        mgr = SessionManager(redis=mock_redis)
        await mgr.create_session(mock_provider, task, "/tmp")
        mock_redis.set.assert_called_once()


class TestResumeSession:
    async def test_calls_followup(self, mock_provider: AsyncMock) -> None:
        handle = SessionHandle(
            session_id="t-1",
            provider="claude-sdk",
            status=SessionStatus.RUNNING,
        )
        mock_provider.send_followup.return_value = handle
        mgr = SessionManager()
        result = await mgr.resume_session(mock_provider, handle, "fix tests too")
        mock_provider.send_followup.assert_called_once_with(handle, "fix tests too")
        assert result.session_id == "t-1"


class TestFindSessionForPR:
    async def test_finds_in_memory(self, mock_provider: AsyncMock, task: CodingTask) -> None:
        handle = SessionHandle(session_id="t-1", provider="claude-sdk", metadata={"pr_number": 42})
        mock_provider.start_session.return_value = handle
        mgr = SessionManager()
        await mgr.create_session(mock_provider, task, "/tmp")
        found = await mgr.find_session_for_pr("org", "repo", 42)
        assert found is not None
        assert found.session_id == "t-1"

    async def test_returns_none_when_not_found(self) -> None:
        mgr = SessionManager()
        found = await mgr.find_session_for_pr("org", "repo", 999)
        assert found is None

    async def test_finds_in_db(self, mock_session_repo: AsyncMock) -> None:
        mock_session_repo.list_by_pr.return_value = [
            {
                "id": "s-db",
                "provider": "codex",
                "status": "completed",
                "worktree_path": "/tmp",
                "branch_name": "fix",
            }
        ]
        mgr = SessionManager(session_repo=mock_session_repo)
        found = await mgr.find_session_for_pr("org", "repo", 42)
        assert found is not None
        assert found.session_id == "s-db"


class TestGetActiveSessions:
    async def test_empty_initially(self) -> None:
        mgr = SessionManager()
        assert mgr.get_active_sessions() == []

    async def test_tracks_created_sessions(
        self,
        mock_provider: AsyncMock,
        task: CodingTask,
    ) -> None:
        handle = SessionHandle(session_id="t-1", provider="claude-sdk")
        mock_provider.start_session.return_value = handle
        mgr = SessionManager()
        await mgr.create_session(mock_provider, task, "/tmp")
        sessions = mgr.get_active_sessions()
        assert len(sessions) == 1
        assert sessions[0].session_id == "t-1"
