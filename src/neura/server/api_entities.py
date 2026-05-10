"""Org-brain entity read API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from neura.db.repositories.entity_read_repo import EntityReadRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID

entity_router = APIRouter(prefix="/entities", tags=["entities"])


class EntityResponse(BaseModel):
    """Reusable entity read DTO for org-brain surfaces."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    entity_type: str
    slug: str
    display_name: str
    aliases: list[str] = Field(default_factory=list)
    properties: dict[str, Any] = Field(default_factory=dict)
    compiled_truth_dirty: bool = False
    last_refresh_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@entity_router.get("/{entity_id}", response_model=EntityResponse)
async def get_entity(
    entity_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> EntityResponse:
    """Read one org-brain entity by ID."""
    user = _require_authenticated_user(request)
    repo = _get_entity_read_repo(request)
    entity = await repo.get_entity(
        tenant_id=_tenant_id(request, tenant_id),
        entity_id=entity_id,
        asker_user_id=_user_id(user),
    )
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    return _entity_response(entity)


def _get_entity_read_repo(request: Request) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "entity_read_repo", None) if ctx else None
    if repo is not None:
        return repo

    db_pool = getattr(ctx, "db_pool", None) if ctx else None
    if db_pool is None:
        raise HTTPException(status_code=503, detail="Entity repository unavailable")
    return EntityReadRepository(db_pool)


def _require_authenticated_user(request: Request) -> Any:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    is_active = getattr(user, "is_active", None)
    if is_active is None and isinstance(user, dict):
        is_active = user.get("is_active", True)
    if is_active is False:
        raise HTTPException(status_code=403, detail="Account is inactive")
    return user


def _user_id(user: Any) -> str:
    user_id = getattr(user, "id", None) or (user.get("id") if isinstance(user, dict) else None)
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return str(user_id)


def _tenant_id(request: Request, tenant_id: str | None) -> str:
    state_tenant_id = getattr(request.state, "tenant_id", None)
    if state_tenant_id:
        return str(state_tenant_id)
    return tenant_id or DEFAULT_TENANT_ID


_PRIVATE_PROPERTY_KEYS = frozenset(
    {
        "addenda",
        "per_asker_addenda",
        "personal_addenda",
        "personal_context",
        "private_addenda",
        "tier_personal",
        "visibility_scoped_facts",
    }
)


def _entity_response(entity: Any) -> EntityResponse:
    response = EntityResponse.model_validate(entity)
    response.properties = {
        key: value
        for key, value in response.properties.items()
        if key not in _PRIVATE_PROPERTY_KEYS
    }
    return response
