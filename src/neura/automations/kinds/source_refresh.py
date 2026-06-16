"""Provider-neutral source refresh automation target.

This kind gives adopted managed schedules a real Neura-owned execution
row without binding the automation framework directly to any one source
provider. It records explicit source metadata, returns a structured
metadata-only brief, and leaves provider-specific fetching to a later
adapter slice.
"""

from __future__ import annotations

import re
from typing import ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from neura.automations.base import AutomationKind, BriefBlock, ModelConfig, ToolGrants
from neura.automations.registry import register
from neura.automations.types import Brief, RunContext

SourceRefreshSourceKey = Literal[
    "github",
    "linear",
    "notion",
    "slack",
    "calendar",
    "circleback",
    "briefs",
    "knowledge",
    "operations",
]

_SAFE_MANAGED_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,119}$")
_SOURCE_LABELS: dict[str, str] = {
    "github": "GitHub",
    "linear": "Linear",
    "notion": "Notion",
    "slack": "Slack",
    "calendar": "Calendar",
    "circleback": "Meetings",
    "briefs": "Briefs",
    "knowledge": "Knowledge",
    "operations": "Operations",
}


class SourceRefreshInputs(BaseModel):
    """Configuration for one Neura source-refresh target row."""

    model_config = ConfigDict(extra="forbid")

    source_key: SourceRefreshSourceKey | None = Field(
        default=None,
        description="Single Neura source area this target refreshes.",
    )
    source_keys: list[SourceRefreshSourceKey] = Field(
        default_factory=list,
        description="One or more Neura source areas this target refreshes.",
        max_length=len(_SOURCE_LABELS),
    )
    managed_schedule_key: str | None = Field(
        default=None,
        description="Optional safe schedule key used for schedule handoff.",
        max_length=120,
    )
    action: Literal["refresh"] = Field(
        default="refresh",
        description="Source-control matcher hint; fixed to refresh.",
    )
    refresh_source: bool = Field(
        default=True,
        description="Source-control matcher hint; keep true for refresh targets.",
    )

    @model_validator(mode="after")
    def validate_refresh_contract(self) -> Self:
        if not _effective_source_keys(self):
            raise ValueError("at least one source key is required")
        if self.managed_schedule_key is not None:
            key = self.managed_schedule_key.strip().lower()
            if not _SAFE_MANAGED_KEY_RE.fullmatch(key):
                raise ValueError("managed_schedule_key must be a safe Neura schedule key")
            self.managed_schedule_key = key
        return self


class SourceRefreshStatusBlock(BriefBlock):
    """Metadata-only proof that a source-refresh target ran."""

    type: Literal["source_refresh.status"] = "source_refresh.status"
    source_keys: list[SourceRefreshSourceKey]
    source_labels: list[str]
    managed_schedule_key: str | None = None
    execution_state: Literal["accepted"] = "accepted"
    source_fetch_started: bool = False
    persisted_payload: Literal["metadata_only"] = "metadata_only"


@register
class SourceRefresh(AutomationKind):
    """Neura-owned execution target for source-refresh schedules."""

    name: ClassVar[str] = "source_refresh"
    version: ClassVar[int] = 1
    inputs_schema: ClassVar[type[BaseModel]] = SourceRefreshInputs
    block_types: ClassVar[list[type[BriefBlock]]] = [SourceRefreshStatusBlock]
    default_model_config: ClassVar[ModelConfig] = ModelConfig(
        provider="deepseek",
        model_id="deepseek/deepseek-v4-pro",
        reasoning_effort="low",
        max_output_tokens=512,
        fallback_model=None,
    )
    default_tool_grants: ClassVar[ToolGrants] = ToolGrants(
        mcp_servers=[],
        dollar_cap=0.0,
    )
    default_schedule_cron: ClassVar[str] = "0 9 * * *"
    default_schedule_tz: ClassVar[str] = "UTC"

    async def run(self, ctx: RunContext) -> Brief:
        inputs: SourceRefreshInputs = ctx.inputs  # type: ignore[assignment]
        source_keys = _effective_source_keys(inputs)
        block_payload = SourceRefreshStatusBlock(
            source_keys=source_keys,
            source_labels=[_SOURCE_LABELS[key] for key in source_keys],
            managed_schedule_key=inputs.managed_schedule_key,
        ).model_dump(mode="json")
        block = BriefBlock.model_validate(block_payload)
        await ctx.chat.write_tool_result(
            call_id="source_refresh.accepted",
            result=block_payload,
        )
        return Brief(blocks=[block])


def _effective_source_keys(inputs: SourceRefreshInputs) -> list[SourceRefreshSourceKey]:
    keys: list[SourceRefreshSourceKey] = []
    if inputs.source_key is not None:
        keys.append(inputs.source_key)
    keys.extend(inputs.source_keys)
    return list(dict.fromkeys(keys))


__all__ = [
    "SourceRefresh",
    "SourceRefreshInputs",
    "SourceRefreshSourceKey",
    "SourceRefreshStatusBlock",
]
