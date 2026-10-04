"""Tests for persistent chat turn orchestration."""

from __future__ import annotations

from typing import Any

import pytest

from neura.agents import chat_agent
from neura.agents.chat_agent import ChatAgent
from neura.agents.gateway_chat import (
    DoneEvent,
    ErrorEvent,
    MessageCreatedEvent,
    MessageDeltaEvent,
    ToolResultEvent,
    ToolStartEvent,
)
from neura.brainstorm import DeterministicCrossSourceTraceService, reference_trace_questions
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


class FakeLangfuseObservation:
    def __init__(
        self,
        *,
        name: str,
        as_type: str,
        input: Any = None,
        metadata: Any = None,
        trace_id: str = "0123456789abcdef0123456789abcdef",
        observation_id: str = "0123456789abcdef",
    ) -> None:
        self.name = name
        self.as_type = as_type
        self.input = input
        self.metadata = metadata
        self.trace_id = trace_id
        self.id = observation_id
        self.children: list[FakeLangfuseObservation] = []
        self.updates: list[dict[str, Any]] = []
        self.ended = False

    def start_observation(self, **kwargs: Any) -> FakeLangfuseObservation:
        child = FakeLangfuseObservation(
            name=kwargs["name"],
            as_type=kwargs.get("as_type", "span"),
            input=kwargs.get("input"),
            metadata=kwargs.get("metadata"),
            trace_id=self.trace_id,
            observation_id=f"{len(self.children) + 1:016x}",
        )
        self.children.append(child)
        return child

    def update(self, **kwargs: Any) -> None:
        self.updates.append(kwargs)

    def end(self) -> None:
        self.ended = True


class FakeLangfuseClient:
    def __init__(self) -> None:
        self.roots: list[FakeLangfuseObservation] = []

    def start_observation(self, **kwargs: Any) -> FakeLangfuseObservation:
        root = FakeLangfuseObservation(
            name=kwargs["name"],
            as_type=kwargs.get("as_type", "span"),
            input=kwargs.get("input"),
            metadata=kwargs.get("metadata"),
        )
        self.roots.append(root)
        return root


@pytest.mark.asyncio
async def test_run_chat_turn_persists_user_before_streaming(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeConversationRepo()

    async def fake_stream_completion(**_: Any):
        yield MessageCreatedEvent(message_id="temp")
        yield MessageDeltaEvent(message_id="temp", delta="hello")
        yield DoneEvent(message_id="temp", model="openai/gpt-6.1-sol")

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
            model="openai/gpt-6.1-sol",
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
@pytest.mark.skip(reason="Linear MCP removed Phase D")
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
        yield DoneEvent(message_id="temp", model="openai/gpt-6.1-sol")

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
            model="openai/gpt-6.1-sol",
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
async def test_run_chat_turn_loops_after_tool_call_finish_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Regression: Langfuse trace 24ee85c showed a stall where the LLM returned
    # finish_reason=tool_calls, the tool ran, and the turn ended with empty
    # content. The agent must loop and feed the tool result back to the LLM.
    repo = FakeConversationRepo()
    repo.project_id = "p1"
    manager = FakeMCPManager()

    call_log: list[dict[str, Any]] = []

    async def fake_stream_completion(**kwargs: Any):
        call_log.append(kwargs)
        turn = len(call_log)
        if turn == 1:
            yield MessageCreatedEvent(message_id="temp-1")
            yield ToolStartEvent(
                call_id="call-1",
                tool_name="linear_search",
                arguments={"query": "latest", "team_key": "SAI"},
            )
            yield ToolResultEvent(call_id="call-1", result=None, error=None)
            yield DoneEvent(
                message_id="temp-1",
                model="openai/gpt-6.1-sol",
                finish_reason="tool_calls",
            )
        else:
            yield MessageCreatedEvent(message_id="temp-2")
            yield MessageDeltaEvent(message_id="temp-2", delta="The latest issue is NEURA-1.")
            yield DoneEvent(
                message_id="temp-2",
                model="openai/gpt-6.1-sol",
                finish_reason="stop",
            )

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Latest Issue", None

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
            user_message="what is the latest issue on Linear",
            user_id="u1",
            model="openai/gpt-6.1-sol",
        )
    ]

    assert len(call_log) == 2, "agent must invoke stream_completion twice"
    second_turn_messages = call_log[1]["messages"]
    assistant_msg = next(m for m in second_turn_messages if m["role"] == "assistant")
    assert assistant_msg["tool_calls"][0]["function"]["name"] == "linear_search"
    tool_msg = next(m for m in second_turn_messages if m["role"] == "tool")
    assert tool_msg["tool_call_id"] == "call-1"

    assert repo.updated["content"] == "The latest issue is NEURA-1."
    assert repo.updated["status"] == "complete"
    assert [event.type for event in events] == [
        "message.created",
        "tool.start",
        "tool.result",
        "message.delta",
        "done",
    ]


@pytest.mark.asyncio
async def test_run_chat_turn_attaches_graph_grounding_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeConversationRepo()
    captured: dict[str, Any] = {}

    async def fake_stream_completion(**kwargs: Any):
        captured.update(kwargs)
        yield MessageCreatedEvent(message_id="temp")
        yield MessageDeltaEvent(message_id="temp", delta="The chat panel exists for graph context.")
        yield DoneEvent(message_id="temp", model=kwargs["model"])

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Graph Title", None

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)

    events = [
        event
        async for event in ChatAgent(conversation_repo=repo).run_chat_turn(
            conversation_id=42,
            user_message="Why does the chat panel exist? Trace it from commits.",
            user_id="u1",
            model="openai/gpt-6.1-sol",
        )
    ]

    tool_result = repo.updated["tool_calls"][-1]
    assert tool_result["tool_name"] == "graph.grounding"
    assert tool_result["result"]["type"] == "graph.grounding"
    assert tool_result["result"]["cited_entity_ids"]
    assert tool_result["result"]["graph_context"]["entities"][0]["id"]
    streaming_grounding = next(event for event in events if event.type == "tool.result")
    assert streaming_grounding.result["type"] == "graph.grounding"
    assert "Source pills" in captured["messages"][0]["content"]
    assert events[-1].type == "done"


@pytest.mark.asyncio
async def test_slash_profile_short_circuits_with_profile_grounding() -> None:
    repo = FakeConversationRepo()

    events = [
        event
        async for event in ChatAgent(conversation_repo=repo).run_chat_turn(
            conversation_id=42,
            user_message="/profile sapna-g",
            user_id="u1",
            model="openai/gpt-6.1-sol",
        )
    ]

    assert [event.type for event in events] == ["message.created", "message.delta", "done"]
    assert "Sapna G profile" in repo.updated["content"]
    grounding = repo.updated["tool_calls"][0]["result"]
    assert grounding["slash_command_response"]["command"] == "profile"
    assert grounding["cited_entity_ids"] == ["person-sapna-g"]


@pytest.mark.asyncio
async def test_slash_profile_uses_argument_specific_fixture_source() -> None:
    repo = FakeConversationRepo()

    events = [
        event
        async for event in ChatAgent(conversation_repo=repo).run_chat_turn(
            conversation_id=42,
            user_message="/profile alice",
            user_id="u1",
            model="openai/gpt-6.1-sol",
        )
    ]

    assert [event.type for event in events] == ["message.created", "message.delta", "done"]
    assert "alice profile" in repo.updated["content"]
    grounding = repo.updated["tool_calls"][0]["result"]
    assert grounding["source_pills"][0]["id"] == "profile-alice"
    assert grounding["source_pills"][0]["excerpt"] == "alice profile fixture data."
    assert grounding["cited_entity_ids"] == ["person-alice"]


@pytest.mark.asyncio
async def test_slash_trace_unknown_artifact_does_not_fabricate_trace() -> None:
    repo = FakeConversationRepo()

    events = [
        event
        async for event in ChatAgent(conversation_repo=repo).run_chat_turn(
            conversation_id=42,
            user_message="/trace unknown-artifact",
            user_id="u1",
            model="openai/gpt-6.1-sol",
        )
    ]

    assert [event.type for event in events] == ["message.created", "message.delta", "done"]
    assert "No graph trace found for unknown-artifact." in repo.updated["content"]
    grounding = repo.updated["tool_calls"][0]["result"]
    assert grounding["source_pills"] == []
    assert grounding["cited_entity_ids"] == []
    assert grounding["slash_command_response"]["command"] == "trace"


@pytest.mark.asyncio
async def test_cross_source_trace_covers_reference_questions() -> None:
    service = DeterministicCrossSourceTraceService()

    traces = [await service.trace(question) for question in reference_trace_questions()]

    assert len(traces) == 5
    for trace in traces:
        assert trace is not None
        systems = {step["source_system"] for step in trace.result.graph_context["trace"]}
        assert {"github", "slack", "linear", "notion", "figma"} <= systems
        assert trace.result.cited_entity_ids
        assert trace.result.source_pills


@pytest.mark.asyncio
async def test_cross_source_trace_caches_per_artifact_for_one_hour() -> None:
    service = DeterministicCrossSourceTraceService()

    first = await service.trace("Why does the chat panel exist?")
    second = await service.trace("chat-panel")

    assert first is not None
    assert second is not None
    assert first.artifact_id == "chat-panel"
    assert second.artifact_id == "chat-panel"
    assert first.cached_until == second.cached_until


@pytest.mark.asyncio
async def test_cross_source_trace_does_not_match_broad_design_terms() -> None:
    service = DeterministicCrossSourceTraceService()

    assert await service.trace("How do I write inline CSS?") is None
    assert await service.trace("Should this use a full-bleed layout?") is None


@pytest.mark.asyncio
async def test_per_asker_addenda_requires_prior_touchpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeConversationRepo()
    repo.messages.append(
        {
            "id": 1,
            "conversation_id": 42,
            "author_user_id": "u1",
            "role": "user",
            "content": "Earlier Sapna mentioned rollback risk.",
        }
    )

    async def fake_stream_completion(**_: Any):
        yield MessageCreatedEvent(message_id="temp")
        yield MessageDeltaEvent(message_id="temp", delta="Canonical answer.")
        yield DoneEvent(message_id="temp", model="openai/gpt-6.1-sol")

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)

    _ = [
        event
        async for event in ChatAgent(conversation_repo=repo).run_chat_turn(
            conversation_id=42,
            user_message="What's Sapna's stance on Postgres?",
            user_id="u1",
            model="openai/gpt-6.1-sol",
        )
    ]

    grounding = repo.updated["tool_calls"][-1]["result"]
    assert grounding["per_asker_addenda"][0]["id"] == "sapna-postgres-personal-touchpoint"


@pytest.mark.asyncio
async def test_per_asker_addenda_ignores_other_users_prior_touchpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeConversationRepo()
    repo.project_id = "p1"
    repo.messages.append(
        {
            "id": 1,
            "conversation_id": 42,
            "author_user_id": "u2",
            "role": "user",
            "content": "Earlier Sapna mentioned rollback risk.",
        }
    )

    async def fake_stream_completion(**_: Any):
        yield MessageCreatedEvent(message_id="temp")
        yield MessageDeltaEvent(message_id="temp", delta="Canonical answer.")
        yield DoneEvent(message_id="temp", model="openai/gpt-6.1-sol")

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)

    _ = [
        event
        async for event in ChatAgent(conversation_repo=repo).run_chat_turn(
            conversation_id=42,
            user_message="What's Sapna's stance on Postgres?",
            user_id="u1",
            model="openai/gpt-6.1-sol",
        )
    ]

    grounding = repo.updated["tool_calls"][-1]["result"]
    assert grounding["per_asker_addenda"] == []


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
            model="openai/gpt-6.1-sol",
            reasoning_effort="high",
        )
    ]

    assert captured["model"] == "openai/gpt-6.1-sol"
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
            model="openai/gpt-6.1-sol",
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
async def test_run_chat_turn_records_gateway_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeConversationRepo()
    usage_repo = FakeUsageRepo()
    turn_usage = LLMUsage(
        model="openai/gpt-6.1-sol",
        provider_request_id="chatcmpl-1",
        prompt_tokens=12,
        completion_tokens=8,
        total_tokens=20,
        cost_credits=0.001,
    )
    title_usage = LLMUsage(
        model="openai/gpt-6-luna",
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
            model="openai/gpt-6.1-sol",
        )
    ]

    assert events[-1].usage == turn_usage
    assert [event["source"] for event in usage_repo.events] == ["chat", "title_summary"]
    assert usage_repo.events[0]["message_id"] == 2
    assert usage_repo.events[0]["conversation_id"] == 42
    assert usage_repo.events[0]["usage"].total_tokens == 20
    assert usage_repo.events[1]["usage"].total_tokens == 8


@pytest.mark.asyncio
async def test_run_chat_turn_records_langfuse_chat_generation_and_message_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeConversationRepo()
    client = FakeLangfuseClient()
    usage = LLMUsage(
        model="openai/gpt-6.1-sol",
        prompt_tokens=12,
        completion_tokens=8,
        total_tokens=20,
        cost_credits=0.001,
    )

    async def fake_stream_completion(**kwargs: Any):
        yield MessageCreatedEvent(message_id="temp")
        yield MessageDeltaEvent(message_id="temp", delta="observed")
        yield DoneEvent(message_id="temp", model=kwargs["model"], usage=usage)

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Trace Title", None

    monkeypatch.setattr(chat_agent, "get_langfuse_client", lambda: client)
    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)

    events = [
        event
        async for event in ChatAgent(conversation_repo=repo).run_chat_turn(
            conversation_id=42,
            user_message="trace this full prompt",
            user_id="u1",
            model="openai/gpt-6.1-sol",
        )
    ]

    assert events[-1].type == "done"
    root = client.roots[0]
    assert root.name == "neura.chat.turn"
    assert root.input["message"] == "trace this full prompt"
    assert root.metadata["conversation_id"] == 42
    generation = next(child for child in root.children if child.as_type == "generation")
    assert generation.name == "neura.gateway.chat_completion"
    assert generation.metadata["provider"] == "vercel-ai-gateway"
    assert generation.input["messages"][-1]["content"] == "trace this full prompt"
    assert generation.updates[-1]["output"] == "observed"
    assert generation.updates[-1]["usage_details"]["input_tokens"] == 12
    assert generation.updates[-1]["cost_details"]["total"] == 0.001
    assert repo.updated["langfuse_trace_id"] == root.trace_id
    assert repo.updated["langfuse_observation_id"] == root.id
    assert root.ended is True
    assert all(child.ended for child in root.children)


@pytest.mark.asyncio
@pytest.mark.skip(reason="Linear tool surface removed Phase D")
async def test_run_chat_turn_records_langfuse_tool_observation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeConversationRepo()
    repo.project_id = "p1"
    manager = FakeMCPManager()
    client = FakeLangfuseClient()

    async def fake_stream_completion(**_: Any):
        yield MessageCreatedEvent(message_id="temp")
        yield ToolStartEvent(
            call_id="call-1",
            tool_name="linear_search",
            arguments={"query": "bug"},
        )
        yield MessageDeltaEvent(message_id="temp", delta="done")
        yield DoneEvent(message_id="temp", model="openai/gpt-6.1-sol")

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Tool Trace Title", None

    monkeypatch.setattr(chat_agent, "get_langfuse_client", lambda: client)
    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)

    _ = [
        event
        async for event in ChatAgent(
            conversation_repo=repo,
            project_integration_repo=FakeIntegrationRepo(),
            mcp_manager=manager,
        ).run_chat_turn(
            conversation_id=42,
            user_message="find NEURA-1",
            user_id="u1",
            model="openai/gpt-6.1-sol",
        )
    ]

    root = client.roots[0]
    tool_observation = next(child for child in root.children if child.as_type == "tool")
    assert tool_observation.name == "neura.tool.linear_search"
    assert tool_observation.input == {"query": "bug"}
    assert tool_observation.updates[-1]["output"] == {"results": [{"identifier": "NEURA-1"}]}
    assert tool_observation.ended is True


@pytest.mark.asyncio
@pytest.mark.skip(reason="Linear MCP removed Phase D")
async def test_system_prompt_includes_org_context_and_tool_surface(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Langfuse traces showed the model denying it had Notion/Linear tools it
    # actually held, and not knowing the Neura Notion/Linear/repo structure.
    # The system prompt must carry that context plus the live tool surface.
    repo = FakeConversationRepo()
    repo.project_id = "p1"
    captured: dict[str, Any] = {}

    async def fake_stream_completion(**kwargs: Any):
        captured.update(kwargs)
        yield MessageCreatedEvent(message_id="temp")
        yield MessageDeltaEvent(message_id="temp", delta="ok")
        yield DoneEvent(message_id="temp", model="openai/gpt-6.1-sol")

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Title", None

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)

    _ = [
        event
        async for event in ChatAgent(
            conversation_repo=repo,
            project_integration_repo=FakeIntegrationRepo(),
            mcp_manager=FakeMCPManager(),
        ).run_chat_turn(
            conversation_id=42,
            user_message="what meetings happened recently",
            user_id="u1",
            model="openai/gpt-6.1-sol",
        )
    ]

    system_msg = captured["messages"][0]
    assert system_msg["role"] == "system"
    content = system_msg["content"]
    assert "Product Meetings" in content
    assert "NEU-" in content and "Neura" in content
    for repo_name in ("pepper", "neura-frontend", "neura", "document-intelligence"):
        assert repo_name in content
    # The live tool surface must be listed so the model stops denying its tools.
    assert "linear_search" in content


@pytest.mark.asyncio
async def test_budget_exceeded_falls_back_to_final_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Langfuse traces 4f2fead3 and 68bb5000 returned an empty message when the
    # tool-call budget tripped mid-turn. The agent must instead force one final
    # no-tools completion so the user gets a real answer.
    repo = FakeConversationRepo()
    call_log: list[dict[str, Any]] = []

    async def fake_stream_completion(**kwargs: Any):
        call_log.append(kwargs)
        if len(call_log) == 1:
            yield MessageCreatedEvent(message_id="temp-1")
            yield ErrorEvent(
                error_type="tool_budget_exceeded",
                message="Tool call budget exceeded: max 25",
                http_status=None,
            )
        else:
            yield MessageCreatedEvent(message_id="temp-2")
            yield MessageDeltaEvent(message_id="temp-2", delta="Here is what I found so far.")
            yield DoneEvent(message_id="temp-2", model="openai/gpt-6.1-sol", finish_reason="stop")

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Budget Title", None

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)

    events = [
        event
        async for event in ChatAgent(conversation_repo=repo).run_chat_turn(
            conversation_id=42,
            user_message="what was discussed yesterday",
            user_id="u1",
            model="openai/gpt-6.1-sol",
        )
    ]

    assert len(call_log) == 2, "agent must run a final no-tools completion after budget exceed"
    assert call_log[1]["tools"] is None
    assert repo.updated["content"] == "Here is what I found so far."
    assert repo.updated["status"] == "complete"
    assert events[-1].type == "done"


def test_content_blocks_builder_merges_tool_start_and_result() -> None:
    builder = chat_agent.ContentBlocksBuilder()
    builder.add_text("Let me check.")
    builder.add_tool_start("c1", "linear_search", {"query": "bug"})
    builder.add_tool_result("c1", {"results": ["NEURA-1"]}, None)
    builder.add_text("Found it.")

    assert builder.build() == [
        {"type": "text", "text": "Let me check."},
        {
            "type": "tool_call",
            "call_id": "c1",
            "tool_name": "linear_search",
            "arguments": {"query": "bug"},
            "result": {"results": ["NEURA-1"]},
            "error": None,
        },
        {"type": "text", "text": "Found it."},
    ]


def test_content_blocks_builder_omits_empty_text_and_grounding() -> None:
    builder = chat_agent.ContentBlocksBuilder()
    builder.add_text("   ")  # whitespace-only -> omitted
    builder.add_tool_start("graph-grounding", "graph.grounding", {"x": 1})  # excluded
    builder.add_tool_result("graph-grounding", {"type": "graph.grounding"}, None)  # excluded
    builder.add_tool_start("c1", "search", {})
    builder.add_tool_result("c1", "ok", None)

    assert builder.build() == [
        {
            "type": "tool_call",
            "call_id": "c1",
            "tool_name": "search",
            "arguments": {},
            "result": "ok",
            "error": None,
        }
    ]


def test_content_blocks_builder_records_error_on_tool_block() -> None:
    builder = chat_agent.ContentBlocksBuilder()
    builder.add_tool_start("c1", "search", {"q": "x"})
    builder.add_tool_result("c1", None, {"type": "ToolError", "message": "boom"})

    assert builder.build() == [
        {
            "type": "tool_call",
            "call_id": "c1",
            "tool_name": "search",
            "arguments": {"q": "x"},
            "result": None,
            "error": {"type": "ToolError", "message": "boom"},
        }
    ]


@pytest.mark.asyncio
@pytest.mark.skip(reason="Linear tool surface removed Phase D")
async def test_run_chat_turn_persists_ordered_content_blocks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeConversationRepo()
    repo.project_id = "p1"
    manager = FakeMCPManager()

    async def fake_stream_completion(**kwargs: Any):
        call_log = getattr(fake_stream_completion, "calls", 0) + 1
        fake_stream_completion.calls = call_log  # type: ignore[attr-defined]
        if call_log == 1:
            yield MessageCreatedEvent(message_id="temp-1")
            yield MessageDeltaEvent(message_id="temp-1", delta="Let me ")
            yield MessageDeltaEvent(message_id="temp-1", delta="look that up.")
            yield ToolStartEvent(
                call_id="call-1",
                tool_name="linear_search",
                arguments={"query": "latest", "team_key": "SAI"},
            )
            yield ToolResultEvent(call_id="call-1", result=None, error=None)
            yield DoneEvent(
                message_id="temp-1",
                model="openai/gpt-6.1-sol",
                finish_reason="tool_calls",
            )
        else:
            yield MessageCreatedEvent(message_id="temp-2")
            yield MessageDeltaEvent(message_id="temp-2", delta="The latest issue is NEURA-1.")
            yield DoneEvent(
                message_id="temp-2",
                model="openai/gpt-6.1-sol",
                finish_reason="stop",
            )

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Ordered Title", None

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
            user_message="what is the latest issue on Linear",
            user_id="u1",
            model="openai/gpt-6.1-sol",
        )
    ]

    blocks = repo.updated["content_blocks"]
    assert blocks == [
        {"type": "text", "text": "Let me look that up."},
        {
            "type": "tool_call",
            "call_id": "call-1",
            "tool_name": "linear_search",
            "arguments": {"query": "latest", "team_key": "SAI"},
            "result": {"results": [{"identifier": "NEURA-1"}]},
            "error": None,
        },
        {"type": "text", "text": "The latest issue is NEURA-1."},
    ]
    # Grounding stays only in tool_calls, never in content_blocks.
    assert all(
        block.get("call_id") != "graph-grounding"
        for block in blocks
        if block["type"] == "tool_call"
    )
    # content + tool_calls remain unchanged (additive contract).
    assert repo.updated["content"] == "Let me look that up.The latest issue is NEURA-1."
    assert all(event.type != "error" for event in events)
