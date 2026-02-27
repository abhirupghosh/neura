"""Tests for ClaudeCLIAgent — all subprocess calls are mocked."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neura.agents.base import AgentStatus
from neura.agents.claude_cli import DEFAULT_TIMEOUT_SECONDS, ClaudeCLIAgent


@pytest.fixture
def cli_agent(monkeypatch: pytest.MonkeyPatch) -> ClaudeCLIAgent:
    """Provide a ClaudeCLIAgent with a known CLI path."""
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    return ClaudeCLIAgent(cli_path="/usr/bin/claude", timeout=10)


def _make_mock_process(
    stdout: bytes = b"output", stderr: bytes = b"", returncode: int = 0
) -> AsyncMock:
    """Build a mock asyncio.subprocess.Process."""
    proc = AsyncMock()
    proc.communicate = AsyncMock(return_value=(stdout, stderr))
    proc.returncode = returncode
    proc.kill = MagicMock()
    proc.wait = AsyncMock()
    return proc


class TestClaudeCLIAgentInit:
    def test_name(self, cli_agent: ClaudeCLIAgent) -> None:
        assert cli_agent.name == "claude-cli"

    def test_default_status_is_idle(self, cli_agent: ClaudeCLIAgent) -> None:
        assert cli_agent.status == AgentStatus.IDLE

    def test_default_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        agent = ClaudeCLIAgent(cli_path="claude")
        assert agent._timeout == DEFAULT_TIMEOUT_SECONDS


class TestClaudeCLIAgentRun:
    @pytest.mark.asyncio
    async def test_successful_run(self, cli_agent: ClaudeCLIAgent, tmp_path: Path) -> None:
        mock_proc = _make_mock_process(stdout=b"response text", returncode=0)

        with patch(
            "neura.agents.claude_cli.asyncio.create_subprocess_exec", return_value=mock_proc
        ) as mock_exec:
            result = await cli_agent.run("do something", tmp_path)

        mock_exec.assert_called_once()
        call_args = mock_exec.call_args
        assert call_args[0] == ("/usr/bin/claude", "--print")
        assert call_args[1]["cwd"] == tmp_path

        assert result.output == "response text"
        assert result.exit_code == 0
        assert result.success is True
        assert result.backend == "claude-cli"
        assert result.error is None
        assert result.duration_seconds >= 0
        assert cli_agent.status == AgentStatus.COMPLETED

    @pytest.mark.asyncio
    async def test_run_passes_prompt_via_stdin(
        self, cli_agent: ClaudeCLIAgent, tmp_path: Path
    ) -> None:
        mock_proc = _make_mock_process()

        with patch(
            "neura.agents.claude_cli.asyncio.create_subprocess_exec", return_value=mock_proc
        ):
            await cli_agent.run("my prompt", tmp_path)

        mock_proc.communicate.assert_called_once_with(input=b"my prompt")

    @pytest.mark.asyncio
    async def test_run_with_model_kwarg(self, cli_agent: ClaudeCLIAgent, tmp_path: Path) -> None:
        mock_proc = _make_mock_process()

        with patch(
            "neura.agents.claude_cli.asyncio.create_subprocess_exec", return_value=mock_proc
        ) as mock_exec:
            await cli_agent.run("prompt", tmp_path, model="opus")

        call_args = mock_exec.call_args[0]
        assert "--model" in call_args
        assert "opus" in call_args

    @pytest.mark.asyncio
    async def test_nonzero_exit_code(self, cli_agent: ClaudeCLIAgent, tmp_path: Path) -> None:
        mock_proc = _make_mock_process(stdout=b"partial", stderr=b"error details", returncode=1)

        with patch(
            "neura.agents.claude_cli.asyncio.create_subprocess_exec", return_value=mock_proc
        ):
            result = await cli_agent.run("prompt", tmp_path)

        assert result.exit_code == 1
        assert result.success is False
        assert result.error == "error details"
        assert result.output == "partial"
        assert cli_agent.status == AgentStatus.FAILED

    @pytest.mark.asyncio
    async def test_nonzero_exit_no_stderr(self, cli_agent: ClaudeCLIAgent, tmp_path: Path) -> None:
        mock_proc = _make_mock_process(stdout=b"", stderr=b"", returncode=2)

        with patch(
            "neura.agents.claude_cli.asyncio.create_subprocess_exec", return_value=mock_proc
        ):
            result = await cli_agent.run("prompt", tmp_path)

        assert result.error == "Process exited with code 2"

    @pytest.mark.asyncio
    async def test_timeout_kills_process(self, cli_agent: ClaudeCLIAgent, tmp_path: Path) -> None:
        mock_proc = AsyncMock()
        mock_proc.communicate = AsyncMock(side_effect=asyncio.TimeoutError)
        mock_proc.kill = MagicMock()
        mock_proc.wait = AsyncMock()
        mock_proc.returncode = -9

        with patch(
            "neura.agents.claude_cli.asyncio.create_subprocess_exec", return_value=mock_proc
        ):
            result = await cli_agent.run("prompt", tmp_path)

        mock_proc.kill.assert_called_once()
        assert result.exit_code == -1
        assert result.success is False
        assert "timed out" in result.error
        assert cli_agent.status == AgentStatus.FAILED

    @pytest.mark.asyncio
    async def test_cli_not_found(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        agent = ClaudeCLIAgent(cli_path="/nonexistent/claude")

        with patch(
            "neura.agents.claude_cli.asyncio.create_subprocess_exec",
            side_effect=FileNotFoundError,
        ):
            result = await agent.run("prompt", tmp_path)

        assert result.exit_code == -1
        assert "not found" in result.error.lower()
        assert agent.status == AgentStatus.FAILED


class TestClaudeCLIAgentStop:
    @pytest.mark.asyncio
    async def test_stop_when_idle(self, cli_agent: ClaudeCLIAgent) -> None:
        await cli_agent.stop()
        assert cli_agent.status == AgentStatus.STOPPED

    @pytest.mark.asyncio
    async def test_stop_kills_running_process(self, cli_agent: ClaudeCLIAgent) -> None:
        mock_proc = MagicMock()
        mock_proc.kill = MagicMock()
        mock_proc.wait = AsyncMock()
        cli_agent._process = mock_proc

        await cli_agent.stop()

        mock_proc.kill.assert_called_once()
        assert cli_agent._process is None
        assert cli_agent.status == AgentStatus.STOPPED

    @pytest.mark.asyncio
    async def test_stop_handles_process_already_exited(self, cli_agent: ClaudeCLIAgent) -> None:
        mock_proc = MagicMock()
        mock_proc.kill = MagicMock(side_effect=ProcessLookupError)
        mock_proc.wait = AsyncMock()
        cli_agent._process = mock_proc

        await cli_agent.stop()
        assert cli_agent.status == AgentStatus.STOPPED
