"""Persistent chat turn orchestration."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from neura.agents.openrouter_chat import (
    ChatEvent,
    DoneEvent,
    ErrorEvent,
    MessageCreatedEvent,
    MessageDeltaEvent,
    ToolResultEvent,
    ToolStartEvent,
    stream_completion,
    summarize_title,
)
from neura.config import get_settings
from neura.mcp.toolset_selector import MCPToolsetSelector


def _row_to_openai_message(row: dict[str, Any]) -> dict[str, Any]:
    return {"role": row["role"], "content": row.get("content", "")}


def _attachment_summary(artifacts: list[dict[str, Any]]) -> str:
    if not artifacts:
        return ""
    blocks = ["Attached artifacts:"]
    for artifact in artifacts:
        blocks.append(f"\n[{artifact['kind']}: {artifact['name']}]\n{artifact.get('content', '')}")
    return "\n".join(blocks)


class ChatAgent:
    """Runs chat turns against persisted conversations."""

    def __init__(
        self,
        *,
        conversation_repo: Any,
        project_integration_repo: Any | None = None,
        artifact_repo: Any | None = None,
        mcp_manager: Any | None = None,
    ) -> None:
        self._conversation_repo = conversation_repo
        self._project_integration_repo = project_integration_repo
        self._artifact_repo = artifact_repo
        self._mcp_manager = mcp_manager

    async def run_chat_turn(
        self,
        conversation_id: int,
        user_message: str,
        user_id: str,
        model: str,
        reasoning_effort: str = "medium",
        attachments: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[ChatEvent]:
        """Persist and stream one chat turn."""
        settings = get_settings()
        conversation = await self._conversation_repo.get(conversation_id)
        if not conversation:
            yield ErrorEvent(error_type="bad_request", message="Conversation not found")
            return

        prior_messages = await self._conversation_repo.list_messages(conversation_id)
        first_user_message = not any(row.get("role") == "user" for row in prior_messages)
        attached_artifacts = []
        if attachments and self._artifact_repo:
            for attachment in attachments:
                artifact = await self._artifact_repo.get(int(attachment["artifact_id"]))
                if artifact:
                    attached_artifacts.append(artifact)
        await self._conversation_repo.append_message(
            conversation_id=conversation_id,
            role="user",
            content=user_message,
            author_user_id=user_id,
            attachments=attachments,
        )
        assistant = await self._conversation_repo.append_message(
            conversation_id=conversation_id,
            role="assistant",
            content="",
            model=model,
            status="streaming",
        )
        assistant_id = int(assistant["id"])

        tools = []
        if self._project_integration_repo:
            selector = MCPToolsetSelector(
                project_integration_repo=self._project_integration_repo,
                mcp_manager=self._mcp_manager,
            )
            tools = await selector.select_for_project(conversation.get("project_id"), user_id)

        messages = [{"role": "system", "content": "Answer using project tools when relevant."}]
        messages.extend(_row_to_openai_message(row) for row in prior_messages)
        attachment_context = _attachment_summary(attached_artifacts)
        messages.append(
            {
                "role": "user",
                "content": f"{user_message}\n\n{attachment_context}"
                if attachment_context
                else user_message,
            }
        )
        content_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        tool_by_name = {tool.name: tool for tool in tools}

        yield MessageCreatedEvent(message_id=str(assistant_id), role="assistant")
        async for event in stream_completion(
            model=model,
            messages=messages,
            tools=[tool.to_openai_tool() for tool in tools] or None,
            reasoning_effort=reasoning_effort,  # type: ignore[arg-type]
            max_tool_calls=settings.chat_max_tool_calls,
        ):
            if isinstance(event, MessageCreatedEvent):
                continue
            if isinstance(event, MessageDeltaEvent):
                content_parts.append(event.delta)
                yield event.model_copy(update={"message_id": str(assistant_id)})
            elif isinstance(event, ToolStartEvent):
                tool_calls.append(event.model_dump())
                yield event
                tool = tool_by_name.get(event.tool_name)
                if tool is None:
                    result_event = ToolResultEvent(
                        call_id=event.call_id,
                        result=None,
                        error={
                            "type": "ToolUnavailable",
                            "message": f"Tool {event.tool_name} is not available",
                        },
                    )
                else:
                    try:
                        result_event = ToolResultEvent(
                            call_id=event.call_id,
                            result=await tool.invoke(event.arguments),
                            error=None,
                        )
                    except Exception as exc:
                        result_event = ToolResultEvent(
                            call_id=event.call_id,
                            result=None,
                            error={"type": "ToolError", "message": str(exc)},
                        )
                tool_calls.append(result_event.model_dump())
                yield result_event
            elif isinstance(event, ToolResultEvent):
                continue
            elif isinstance(event, DoneEvent):
                title_updated = None
                if first_user_message:
                    title_updated = await summarize_title(user_message)
                    await self._conversation_repo.update_title(conversation_id, title_updated)
                await self._conversation_repo.update_message(
                    assistant_id,
                    content="".join(content_parts),
                    status="complete",
                    finish_reason="stop",
                    tool_calls=tool_calls or None,
                )
                yield DoneEvent(
                    message_id=str(assistant_id),
                    model=event.model,
                    title_updated=title_updated,
                )
                return
            elif isinstance(event, ErrorEvent):
                await self._conversation_repo.update_message(
                    assistant_id,
                    content="".join(content_parts),
                    status="errored",
                    error_type=event.error_type,
                    error_message=event.message,
                    tool_calls=tool_calls or None,
                )
                yield event
                return
