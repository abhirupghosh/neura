"""Tests for ClaudeAgentSDKBackend."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neura.agents.base import AgentStatus
from neura.agents.claude_agent_sdk_backend import (
    ClaudeAgentSDKBackend,
    _extract_text,
    _is_tool_result,
    _summarize_input,
)

# ---------------------------------------------------------------------------
# Fake SDK message types — we create real subclasses so isinstance() works
# ---------------------------------------------------------------------------


class _FakeAssistantMessage:
    """Stand-in for claude_agent_sdk.types.AssistantMessage."""

    def __init__(self, content: list) -> None:
        self.content = content


class _FakeResultMessage:
    """Stand-in for claude_agent_sdk.types.ResultMessage."""

    def __init__(self, result: str) -> None:
        self.result = result


def _text_block(text: str) -> SimpleNamespace:
    return SimpleNamespace(text=text)


def _tool_use_block(name: str, input_dict: dict) -> SimpleNamespace:
    return SimpleNamespace(name=name, input=input_dict)


def _tool_result_message(text: str) -> SimpleNamespace:
    return SimpleNamespace(role="tool", content=[SimpleNamespace(text=text)])


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> ClaudeAgentSDKBackend:
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test-key")
    return ClaudeAgentSDKBackend(api_key="sk-or-test-key")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class TestSummarizeInput:
    def test_command(self) -> None:
        assert _summarize_input({"command": "ls -la"}) == "ls -la"

    def test_file_path(self) -> None:
        assert _summarize_input({"file_path": "/tmp/foo.py"}) == "/tmp/foo.py"

    def test_pattern(self) -> None:
        assert _summarize_input({"pattern": "*.py"}) == "*.py"

    def test_prompt(self) -> None:
        assert _summarize_input({"prompt": "do something"}) == "do something"

    def test_fallback(self) -> None:
        result = _summarize_input({"other": "value"})
        assert "other" in result


class TestExtractText:
    def test_extracts_text_blocks(self) -> None:
        msg = SimpleNamespace(content=[SimpleNamespace(text="hello")])
        assert _extract_text(msg) == "hello"

    def test_fallback_str(self) -> None:
        msg = "just a string"
        assert _extract_text(msg) == "just a string"


class TestIsToolResult:
    def test_tool_result(self) -> None:
        msg = SimpleNamespace(role="tool")
        assert _is_tool_result(msg) is True

    def test_not_tool_result(self) -> None:
        msg = SimpleNamespace(role="assistant")
        assert _is_tool_result(msg) is False

    def test_no_role(self) -> None:
        assert _is_tool_result("nope") is False


# ---------------------------------------------------------------------------
# Backend properties
# ---------------------------------------------------------------------------


class TestBackendProperties:
    def test_name(self, backend: ClaudeAgentSDKBackend) -> None:
        assert backend.name == "claude-agent-sdk"

    def test_initial_status_idle(self, backend: ClaudeAgentSDKBackend) -> None:
        assert backend.status == AgentStatus.IDLE


# ---------------------------------------------------------------------------
# _build_options
# ---------------------------------------------------------------------------


class TestBuildOptions:
    @pytest.mark.asyncio
    async def test_includes_openrouter_env(
        self, backend: ClaudeAgentSDKBackend, tmp_path: Path
    ) -> None:
        mock_options_cls = MagicMock()
        mock_proxy = MagicMock()
        mock_proxy.base_url = "http://127.0.0.1:9999/api"
        with (
            patch.dict(
                "sys.modules", {"claude_agent_sdk": MagicMock(ClaudeAgentOptions=mock_options_cls)}
            ),
            patch.object(ClaudeAgentSDKBackend, "_ensure_proxy", return_value=mock_proxy),
        ):
            await backend._build_options(tmp_path, model="test-model")

        mock_options_cls.assert_called_once()
        call_kwargs = mock_options_cls.call_args[1]
        assert call_kwargs["env"]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:9999/api"
        assert call_kwargs["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-or-test-key"
        assert call_kwargs["env"]["ANTHROPIC_API_KEY"] == ""
        assert call_kwargs["model"] == "test-model"
        assert call_kwargs["permission_mode"] == "bypassPermissions"


# ---------------------------------------------------------------------------
# run()
# ---------------------------------------------------------------------------


class TestRun:
    @pytest.mark.asyncio
    async def test_run_collects_final_result(
        self, backend: ClaudeAgentSDKBackend, tmp_path: Path
    ) -> None:
        result_msg = _FakeResultMessage("final answer")

        async def fake_query(**kwargs):
            yield result_msg

        mock_sdk = MagicMock()
        mock_sdk.query = fake_query
        mock_sdk.ClaudeAgentOptions = MagicMock()
        mock_sdk.types.AssistantMessage = _FakeAssistantMessage
        mock_sdk.types.ResultMessage = _FakeResultMessage

        with patch.dict(
            "sys.modules",
            {
                "claude_agent_sdk": mock_sdk,
                "claude_agent_sdk.types": mock_sdk.types,
            },
        ):
            result = await backend.run("test prompt", tmp_path)

        assert result.output == "final answer"
        assert result.exit_code == 0
        assert result.backend == "claude-agent-sdk"
        assert backend.status == AgentStatus.COMPLETED

    @pytest.mark.asyncio
    async def test_run_handles_error(self, backend: ClaudeAgentSDKBackend, tmp_path: Path) -> None:
        async def failing_query(**kwargs):
            raise RuntimeError("SDK error")
            yield  # make it a generator  # noqa: E501

        mock_sdk = MagicMock()
        mock_sdk.query = failing_query
        mock_sdk.ClaudeAgentOptions = MagicMock()
        mock_sdk.types.AssistantMessage = _FakeAssistantMessage
        mock_sdk.types.ResultMessage = _FakeResultMessage

        with patch.dict(
            "sys.modules",
            {
                "claude_agent_sdk": mock_sdk,
                "claude_agent_sdk.types": mock_sdk.types,
            },
        ):
            result = await backend.run("test", tmp_path)

        assert result.exit_code == 1
        assert "SDK error" in (result.error or "")
        assert backend.status == AgentStatus.FAILED


# ---------------------------------------------------------------------------
# run_streaming()
# ---------------------------------------------------------------------------


class TestRunStreaming:
    @pytest.mark.asyncio
    async def test_streaming_calls_renderer_methods(
        self, backend: ClaudeAgentSDKBackend, tmp_path: Path
    ) -> None:
        # Build a sequence: assistant text -> tool call -> tool result -> final result
        text_block = _text_block("thinking...")
        tool_block = _tool_use_block("Grep", {"pattern": "foo"})

        assistant_msg = _FakeAssistantMessage(content=[text_block, tool_block])
        tool_result = SimpleNamespace(
            role="tool", content=[SimpleNamespace(text="found 3 matches")]
        )
        result_msg = _FakeResultMessage("Here is the answer")

        async def fake_query(**kwargs):
            yield assistant_msg
            yield tool_result
            yield result_msg

        mock_sdk = MagicMock()
        mock_sdk.query = fake_query
        mock_sdk.ClaudeAgentOptions = MagicMock()
        mock_sdk.types.AssistantMessage = _FakeAssistantMessage
        mock_sdk.types.ResultMessage = _FakeResultMessage

        renderer = AsyncMock()

        with patch.dict(
            "sys.modules",
            {
                "claude_agent_sdk": mock_sdk,
                "claude_agent_sdk.types": mock_sdk.types,
            },
        ):
            result = await backend.run_streaming("test", tmp_path, renderer)

        # Verify renderer was called correctly
        renderer.start.assert_called_once()
        renderer.on_tool_call.assert_called_once_with("Grep", "foo")
        renderer.on_tool_result.assert_called_once()
        renderer.on_complete.assert_called_once()
        assert "Here is the answer" in renderer.on_complete.call_args[0][0]
        assert result.exit_code == 0

    @pytest.mark.asyncio
    async def test_streaming_error_calls_renderer_on_error(
        self, backend: ClaudeAgentSDKBackend, tmp_path: Path
    ) -> None:
        async def failing_query(**kwargs):
            raise RuntimeError("stream failed")
            yield  # noqa: E501

        mock_sdk = MagicMock()
        mock_sdk.query = failing_query
        mock_sdk.ClaudeAgentOptions = MagicMock()
        mock_sdk.types.AssistantMessage = _FakeAssistantMessage
        mock_sdk.types.ResultMessage = _FakeResultMessage

        renderer = AsyncMock()

        with patch.dict(
            "sys.modules",
            {
                "claude_agent_sdk": mock_sdk,
                "claude_agent_sdk.types": mock_sdk.types,
            },
        ):
            result = await backend.run_streaming("test", tmp_path, renderer)

        renderer.start.assert_called_once()
        renderer.on_error.assert_called_once()
        assert "stream failed" in renderer.on_error.call_args[0][0]
        assert result.exit_code == 1

    @pytest.mark.asyncio
    async def test_streaming_task_tool_delegation(
        self, backend: ClaudeAgentSDKBackend, tmp_path: Path
    ) -> None:
        task_block = _tool_use_block(
            "Task", {"subagent_type": "researcher", "prompt": "find the bug"}
        )
        assistant_msg = _FakeAssistantMessage(content=[task_block])
        result_msg = _FakeResultMessage("done")

        async def fake_query(**kwargs):
            yield assistant_msg
            yield result_msg

        mock_sdk = MagicMock()
        mock_sdk.query = fake_query
        mock_sdk.ClaudeAgentOptions = MagicMock()
        mock_sdk.types.AssistantMessage = _FakeAssistantMessage
        mock_sdk.types.ResultMessage = _FakeResultMessage

        renderer = AsyncMock()

        with patch.dict(
            "sys.modules",
            {
                "claude_agent_sdk": mock_sdk,
                "claude_agent_sdk.types": mock_sdk.types,
            },
        ):
            await backend.run_streaming("delegate task", tmp_path, renderer)

        renderer.on_tool_call.assert_called_once_with("Agent: researcher", "find the bug")


# ---------------------------------------------------------------------------
# stop()
# ---------------------------------------------------------------------------


class TestStop:
    @pytest.mark.asyncio
    async def test_stop_sets_status(self, backend: ClaudeAgentSDKBackend) -> None:
        await backend.stop()
        assert backend.status == AgentStatus.STOPPED
