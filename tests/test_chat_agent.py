"""Tests for persistent chat turn orchestration."""

from __future__ import annotations

from typing import Any

import pytest

from neura.agents import chat_agent
from neura.agents.chat_agent import ChatAgent
from neura.agents.openrouter_chat import (
    DoneEvent,
    MessageCreatedEvent,
    MessageDeltaEvent,
    ToolResultEvent,
    ToolStartEvent,
)
from neura.llm_usage import LLMUsage


class FakeConversationRepo:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.updated: dict[str, Any] = {}
        self.title: str | None = None
        self.project_id: str | None = None

    async def get(self, conversation_id: int) -> dict[str, Any] | None:
        return {
            "id": conversation_id,
            "user_id": "u1",
            "project_id": self.project_id,
            "title": "New chat",
        }

    async def list_messages(self, conversation_id: int) -> list[dict[str, Any]]:
        return list(self.messages)

    async def append_message(self, **kwargs: Any) -> dict[str, Any]:
        row = {"id": len(self.messages) + 1, **kwargs}
        self.messages.append(row)
        return row

    async def update_message(self, message_id: int, **kwargs: Any) -> None:
        self.updated = {"id": message_id, **kwargs}

    async def update_title(self, conversation_id: int, title: str) -> None:
        self.title = title


class FakeIntegrationRepo:
    async def get_by_project(self, project_id: str) -> list[dict[str, Any]]:
        return [
            {
                "project_id": project_id,
                "integration_type": "linear",
                "config": {"team_key": "SAI"},
            }
        ]


class FakeMCPManager:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def health_check(self, server_name: str) -> bool:
        return True

    async def discover_tools(self, server_name: str) -> list[dict[str, Any]]:
        assert server_name == "linear"
        return [{"name": "linear_search", "description": "Search", "inputSchema": {}}]

    async def call_tool(self, server_name: str, tool_name: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((server_name, tool_name, arguments))
        return {"results": [{"identifier": "NEURA-1"}]}


class FakeArtifactRepo:
    async def get(self, artifact_id: int) -> dict[str, Any] | None:
        assert artifact_id == 1
        return {
            "id": 1,
            "kind": "prompt",
            "name": "Review prompt",
            "content": "Check edge cases.",
        }


class FakeUsageRepo:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def record_event(self, **kwargs: Any) -> int:
        self.events.append(kwargs)
        return len(self.events)


@pytest.mark.asyncio
async def test_run_chat_turn_persists_user_before_streaming(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeConversationRepo()

    async def fake_stream_completion(**_: Any):
        yield MessageCreatedEvent(message_id="temp")
        yield MessageDeltaEvent(message_id="temp", delta="hello")
        yield DoneEvent(message_id="temp", model="openai/gpt-5.5")

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Short Title", None

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)

    events = [
        event
        async for event in ChatAgent(conversation_repo=repo).run_chat_turn(
            conversation_id=42,
            user_message="hi",
            user_id="u1",
            model="openai/gpt-5.5",
        )
    ]

    assert repo.messages[0]["role"] == "user"
    assert repo.messages[0]["content"] == "hi"
    assert repo.messages[1]["role"] == "assistant"
    assert repo.updated["content"] == "hello"
    assert repo.updated["status"] == "complete"
    assert repo.title == "Short Title"
    assert [event.type for event in events] == ["message.created", "message.delta", "done"]


@pytest.mark.asyncio
async def test_run_chat_turn_invokes_project_scoped_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeConversationRepo()
    repo.project_id = "p1"
    manager = FakeMCPManager()

    async def fake_stream_completion(**_: Any):
        yield MessageCreatedEvent(message_id="temp")
        yield ToolStartEvent(
            call_id="call-1",
            tool_name="linear_search",
            arguments={"query": "bug", "team_key": "OTHER"},
        )
        yield ToolResultEvent(call_id="call-1", result=None, error=None)
        yield MessageDeltaEvent(message_id="temp", delta="done")
        yield DoneEvent(message_id="temp", model="openai/gpt-5.5")

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Tool Title", None

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)

    events = [
        event
        async for event in ChatAgent(
            conversation_repo=repo,
            project_integration_repo=FakeIntegrationRepo(),
            mcp_manager=manager,
        ).run_chat_turn(
            conversation_id=42,
            user_message="find NEURA-1",
            user_id="u1",
            model="openai/gpt-5.5",
        )
    ]

    assert manager.calls == [("linear", "linear_search", {"query": "bug", "team_key": "SAI"})]
    assert [event.type for event in events] == [
        "message.created",
        "tool.start",
        "tool.result",
        "message.delta",
        "done",
    ]
    assert repo.updated["tool_calls"][1]["result"] == {"results": [{"identifier": "NEURA-1"}]}


@pytest.mark.asyncio
async def test_reasoning_effort_maps_to_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = FakeConversationRepo()
    captured: dict[str, Any] = {}

    async def fake_stream_completion(**kwargs: Any):
        captured.update(kwargs)
        yield MessageCreatedEvent(message_id="temp")
        yield MessageDeltaEvent(message_id="temp", delta="ok")
        yield DoneEvent(message_id="temp", model=kwargs["model"])

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Reasoning Title", None

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)

    events = [
        event
        async for event in ChatAgent(conversation_repo=repo).run_chat_turn(
            conversation_id=42,
            user_message="think harder",
            user_id="u1",
            model="openai/gpt-5.5",
            reasoning_effort="high",
        )
    ]

    assert captured["model"] == "openai/gpt-5.5"
    assert captured["reasoning_effort"] == "high"
    assert events[-1].type == "done"


@pytest.mark.asyncio
async def test_run_chat_turn_includes_attached_artifact_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeConversationRepo()
    captured: dict[str, Any] = {}

    async def fake_stream_completion(**kwargs: Any):
        captured.update(kwargs)
        yield MessageCreatedEvent(message_id="temp")
        yield MessageDeltaEvent(message_id="temp", delta="ok")
        yield DoneEvent(message_id="temp", model=kwargs["model"])

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Artifact Title", None

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)

    events = [
        event
        async for event in ChatAgent(
            conversation_repo=repo,
            artifact_repo=FakeArtifactRepo(),
        ).run_chat_turn(
            conversation_id=42,
            user_message="Use this",
            user_id="u1",
            model="openai/gpt-5.5",
            attachments=[{"artifact_id": 1, "kind": "prompt", "name": "Review prompt"}],
        )
    ]

    assert repo.messages[0]["attachments"] == [
        {"artifact_id": 1, "kind": "prompt", "name": "Review prompt"}
    ]
    assert "Attached artifacts:" in captured["messages"][-1]["content"]
    assert "[prompt: Review prompt]" in captured["messages"][-1]["content"]
    assert "Check edge cases." in captured["messages"][-1]["content"]
    assert events[-1].type == "done"


@pytest.mark.asyncio
async def test_run_chat_turn_records_openrouter_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeConversationRepo()
    usage_repo = FakeUsageRepo()
    turn_usage = LLMUsage(
        model="openai/gpt-5.5",
        provider_request_id="chatcmpl-1",
        prompt_tokens=12,
        completion_tokens=8,
        total_tokens=20,
        cost_credits=0.001,
    )
    title_usage = LLMUsage(
        model="openai/gpt-5.4-nano",
        provider_request_id="chatcmpl-title",
        prompt_tokens=5,
        completion_tokens=3,
        total_tokens=8,
    )

    async def fake_stream_completion(**kwargs: Any):
        yield MessageCreatedEvent(message_id="temp")
        yield MessageDeltaEvent(message_id="temp", delta="ok")
        yield DoneEvent(message_id="temp", model=kwargs["model"], usage=turn_usage)

    async def fake_summary(_: str) -> tuple[str, LLMUsage]:
        return "Usage Title", title_usage

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)

    events = [
        event
        async for event in ChatAgent(
            conversation_repo=repo,
            llm_usage_repo=usage_repo,
        ).run_chat_turn(
            conversation_id=42,
            user_message="count this",
            user_id="u1",
            model="openai/gpt-5.5",
        )
    ]

    assert events[-1].usage == turn_usage
    assert [event["source"] for event in usage_repo.events] == ["chat", "title_summary"]
    assert usage_repo.events[0]["message_id"] == 2
    assert usage_repo.events[0]["conversation_id"] == 42
    assert usage_repo.events[0]["usage"].total_tokens == 20
    assert usage_repo.events[1]["usage"].total_tokens == 8
