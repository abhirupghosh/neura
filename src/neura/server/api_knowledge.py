"""Neura knowledge, memory, and intelligence status API."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from datetime import datetime
from typing import Literal, TypedDict

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from neura.config import get_settings
from neura.errors import CredentialDecryptionError
from neura.intelligence.activity import build_activity_snapshot
from neura.intelligence.automation_control import (
    AutomationControlRequest,
    AutomationControlResult,
    execute_automation_control,
)
from neura.intelligence.brief_activity import build_brief_activity_snapshot
from neura.intelligence.conversation_activity import (
    build_conversation_activity_snapshot,
)
from neura.intelligence.knowledge_store import build_knowledge_store_snapshot
from neura.intelligence.memory_credentials import (
    MemoryCredentialError,
    MemoryCredentialPolicyNextReview,
    get_memory_credential_status,
    memory_credential_policy_requirements,
    memory_credential_policy_summary,
    revoke_memory_credential,
    store_memory_credential,
)
from neura.intelligence.memory_query import (
    MEMORY_QUERY_TIMEOUT_SECONDS,
    MemoryCitation,
    MemoryQueryError,
    MemoryQueryRequest,
    MemoryQueryResult,
    sanitize_memory_query_result,
    unavailable_memory_result,
)
from neura.intelligence.reasoning_activity import build_reasoning_activity_snapshot
from neura.intelligence.review_queue import build_review_queue_snapshot
from neura.intelligence.schedule_adoption import (
    ScheduleAdoptionRequest,
    ScheduleAdoptionResult,
    execute_schedule_adoption,
)
from neura.intelligence.schedule_handoff import (
    ScheduleHandoffRequest,
    ScheduleHandoffResult,
    execute_schedule_handoff,
)
from neura.intelligence.schedule_reconciliation import (
    ScheduleNextReview,
    ScheduleReconciliationSnapshot,
    build_schedule_reconciliation,
)
from neura.intelligence.source_control import (
    SourceRefreshAllRequest,
    SourceRefreshReadiness,
    SourceRefreshRequest,
    SourceRefreshResult,
    build_source_refresh_readiness,
    execute_all_source_refreshes,
    execute_source_refresh,
)
from neura.intelligence.source_health import (
    SourceHealthItem,
    SourceHealthSnapshot,
    build_source_health_snapshot,
    source_freshness_status,
    source_health_by_key,
)
from neura.intelligence.status import build_intelligence_status
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.dependencies import get_current_user_id

knowledge_router = APIRouter(
    prefix="/api/knowledge",
    tags=["knowledge"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)
logger = structlog.get_logger(__name__)


class _MemoryCredentialUploadPayload(TypedDict):
    token_url: str
    client_id: str
    client_secret: str
    scope: str
    consent: bool


class CapabilityResponse(BaseModel):
    key: str
    label: str
    scope: Literal["organization", "user", "workspace"]
    status: Literal["ready", "available", "disabled", "not_configured"]
    signals: list[str]
    detail: str


class ScopeResponse(BaseModel):
    scope: Literal["organization", "user", "workspace"]
    owns: list[str]
    receives: list[str]


class CommandResponse(BaseModel):
    name: str
    description: str


class ManagedAutomationResponse(BaseModel):
    key: str
    name: str
    category: str
    source_keys: list[str]
    source_labels: list[str]
    schedule: str
    enabled: bool
    state: str
    last_status: str | None = None
    last_run_at: str | None = None
    next_run_at: str | None = None
    output_artifact_count: int = 0
    last_output_at: str | None = None


class SourceCoverageResponse(BaseModel):
    key: str
    label: str
    scope: Literal["organization", "user", "workspace"]
    ingest_status: Literal["ready", "available", "disabled", "not_configured"]
    knowledge_status: Literal["ready", "available", "disabled", "not_configured"]
    managed_automation_count: int
    managed_automation_names: list[str]
    signals: list[str]
    detail: str


class SourceHealthResponse(BaseModel):
    key: str
    label: str
    scope: Literal["organization", "user", "workspace"]
    ingest_status: Literal["ready", "available", "disabled", "not_configured"]
    knowledge_status: Literal["ready", "available", "disabled", "not_configured"]
    freshness_status: Literal["active", "no_activity", "unavailable"]
    total_events: int
    processed_events: int
    open_events: int
    failed_events: int
    last_event_at: str | None = None
    last_processed_at: str | None = None
    managed_automation_count: int
    managed_automation_names: list[str]
    signals: list[str]
    detail: str


class SourceRefreshReadinessResponse(BaseModel):
    key: Literal[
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
    status: Literal[
        "configured",
        "missing",
        "ambiguous",
        "needs_review",
        "not_configured",
        "unavailable",
    ]
    configured_count: int
    metadata_only_count: int
    manual_request_count: int
    needs_review_count: int
    detail: str


class DataSurfaceResponse(BaseModel):
    key: str
    label: str
    scope: Literal["organization", "user", "workspace"]
    records: list[str]
    receives: list[str]
    controls: list[str]
    detail: str


class ActivityItemResponse(BaseModel):
    key: str
    kind: Literal[
        "source_event",
        "automation_run",
        "control_event",
        "managed_schedule",
        "managed_output",
    ]
    label: str
    scope: Literal["organization", "user", "workspace"]
    status: str
    occurred_at: str | None = None
    detail: str


class KnowledgeActivityResponse(BaseModel):
    generated_at: datetime
    items: list[ActivityItemResponse]
    unavailable: list[str]


class ConversationActivityItemResponse(BaseModel):
    key: str
    kind: Literal["chat", "slack_thread"]
    label: str
    scope: Literal["organization", "user", "workspace"]
    status: Literal["active", "no_activity"]
    message_count: int
    last_activity_at: str | None = None
    detail: str


class KnowledgeConversationsResponse(BaseModel):
    generated_at: datetime
    items: list[ConversationActivityItemResponse]
    unavailable: list[str]


class ReasoningActivityItemResponse(BaseModel):
    key: str
    label: str
    scope: Literal["organization", "user", "workspace"]
    status: Literal["recorded", "no_activity"]
    total_tokens: int
    reasoning_tokens: int
    occurred_at: str | None = None
    detail: str


class KnowledgeReasoningResponse(BaseModel):
    generated_at: datetime
    items: list[ReasoningActivityItemResponse]
    unavailable: list[str]


class BriefActivityItemResponse(BaseModel):
    key: str
    kind: Literal["meeting_delivery", "automation_run"]
    label: str
    scope: Literal["organization", "user", "workspace"]
    status: str
    occurred_at: str | None = None
    detail: str


class KnowledgeBriefsResponse(BaseModel):
    generated_at: datetime
    items: list[BriefActivityItemResponse]
    unavailable: list[str]


class KnowledgeStoreBucketResponse(BaseModel):
    key: str
    label: str
    kind: Literal["entity_type", "source"]
    scope: Literal["organization", "user", "workspace"]
    total_entities: int
    dirty_entities: int
    latest_entity_at: str | None = None


class KnowledgeStoreResponse(BaseModel):
    generated_at: datetime
    total_entities: int
    total_relationships: int
    total_facts: int
    dirty_entities: int
    latest_entity_at: str | None = None
    entity_types: list[KnowledgeStoreBucketResponse]
    sources: list[KnowledgeStoreBucketResponse]
    unavailable: list[str]


class KnowledgeSourcesResponse(BaseModel):
    generated_at: datetime
    activity_window_days: int
    sources: list[SourceHealthResponse]
    source_refresh: list[SourceRefreshReadinessResponse]
    unavailable: list[str]


class SourceRefreshResponse(BaseModel):
    status: Literal[
        "queued",
        "not_configured",
        "not_found",
        "not_authorized",
        "ambiguous",
        "needs_review",
        "unavailable",
    ]
    source_key: Literal[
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
    enqueued: bool | None = None


class SourceRefreshAllResponse(BaseModel):
    results: list[SourceRefreshResponse]


class AutomationControlRequestBody(BaseModel):
    action: Literal["run"]


class AutomationControlResponse(BaseModel):
    status: Literal[
        "queued",
        "updated",
        "not_configured",
        "not_found",
        "not_authorized",
        "unavailable",
    ]
    action: Literal["run"]
    control_key: str | None = None
    enqueued: bool | None = None


class ScheduleAdoptionResponse(BaseModel):
    status: Literal[
        "adopted",
        "already_adopted",
        "not_enabled",
        "not_configured",
        "not_found",
        "not_authorized",
        "not_adoption_candidate",
        "ambiguous",
        "unsupported_schedule",
        "unavailable",
    ]
    action: Literal["adopt"] = "adopt"
    control_key: str | None = None
    adopted: bool


class ScheduleHandoffResponse(BaseModel):
    status: Literal[
        "configured",
        "already_configured",
        "not_enabled",
        "not_configured",
        "not_found",
        "not_authorized",
        "target_not_found",
        "ambiguous",
        "unavailable",
    ]
    action: Literal["handoff"] = "handoff"
    control_key: str | None = None
    configured: bool


class ScheduleOwnershipItemResponse(BaseModel):
    key: str
    name: str
    scope: Literal["organization", "user", "workspace"]
    source_keys: list[str]
    source_labels: list[str]
    schedule: str
    enabled: bool
    ownership_status: Literal["matched", "visible_only", "neura_only", "ambiguous"]
    authority_status: Literal[
        "neura_controlled",
        "observed_only",
        "adoption_candidate",
        "needs_review",
    ]
    control_status: Literal[
        "controllable",
        "visible_only",
        "not_enabled",
        "not_configured",
        "unavailable",
        "ambiguous",
    ]
    control_key: str | None = None
    automation_match_count: int
    detail: str


class ScheduleReconciliationSummaryResponse(BaseModel):
    total: int
    neura_controlled: int
    adoption_candidates: int
    needs_review: int
    observed_only: int
    controllable: int
    not_controllable: int
    next_review: ScheduleNextReview


class KnowledgeScheduleReconciliationResponse(BaseModel):
    enabled: bool
    generated_at: datetime
    status: Literal["ready", "disabled", "not_configured", "unavailable"]
    summary: ScheduleReconciliationSummaryResponse
    items: list[ScheduleOwnershipItemResponse]
    unavailable: list[str]


class KnowledgeReviewQueueResponse(BaseModel):
    generated_at: datetime
    status: Literal["ready", "not_configured", "unavailable"]
    open_count: int
    suggested_count: int
    active_count: int
    snoozed_count: int
    other_count: int
    overdue_count: int
    due_soon_count: int
    latest_item_at: str | None = None
    unavailable: list[str]


class KnowledgeStatusResponse(BaseModel):
    enabled: bool
    generated_at: datetime
    flags: dict[str, bool]
    capabilities: list[CapabilityResponse]
    scopes: list[ScopeResponse]
    commands: list[CommandResponse]
    managed_automations: list[ManagedAutomationResponse]
    managed_automations_updated_at: str | None = None
    source_coverage: list[SourceCoverageResponse]
    data_surfaces: list[DataSurfaceResponse]


class MemoryQueryRequestBody(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    scope: Literal["organization", "user", "workspace"] = "user"
    limit: int = Field(default=5, ge=1, le=20)


class MemoryCitationResponse(BaseModel):
    title: str
    source: str
    scope: Literal["organization", "user", "workspace"]
    url: str | None = None


class MemoryQueryResponse(BaseModel):
    status: Literal["ready", "partial", "unavailable"]
    answer: str
    scope: Literal["organization", "user", "workspace"]
    citations: list[MemoryCitationResponse]
    confidence: float | None = None
    latency_ms: int | None = None


class MemoryCredentialPolicyRequirementResponse(BaseModel):
    key: Literal[
        "credential_provisioning",
        "timeout_posture",
        "audit_trail",
        "data_residency",
    ]
    label: str
    status: Literal["ready", "needs_setup", "needs_review"]
    detail: str


class MemoryCredentialPolicySummaryResponse(BaseModel):
    total: int
    ready: int
    needs_setup: int
    needs_review: int
    next_review: MemoryCredentialPolicyNextReview


class MemoryCredentialStatusResponse(BaseModel):
    configured: bool
    revoked: bool = False
    token_url_configured: bool = False
    scope_configured: bool = False
    client_id_suffix: str | None = None
    updated_at: str | None = None
    revoked_at: str | None = None
    policy_requirements: list[MemoryCredentialPolicyRequirementResponse] = Field(
        default_factory=list
    )
    policy_summary: MemoryCredentialPolicySummaryResponse | None = None


@knowledge_router.get("/status", response_model=KnowledgeStatusResponse)
async def get_knowledge_status(request: Request) -> KnowledgeStatusResponse:
    """Return Neura's read-only knowledge and intelligence capability inventory."""
    settings = get_settings()
    if not settings.NEURA_INTELLIGENCE_ENABLED:
        raise HTTPException(status_code=503, detail="Knowledge status is disabled")

    ctx = getattr(request.app.state, "ctx", None)
    status = build_intelligence_status(settings=settings, context=ctx)
    return KnowledgeStatusResponse(
        enabled=status.enabled,
        generated_at=status.generated_at,
        flags=status.flags,
        capabilities=[
            CapabilityResponse(
                key=capability.key,
                label=capability.label,
                scope=capability.scope,
                status=capability.status,
                signals=list(capability.signals),
                detail=capability.detail,
            )
            for capability in status.capabilities
        ],
        scopes=[
            ScopeResponse(
                scope=scope.scope,
                owns=list(scope.owns),
                receives=list(scope.receives),
            )
            for scope in status.scopes
        ],
        commands=[
            CommandResponse(name=command.name, description=command.description)
            for command in status.commands
        ],
        managed_automations=[
            ManagedAutomationResponse(
                key=automation.key,
                name=automation.name,
                category=automation.category,
                source_keys=list(automation.source_keys),
                source_labels=list(automation.source_labels),
                schedule=automation.schedule,
                enabled=automation.enabled,
                state=automation.state,
                last_status=automation.last_status,
                last_run_at=automation.last_run_at,
                next_run_at=automation.next_run_at,
                output_artifact_count=automation.output_artifact_count,
                last_output_at=automation.last_output_at,
            )
            for automation in status.managed_automations
        ],
        managed_automations_updated_at=status.managed_automations_updated_at,
        source_coverage=[
            SourceCoverageResponse(
                key=source.key,
                label=source.label,
                scope=source.scope,
                ingest_status=source.ingest_status,
                knowledge_status=source.knowledge_status,
                managed_automation_count=source.managed_automation_count,
                managed_automation_names=list(source.managed_automation_names),
                signals=list(source.signals),
                detail=source.detail,
            )
            for source in status.source_coverage
        ],
        data_surfaces=[
            DataSurfaceResponse(
                key=surface.key,
                label=surface.label,
                scope=surface.scope,
                records=list(surface.records),
                receives=list(surface.receives),
                controls=list(surface.controls),
                detail=surface.detail,
            )
            for surface in status.data_surfaces
        ],
    )


@knowledge_router.get("/sources", response_model=KnowledgeSourcesResponse)
async def get_knowledge_sources(request: Request) -> KnowledgeSourcesResponse:
    """Return source coverage plus recent source-health metadata."""

    settings = get_settings()
    if not settings.NEURA_INTELLIGENCE_ENABLED:
        raise HTTPException(status_code=503, detail="Knowledge sources are disabled")

    ctx = getattr(request.app.state, "ctx", None)
    status = build_intelligence_status(settings=settings, context=ctx)
    snapshot = await build_source_health_snapshot(context=ctx)
    source_refresh = await build_source_refresh_readiness(ctx)
    return KnowledgeSourcesResponse(
        generated_at=snapshot.generated_at,
        activity_window_days=snapshot.activity_window_days,
        sources=_source_health_responses(status.source_coverage, snapshot),
        source_refresh=_source_refresh_readiness_responses(source_refresh),
        unavailable=list(snapshot.unavailable),
    )


@knowledge_router.get("/store", response_model=KnowledgeStoreResponse)
async def get_knowledge_store(request: Request) -> KnowledgeStoreResponse:
    """Return aggregate org knowledge metadata without entity contents."""

    settings = get_settings()
    if not settings.NEURA_INTELLIGENCE_ENABLED:
        raise HTTPException(status_code=503, detail="Knowledge store is disabled")

    ctx = getattr(request.app.state, "ctx", None)
    snapshot = await build_knowledge_store_snapshot(context=ctx)
    return KnowledgeStoreResponse(
        generated_at=snapshot.generated_at,
        total_entities=snapshot.total_entities,
        total_relationships=snapshot.total_relationships,
        total_facts=snapshot.total_facts,
        dirty_entities=snapshot.dirty_entities,
        latest_entity_at=snapshot.latest_entity_at,
        entity_types=[
            KnowledgeStoreBucketResponse(
                key=item.key,
                label=item.label,
                kind=item.kind,
                scope=item.scope,
                total_entities=item.total_entities,
                dirty_entities=item.dirty_entities,
                latest_entity_at=item.latest_entity_at,
            )
            for item in snapshot.entity_types
        ],
        sources=[
            KnowledgeStoreBucketResponse(
                key=item.key,
                label=item.label,
                kind=item.kind,
                scope=item.scope,
                total_entities=item.total_entities,
                dirty_entities=item.dirty_entities,
                latest_entity_at=item.latest_entity_at,
            )
            for item in snapshot.sources
        ],
        unavailable=list(snapshot.unavailable),
    )


@knowledge_router.post("/sources/{source_key}/refresh", response_model=SourceRefreshResponse)
async def refresh_knowledge_source(
    source_key: Literal[
        "github",
        "linear",
        "notion",
        "slack",
        "calendar",
        "circleback",
        "briefs",
        "knowledge",
        "operations",
    ],
    request: Request,
) -> SourceRefreshResponse:
    """Queue a configured source refresh automation without exposing source contents."""

    settings = get_settings()
    if not settings.NEURA_INTELLIGENCE_ENABLED:
        raise HTTPException(status_code=503, detail="Source refresh is disabled")
    if not (settings.AUTOMATIONS_ENABLED and settings.NEURA_SLACK_SOURCE_REFRESH_ENABLED):
        raise HTTPException(status_code=503, detail="Source refresh controls are disabled")

    user_id = get_current_user_id(request)
    ctx = getattr(request.app.state, "ctx", None)
    result = await execute_source_refresh(
        context=ctx,
        request=SourceRefreshRequest(
            source_key=source_key,
            actor_user_id=user_id,
            actor_role=_current_user_role(request),
        ),
    )
    await _record_web_control_event(
        request,
        actor_user_id=user_id,
        intent="source_refresh",
        action="refresh",
        target_kind="source",
        target_ref=source_key,
        status=_control_event_status(result.status),
    )
    return _source_refresh_response(result)


@knowledge_router.post("/sources/refresh", response_model=SourceRefreshAllResponse)
async def refresh_all_knowledge_sources(request: Request) -> SourceRefreshAllResponse:
    """Queue configured source refresh automations for every supported source."""

    settings = get_settings()
    if not settings.NEURA_INTELLIGENCE_ENABLED:
        raise HTTPException(status_code=503, detail="Source refresh is disabled")
    if not (settings.AUTOMATIONS_ENABLED and settings.NEURA_SLACK_SOURCE_REFRESH_ENABLED):
        raise HTTPException(status_code=503, detail="Source refresh controls are disabled")

    user_id = get_current_user_id(request)
    ctx = getattr(request.app.state, "ctx", None)
    results = await execute_all_source_refreshes(
        context=ctx,
        request=SourceRefreshAllRequest(
            actor_user_id=user_id,
            actor_role=_current_user_role(request),
        ),
    )
    await _record_web_control_event(
        request,
        actor_user_id=user_id,
        intent="source_refresh_all",
        action="refresh",
        target_kind="source_set",
        target_ref="all",
        status=_aggregate_control_event_status(result.status for result in results),
    )
    return SourceRefreshAllResponse(
        results=[_source_refresh_response(result) for result in results]
    )


@knowledge_router.post(
    "/schedules/{schedule_key}/adopt",
    response_model=ScheduleAdoptionResponse,
)
async def adopt_knowledge_schedule(
    schedule_key: str,
    request: Request,
) -> ScheduleAdoptionResponse:
    """Adopt one visible schedule into a paused Neura automation row."""

    settings = get_settings()
    if not settings.NEURA_INTELLIGENCE_ENABLED:
        raise HTTPException(status_code=503, detail="Schedule adoption is disabled")
    if not (
        settings.AUTOMATIONS_ENABLED
        and settings.NEURA_SCHEDULE_RECONCILIATION_ENABLED
        and settings.NEURA_SCHEDULE_ADOPTION_ENABLED
    ):
        raise HTTPException(status_code=503, detail="Schedule adoption controls are disabled")

    user_id = get_current_user_id(request)
    control_key = _schedule_control_key(schedule_key)
    ctx = getattr(request.app.state, "ctx", None)
    result = await execute_schedule_adoption(
        settings=settings,
        context=ctx,
        request=ScheduleAdoptionRequest(
            schedule_key=schedule_key,
            actor_user_id=user_id,
            actor_role=_current_user_role(request),
        ),
    )
    await _record_web_control_event(
        request,
        actor_user_id=user_id,
        intent="schedule_adoption",
        action="adopt",
        target_kind="schedule",
        target_ref=control_key,
        status=_control_event_status(result.status),
    )
    return _schedule_adoption_response(result, control_key=control_key)


@knowledge_router.post(
    "/schedules/{schedule_key}/handoff",
    response_model=ScheduleHandoffResponse,
)
async def handoff_knowledge_schedule(
    schedule_key: str,
    request: Request,
) -> ScheduleHandoffResponse:
    """Mark an adopted schedule ready for its real Neura execution row."""

    settings = get_settings()
    if not settings.NEURA_INTELLIGENCE_ENABLED:
        raise HTTPException(status_code=503, detail="Schedule handoff is disabled")
    if not (
        settings.AUTOMATIONS_ENABLED
        and settings.NEURA_SCHEDULE_RECONCILIATION_ENABLED
        and settings.NEURA_SCHEDULE_HANDOFF_ENABLED
    ):
        raise HTTPException(status_code=503, detail="Schedule handoff controls are disabled")

    user_id = get_current_user_id(request)
    control_key = _schedule_control_key(schedule_key)
    ctx = getattr(request.app.state, "ctx", None)
    result = await execute_schedule_handoff(
        settings=settings,
        context=ctx,
        request=ScheduleHandoffRequest(
            schedule_key=schedule_key,
            actor_user_id=user_id,
            actor_role=_current_user_role(request),
        ),
    )
    await _record_web_control_event(
        request,
        actor_user_id=user_id,
        intent="schedule_handoff",
        action="handoff",
        target_kind="schedule",
        target_ref=control_key,
        status=_control_event_status(result.status),
    )
    return _schedule_handoff_response(result, control_key=control_key)


@knowledge_router.post(
    "/schedules/{schedule_key}/control",
    response_model=AutomationControlResponse,
)
async def control_knowledge_schedule(
    schedule_key: str,
    body: AutomationControlRequestBody,
    request: Request,
) -> AutomationControlResponse:
    """Run a visible Neura schedule through its public schedule key."""

    settings = get_settings()
    if not settings.NEURA_INTELLIGENCE_ENABLED:
        raise HTTPException(status_code=503, detail="Schedule control is disabled")
    if not (
        settings.AUTOMATIONS_ENABLED
        and settings.NEURA_SLACK_AUTOMATION_CONTROL_ENABLED
        and settings.NEURA_SCHEDULE_RECONCILIATION_ENABLED
    ):
        raise HTTPException(status_code=503, detail="Schedule controls are disabled")

    user_id = get_current_user_id(request)
    ctx = getattr(request.app.state, "ctx", None)
    snapshot = await build_schedule_reconciliation(settings=settings, context=ctx)
    control_key = _schedule_control_key(schedule_key)
    automation_id = _automation_id_for_schedule_key(snapshot, schedule_key)
    if automation_id is None:
        await _record_web_control_event(
            request,
            actor_user_id=user_id,
            intent="schedule_action",
            action=body.action,
            target_kind="schedule",
            target_ref=control_key,
            status=_control_event_status("not_found"),
        )
        return AutomationControlResponse(
            status="not_found",
            action=body.action,
            control_key=control_key,
            enqueued=None,
        )

    result = await execute_automation_control(
        context=ctx,
        request=AutomationControlRequest(
            action=body.action,
            automation_id=automation_id,
            actor_user_id=user_id,
            actor_role=_current_user_role(request),
        ),
    )
    await _record_web_control_event(
        request,
        actor_user_id=user_id,
        intent="schedule_action",
        action=body.action,
        target_kind="schedule",
        target_ref=control_key,
        status=_control_event_status(result.status),
    )
    return _automation_control_response(result, control_key=control_key)


@knowledge_router.get("/schedules", response_model=KnowledgeScheduleReconciliationResponse)
async def get_knowledge_schedules(request: Request) -> KnowledgeScheduleReconciliationResponse:
    """Return read-only schedule ownership reconciliation metadata."""

    settings = get_settings()
    if not (settings.NEURA_INTELLIGENCE_ENABLED and settings.NEURA_SCHEDULE_RECONCILIATION_ENABLED):
        raise HTTPException(status_code=503, detail="Schedule ownership is disabled")

    ctx = getattr(request.app.state, "ctx", None)
    snapshot = await build_schedule_reconciliation(settings=settings, context=ctx)
    return KnowledgeScheduleReconciliationResponse(
        enabled=snapshot.enabled,
        generated_at=snapshot.generated_at,
        status=snapshot.status,
        summary=ScheduleReconciliationSummaryResponse(
            total=snapshot.summary.total,
            neura_controlled=snapshot.summary.neura_controlled,
            adoption_candidates=snapshot.summary.adoption_candidates,
            needs_review=snapshot.summary.needs_review,
            observed_only=snapshot.summary.observed_only,
            controllable=snapshot.summary.controllable,
            not_controllable=snapshot.summary.not_controllable,
            next_review=snapshot.summary.next_review,
        ),
        items=[
            ScheduleOwnershipItemResponse(
                key=item.key,
                name=item.name,
                scope=item.scope,
                source_keys=list(item.source_keys),
                source_labels=list(item.source_labels),
                schedule=item.schedule,
                enabled=item.enabled,
                ownership_status=item.ownership_status,
                authority_status=item.authority_status,
                control_status=item.control_status,
                control_key=_control_key_for_schedule_item(item),
                automation_match_count=len(item.neura_automation_ids),
                detail=item.detail,
            )
            for item in snapshot.items
        ],
        unavailable=list(snapshot.unavailable),
    )


@knowledge_router.get("/activity", response_model=KnowledgeActivityResponse)
async def get_knowledge_activity(
    request: Request,
    limit: int = 10,
) -> KnowledgeActivityResponse:
    """Return recent Neura activity metadata without source contents."""

    settings = get_settings()
    if not settings.NEURA_INTELLIGENCE_ENABLED:
        raise HTTPException(status_code=503, detail="Knowledge activity is disabled")

    bounded_limit = max(1, min(int(limit), 20))
    ctx = getattr(request.app.state, "ctx", None)
    user_id = get_current_user_id(request)
    snapshot = await build_activity_snapshot(
        context=ctx,
        settings=settings,
        owner_user_id=user_id,
        limit=bounded_limit,
    )
    return KnowledgeActivityResponse(
        generated_at=snapshot.generated_at,
        items=[
            ActivityItemResponse(
                key=item.key,
                kind=item.kind,
                label=item.label,
                scope=item.scope,
                status=item.status,
                occurred_at=item.occurred_at,
                detail=item.detail,
            )
            for item in snapshot.items
        ],
        unavailable=list(snapshot.unavailable),
    )


@knowledge_router.get("/conversations", response_model=KnowledgeConversationsResponse)
async def get_knowledge_conversations(
    request: Request,
    limit: int = 10,
) -> KnowledgeConversationsResponse:
    """Return owner-scoped conversation metadata without transcripts."""

    settings = get_settings()
    if not settings.NEURA_INTELLIGENCE_ENABLED:
        raise HTTPException(status_code=503, detail="Conversation activity is disabled")

    bounded_limit = max(1, min(int(limit), 20))
    ctx = getattr(request.app.state, "ctx", None)
    user_id = get_current_user_id(request)
    snapshot = await build_conversation_activity_snapshot(
        context=ctx,
        owner_user_id=user_id,
        owner_email=_current_user_email(request),
        limit=bounded_limit,
    )
    return KnowledgeConversationsResponse(
        generated_at=snapshot.generated_at,
        items=[
            ConversationActivityItemResponse(
                key=item.key,
                kind=item.kind,
                label=item.label,
                scope=item.scope,
                status=item.status,
                message_count=item.message_count,
                last_activity_at=item.last_activity_at,
                detail=item.detail,
            )
            for item in snapshot.items
        ],
        unavailable=list(snapshot.unavailable),
    )


@knowledge_router.get("/reasoning", response_model=KnowledgeReasoningResponse)
async def get_knowledge_reasoning(
    request: Request,
    limit: int = 10,
) -> KnowledgeReasoningResponse:
    """Return owner-scoped reasoning metadata without prompts or provider details."""

    settings = get_settings()
    if not settings.NEURA_INTELLIGENCE_ENABLED:
        raise HTTPException(status_code=503, detail="Reasoning activity is disabled")

    bounded_limit = max(1, min(int(limit), 20))
    ctx = getattr(request.app.state, "ctx", None)
    user_id = get_current_user_id(request)
    snapshot = await build_reasoning_activity_snapshot(
        context=ctx,
        owner_user_id=user_id,
        limit=bounded_limit,
    )
    return KnowledgeReasoningResponse(
        generated_at=snapshot.generated_at,
        items=[
            ReasoningActivityItemResponse(
                key=item.key,
                label=item.label,
                scope=item.scope,
                status=item.status,
                total_tokens=item.total_tokens,
                reasoning_tokens=item.reasoning_tokens,
                occurred_at=item.occurred_at,
                detail=item.detail,
            )
            for item in snapshot.items
        ],
        unavailable=list(snapshot.unavailable),
    )


@knowledge_router.get("/briefs", response_model=KnowledgeBriefsResponse)
async def get_knowledge_briefs(
    request: Request,
    limit: int = 10,
) -> KnowledgeBriefsResponse:
    """Return owner-visible brief metadata without brief contents."""

    settings = get_settings()
    if not settings.NEURA_INTELLIGENCE_ENABLED:
        raise HTTPException(status_code=503, detail="Brief activity is disabled")

    bounded_limit = max(1, min(int(limit), 20))
    ctx = getattr(request.app.state, "ctx", None)
    user_id = get_current_user_id(request)
    snapshot = await build_brief_activity_snapshot(
        context=ctx,
        owner_user_id=user_id,
        limit=bounded_limit,
    )
    return KnowledgeBriefsResponse(
        generated_at=snapshot.generated_at,
        items=[
            BriefActivityItemResponse(
                key=item.key,
                kind=item.kind,
                label=item.label,
                scope=item.scope,
                status=item.status,
                occurred_at=item.occurred_at,
                detail=item.detail,
            )
            for item in snapshot.items
        ],
        unavailable=list(snapshot.unavailable),
    )


@knowledge_router.get("/review", response_model=KnowledgeReviewQueueResponse)
async def get_knowledge_review(request: Request) -> KnowledgeReviewQueueResponse:
    """Return owner-scoped review queue metadata without review item contents."""

    settings = get_settings()
    if not settings.NEURA_INTELLIGENCE_ENABLED:
        raise HTTPException(status_code=503, detail="Review queue is disabled")

    ctx = getattr(request.app.state, "ctx", None)
    user_id = get_current_user_id(request)
    snapshot = await build_review_queue_snapshot(context=ctx, owner_user_id=user_id)
    return KnowledgeReviewQueueResponse(
        generated_at=snapshot.generated_at,
        status=snapshot.status,
        open_count=snapshot.open_count,
        suggested_count=snapshot.suggested_count,
        active_count=snapshot.active_count,
        snoozed_count=snapshot.snoozed_count,
        other_count=snapshot.other_count,
        overdue_count=snapshot.overdue_count,
        due_soon_count=snapshot.due_soon_count,
        latest_item_at=snapshot.latest_item_at,
        unavailable=list(snapshot.unavailable),
    )


@knowledge_router.post("/memory/query", response_model=MemoryQueryResponse)
async def query_memory(
    body: MemoryQueryRequestBody,
    request: Request,
) -> MemoryQueryResponse:
    """Ask a scoped Neura memory question through the configured provider."""

    settings = get_settings()
    if not (settings.NEURA_INTELLIGENCE_ENABLED and settings.NEURA_MEMORY_QUERY_ENABLED):
        raise HTTPException(status_code=503, detail="Memory answers are disabled")

    user_id = get_current_user_id(request)
    ctx = getattr(request.app.state, "ctx", None)
    service = _memory_query_service(ctx)
    if service is None:
        raise HTTPException(status_code=503, detail="Memory answers are not configured")

    query = MemoryQueryRequest(
        question=body.question,
        scope=body.scope,
        owner_user_id=user_id,
        actor_user_id=user_id,
        limit=body.limit,
    )
    try:
        result = await asyncio.wait_for(
            service.query(query),
            timeout=MEMORY_QUERY_TIMEOUT_SECONDS,
        )
    except (MemoryQueryError, TimeoutError):
        result = unavailable_memory_result(body.scope)
    except Exception:
        result = unavailable_memory_result(body.scope)
    return _memory_query_response(sanitize_memory_query_result(result))


@knowledge_router.get(
    "/memory/credentials",
    response_model=MemoryCredentialStatusResponse,
)
async def get_memory_credentials(request: Request) -> MemoryCredentialStatusResponse:
    """Return secrets-free Neura memory credential status."""

    _require_memory_credential_controls()
    _require_admin_user_id(request)
    status = await get_memory_credential_status(_memory_credential_repo(request))
    return _memory_credential_response(
        status,
        audit_metadata_available=_memory_audit_metadata_available(request),
    )


@knowledge_router.post(
    "/memory/credentials",
    response_model=MemoryCredentialStatusResponse,
)
async def put_memory_credentials(
    request: Request,
) -> MemoryCredentialStatusResponse:
    """Validate, encrypt, and store Neura memory OAuth credentials."""

    _require_memory_credential_controls()
    body = await _memory_credential_upload(request)
    if not body["consent"]:
        raise HTTPException(
            400,
            "Consent required: set consent=true to store Neura memory credentials.",
        )
    user_id = _require_admin_user_id(request)
    try:
        status = await store_memory_credential(
            _memory_credential_repo(request),
            token_url=body["token_url"],
            client_id=body["client_id"],
            client_secret=body["client_secret"],
            scope=body["scope"],
            updated_by_user_id=user_id,
        )
    except MemoryCredentialError as exc:
        raise HTTPException(400, str(exc)) from exc
    except CredentialDecryptionError as exc:
        raise HTTPException(503, "Memory credential encryption is not configured") from exc
    await _record_web_control_event(
        request,
        actor_user_id=user_id,
        intent="memory_credentials",
        action="store",
        target_kind="memory_credentials",
    )
    return _memory_credential_response(
        status,
        audit_metadata_available=_memory_audit_metadata_available(request),
    )


@knowledge_router.delete(
    "/memory/credentials",
    response_model=MemoryCredentialStatusResponse,
)
async def delete_memory_credentials(request: Request) -> MemoryCredentialStatusResponse:
    """Soft-revoke Neura memory credentials without deleting audit metadata."""

    _require_memory_credential_controls()
    user_id = _require_admin_user_id(request)
    status = await revoke_memory_credential(
        _memory_credential_repo(request),
        updated_by_user_id=user_id,
    )
    await _record_web_control_event(
        request,
        actor_user_id=user_id,
        intent="memory_credentials",
        action="revoke",
        target_kind="memory_credentials",
    )
    return _memory_credential_response(
        status,
        audit_metadata_available=_memory_audit_metadata_available(request),
    )


def _memory_query_service(ctx: object | None) -> object | None:
    if ctx is None:
        return None
    if isinstance(ctx, dict):
        return ctx.get("memory_query_service")
    return getattr(ctx, "memory_query_service", None)


def _current_user_role(request: Request) -> str | None:
    user = getattr(request.state, "user", None)
    role = user.get("role") if isinstance(user, dict) else getattr(user, "role", None)
    return str(role) if role else None


def _require_admin_user_id(request: Request) -> str:
    user_id = get_current_user_id(request)
    if _current_user_role(request) != "admin":
        raise HTTPException(403, "Admin access required")
    return user_id


def _current_user_email(request: Request) -> str | None:
    user = getattr(request.state, "user", None)
    email = user.get("email") if isinstance(user, dict) else getattr(user, "email", None)
    return str(email) if email else None


def _require_memory_credential_controls() -> None:
    settings = get_settings()
    if not (settings.NEURA_INTELLIGENCE_ENABLED and settings.NEURA_MEMORY_CREDENTIALS_ENABLED):
        raise HTTPException(status_code=503, detail="Memory credential storage is disabled")


async def _memory_credential_upload(request: Request) -> _MemoryCredentialUploadPayload:
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "Invalid memory credential payload") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "Invalid memory credential payload")
    return {
        "token_url": _credential_string(payload, "token_url", max_length=2000),
        "client_id": _credential_string(payload, "client_id", max_length=512),
        "client_secret": _credential_string(payload, "client_secret", max_length=4096),
        "scope": _credential_string(payload, "scope", max_length=512, default="read"),
        "consent": payload.get("consent") is True,
    }


def _credential_string(
    payload: dict[object, object],
    key: str,
    *,
    max_length: int,
    default: str | None = None,
) -> str:
    value = payload.get(key, default)
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(400, "Invalid memory credential payload")
    if len(value) > max_length:
        raise HTTPException(400, "Memory credential payload is too large")
    return value


def _memory_credential_repo(request: Request) -> object:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "memory_mcp_credentials_repo", None) if ctx else None
    if repo is None:
        raise HTTPException(503, "Memory credential store unavailable")
    return repo


async def _record_web_control_event(
    request: Request,
    *,
    actor_user_id: str,
    intent: str,
    action: str,
    target_kind: str,
    target_ref: str | None = None,
    status: Literal["responded", "denied", "failed", "unavailable"] = "responded",
) -> None:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "slack_control_event_repo", None) if ctx else None
    record = getattr(repo, "record_event", None)
    if record is None:
        return
    try:
        await record(
            actor_user_id=actor_user_id,
            intent=intent,
            action=action,
            target_kind=target_kind,
            target_ref=target_ref,
            status=status,
            surface="web",
        )
    except Exception:
        logger.warning(
            "knowledge.web_control_event_failed",
            intent=intent,
            action=action,
            target_kind=target_kind,
            status=status,
        )
        return


def _control_event_status(
    result_status: str,
) -> Literal["responded", "denied", "failed", "unavailable"]:
    if result_status == "not_authorized":
        return "denied"
    if result_status in {"not_configured", "unavailable"}:
        return "unavailable"
    return "responded"


def _aggregate_control_event_status(
    result_statuses: Iterable[object],
) -> Literal["responded", "denied", "failed", "unavailable"]:
    statuses = tuple(str(status or "") for status in result_statuses)
    if not statuses:
        return "unavailable"
    if any(status in {"not_configured", "unavailable"} for status in statuses):
        return "unavailable"
    if any(status == "not_authorized" for status in statuses):
        return "denied"
    actionable = {"queued", "updated", "not_found", "ambiguous"}
    if any(status in actionable for status in statuses):
        return "responded"
    return "responded"


def _memory_credential_response(
    status: dict[str, object],
    *,
    audit_metadata_available: bool,
) -> MemoryCredentialStatusResponse:
    requirements = memory_credential_policy_requirements(
        status,
        audit_metadata_available=audit_metadata_available,
    )
    summary = memory_credential_policy_summary(requirements)
    return MemoryCredentialStatusResponse(
        configured=bool(status.get("configured")),
        revoked=bool(status.get("revoked")),
        token_url_configured=bool(status.get("token_url_configured")),
        scope_configured=bool(status.get("scope_configured")),
        client_id_suffix=(
            status.get("client_id_suffix")
            if isinstance(status.get("client_id_suffix"), str)
            else None
        ),
        updated_at=_iso(status.get("updated_at")),
        revoked_at=_iso(status.get("revoked_at")),
        policy_requirements=[
            MemoryCredentialPolicyRequirementResponse(**requirement) for requirement in requirements
        ],
        policy_summary=MemoryCredentialPolicySummaryResponse(**summary),
    )


def _memory_audit_metadata_available(request: Request) -> bool:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "slack_control_event_repo", None) if ctx else None
    return callable(getattr(repo, "record_event", None))


def _iso(value: object) -> str | None:
    if value is None:
        return None
    isoformat = getattr(value, "isoformat", None)
    return isoformat() if callable(isoformat) else str(value)


def _source_health_responses(
    source_coverage: tuple,
    snapshot: SourceHealthSnapshot,
) -> list[SourceHealthResponse]:
    by_key = source_health_by_key(snapshot)
    responses: list[SourceHealthResponse] = []
    covered_keys: set[str] = set()
    for source in source_coverage:
        covered_keys.add(source.key)
        item = by_key.get(source.key)
        responses.append(
            SourceHealthResponse(
                key=source.key,
                label=source.label,
                scope=source.scope,
                ingest_status=(
                    "ready"
                    if item is not None and source.ingest_status != "disabled"
                    else source.ingest_status
                ),
                knowledge_status=source.knowledge_status,
                freshness_status=source_freshness_status(snapshot=snapshot, item=item),
                total_events=item.total_events if item else 0,
                processed_events=item.processed_events if item else 0,
                open_events=item.open_events if item else 0,
                failed_events=item.failed_events if item else 0,
                last_event_at=item.last_event_at if item else None,
                last_processed_at=item.last_processed_at if item else None,
                managed_automation_count=source.managed_automation_count,
                managed_automation_names=list(source.managed_automation_names),
                signals=list(source.signals),
                detail=source.detail,
            )
        )
    observed_items = sorted(
        (item for item in snapshot.items if item.key not in covered_keys),
        key=lambda item: item.label,
    )
    responses.extend(_observed_source_health_response(item) for item in observed_items)
    return responses


def _observed_source_health_response(item: SourceHealthItem) -> SourceHealthResponse:
    return SourceHealthResponse(
        key=item.key,
        label=item.label,
        scope="organization",
        ingest_status="ready",
        knowledge_status="available",
        freshness_status="active",
        total_events=item.total_events,
        processed_events=item.processed_events,
        open_events=item.open_events,
        failed_events=item.failed_events,
        last_event_at=item.last_event_at,
        last_processed_at=item.last_processed_at,
        managed_automation_count=0,
        managed_automation_names=[],
        signals=["observed activity", "source metadata", "recent events"],
        detail="Recent source activity is visible in Neura.",
    )


def _source_refresh_readiness_responses(
    readiness: tuple[SourceRefreshReadiness, ...],
) -> list[SourceRefreshReadinessResponse]:
    return [
        SourceRefreshReadinessResponse(
            key=item.source_key,
            status=item.status,
            configured_count=item.configured_count,
            metadata_only_count=item.metadata_only_count,
            manual_request_count=item.manual_request_count,
            needs_review_count=item.needs_review_count,
            detail=item.detail,
        )
        for item in readiness
    ]


def _source_refresh_response(result: SourceRefreshResult) -> SourceRefreshResponse:
    return SourceRefreshResponse(
        status=result.status,
        source_key=result.source_key,
        enqueued=result.enqueued,
    )


def _automation_control_response(
    result: AutomationControlResult,
    *,
    control_key: str | None = None,
) -> AutomationControlResponse:
    return AutomationControlResponse(
        status=result.status,
        action=result.action,
        control_key=control_key,
        enqueued=result.enqueued,
    )


def _schedule_adoption_response(
    result: ScheduleAdoptionResult,
    *,
    control_key: str | None = None,
) -> ScheduleAdoptionResponse:
    return ScheduleAdoptionResponse(
        status=result.status,
        control_key=control_key or result.control_key,
        adopted=result.adopted,
    )


def _schedule_handoff_response(
    result: ScheduleHandoffResult,
    *,
    control_key: str | None = None,
) -> ScheduleHandoffResponse:
    return ScheduleHandoffResponse(
        status=result.status,
        control_key=control_key or result.control_key,
        configured=result.configured,
    )


def _control_key_for_schedule_item(item: object) -> str | None:
    if getattr(item, "control_status", "") != "controllable":
        return None
    automation_ids = tuple(getattr(item, "neura_automation_ids", ()) or ())
    if len(automation_ids) != 1:
        return None
    return _schedule_control_key(getattr(item, "key", ""))


def _automation_id_for_schedule_key(
    snapshot: ScheduleReconciliationSnapshot,
    schedule_key: str,
) -> str | None:
    normalized_key = _schedule_control_key(schedule_key)
    matches = tuple(
        item for item in snapshot.items if _schedule_control_key(item.key) == normalized_key
    )
    if len(matches) != 1:
        return None
    item = matches[0]
    if item.control_status != "controllable":
        return None
    automation_ids = tuple(item.neura_automation_ids or ())
    if len(automation_ids) != 1:
        return None
    automation_id = str(automation_ids[0] or "")
    return automation_id or None


def _schedule_control_key(value: object) -> str:
    return str(value or "").strip().lower()


def _memory_query_response(result: MemoryQueryResult) -> MemoryQueryResponse:
    return MemoryQueryResponse(
        status=result.status,
        answer=result.answer,
        scope=result.scope,
        citations=[_memory_citation_response(citation) for citation in result.citations],
        confidence=result.confidence,
        latency_ms=result.latency_ms,
    )


def _memory_citation_response(citation: MemoryCitation) -> MemoryCitationResponse:
    return MemoryCitationResponse(
        title=citation.title,
        source=citation.source,
        scope=citation.scope,
        url=citation.url,
    )


__all__ = ["knowledge_router"]
