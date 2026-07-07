"""Neura-owned record for adopted managed schedules.

This class intentionally is not registered in the public automation
kind registry. It gives the schedule-adoption service a typed source of
defaults while adopted rows remain paused until a real execution handoff
is configured.
"""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import BaseModel, Field

from neura.automations.base import AutomationKind, BriefBlock, ModelConfig, ToolGrants
from neura.automations.types import Brief, RunContext


class ManagedScheduleAdoptionInputs(BaseModel):
    """Metadata persisted for one adopted schedule."""

    managed_schedule_key: str = Field(..., pattern=r"^[a-z0-9][a-z0-9_-]{0,127}$")
    source_keys: list[str] = Field(default_factory=list, max_length=16)
    adoption: dict[str, str] = Field(default_factory=dict)


class ManagedScheduleAdoptionStatus(BriefBlock):
    type: Literal["managed_schedule_adoption.status"] = "managed_schedule_adoption.status"
    schedule_key: str
    source_count: int
    execution_state: Literal["pending_handoff"] = "pending_handoff"


class ManagedScheduleAdoption(AutomationKind):
    """Paused Neura-owned control record for an adopted schedule."""

    name: ClassVar[str] = "managed_schedule_adoption"
    version: ClassVar[int] = 1
    inputs_schema: ClassVar[type[BaseModel]] = ManagedScheduleAdoptionInputs
    block_types: ClassVar[list[type[BriefBlock]]] = [ManagedScheduleAdoptionStatus]
    default_model_config: ClassVar[ModelConfig] = ModelConfig(max_output_tokens=512)
    default_tool_grants: ClassVar[ToolGrants] = ToolGrants(mcp_servers=[], dollar_cap=0.0)
    default_schedule_cron: ClassVar[str] = "0 9 * * *"
    default_schedule_tz: ClassVar[str] = "UTC"

    async def run(self, ctx: RunContext) -> Brief:
        inputs: ManagedScheduleAdoptionInputs = ctx.inputs  # type: ignore[assignment]
        return Brief(
            blocks=[
                ManagedScheduleAdoptionStatus(
                    schedule_key=inputs.managed_schedule_key,
                    source_count=len(inputs.source_keys),
                )
            ]
        )
