"""Chat stream renderer — publishes agent events to Redis for SSE delivery.

Same interface as SlackMessageRenderer so it can be used with
AgentLifecycleManager.spawn_streaming().
"""

from __future__ import annotations

import json
from typing import Any

import structlog

logger = structlog.get_logger(__name__)


class ChatStreamRenderer:
    """Renders streaming agent output to Redis pub/sub for SSE clients.

    Implements the same callback interface as SlackMessageRenderer:
    - start() — signals thinking has begun
    - on_tool_call() — agent invoked a tool
    - on_tool_result() — tool returned a result
    - on_complete() — agent finished, final text available
    - on_error() — agent encountered an error
    """

    def __init__(self, redis: Any, channel: str) -> None:
        self.redis = redis
        self.channel = channel

    async def _publish(self, event: str, data: dict[str, Any]) -> None:
        payload = json.dumps({"_event": event, **data})
        await self.redis.publish(self.channel, payload)

    async def start(self) -> None:
        """Signal that the agent is thinking."""
        await self._publish("thinking", {"text": ""})

    async def on_tool_call(self, tool_name: str, tool_input_summary: str) -> None:
        """Publish a tool call event."""
        await self._publish(
            "tool_call",
            {
                "tool_name": tool_name,
                "input": tool_input_summary[:500],
            },
        )

    async def on_tool_result(self, result_text: str) -> None:
        """Publish a tool result event."""
        truncated = result_text[:2000] + "..." if len(result_text) > 2000 else result_text
        await self._publish(
            "tool_result",
            {
                "tool_name": "",
                "output": truncated,
            },
        )

    async def on_complete(self, final_text: str, *, model: str = "", duration: float = 0) -> None:
        """Publish the final response and mark stream complete."""
        await self._publish(
            "complete",
            {
                "text": final_text,
                "model": model,
                "duration": duration,
            },
        )

    async def on_error(self, error_text: str) -> None:
        """Publish an error event."""
        await self._publish("error", {"message": error_text})
