"""End-to-end chat orchestration regression for native Notion tools."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx

from neura.agents import chat_agent
from neura.agents.chat_agent import ChatAgent
from neura.agents.gateway_chat import (
    DoneEvent,
    MessageCreatedEvent,
    MessageDeltaEvent,
    ToolStartEvent,
)
from neura.config import Settings, get_settings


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
                    "notion_token": "project-secret",
                },
            }
        ]


class FakeMCPManager:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.servers: list[str] = []

    def list_servers(self) -> list[str]:
        return list(self.servers)

    async def health_check(self, server_name: str) -> bool:
        return True


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Any:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_project_chat_invokes_notion_query_via_native_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The LLM emits a tool_call for notion_query. The chat agent must invoke
    # the native NotionClient (hitting api.notion.com) and surface a trimmed
    # result to the conversation message log. This is the cross-layer
    # regression for the Langfuse stall where Notion appeared absent.
    monkeypatch.setattr(
        "neura.mcp.toolset_selector.get_settings",
        lambda: Settings(_env_file=None, NOTION_TOKEN="org-wide-token"),
    )
    repo = FakeConversationRepo()
    manager = FakeMCPManager()

    async def fake_stream_completion(**_: Any):
        yield MessageCreatedEvent(message_id="temp")
        yield ToolStartEvent(
            call_id="call-1",
            tool_name="notion_query",
            arguments={"query": "customer context"},
        )
        yield MessageDeltaEvent(message_id="temp", delta="done")
        yield DoneEvent(message_id="temp", model="openai/gpt-6.1-sol", finish_reason="stop")

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Notion Title", None

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)

    with respx.mock(base_url="https://api.notion.com/v1") as router:
        route = router.post("/search").mock(
            return_value=httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "object": "page",
                            "id": "page-1",
                            "url": "https://www.notion.so/page-1",
                            "last_edited_time": "2026-05-01T00:00:00Z",
                            "properties": {
                                "Name": {
                                    "type": "title",
                                    "title": [{"plain_text": "Customer context"}],
                                }
                            },
                        }
                    ]
                },
            )
        )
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
                model="openai/gpt-6.1-sol",
            )
        ]

    assert route.called
    # Per-project token wins over the org-wide one.
    assert route.calls.last.request.headers["authorization"] == "Bearer project-secret"
    assert manager.calls == [], "Notion never round-trips through the MCP manager"
    assert [event.type for event in events] == [
        "message.created",
        "tool.start",
        "tool.result",
        "message.delta",
        "done",
    ]
    persisted_result = repo.updated["tool_calls"][1]["result"]
    assert persisted_result["results"][0]["title"] == "Customer context"
    assert persisted_result["results"][0]["url"] == "https://www.notion.so/page-1"
