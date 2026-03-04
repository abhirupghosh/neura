"""Redis-backed message queue per agent."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field
from redis.asyncio import Redis


class Message(BaseModel):
    """A message sent between agents."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    from_agent: str
    to_agent: str
    content: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    message_type: str = "text"


def _queue_key(agent_name: str) -> str:
    """Return the Redis key for an agent's mailbox queue."""
    from neura.redis_keys import agent_mailbox_key

    return agent_mailbox_key(agent_name)


class AgentMailbox:
    """Redis-backed message queue for inter-agent communication.

    Uses Redis lists with LPUSH/BRPOP for ordered, blocking message delivery.
    """

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def send(
        self,
        from_agent: str,
        to_agent: str,
        message: str,
        *,
        message_type: str = "text",
    ) -> str:
        """Send a message to another agent's mailbox.

        Args:
            from_agent: Name of the sending agent.
            to_agent: Name of the receiving agent.
            message: Message content.
            message_type: Type of message (default "text").

        Returns:
            The generated message ID.
        """
        msg = Message(
            from_agent=from_agent,
            to_agent=to_agent,
            content=message,
            message_type=message_type,
        )
        await self._redis.lpush(_queue_key(to_agent), msg.model_dump_json())
        return msg.id

    async def receive(self, agent_name: str, timeout: float = 0) -> Message | None:
        """Receive the next message from an agent's mailbox.

        Args:
            agent_name: Name of the receiving agent.
            timeout: Seconds to wait for a message. 0 means block indefinitely.

        Returns:
            The next Message or None if the queue is empty (non-blocking case).
        """
        result = await self._redis.brpop(_queue_key(agent_name), timeout=timeout)
        if result is None:
            return None
        _key, data = result
        return Message.model_validate_json(data)

    async def peek(self, agent_name: str) -> list[Message]:
        """List all pending messages without removing them.

        Args:
            agent_name: Name of the agent whose mailbox to inspect.

        Returns:
            List of pending messages (oldest first).
        """
        raw = await self._redis.lrange(_queue_key(agent_name), 0, -1)
        return [Message.model_validate_json(item) for item in reversed(raw)]

    async def depth(self, agent_name: str) -> int:
        """Return the number of pending messages for an agent."""
        return await self._redis.llen(_queue_key(agent_name))
