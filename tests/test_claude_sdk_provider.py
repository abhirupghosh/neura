"""Tests for ClaudeSDKProvider — ClaudeCLIAgent is mocked throughout."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from neura.agents.base import AgentResult
from neura.agents.providers.base import (
    CodingTask,
    SessionHandle,
    SessionStatus,
)
from neura.agents.providers.claude_sdk_provider import ClaudeSDKProvider


def _make_task(
    task_id: str = "t-1",
    title: str = "Fix bug",
    description: str = "Fix the login bug",
    repo_owner: str = "org",
    repo_name: str = "repo",
) -> CodingTask:
    return CodingTask(
        task_id=task_id,
        title=title,
        description=description,
        repo_owner=repo_owner,
        repo_name=repo_name,
    )


def _make_success_result(output: str = "done") -> AgentResult:
    return AgentResult(
        output=output,
        exit_code=0,
        duration_seconds=0.1,
        backend="claude-cli",
    )


def _make_error_result(error: str = "something went wrong") -> AgentResult:
    return AgentResult(
        output="",
        exit_code=-1,
        duration_seconds=0.1,
        backend="claude-cli",
        error=error,
    )


@pytest.fixture
def mock_backend() -> AsyncMock:
    backend = AsyncMock()
    backend.name = "claude-cli"
    backend.run = AsyncMock(return_value=_make_success_result())
    backend.stop = AsyncMock()
    return backend


@pytest.fixture
def provider() -> ClaudeSDKProvider:
    return ClaudeSDKProvider(api_key="test-key", model="test-model")


class TestClaudeSDKProviderName:
    def test_name_property(self, provider: ClaudeSDKProvider) -> None:
        assert provider.name == "claude-sdk"


class TestClaudeSDKProviderStartSession:
    async def test_start_session_returns_handle(
        self, provider: ClaudeSDKProvider, mock_backend: AsyncMock
    ) -> None:
        with patch(
            "neura.agents.claude_cli.ClaudeCLIAgent",
            return_value=mock_backend,
        ):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        assert isinstance(handle, SessionHandle)
        assert handle.provider == "claude-sdk"
        assert handle.session_id == "t-1"

    async def test_start_session_calls_backend_run(
        self, provider: ClaudeSDKProvider, mock_backend: AsyncMock
    ) -> None:
        with patch(
            "neura.agents.claude_cli.ClaudeCLIAgent",
            return_value=mock_backend,
        ):
            await provider.start_session(
                _make_task(title="Add feature", description="Add dark mode"),
                "/tmp/work",
            )

        mock_backend.run.assert_called_once()
        call_kwargs = mock_backend.run.call_args
        prompt = (
            call_kwargs.kwargs.get("prompt")
            or call_kwargs[0][0]
        )
        assert "Add feature" in prompt
        assert "Add dark mode" in prompt

    async def test_start_session_completed_on_success(
        self, provider: ClaudeSDKProvider, mock_backend: AsyncMock
    ) -> None:
        mock_backend.run.return_value = _make_success_result("PR created")
        with patch(
            "neura.agents.claude_cli.ClaudeCLIAgent",
            return_value=mock_backend,
        ):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        assert handle.status == SessionStatus.COMPLETED

    async def test_start_session_failed_on_error(
        self, provider: ClaudeSDKProvider, mock_backend: AsyncMock
    ) -> None:
        mock_backend.run.return_value = _make_error_result("API timeout")
        with patch(
            "neura.agents.claude_cli.ClaudeCLIAgent",
            return_value=mock_backend,
        ):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        assert handle.status == SessionStatus.FAILED

    async def test_start_session_stores_worktree_path(
        self, provider: ClaudeSDKProvider, mock_backend: AsyncMock
    ) -> None:
        with patch(
            "neura.agents.claude_cli.ClaudeCLIAgent",
            return_value=mock_backend,
        ):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        assert handle.worktree_path == "/tmp/work"

    async def test_start_session_unique_ids_for_different_tasks(
        self, provider: ClaudeSDKProvider, mock_backend: AsyncMock
    ) -> None:
        with patch(
            "neura.agents.claude_cli.ClaudeCLIAgent",
            return_value=mock_backend,
        ):
            h1 = await provider.start_session(_make_task(task_id="t-1"), "/tmp/work")
            h2 = await provider.start_session(_make_task(task_id="t-2"), "/tmp/work")

        assert h1.session_id != h2.session_id

    async def test_start_session_passes_model(
        self, mock_backend: AsyncMock
    ) -> None:
        provider = ClaudeSDKProvider(model="my-model")
        with patch(
            "neura.agents.claude_cli.ClaudeCLIAgent",
            return_value=mock_backend,
        ):
            await provider.start_session(_make_task(), "/tmp/work")

        call_kwargs = mock_backend.run.call_args
        assert call_kwargs.kwargs.get("model") == "my-model"


class TestClaudeSDKProviderSendFollowup:
    async def test_send_followup_calls_backend_run(
        self, provider: ClaudeSDKProvider, mock_backend: AsyncMock
    ) -> None:
        with patch(
            "neura.agents.claude_cli.ClaudeCLIAgent",
            return_value=mock_backend,
        ):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        mock_backend.run.reset_mock()
        await provider.send_followup(handle, "Add tests")

        mock_backend.run.assert_called_once()
        call_kwargs = mock_backend.run.call_args
        prompt = call_kwargs.kwargs.get("prompt") or call_kwargs[0][0]
        assert prompt == "Add tests"

    async def test_send_followup_completed_on_success(
        self, provider: ClaudeSDKProvider, mock_backend: AsyncMock
    ) -> None:
        with patch(
            "neura.agents.claude_cli.ClaudeCLIAgent",
            return_value=mock_backend,
        ):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        mock_backend.run.return_value = _make_success_result()
        await provider.send_followup(handle, "More work")
        assert handle.status == SessionStatus.COMPLETED

    async def test_send_followup_failed_on_error(
        self, provider: ClaudeSDKProvider, mock_backend: AsyncMock
    ) -> None:
        with patch(
            "neura.agents.claude_cli.ClaudeCLIAgent",
            return_value=mock_backend,
        ):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        mock_backend.run.return_value = _make_error_result("network error")
        await provider.send_followup(handle, "More work")
        assert handle.status == SessionStatus.FAILED

    async def test_send_followup_raises_for_unknown_session(
        self, provider: ClaudeSDKProvider
    ) -> None:
        from neura.errors import ProviderError

        handle = SessionHandle(session_id="unknown", provider="claude-sdk")
        with pytest.raises(ProviderError):
            await provider.send_followup(handle, "message")


class TestClaudeSDKProviderStop:
    async def test_stop_calls_backend_stop(
        self, provider: ClaudeSDKProvider, mock_backend: AsyncMock
    ) -> None:
        with patch(
            "neura.agents.claude_cli.ClaudeCLIAgent",
            return_value=mock_backend,
        ):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        await provider.stop(handle)
        mock_backend.stop.assert_called_once()

    async def test_stop_sets_handle_status_stopped(
        self, provider: ClaudeSDKProvider, mock_backend: AsyncMock
    ) -> None:
        with patch(
            "neura.agents.claude_cli.ClaudeCLIAgent",
            return_value=mock_backend,
        ):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        await provider.stop(handle)
        assert handle.status == SessionStatus.STOPPED

    async def test_stop_removes_session(
        self, provider: ClaudeSDKProvider, mock_backend: AsyncMock
    ) -> None:
        with patch(
            "neura.agents.claude_cli.ClaudeCLIAgent",
            return_value=mock_backend,
        ):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        await provider.stop(handle)
        assert handle.session_id not in provider._sessions


class TestClaudeSDKProviderGetStatus:
    async def test_get_status_returns_handle_status(
        self, provider: ClaudeSDKProvider
    ) -> None:
        handle = SessionHandle(
            session_id="s-1", provider="claude-sdk", status=SessionStatus.RUNNING
        )
        status = await provider.get_status(handle)
        assert status == SessionStatus.RUNNING

    async def test_get_status_pending(self, provider: ClaudeSDKProvider) -> None:
        handle = SessionHandle(session_id="s-1", provider="claude-sdk")
        status = await provider.get_status(handle)
        assert status == SessionStatus.PENDING

    async def test_get_status_completed(self, provider: ClaudeSDKProvider) -> None:
        handle = SessionHandle(
            session_id="s-1", provider="claude-sdk", status=SessionStatus.COMPLETED
        )
        status = await provider.get_status(handle)
        assert status == SessionStatus.COMPLETED
