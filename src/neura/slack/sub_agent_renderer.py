"""SubAgentRenderer -- routes and renders sub-agent messages to Slack threads.

Provides:
- SubAgentStreamRouter: routes messages from multiple sub-agents to the correct
  Slack thread based on session/agent mappings.
- SubAgentRenderer: formats and posts agent output to Slack with agent-name
  prefixes and 2-second throttle batching to avoid rate limits.

NEURA-287 (supporting module)
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

import structlog

logger = structlog.get_logger(__name__)

# Minimum interval between Slack posts per thread to avoid rate limits.
_THROTTLE_SECONDS = 2.0

# Maximum number of lines to batch before forcing a post.
_MAX_BATCH_LINES = 50


@dataclass
class ThreadMapping:
    """Maps a sub-agent to a specific Slack channel + thread."""

    agent_name: str
    session_id: str
    channel: str
    thread_ts: str


@dataclass
class _PendingBatch:
    """Accumulator for messages waiting to be flushed to Slack."""

    lines: list[str] = field(default_factory=list)
    last_flush: float = 0.0


class SubAgentStreamRouter:
    """Routes messages from sub-agents to the correct Slack thread.

    Maintains a mapping from session_id to ThreadMapping so that each
    agent's output lands in the right conversation thread.
    """

    def __init__(self) -> None:
        self._mappings: dict[str, ThreadMapping] = {}

    def register(
        self,
        session_id: str,
        agent_name: str,
        channel: str,
        thread_ts: str,
    ) -> ThreadMapping:
        """Register a sub-agent's output destination.

        Args:
            session_id: Unique session identifier.
            agent_name: Name of the agent (used as prefix in messages).
            channel: Slack channel ID.
            thread_ts: Thread timestamp for the Slack thread.

        Returns:
            The created ThreadMapping.
        """
        mapping = ThreadMapping(
            agent_name=agent_name,
            session_id=session_id,
            channel=channel,
            thread_ts=thread_ts,
        )
        self._mappings[session_id] = mapping
        logger.info(
            "sub_agent_router.registered",
            session_id=session_id,
            agent_name=agent_name,
            channel=channel,
        )
        return mapping

    def unregister(self, session_id: str) -> bool:
        """Remove a session's thread mapping. Returns True if it existed."""
        removed = self._mappings.pop(session_id, None)
        return removed is not None

    def get_mapping(self, session_id: str) -> ThreadMapping | None:
        """Look up the thread mapping for a session."""
        return self._mappings.get(session_id)

    def list_mappings(self) -> list[ThreadMapping]:
        """Return all active thread mappings."""
        return list(self._mappings.values())


class SubAgentRenderer:
    """Renders sub-agent output to Slack with throttle batching.

    Messages are prefixed with ``[AgentName]`` and batched with a 2-second
    throttle window to stay within Slack's rate limits.  Call
    :meth:`flush_all` to force-send any remaining buffered messages.
    """

    def __init__(
        self,
        slack_client: Any,
        router: SubAgentStreamRouter | None = None,
    ) -> None:
        self._slack = slack_client
        self._router = router or SubAgentStreamRouter()
        self._batches: dict[str, _PendingBatch] = {}
        self._lock = asyncio.Lock()

    @property
    def router(self) -> SubAgentStreamRouter:
        """Access the underlying stream router."""
        return self._router

    async def send(self, session_id: str, text: str) -> None:
        """Queue a message from a sub-agent for delivery to Slack.

        The message is prefixed with the agent name and batched with
        other messages in the same throttle window.

        Args:
            session_id: The session whose thread mapping to use.
            text: Raw text output from the agent.
        """
        mapping = self._router.get_mapping(session_id)
        if mapping is None:
            logger.warning(
                "sub_agent_renderer.no_mapping",
                session_id=session_id,
            )
            return

        prefixed = f"[{mapping.agent_name}] {text}"

        async with self._lock:
            batch = self._batches.setdefault(session_id, _PendingBatch())
            batch.lines.append(prefixed)

            now = time.monotonic()
            elapsed = now - batch.last_flush

            if elapsed >= _THROTTLE_SECONDS or len(batch.lines) >= _MAX_BATCH_LINES:
                await self._flush_batch(session_id, mapping, batch)

    async def flush(self, session_id: str) -> None:
        """Force-flush any pending messages for a specific session."""
        mapping = self._router.get_mapping(session_id)
        if mapping is None:
            return

        async with self._lock:
            batch = self._batches.get(session_id)
            if batch and batch.lines:
                await self._flush_batch(session_id, mapping, batch)

    async def flush_all(self) -> None:
        """Force-flush all pending message batches."""
        async with self._lock:
            for session_id, batch in list(self._batches.items()):
                if not batch.lines:
                    continue
                mapping = self._router.get_mapping(session_id)
                if mapping:
                    await self._flush_batch(session_id, mapping, batch)

    async def _flush_batch(
        self,
        session_id: str,
        mapping: ThreadMapping,
        batch: _PendingBatch,
    ) -> None:
        """Send batched lines to Slack and reset the batch.

        Must be called while holding ``self._lock``.
        """
        if not batch.lines:
            return

        message = "\n".join(batch.lines)
        batch.lines.clear()
        batch.last_flush = time.monotonic()

        try:
            await self._slack.post_message(
                channel=mapping.channel,
                text=message,
                thread_ts=mapping.thread_ts,
            )
            logger.debug(
                "sub_agent_renderer.flushed",
                session_id=session_id,
                channel=mapping.channel,
            )
        except Exception as exc:
            logger.warning(
                "sub_agent_renderer.flush_failed",
                session_id=session_id,
                error=str(exc),
            )
