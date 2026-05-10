"""Admin purge API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from neura.admin.purge import (
    LEGAL_BASIS_VALUES,
    AdminPurgeService,
    LegalBasis,
    PurgeImpactSummary,
    PurgeMode,
    PurgeTargetUser,
)
from neura.db.repositories.admin_purge_repo import AdminPurgeRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID

admin_purge_router = APIRouter(prefix="/admin/purge", tags=["admin-purge"])


class PurgePreviewRequest(BaseModel):
    """Request body for a safe purge impact preview."""

    user_id: str = Field(min_length=1)
    mode: PurgeMode = "both"
    legal_basis: LegalBasis | None = None
    legal_basis_text: str | None = None

    @field_validator("user_id")
    @classmethod
    def _strip_user_id(cls, value: str) -> str:
        return value.strip()


class PurgeExecuteRequest(PurgePreviewRequest):
    """Request body for a confirmed purge execution."""

    confirm_email: str = Field(min_length=1)
    admin_password: str = Field(min_length=1)
    legal_basis: LegalBasis
    legal_basis_text: str = Field(min_length=1)

    @field_validator("confirm_email", "legal_basis_text")
    @classmethod
    def _strip_required_text(cls, value: str) -> str:
        return value.strip()


class PurgeTargetUserResponse(BaseModel):
    """Target user shown in preview and execute responses."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    name: str
    role: str
    is_active: bool = True


class PurgeImpactResponse(BaseModel):
    """Purge impact counts returned to admins."""

    entity_count: int
    edge_count: int
    audit_count: int
    projection_count: int
    embedding_count: int
    redaction_count: int


class PurgePreviewResponse(BaseModel):
    """Response for purge preview."""

    target_user: PurgeTargetUserResponse
    mode: PurgeMode
    impact: PurgeImpactResponse
    safe_to_preview: bool = True


class PurgeExecuteResponse(BaseModel):
    """Response for purge execution."""

    redaction_id: str
    redaction_ref: str
    target_user: PurgeTargetUserResponse
    mode: PurgeMode
    impact: PurgeImpactResponse


@admin_purge_router.post("/preview", response_model=PurgePreviewResponse)
async def preview_purge(
    body: PurgePreviewRequest,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> PurgePreviewResponse:
    """Preview user purge impact without mutating data."""
    _require_admin(request)
    service = _get_purge_service(request)
    result = await service.preview(
        tenant_id=_tenant_id(request, tenant_id),
        user_id=body.user_id,
        mode=body.mode,
    )
    return PurgePreviewResponse(
        target_user=_target_response(result.target_user),
        mode=result.mode,
        impact=_impact_response(result.impact),
        safe_to_preview=result.safe_to_preview,
    )


@admin_purge_router.post("/execute", response_model=PurgeExecuteResponse)
async def execute_purge(
    body: PurgeExecuteRequest,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> PurgeExecuteResponse:
    """Record a confirmed admin purge redaction."""
    _require_admin(request)
    admin_user_id = _get_current_user_id(request)
    service = _get_purge_service(request)
    result = await service.execute(
        tenant_id=_tenant_id(request, tenant_id),
        user_id=body.user_id,
        mode=body.mode,
        confirm_email=body.confirm_email,
        admin_user_id=admin_user_id,
        admin_password=body.admin_password,
        legal_basis=body.legal_basis,
        legal_basis_text=body.legal_basis_text,
    )
    return PurgeExecuteResponse(
        redaction_id=result.redaction_id,
        redaction_ref=result.redaction_ref,
        target_user=_target_response(result.target_user),
        mode=result.mode,
        impact=_impact_response(result.impact),
    )


def _require_admin(request: Request) -> None:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(401, "Not authenticated")
    role = getattr(user, "role", None) or (user.get("role") if isinstance(user, dict) else None)
    if role != "admin":
        raise HTTPException(403, "Admin access required")
    is_active = getattr(user, "is_active", None)
    if is_active is None and isinstance(user, dict):
        is_active = user.get("is_active", True)
    if is_active is False:
        raise HTTPException(403, "Admin account is inactive")


def _get_current_user_id(request: Request) -> str:
    user = getattr(request.state, "user", None)
    user_id = getattr(user, "id", None) or (user.get("id") if isinstance(user, dict) else None)
    if not user_id:
        raise HTTPException(401, "Not authenticated")
    return str(user_id)


def _tenant_id(request: Request, tenant_id: str | None) -> str:
    state_tenant_id = getattr(request.state, "tenant_id", None)
    if state_tenant_id:
        return str(state_tenant_id)
    return tenant_id or DEFAULT_TENANT_ID


def _get_purge_service(request: Request) -> AdminPurgeService:
    ctx = getattr(request.app.state, "ctx", None)
    service = getattr(ctx, "admin_purge_service", None) if ctx else None
    if service is not None:
        return service

    repo = getattr(ctx, "admin_purge_repo", None) if ctx else None
    if repo is not None:
        return AdminPurgeService(repo)

    db_pool = getattr(ctx, "db_pool", None) if ctx else None
    if db_pool is None:
        raise HTTPException(503, "Admin purge repository unavailable")
    return AdminPurgeService(AdminPurgeRepository(db_pool))


def _target_response(target_user: PurgeTargetUser) -> PurgeTargetUserResponse:
    return PurgeTargetUserResponse.model_validate(target_user)


def _impact_response(impact: PurgeImpactSummary) -> PurgeImpactResponse:
    return PurgeImpactResponse(
        entity_count=impact.entity_count,
        edge_count=impact.edge_count,
        audit_count=impact.audit_count,
        projection_count=impact.projection_count,
        embedding_count=impact.embedding_count,
        redaction_count=impact.redaction_count,
    )


def legal_basis_options() -> tuple[str, ...]:
    """Expose supported legal-basis values to tests without leaking UI copy."""
    return tuple(sorted(LEGAL_BASIS_VALUES))
