"""Neura knowledge, memory, and intelligence status API."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from neura.config import get_settings
from neura.intelligence.status import build_intelligence_status
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

knowledge_router = APIRouter(
    prefix="/api/knowledge",
    tags=["knowledge"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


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
    schedule: str
    enabled: bool
    state: str
    last_status: str | None = None
    last_run_at: str | None = None
    next_run_at: str | None = None


class SourceCoverageResponse(BaseModel):
    key: str
    label: str
    scope: Literal["organization", "user", "workspace"]
    ingest_status: Literal["ready", "available", "disabled", "not_configured"]
    knowledge_status: Literal["ready", "available", "disabled", "not_configured"]
    signals: list[str]
    detail: str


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
                schedule=automation.schedule,
                enabled=automation.enabled,
                state=automation.state,
                last_status=automation.last_status,
                last_run_at=automation.last_run_at,
                next_run_at=automation.next_run_at,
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
                signals=list(source.signals),
                detail=source.detail,
            )
            for source in status.source_coverage
        ],
    )


__all__ = ["knowledge_router"]
