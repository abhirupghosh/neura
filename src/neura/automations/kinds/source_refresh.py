"""Provider-neutral source refresh automation target.

This kind gives adopted managed schedules a real Neura-owned execution
row without binding the automation framework directly to any one source
provider. It records explicit source metadata, returns a structured
metadata-only brief, and can hand an explicitly scoped manual request to a
separate bounded source-refresh worker.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from neura.automations.base import AutomationKind, BriefBlock, ModelConfig, ToolGrants
from neura.automations.registry import register
from neura.automations.types import Brief, RunContext
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.ingest.models import IngestEventDraft, stable_event_id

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
_SAFE_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$")
_SAFE_REPO_FULL_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SAFE_CALENDAR_USER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@:+-]{0,199}$")
_SAFE_MEETING_PARTICIPANT_DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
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
_MANUAL_REQUEST_SOURCE_KEYS = {
    "github",
    "linear",
    "notion",
    "slack",
    "calendar",
    "circleback",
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
    ingest_mode: Literal["metadata_only", "manual_request"] = Field(
        default="metadata_only",
        description=(
            "Optional ingest bridge mode. metadata_only records the automation run only; "
            "manual_request enqueues a metadata-only Neura ingest request for supported sources."
        ),
    )
    project_id: str | None = Field(
        default=None,
        description="Optional Neura project scope for bounded source refresh workers.",
        max_length=120,
    )
    repo_full_name: str | None = Field(
        default=None,
        description="Optional GitHub repo scope, in owner/repo form, for bounded refresh workers.",
        max_length=200,
    )
    max_repos: int = Field(
        default=1,
        description="Maximum linked GitHub repos a manual request may refresh.",
        ge=1,
        le=10,
    )
    max_bindings: int = Field(
        default=1,
        description="Maximum linked non-GitHub source bindings a manual request may refresh.",
        ge=1,
        le=10,
    )
    max_pages: int = Field(
        default=25,
        description="Maximum selected Notion pages a manual request may refresh.",
        ge=1,
        le=100,
    )
    max_conversations: int = Field(
        default=100,
        description="Maximum Slack conversations a manual access refresh may inspect.",
        ge=1,
        le=1000,
    )
    calendar_user_id: str | None = Field(
        default=None,
        description="Microsoft Graph user id for bounded calendar refresh.",
        max_length=200,
    )
    calendar_window_days: int = Field(
        default=90,
        description="Maximum recent calendar window for refresh requests.",
        ge=1,
        le=365,
    )
    max_events: int = Field(
        default=100,
        description="Maximum calendar events a refresh request may enqueue.",
        ge=1,
        le=1000,
    )
    circleback_window_days: int = Field(
        default=7,
        description="Maximum recent meeting window for meeting refresh requests.",
        ge=1,
        le=30,
    )
    max_meetings: int = Field(
        default=25,
        description="Maximum recent meetings a refresh request may enqueue.",
        ge=1,
        le=100,
    )
    meeting_participant_domains: list[str] = Field(
        default_factory=list,
        description="Optional allowed participant email domains for bounded meeting refresh.",
        max_length=10,
    )

    @model_validator(mode="after")
    def validate_refresh_contract(self) -> Self:
        source_keys = _effective_source_keys(self)
        if not source_keys:
            raise ValueError("at least one source key is required")
        unsupported_manual_sources = sorted(
            source_key
            for source_key in source_keys
            if source_key not in _MANUAL_REQUEST_SOURCE_KEYS
        )
        if self.ingest_mode == "manual_request" and unsupported_manual_sources:
            raise ValueError(
                "manual_request ingest mode is only supported for worker-backed sources"
            )
        if self.managed_schedule_key is not None:
            key = self.managed_schedule_key.strip().lower()
            if not _SAFE_MANAGED_KEY_RE.fullmatch(key):
                raise ValueError("managed_schedule_key must be a safe Neura schedule key")
            self.managed_schedule_key = key
        if self.project_id is not None:
            project_id = self.project_id.strip()
            if not _SAFE_PROJECT_ID_RE.fullmatch(project_id):
                raise ValueError("project_id must be a safe Neura project id")
            self.project_id = project_id
        if self.repo_full_name is not None:
            repo_full_name = self.repo_full_name.strip()
            if not _SAFE_REPO_FULL_NAME_RE.fullmatch(repo_full_name):
                raise ValueError("repo_full_name must be in owner/repo form")
            self.repo_full_name = repo_full_name
        if self.calendar_user_id is not None:
            calendar_user_id = self.calendar_user_id.strip()
            if not _SAFE_CALENDAR_USER_ID_RE.fullmatch(calendar_user_id):
                raise ValueError("calendar_user_id must be a safe Microsoft Graph user id")
            self.calendar_user_id = calendar_user_id
        self.meeting_participant_domains = _normalize_meeting_participant_domains(
            self.meeting_participant_domains
        )
        if self.meeting_participant_domains and "circleback" not in source_keys:
            raise ValueError("meeting_participant_domains is only supported for meeting refresh")
        if "calendar" in source_keys:
            if not self.calendar_user_id:
                raise ValueError("calendar refresh requires calendar_user_id")
            if self.calendar_user_id.lower() == "me":
                raise ValueError("calendar_user_id must be an explicit Microsoft Graph user id")
        return self


class SourceRefreshStatusBlock(BriefBlock):
    """Metadata-only proof that a source-refresh target ran."""

    type: Literal["source_refresh.status"] = "source_refresh.status"
    source_keys: list[SourceRefreshSourceKey]
    source_labels: list[str]
    managed_schedule_key: str | None = None
    execution_state: Literal["accepted"] = "accepted"
    source_fetch_started: bool = False
    ingest_request_recorded: bool = False
    ingest_request_count: int = 0
    ingest_request_source_keys: list[SourceRefreshSourceKey] = Field(default_factory=list)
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
        ingest_request_source_keys = await _record_ingest_requests(ctx, inputs, source_keys)
        block_payload = SourceRefreshStatusBlock(
            source_keys=source_keys,
            source_labels=[_SOURCE_LABELS[key] for key in source_keys],
            managed_schedule_key=inputs.managed_schedule_key,
            ingest_request_recorded=bool(ingest_request_source_keys),
            ingest_request_count=len(ingest_request_source_keys),
            ingest_request_source_keys=ingest_request_source_keys,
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


async def _record_ingest_requests(
    ctx: RunContext,
    inputs: SourceRefreshInputs,
    source_keys: list[SourceRefreshSourceKey],
) -> list[SourceRefreshSourceKey]:
    if inputs.ingest_mode != "manual_request":
        return []
    repo = _resolve_ingest_repository(ctx)
    if repo is None:
        await ctx.chat.write_tool_result(
            call_id="source_refresh.ingest_request",
            result={"requested_source_keys": source_keys, "recorded": 0},
            error={"type": "ingest_repository_missing"},
        )
        return []

    recorded: list[SourceRefreshSourceKey] = []
    for source_key in source_keys:
        if source_key not in _MANUAL_REQUEST_SOURCE_KEYS:
            continue
        event = _manual_ingest_request_event(ctx, inputs, source_key)
        try:
            await repo.enqueue_event(event)
        except Exception:  # noqa: BLE001 - ingest queue failure must not fail the automation run
            await ctx.chat.write_tool_result(
                call_id=f"source_refresh.{source_key}.ingest_request",
                result={"source_key": source_key, "event_type": event.event_type},
                error={"type": "ingest_request_failed"},
            )
            continue
        recorded.append(source_key)
        await ctx.chat.write_tool_result(
            call_id=f"source_refresh.{source_key}.ingest_request",
            result={
                "source_key": source_key,
                "event_type": event.event_type,
                "recorded": True,
            },
        )
    return recorded


def _resolve_ingest_repository(ctx: RunContext):
    db_or_repo = getattr(ctx, "db_pool", None)
    if db_or_repo is None:
        return None
    if hasattr(db_or_repo, "enqueue_event"):
        return db_or_repo
    from neura.ingest.repository import IngestEventRepository

    return IngestEventRepository(db_or_repo)


def _manual_ingest_request_event(
    ctx: RunContext,
    inputs: SourceRefreshInputs,
    source_key: SourceRefreshSourceKey,
) -> IngestEventDraft:
    requested_at = datetime.now(UTC).isoformat()
    event_type = "manual_refresh_request"
    source_event_id = stable_event_id(
        source_key,
        event_type,
        ctx.automation_run_id,
        source_key,
    )
    source_ref = stable_event_id("neura", "source_refresh", source_key)
    request_payload: dict[str, object] = {
        "source_key": source_key,
        "managed_schedule_key": inputs.managed_schedule_key,
        "project_id": inputs.project_id,
        "requested_at": requested_at,
    }
    provenance: dict[str, object] = {
        "adapter": "source_refresh",
        "source_key": source_key,
        "source_event_id": source_event_id,
        "source_ref": source_ref,
        "automation_kind": SourceRefresh.name,
        "automation_id": ctx.automation_id,
        "automation_run_id": ctx.automation_run_id,
        "managed_schedule_key": inputs.managed_schedule_key,
        "project_id": inputs.project_id,
        "data_classification": "metadata_only",
    }
    if source_key == "github":
        request_payload["repo_full_name"] = inputs.repo_full_name
        request_payload["max_repos"] = inputs.max_repos
        provenance["repo_full_name"] = inputs.repo_full_name
        provenance["max_repos"] = inputs.max_repos
    elif source_key in {"linear", "notion"}:
        request_payload["max_bindings"] = inputs.max_bindings
        provenance["max_bindings"] = inputs.max_bindings
        if source_key == "notion":
            request_payload["max_pages"] = inputs.max_pages
            provenance["max_pages"] = inputs.max_pages
    elif source_key == "slack":
        request_payload["max_conversations"] = inputs.max_conversations
        provenance["max_conversations"] = inputs.max_conversations
    elif source_key == "calendar":
        request_payload["calendar_user_id"] = inputs.calendar_user_id
        request_payload["calendar_window_days"] = inputs.calendar_window_days
        request_payload["max_events"] = inputs.max_events
        provenance["calendar_user_id"] = inputs.calendar_user_id
        provenance["calendar_window_days"] = inputs.calendar_window_days
        provenance["max_events"] = inputs.max_events
    elif source_key == "circleback":
        request_payload["circleback_window_days"] = inputs.circleback_window_days
        request_payload["max_meetings"] = inputs.max_meetings
        provenance["circleback_window_days"] = inputs.circleback_window_days
        provenance["max_meetings"] = inputs.max_meetings
        if inputs.meeting_participant_domains:
            request_payload["meeting_participant_domains"] = list(
                inputs.meeting_participant_domains
            )
            provenance["meeting_participant_domain_count"] = len(inputs.meeting_participant_domains)
    payload = {
        "normalized_event": {
            "source": source_key,
            "event_type": event_type,
            "action": "requested",
            "payload": request_payload,
        },
        "request": request_payload,
    }
    return IngestEventDraft(
        tenant_id=DEFAULT_TENANT_ID,
        source=source_key,
        source_event_id=source_event_id,
        source_ref=source_ref,
        event_type=event_type,
        status="manual_request",
        payload=payload,
        provenance=provenance,
    )


def _normalize_meeting_participant_domains(values: list[str]) -> list[str]:
    domains: list[str] = []
    for raw_value in values:
        value = raw_value.strip().lower()
        if (
            not value
            or len(value) > 253
            or not _SAFE_MEETING_PARTICIPANT_DOMAIN_RE.fullmatch(value)
        ):
            raise ValueError("meeting_participant_domains must contain safe domains")
        domains.append(value)
    return list(dict.fromkeys(domains))


__all__ = [
    "SourceRefresh",
    "SourceRefreshInputs",
    "SourceRefreshSourceKey",
    "SourceRefreshStatusBlock",
]
