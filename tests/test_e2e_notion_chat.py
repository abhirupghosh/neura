"""End-to-end chat orchestration regression for project-scoped Notion tools."""

from __future__ import annotations

from typing import Any

import pytest

from neura.agents import chat_agent
from neura.agents.chat_agent import ChatAgent
from neura.agents.openrouter_chat import (
    DoneEvent,
    MessageCreatedEvent,
    MessageDeltaEvent,
    ToolStartEvent,
)


class FakeConversationRepo:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.updated: dict[str, Any] = {}

    async def get(self, conversation_id: int) -> dict[str, Any] | None:
        return {
            "id": conversation_id,
            "user_id": "u1",
            "project_id": "p1",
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
                "integration_type": "notion",
                "config": {
                    "workspace_id": "ws-123",
                    "workspace_name": "Neura",
                    "notion_token": "secret",
                },
            }
        ]


class FakeMCPManager:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def health_check(self, server_name: str) -> bool:
        return True

    async def discover_tools(self, server_name: str) -> list[dict[str, Any]]:
        assert server_name == "notion"
        return [
            {
                "name": "search",
                "description": "Search workspace pages",
                "inputSchema": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            },
            {
                "name": "get_page",
                "description": "Read page",
                "inputSchema": {
                    "type": "object",
                    "properties": {"page_id": {"type": "string"}},
                    "required": ["page_id"],
                },
            },
        ]

    async def call_tool(self, server_name: str, tool_name: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((server_name, tool_name, arguments))
        return {"results": [{"page_id": "page-1", "title": "Customer context"}]}


@pytest.mark.asyncio
async def test_project_chat_invokes_notion_query_with_project_workspace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeConversationRepo()
    manager = FakeMCPManager()

    async def fake_stream_completion(**_: Any):
        yield MessageCreatedEvent(message_id="temp")
        yield ToolStartEvent(
            call_id="call-1",
            tool_name="notion_query",
            arguments={"query": "customer context", "workspace_id": "bad"},
        )
        yield MessageDeltaEvent(message_id="temp", delta="done")
        yield DoneEvent(message_id="temp", model="openai/gpt-5.5")

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Notion Title", None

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
            user_message="Use Notion context",
            user_id="u1",
            model="openai/gpt-5.5",
        )
    ]

    assert manager.calls == [
        (
            "notion",
            "search",
            {"query": "customer context", "workspace_id": "ws-123", "notion_token": "secret"},
        )
    ]
    assert [event.type for event in events] == [
        "message.created",
        "tool.start",
        "tool.result",
        "message.delta",
        "done",
    ]
    assert repo.updated["tool_calls"][1]["result"] == {
        "results": [{"page_id": "page-1", "title": "Customer context"}]
    }
