"""Tests for CodexAppServerAgent — all HTTP calls are mocked via respx."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from runners.agents.base import AgentStatus
from runners.agents.codex_app_server import (
    CodexAppServerAgent,
    DEFAULT_MODEL,
    DEFAULT_TIMEOUT_SECONDS,
    OPENAI_RESPONSES_URL,
    _extract_output,
)


@pytest.fixture
def agent(monkeypatch: pytest.MonkeyPatch) -> CodexAppServerAgent:
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    return CodexAppServerAgent(api_key="sk-test-key", timeout=10)


def _success_body(text: str = "Hello from Codex") -> dict:
    return {
        "id": "resp_123",
        "object": "response",
        "model": "codex-mini-latest",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "content": [
                    {"type": "output_text", "text": text},
                ],
            }
        ],
    }


class TestCodexAppServerInit:
    def test_name(self, agent: CodexAppServerAgent) -> None:
        assert agent.name == "codex-app-server"

    def test_default_status_is_idle(self, agent: CodexAppServerAgent) -> None:
        assert agent.status == AgentStatus.IDLE

    def test_default_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        a = CodexAppServerAgent(api_key="sk-test")
        assert a._timeout == DEFAULT_TIMEOUT_SECONDS

    def test_default_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        a = CodexAppServerAgent(api_key="sk-test")
        assert a._model == DEFAULT_MODEL


class TestCodexAppServerRun:
    @pytest.mark.asyncio
    @respx.mock
    async def test_successful_run(self, agent: CodexAppServerAgent, tmp_path: Path) -> None:
        respx.post(OPENAI_RESPONSES_URL).mock(
            return_value=httpx.Response(200, json=_success_body("result text"))
        )

        result = await agent.run("do something", tmp_path)

        assert result.output == "result text"
        assert result.exit_code == 0
        assert result.success is True
        assert result.backend == "codex-app-server"
        assert result.error is None
        assert result.duration_seconds >= 0
        assert agent.status == AgentStatus.COMPLETED

    @pytest.mark.asyncio
    @respx.mock
    async def test_sends_correct_payload(self, agent: CodexAppServerAgent, tmp_path: Path) -> None:
        route = respx.post(OPENAI_RESPONSES_URL).mock(
            return_value=httpx.Response(200, json=_success_body())
        )

        await agent.run("my prompt", tmp_path)

        request = route.calls.last.request
        import json

        body = json.loads(request.content)
        assert body["model"] == DEFAULT_MODEL
        assert "my prompt" in body["input"]
        assert str(tmp_path) in body["input"]
        assert request.headers["authorization"] == "Bearer sk-test-key"

    @pytest.mark.asyncio
    @respx.mock
    async def test_run_with_model_kwarg(
        self, agent: CodexAppServerAgent, tmp_path: Path
    ) -> None:
        route = respx.post(OPENAI_RESPONSES_URL).mock(
            return_value=httpx.Response(200, json=_success_body())
        )

        await agent.run("prompt", tmp_path, model="o4-mini")

        import json

        body = json.loads(route.calls.last.request.content)
        assert body["model"] == "o4-mini"

    @pytest.mark.asyncio
    @respx.mock
    async def test_api_error_response(
        self, agent: CodexAppServerAgent, tmp_path: Path
    ) -> None:
        respx.post(OPENAI_RESPONSES_URL).mock(
            return_value=httpx.Response(429, text="rate limited")
        )

        result = await agent.run("prompt", tmp_path)

        assert result.exit_code == 429
        assert result.success is False
        assert "429" in result.error
        assert "rate limited" in result.error
        assert agent.status == AgentStatus.FAILED

    @pytest.mark.asyncio
    @respx.mock
    async def test_server_error_response(
        self, agent: CodexAppServerAgent, tmp_path: Path
    ) -> None:
        respx.post(OPENAI_RESPONSES_URL).mock(
            return_value=httpx.Response(500, text="internal server error")
        )

        result = await agent.run("prompt", tmp_path)

        assert result.exit_code == 500
        assert result.success is False
        assert "500" in result.error
        assert agent.status == AgentStatus.FAILED

    @pytest.mark.asyncio
    @respx.mock
    async def test_timeout_handling(
        self, agent: CodexAppServerAgent, tmp_path: Path
    ) -> None:
        respx.post(OPENAI_RESPONSES_URL).mock(side_effect=httpx.ReadTimeout("timed out"))

        result = await agent.run("prompt", tmp_path)

        assert result.exit_code == -1
        assert result.success is False
        assert "timed out" in result.error
        assert agent.status == AgentStatus.FAILED

    @pytest.mark.asyncio
    @respx.mock
    async def test_connection_error(
        self, agent: CodexAppServerAgent, tmp_path: Path
    ) -> None:
        respx.post(OPENAI_RESPONSES_URL).mock(
            side_effect=httpx.ConnectError("connection refused")
        )

        result = await agent.run("prompt", tmp_path)

        assert result.exit_code == -1
        assert result.success is False
        assert "HTTP error" in result.error
        assert agent.status == AgentStatus.FAILED

    @pytest.mark.asyncio
    @respx.mock
    async def test_empty_output_body(
        self, agent: CodexAppServerAgent, tmp_path: Path
    ) -> None:
        respx.post(OPENAI_RESPONSES_URL).mock(
            return_value=httpx.Response(200, json={"output": []})
        )

        result = await agent.run("prompt", tmp_path)

        assert result.output == ""
        assert result.exit_code == 0
        assert result.success is True


class TestCodexAppServerStop:
    @pytest.mark.asyncio
    async def test_stop_when_idle(self, agent: CodexAppServerAgent) -> None:
        await agent.stop()
        assert agent.status == AgentStatus.STOPPED

    @pytest.mark.asyncio
    async def test_stop_closes_client(self, agent: CodexAppServerAgent) -> None:
        # Simulate an in-flight client
        agent._client = httpx.AsyncClient()
        await agent.stop()
        assert agent._client is None
        assert agent.status == AgentStatus.STOPPED


class TestExtractOutput:
    def test_extracts_text_from_message(self) -> None:
        body = _success_body("hello world")
        assert _extract_output(body) == "hello world"

    def test_empty_output_list(self) -> None:
        assert _extract_output({"output": []}) == ""

    def test_missing_output_key(self) -> None:
        assert _extract_output({}) == ""

    def test_multiple_content_blocks(self) -> None:
        body = {
            "output": [
                {
                    "type": "message",
                    "content": [
                        {"type": "output_text", "text": "line1"},
                        {"type": "output_text", "text": "line2"},
                    ],
                }
            ]
        }
        assert _extract_output(body) == "line1\nline2"

    def test_skips_non_message_items(self) -> None:
        body = {
            "output": [
                {"type": "function_call", "name": "foo"},
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "real output"}],
                },
            ]
        }
        assert _extract_output(body) == "real output"
