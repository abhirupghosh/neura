"""Persistent chat turn orchestration."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import structlog

from neura.agents.gateway_chat import (
    ChatEvent,
    DoneEvent,
    ErrorEvent,
    MessageCreatedEvent,
    MessageDeltaEvent,
    ToolResultEvent,
    ToolStartEvent,
    stream_completion,
    summarize_title_with_usage,
)
from neura.brainstorm import (
    DeterministicGraphGroundingService,
    GroundingContext,
    parse_slash_command,
)
from neura.config import get_settings
from neura.llm.gateway import PROVIDER_NAME
from neura.llm.models import BACKGROUND_MODEL, resolve_model
from neura.llm_usage import LLMUsage
from neura.mcp.toolset_selector import MCPToolsetSelector
from neura.observability.langfuse import (
    cost_details_from_llm_usage,
    end_langfuse_observation,
    get_langfuse_client,
    observation_ids,
    start_langfuse_observation,
    update_langfuse_observation,
    usage_details_from_llm_usage,
)

log = structlog.get_logger(__name__)


GROUNDING_CALL_ID = "graph-grounding"


class ContentBlocksBuilder:
    """Builds an ordered ``content_blocks`` array in model-emission order.

    The builder accumulates text deltas into the current text block and merges a
    ``tool.start`` with its matching ``tool.result`` (by ``call_id``) into a single
    ``tool_call`` block. Text emitted after a tool call opens a new text block.
    Empty / whitespace-only text blocks are omitted from the final output, and the
    graph-grounding pseudo-tool (``call_id == "graph-grounding"``) is never recorded
    here — it lives only in the flat ``tool_calls`` array.

    The shape matches the frontend collator contract exactly:

    * text block:  ``{"type": "text", "text": "<markdown>"}``
    * tool block:  ``{"type": "tool_call", "call_id": ..., "tool_name": ...,
      "arguments": {...}, "result": <any|null>, "error": {...}|null}``
    """

    def __init__(self) -> None:
        self._blocks: list[dict[str, Any]] = []
        self._text_buffer: list[str] = []
        # Maps a tool ``call_id`` to the index of its block in ``self._blocks`` so a
        # later ``tool.result`` can merge into the block opened by ``tool.start``.
        self._tool_block_index: dict[str, int] = {}

    def add_text(self, delta: str) -> None:
        if delta:
            self._text_buffer.append(delta)

    def _flush_text(self) -> None:
        text = "".join(self._text_buffer)
        self._text_buffer = []
        if text.strip():
            self._blocks.append({"type": "text", "text": text})

    def add_tool_start(self, call_id: str, tool_name: str, arguments: dict[str, Any]) -> None:
        if call_id == GROUNDING_CALL_ID:
            return
        self._flush_text()
        block = {
            "type": "tool_call",
            "call_id": call_id,
            "tool_name": tool_name,
            "arguments": arguments,
            "result": None,
            "error": None,
        }
        self._tool_block_index[call_id] = len(self._blocks)
        self._blocks.append(block)

    def add_tool_result(self, call_id: str, result: Any, error: dict[str, Any] | None) -> None:
        if call_id == GROUNDING_CALL_ID:
            return
        index = self._tool_block_index.get(call_id)
        if index is None:
            # A result without a preceding start (should not happen in normal flows):
            # close any pending text and record a standalone tool_call block so the
            # result is not silently dropped.
            self._flush_text()
            self._tool_block_index[call_id] = len(self._blocks)
            self._blocks.append(
                {
                    "type": "tool_call",
                    "call_id": call_id,
                    "tool_name": "",
                    "arguments": {},
                    "result": result,
                    "error": error,
                }
            )
            return
        self._blocks[index]["result"] = result
        self._blocks[index]["error"] = error

    def build(self) -> list[dict[str, Any]]:
        self._flush_text()
        return self._blocks


def _row_to_openai_message(row: dict[str, Any]) -> dict[str, Any]:
    return {"role": row["role"], "content": row.get("content", "")}


def _attachment_summary(artifacts: list[dict[str, Any]]) -> str:
    if not artifacts:
        return ""
    blocks = ["Attached artifacts:"]
    for artifact in artifacts:
        blocks.append(f"\n[{artifact['kind']}: {artifact['name']}]\n{artifact.get('content', '')}")
    return "\n".join(blocks)


NEURA_SYSTEM_PROMPT = """\
You are Neura, an AI assistant for the Neura engineering and product team. \
Be direct, concrete, and concise.

## Using your tools
The integrations available to you for this turn are listed under "Tools available \
this turn" below. When a question can be answered with one of those tools, call it — \
never tell the user you lack access to a system whose tools are listed for you. \
Lookups are often multi-step: you typically have to find the right database or \
workspace, then query it, then read the matching entries. Chain several tool calls \
as needed and keep going until you actually have the answer before responding.

## Notion
Meeting notes and product discussions live in Notion. Recent meetings are recorded \
in the **Product Meetings** database. When asked about recent meetings, standups, or \
what was discussed on a call, search Notion to locate the Product Meetings database, \
query it sorted by most-recently edited/created, then read the relevant page bodies — \
do not answer from memory.

## GitHub Issues
Issues and project tracking live in **GitHub Issues** on the linked product \
repos (canonical ticket id format: ``owner/repo#number``). When asked about the \
latest issue, project status, or a specific ticket, use the GitHub / project \
tools available this turn. Prefer the project's Issues cache and GitHub issue \
tools over guessing.

## Repositories
The team works across four primary repositories:
- **pepper** — the new Neura platform, backend-only.
- **neura-frontend** — pepper's new frontend.
- **neura** — this multi-source agent platform (what you run on).
- **document-intelligence** — the order-automation and document-intelligence product.

Format responses for chat (Slack/web): use Markdown, tables for structured data, and \
link to the underlying Notion / GitHub entities when relevant."""


def _build_system_prompt(
    tools: list[Any],
    grounding_prompt_context: str | None,
) -> str:
    """Assemble the chat system prompt with the live tool surface and grounding."""
    parts = [NEURA_SYSTEM_PROMPT]
    if tools:
        tool_names = ", ".join(sorted(tool.name for tool in tools))
        parts.append(f"## Tools available this turn\n{tool_names}")
    if grounding_prompt_context:
        parts.append(grounding_prompt_context)
    return "\n\n".join(parts)


class ChatAgent:
    """Runs chat turns against persisted conversations."""

    def __init__(
        self,
        *,
        conversation_repo: Any,
        project_integration_repo: Any | None = None,
        artifact_repo: Any | None = None,
        mcp_manager: Any | None = None,
        llm_usage_repo: Any | None = None,
        graph_grounding_service: Any | None = None,
    ) -> None:
        self._conversation_repo = conversation_repo
        self._project_integration_repo = project_integration_repo
        self._artifact_repo = artifact_repo
        self._mcp_manager = mcp_manager
        self._llm_usage_repo = llm_usage_repo
        self._graph_grounding_service = (
            graph_grounding_service or DeterministicGraphGroundingService()
        )

    async def _record_usage(
        self,
        *,
        usage: LLMUsage | None,
        source: str,
        user_id: str,
        conversation: dict[str, Any],
        message_id: int | None,
        model: str | None,
    ) -> None:
        if usage is None or self._llm_usage_repo is None:
            return
        try:
            await self._llm_usage_repo.record_event(
                user_id=user_id,
                project_id=conversation.get("project_id"),
                conversation_id=int(conversation["id"]),
                message_id=message_id,
                provider=usage.provider,
                source=source,
                model=model or usage.model,
                usage=usage,
                metadata={"cost_source": usage.cost_source} if usage.cost_source else None,
            )
        except Exception:
            log.warning(
                "chat.llm_usage_record_failed",
                conversation_id=conversation.get("id"),
                source=source,
                exc_info=True,
            )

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
        project_id = (
            str(conversation["project_id"]) if conversation.get("project_id") is not None else None
        )
        tenant_id = str(conversation.get("tenant_id") or "platform")
        chat_metadata = {
            "source": "chat",
            "conversation_id": conversation_id,
            "assistant_message_id": assistant_id,
            "user_id": user_id,
            "project_id": project_id,
            "tenant_id": tenant_id,
            "legacy_session_id": conversation.get("legacy_session_id"),
            "model": model,
            "reasoning_effort": reasoning_effort,
            "first_user_message": first_user_message,
            "attachment_count": len(attachments or []),
        }
        chat_trace = start_langfuse_observation(
            get_langfuse_client(),
            name="neura.chat.turn",
            as_type="span",
            input={"message": user_message, "attachments": attachments or []},
            metadata=chat_metadata,
        )
        langfuse_trace_id, langfuse_observation_id = observation_ids(chat_trace)

        try:
            grounding_context = GroundingContext(
                asker_user_id=user_id,
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                project_id=project_id,
                has_prior_sapna_touchpoint=_has_prior_touchpoint(
                    prior_messages,
                    "sapna",
                    user_id,
                ),
            )
            slash_command = parse_slash_command(user_message)
            if slash_command is not None:
                slash_observation = start_langfuse_observation(
                    chat_trace,
                    name="neura.chat.slash_command",
                    as_type="span",
                    input={"command": slash_command.name, "argument": slash_command.argument},
                    metadata={"conversation_id": conversation_id},
                )
                try:
                    grounding = await self._graph_grounding_service.respond_to_slash_command(
                        slash_command,
                        grounding_context,
                    )
                    update_langfuse_observation(slash_observation, output=grounding.to_metadata())
                except Exception as exc:
                    update_langfuse_observation(
                        slash_observation,
                        level="ERROR",
                        status_message=str(exc),
                    )
                    raise
                finally:
                    end_langfuse_observation(slash_observation)

                response = grounding.slash_command_response or {}
                content = str(response.get("content") or "")
                tool_calls = [grounding.to_tool_result()]
                yield MessageCreatedEvent(message_id=str(assistant_id), role="assistant")
                if content:
                    yield MessageDeltaEvent(message_id=str(assistant_id), delta=content)
                slash_blocks = [{"type": "text", "text": content}] if content.strip() else []
                await self._conversation_repo.update_message(
                    assistant_id,
                    content=content,
                    status="complete",
                    finish_reason="stop",
                    tool_calls=tool_calls,
                    content_blocks=slash_blocks,
                    langfuse_trace_id=langfuse_trace_id,
                    langfuse_observation_id=langfuse_observation_id,
                )
                update_langfuse_observation(
                    chat_trace,
                    output={"message_id": assistant_id, "content": content},
                )
                yield DoneEvent(message_id=str(assistant_id), model=model)
                return

            grounding_observation = start_langfuse_observation(
                chat_trace,
                name="neura.chat.graph_grounding",
                as_type="retriever",
                input={
                    "message": user_message,
                    "context": {
                        "asker_user_id": grounding_context.asker_user_id,
                        "tenant_id": grounding_context.tenant_id,
                        "conversation_id": grounding_context.conversation_id,
                        "project_id": grounding_context.project_id,
                    },
                },
            )
            try:
                grounding = await self._graph_grounding_service.ground(
                    user_message,
                    grounding_context,
                )
                update_langfuse_observation(
                    grounding_observation,
                    output=grounding.to_metadata(),
                )
            except Exception as exc:
                update_langfuse_observation(
                    grounding_observation,
                    level="ERROR",
                    status_message=str(exc),
                )
                raise
            finally:
                end_langfuse_observation(grounding_observation)

            grounding_prompt_context = grounding.to_prompt_context()
            tools = []
            if self._project_integration_repo:
                tool_selection_observation = start_langfuse_observation(
                    chat_trace,
                    name="neura.chat.tool_selection",
                    as_type="span",
                    input={"project_id": conversation.get("project_id"), "user_id": user_id},
                )
                try:
                    selector = MCPToolsetSelector(
                        project_integration_repo=self._project_integration_repo,
                        mcp_manager=self._mcp_manager,
                    )
                    tools = await selector.select_for_project(
                        conversation.get("project_id"),
                        user_id,
                    )
                    update_langfuse_observation(
                        tool_selection_observation,
                        output={"tools": [tool.name for tool in tools]},
                    )
                except Exception as exc:
                    update_langfuse_observation(
                        tool_selection_observation,
                        level="ERROR",
                        status_message=str(exc),
                    )
                    raise
                finally:
                    end_langfuse_observation(tool_selection_observation)

            system_content = _build_system_prompt(tools, grounding_prompt_context)
            messages = [{"role": "system", "content": system_content}]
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
            content_blocks_builder = ContentBlocksBuilder()
            tool_by_name = {tool.name: tool for tool in tools}
            openai_tools = [tool.to_openai_tool() for tool in tools] or None
            max_total_tool_calls = settings.chat_max_tool_calls
            total_tool_calls = 0
            last_done_event: DoneEvent | None = None

            yield MessageCreatedEvent(message_id=str(assistant_id), role="assistant")
            if grounding.source_pills or grounding.graph_context or grounding.cited_entity_ids:
                yield ToolResultEvent(
                    call_id="graph-grounding",
                    result=grounding.to_metadata(),
                    error=None,
                )

            turn_index = 0
            error_to_finalize: ErrorEvent | None = None
            while True:
                turn_index += 1
                turn_tool_starts: list[ToolStartEvent] = []
                turn_tool_results: list[ToolResultEvent] = []
                turn_content_parts: list[str] = []
                remaining_budget = max_total_tool_calls - total_tool_calls
                tools_for_turn = openai_tools if remaining_budget > 0 else None

                generation_observation = start_langfuse_observation(
                    chat_trace,
                    name="neura.gateway.chat_completion",
                    as_type="generation",
                    input={
                        "messages": messages,
                        "tools": tools_for_turn or [],
                        "reasoning_effort": reasoning_effort,
                        "turn_index": turn_index,
                    },
                    model=model,
                    model_parameters={
                        "reasoning_effort": reasoning_effort,
                        "max_tool_calls": max_total_tool_calls,
                    },
                    metadata={
                        "provider": PROVIDER_NAME,
                        "conversation_id": conversation_id,
                        "assistant_message_id": assistant_id,
                        "turn_index": turn_index,
                    },
                )

                saw_done = False
                try:
                    async for event in stream_completion(
                        model=model,
                        messages=messages,
                        tools=tools_for_turn,
                        reasoning_effort=reasoning_effort,  # type: ignore[arg-type]
                        max_tool_calls=max(remaining_budget, 0),
                    ):
                        if isinstance(event, MessageCreatedEvent):
                            continue
                        if isinstance(event, MessageDeltaEvent):
                            content_parts.append(event.delta)
                            turn_content_parts.append(event.delta)
                            content_blocks_builder.add_text(event.delta)
                            yield event.model_copy(update={"message_id": str(assistant_id)})
                        elif isinstance(event, ToolStartEvent):
                            total_tool_calls += 1
                            tool_calls.append(event.model_dump())
                            turn_tool_starts.append(event)
                            content_blocks_builder.add_tool_start(
                                event.call_id, event.tool_name, event.arguments
                            )
                            yield event
                            tool_observation = start_langfuse_observation(
                                chat_trace,
                                name=f"neura.tool.{event.tool_name}",
                                as_type="tool",
                                input=event.arguments,
                                metadata={
                                    "call_id": event.call_id,
                                    "tool_name": event.tool_name,
                                    "conversation_id": conversation_id,
                                },
                            )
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
                            update_langfuse_observation(
                                tool_observation,
                                output=result_event.result,
                                level="ERROR" if result_event.error else None,
                                status_message=result_event.error.get("message")
                                if result_event.error
                                else None,
                                metadata={
                                    "call_id": event.call_id,
                                    "tool_name": event.tool_name,
                                    "error": result_event.error,
                                },
                            )
                            end_langfuse_observation(tool_observation)
                            tool_calls.append(result_event.model_dump())
                            turn_tool_results.append(result_event)
                            content_blocks_builder.add_tool_result(
                                result_event.call_id,
                                result_event.result,
                                result_event.error,
                            )
                            yield result_event
                        elif isinstance(event, ToolResultEvent):
                            continue
                        elif isinstance(event, DoneEvent):
                            last_done_event = event
                            assistant_text_this_turn = "".join(turn_content_parts)
                            update_langfuse_observation(
                                generation_observation,
                                output=assistant_text_this_turn,
                                model=event.model,
                                usage_details=usage_details_from_llm_usage(event.usage),
                                cost_details=cost_details_from_llm_usage(event.usage),
                                metadata={
                                    "finish_reason": event.finish_reason,
                                    "turn_index": turn_index,
                                },
                            )
                            await self._record_usage(
                                usage=event.usage,
                                source="chat",
                                user_id=user_id,
                                conversation=conversation,
                                message_id=assistant_id,
                                model=event.model,
                            )
                            saw_done = True
                            break
                        elif isinstance(event, ErrorEvent):
                            assistant_content = "".join(content_parts)
                            update_langfuse_observation(
                                generation_observation,
                                output=assistant_content,
                                level="ERROR",
                                status_message=event.message,
                                metadata={
                                    **chat_metadata,
                                    "error_type": event.error_type,
                                    "http_status": event.http_status,
                                    "turn_index": turn_index,
                                },
                            )
                            error_to_finalize = event
                            break
                finally:
                    end_langfuse_observation(generation_observation)

                if error_to_finalize is not None:
                    break
                if not saw_done or last_done_event is None:
                    break

                should_continue = (
                    bool(turn_tool_starts) and last_done_event.finish_reason == "tool_calls"
                )
                if not should_continue:
                    break

                messages.append(
                    {
                        "role": "assistant",
                        "content": "".join(turn_content_parts) or None,
                        "tool_calls": [
                            {
                                "id": ts.call_id,
                                "type": "function",
                                "function": {
                                    "name": ts.tool_name,
                                    "arguments": json.dumps(ts.arguments, default=str),
                                },
                            }
                            for ts in turn_tool_starts
                        ],
                    }
                )
                for r in turn_tool_results:
                    if r.error:
                        tool_content = json.dumps({"error": r.error}, default=str)
                    elif isinstance(r.result, str):
                        tool_content = r.result
                    else:
                        tool_content = json.dumps(r.result, default=str)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": r.call_id,
                            "content": tool_content,
                        }
                    )

            if (
                error_to_finalize is not None
                and error_to_finalize.error_type == "tool_budget_exceeded"
            ):
                # Budget tripped mid-turn: force one final completion with no tools so
                # the user gets an answer from what was already gathered instead of an
                # empty message.
                messages.append(
                    {
                        "role": "system",
                        "content": (
                            "You have reached the tool-call limit for this turn. "
                            "Answer the user now using the information already gathered. "
                            "If it is insufficient, say so and explain what is missing. "
                            "Do not request any more tools."
                        ),
                    }
                )
                fallback_observation = start_langfuse_observation(
                    chat_trace,
                    name="neura.gateway.budget_fallback",
                    as_type="generation",
                    input={"messages": messages, "reasoning_effort": reasoning_effort},
                    model=model,
                    model_parameters={"reasoning_effort": reasoning_effort, "max_tool_calls": 0},
                    metadata={
                        "provider": PROVIDER_NAME,
                        "conversation_id": conversation_id,
                        "assistant_message_id": assistant_id,
                    },
                )
                try:
                    async for event in stream_completion(
                        model=model,
                        messages=messages,
                        tools=None,
                        reasoning_effort=reasoning_effort,  # type: ignore[arg-type]
                        max_tool_calls=0,
                    ):
                        if isinstance(event, MessageDeltaEvent):
                            content_parts.append(event.delta)
                            content_blocks_builder.add_text(event.delta)
                            yield event.model_copy(update={"message_id": str(assistant_id)})
                        elif isinstance(event, DoneEvent):
                            last_done_event = event
                            error_to_finalize = None
                            update_langfuse_observation(
                                fallback_observation,
                                output="".join(content_parts),
                                model=event.model,
                                usage_details=usage_details_from_llm_usage(event.usage),
                                cost_details=cost_details_from_llm_usage(event.usage),
                                metadata={"finish_reason": event.finish_reason},
                            )
                            await self._record_usage(
                                usage=event.usage,
                                source="chat",
                                user_id=user_id,
                                conversation=conversation,
                                message_id=assistant_id,
                                model=event.model,
                            )
                            break
                finally:
                    end_langfuse_observation(fallback_observation)

            if error_to_finalize is not None:
                assistant_content = "".join(content_parts)
                await self._conversation_repo.update_message(
                    assistant_id,
                    content=assistant_content,
                    status="errored",
                    error_type=error_to_finalize.error_type,
                    error_message=error_to_finalize.message,
                    tool_calls=[*tool_calls, grounding.to_tool_result()],
                    content_blocks=content_blocks_builder.build(),
                    langfuse_trace_id=langfuse_trace_id,
                    langfuse_observation_id=langfuse_observation_id,
                )
                update_langfuse_observation(
                    chat_trace,
                    output={"message_id": assistant_id, "content": assistant_content},
                    level="ERROR",
                    status_message=error_to_finalize.message,
                    metadata={
                        "error_type": error_to_finalize.error_type,
                        "http_status": error_to_finalize.http_status,
                    },
                )
                yield error_to_finalize
                return

            if last_done_event is None:
                return

            assistant_content = "".join(content_parts)
            title_updated = None
            title_usage = None
            if first_user_message:
                title_observation = start_langfuse_observation(
                    chat_trace,
                    name="neura.gateway.title_summary",
                    as_type="generation",
                    input={"message": user_message[:2000]},
                    model=resolve_model(settings.chat_title_model, BACKGROUND_MODEL),
                    metadata={
                        "provider": PROVIDER_NAME,
                        "conversation_id": conversation_id,
                        "assistant_message_id": assistant_id,
                    },
                )
                try:
                    title_updated, title_usage = await summarize_title_with_usage(user_message)
                    update_langfuse_observation(
                        title_observation,
                        output=title_updated,
                        usage_details=usage_details_from_llm_usage(title_usage),
                        cost_details=cost_details_from_llm_usage(title_usage),
                    )
                except Exception as exc:
                    update_langfuse_observation(
                        title_observation,
                        level="ERROR",
                        status_message=str(exc),
                    )
                    raise
                finally:
                    end_langfuse_observation(title_observation)
                await self._conversation_repo.update_title(
                    conversation_id,
                    title_updated,
                )
            await self._conversation_repo.update_message(
                assistant_id,
                content=assistant_content,
                status="complete",
                finish_reason="stop",
                tool_calls=[*tool_calls, grounding.to_tool_result()],
                content_blocks=content_blocks_builder.build(),
                langfuse_trace_id=langfuse_trace_id,
                langfuse_observation_id=langfuse_observation_id,
            )
            await self._record_usage(
                usage=title_usage,
                source="title_summary",
                user_id=user_id,
                conversation=conversation,
                message_id=assistant_id,
                model=None,
            )
            update_langfuse_observation(
                chat_trace,
                output={
                    "message_id": assistant_id,
                    "content": assistant_content,
                    "title_updated": title_updated,
                },
                metadata={
                    **chat_metadata,
                    "tool_call_count": len(
                        [call for call in tool_calls if call.get("type") == "tool.start"]
                    ),
                    "grounding_cited_entity_count": len(grounding.cited_entity_ids or []),
                    "agent_turns": turn_index,
                },
            )
            yield DoneEvent(
                message_id=str(assistant_id),
                model=last_done_event.model,
                title_updated=title_updated,
                usage=last_done_event.usage,
                finish_reason="stop",
            )
            return
        except Exception as exc:
            update_langfuse_observation(chat_trace, level="ERROR", status_message=str(exc))
            raise
        finally:
            end_langfuse_observation(chat_trace)


def _has_prior_touchpoint(rows: list[dict[str, Any]], token: str, user_id: str) -> bool:
    normalized = token.lower()
    return any(
        row.get("role") == "user"
        and row.get("author_user_id") == user_id
        and normalized in str(row.get("content") or "").lower()
        for row in rows
    )
