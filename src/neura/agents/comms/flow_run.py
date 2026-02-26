"""Flow run context — tracks state for a single flow execution."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from pydantic import BaseModel, Field
from redis.asyncio import Redis


class FlowRunContext(BaseModel):
    """Tracks state for a single flow execution across agent handoffs.

    Serializable to/from Redis so state persists across agent boundaries.
    """

    flow_run_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    event: dict = Field(default_factory=dict)
    agents_involved: list[str] = Field(default_factory=list)
    current_phase: str = "init"
    artifacts: dict[str, str] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def add_artifact(self, key: str, value: str) -> None:
        """Store an artifact in the flow context."""
        self.artifacts[key] = value
        self.updated_at = datetime.now(timezone.utc)

    def get_artifact(self, key: str) -> str | None:
        """Retrieve an artifact by key, or None if missing."""
        return self.artifacts.get(key)

    def set_phase(self, phase: str) -> None:
        """Update the current phase of the flow."""
        self.current_phase = phase
        self.updated_at = datetime.now(timezone.utc)


def _flow_run_key(flow_run_id: str) -> str:
    return f"flow:run:{flow_run_id}"


async def save_flow_run(redis: Redis, ctx: FlowRunContext) -> None:
    """Persist a FlowRunContext to Redis.

    Args:
        redis: Redis client.
        ctx: The flow run context to save.
    """
    await redis.set(_flow_run_key(ctx.flow_run_id), ctx.model_dump_json())


async def load_flow_run(redis: Redis, flow_run_id: str) -> FlowRunContext:
    """Load a FlowRunContext from Redis.

    Args:
        redis: Redis client.
        flow_run_id: The flow run ID.

    Returns:
        The deserialized FlowRunContext.

    Raises:
        KeyError: If the flow run does not exist.
    """
    raw = await redis.get(_flow_run_key(flow_run_id))
    if raw is None:
        raise KeyError(f"Flow run '{flow_run_id}' not found")
    return FlowRunContext.model_validate_json(raw)
