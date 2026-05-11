"""Admin and proxy orchestration API endpoints for org-brain E2E flows."""

from __future__ import annotations

import inspect
import json
import uuid
from collections.abc import Callable
from dataclasses import asdict, is_dataclass
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from neura.db.tenant_context import DEFAULT_TENANT_ID

admin_orchestration_router = APIRouter(tags=["admin-orchestration"])


class CronRunNowRequest(BaseModel):
    """Request body for manually triggering a cron run."""

    args: dict[str, Any] = Field(default_factory=dict)


class CronRunNowResponse(BaseModel):
    """Response for a queued manual cron run."""

    run_id: str
    status: str = "queued"
    result: dict[str, Any] = Field(default_factory=dict)


class PersonMergeRequest(BaseModel):
    """Request body for admin-reviewed person merges."""

    a: str = Field(min_length=1)
    b: str = Field(min_length=1)
    winner: str = Field(min_length=1)

    @model_validator(mode="after")
    def winner_must_be_candidate(self) -> PersonMergeRequest:
        """Reject merges where the chosen survivor is not one of the candidates."""
        if self.winner not in {self.a, self.b}:
            raise ValueError("winner must be one of a or b")
        return self


class PersonMergeResponse(BaseModel):
    """Response for a completed person merge."""

    merged_person_id: str
    result: dict[str, Any] = Field(default_factory=dict)


class NotionRevokeResponse(BaseModel):
    """Response for Notion ACL revoke-and-audit."""

    user: str
    page: str
    audit_hits: list[dict[str, Any]] = Field(default_factory=list)
    result: dict[str, Any] = Field(default_factory=dict)


class SeedTestDataRequest(BaseModel):
    """Request body for sandbox E2E fixture seeding."""

    scenario: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)


class SeedTestDataResponse(BaseModel):
    """Response for sandbox E2E fixture seeding."""

    seed_id: str | None = None
    created: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)


class ProxyPayloadResponse(BaseModel):
    """Generic proxy payload for E2E-facing read APIs."""

    model_config = ConfigDict(extra="allow")


@admin_orchestration_router.post(
    "/admin/cron/{name}/run-now",
    response_model=CronRunNowResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def run_cron_now(
    name: str,
    body: CronRunNowRequest,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> CronRunNowResponse:
    """Trigger a cron run through the injected orchestration seam."""
    user = _require_admin(request)
    result = await _call_ctx_service(
        request,
        service_attrs=("cron_orchestration_service", "cron_service", "admin_orchestration_service"),
        method_names=("run_now", "run_cron_now"),
        unavailable_detail="Cron orchestration service unavailable",
        tenant_id=_tenant_id(request, tenant_id),
        user=user,
        name=name,
        args=body.args,
        body=body.model_dump(),
    )
    payload = _as_mapping(result)
    run_id = payload.get("run_id") or payload.get("id")
    if not run_id:
        raise HTTPException(status_code=502, detail="Cron service response missing run_id")
    return CronRunNowResponse(
        run_id=str(run_id),
        status=str(payload.get("status") or "queued"),
        result=payload,
    )


@admin_orchestration_router.post("/admin/notion/revoke", response_model=NotionRevokeResponse)
async def revoke_notion_access(
    request: Request,
    user: str = Query(min_length=1),
    page: str = Query(min_length=1),
    tenant_id: str | None = Query(default=None),
) -> NotionRevokeResponse:
    """Force-refresh a Notion ACL pair and surface recent retrieval audit hits."""
    admin_user = _require_admin(request)
    result = await _call_ctx_service(
        request,
        service_attrs=("notion_acl_service", "admin_orchestration_service"),
        method_names=("revoke_page_access", "revoke_notion_access"),
        unavailable_detail="Notion ACL service unavailable",
        tenant_id=_tenant_id(request, tenant_id),
        user=admin_user,
        target_user=user,
        page=page,
    )
    payload = _as_mapping(result)
    audit_hits = payload.get("audit_hits") or payload.get("retrieval_audit_hits") or []
    return NotionRevokeResponse(user=user, page=page, audit_hits=list(audit_hits), result=payload)


@admin_orchestration_router.post("/admin/persons/merge", response_model=PersonMergeResponse)
async def merge_persons(
    body: PersonMergeRequest,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> PersonMergeResponse:
    """Perform a manual admin-reviewed person merge with audit context."""
    user = _require_admin(request)
    result = await _call_ctx_service(
        request,
        service_attrs=(
            "identity_resolution_service",
            "person_merge_service",
            "admin_orchestration_service",
        ),
        method_names=("merge_persons",),
        unavailable_detail="Person merge service unavailable",
        tenant_id=_tenant_id(request, tenant_id),
        user=user,
        a=body.a,
        b=body.b,
        winner=body.winner,
        body=body.model_dump(),
    )
    payload = _as_mapping(result)
    merged_person_id = (
        payload.get("merged_person_id") or payload.get("person_id") or payload.get("id")
    )
    if not merged_person_id:
        raise HTTPException(
            status_code=502, detail="Person merge response missing merged_person_id"
        )
    return PersonMergeResponse(merged_person_id=str(merged_person_id), result=payload)


@admin_orchestration_router.get("/proxy/entities/{entity_id}", response_model=ProxyPayloadResponse)
async def get_proxy_entity(
    entity_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Read an entity projection scoped to the authenticated caller."""
    user = _require_authenticated_user(request)
    resolved_tenant_id = _tenant_id(request, tenant_id)
    try:
        result = await _call_ctx_service(
            request,
            service_attrs=(
                "entity_proxy_service",
                "org_brain_proxy_service",
                "admin_orchestration_service",
            ),
            method_names=("get_entity", "get_entity_projection"),
            unavailable_detail="Entity proxy service unavailable",
            tenant_id=resolved_tenant_id,
            user=user,
            entity_id=entity_id,
            id=entity_id,
        )
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        result = await _read_entity_from_db(
            request,
            tenant_id=resolved_tenant_id,
            entity_id=entity_id,
            asker_user_id=str(_user_value(user, "id", default="")),
        )
    return _as_mapping(result)


@admin_orchestration_router.get("/proxy/prs/{number}", response_model=ProxyPayloadResponse)
async def get_proxy_pr(
    number: int,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Read the PR Companion payload scoped to the authenticated caller."""
    user = _require_authenticated_user(request)
    result = await _call_ctx_service(
        request,
        service_attrs=(
            "pr_proxy_service",
            "org_brain_proxy_service",
            "admin_orchestration_service",
        ),
        method_names=("get_pr", "get_pr_payload"),
        unavailable_detail="PR proxy service unavailable",
        tenant_id=_tenant_id(request, tenant_id),
        user=user,
        number=number,
    )
    return _as_mapping(result)


@admin_orchestration_router.get(
    "/proxy/onboarding/{user_id}/state",
    response_model=ProxyPayloadResponse,
)
async def get_proxy_onboarding_state(
    user_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Read onboarding wizard state scoped to the authenticated caller."""
    user = _require_authenticated_user(request)
    requester_id = _user_value(user, "id")
    requester_role = _user_value(user, "role")
    if requester_id != user_id and requester_role != "admin":
        raise HTTPException(status_code=403, detail="Cannot read another user's onboarding state")
    result = await _call_ctx_service(
        request,
        service_attrs=(
            "onboarding_proxy_service",
            "org_brain_proxy_service",
            "admin_orchestration_service",
        ),
        method_names=("get_onboarding_state",),
        unavailable_detail="Onboarding proxy service unavailable",
        tenant_id=_tenant_id(request, tenant_id),
        user=user,
        user_id=user_id,
    )
    return _as_mapping(result)


@admin_orchestration_router.get("/proxy/meetings/{meeting_id}", response_model=ProxyPayloadResponse)
async def get_proxy_meeting(
    meeting_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Read a meeting payload scoped to the authenticated caller."""
    user = _require_authenticated_user(request)
    result = await _call_ctx_service(
        request,
        service_attrs=(
            "meeting_proxy_service",
            "org_brain_proxy_service",
            "admin_orchestration_service",
        ),
        method_names=("get_meeting",),
        unavailable_detail="Meeting proxy service unavailable",
        tenant_id=_tenant_id(request, tenant_id),
        user=user,
        meeting_id=meeting_id,
        id=meeting_id,
    )
    return _as_mapping(result)


@admin_orchestration_router.post(
    "/proxy/admin/seed-test-data",
    response_model=SeedTestDataResponse,
)
async def seed_test_data(
    body: SeedTestDataRequest,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> SeedTestDataResponse:
    """Seed sandbox fixture data for E2E flows through an injected service."""
    user = _require_admin(request)
    resolved_tenant_id = _tenant_id(request, tenant_id)
    try:
        result = await _call_ctx_service(
            request,
            service_attrs=("e2e_seed_service", "admin_orchestration_service"),
            method_names=("seed_test_data",),
            unavailable_detail="E2E seed service unavailable",
            tenant_id=resolved_tenant_id,
            user=user,
            scenario=body.scenario,
            args=body.args,
            body=body.model_dump(),
        )
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        result = await _seed_e2e_fixture_from_db(
            request,
            tenant_id=resolved_tenant_id,
            scenario=body.scenario,
            args=body.args,
        )
    payload = _as_mapping(result)
    return SeedTestDataResponse(
        seed_id=payload.get("seed_id"),
        created=dict(payload.get("created") or {}),
        result=payload,
    )


def _require_admin(request: Request) -> Any:
    user = _require_authenticated_user(request)
    role = _user_value(user, "role")
    if role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def _require_authenticated_user(request: Request) -> Any:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if _user_value(user, "is_active", default=True) is False:
        raise HTTPException(status_code=403, detail="Account is inactive")
    return user


def _user_value(user: Any, key: str, *, default: Any = None) -> Any:
    if isinstance(user, dict):
        return user.get(key, default)
    return getattr(user, key, default)


def _tenant_id(request: Request, tenant_id: str | None) -> str:
    state_tenant_id = getattr(request.state, "tenant_id", None)
    if state_tenant_id:
        return str(state_tenant_id)
    return tenant_id or DEFAULT_TENANT_ID


async def _read_entity_from_db(
    request: Request,
    *,
    tenant_id: str,
    entity_id: str,
    asker_user_id: str,
) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "entity_read_repo", None) if ctx else None
    if repo is None:
        db_pool = getattr(ctx, "db_pool", None) if ctx else None
        if db_pool is None:
            raise HTTPException(status_code=503, detail="Entity proxy service unavailable")
        from neura.db.repositories.entity_read_repo import EntityReadRepository

        repo = EntityReadRepository(db_pool)
    entity = await repo.get_entity(
        tenant_id=tenant_id,
        entity_id=entity_id,
        asker_user_id=asker_user_id or None,
    )
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    return entity


async def _seed_e2e_fixture_from_db(
    request: Request,
    *,
    tenant_id: str,
    scenario: str | None,
    args: dict[str, Any],
) -> dict[str, Any]:
    ctx = getattr(request.app.state, "ctx", None)
    db_pool = getattr(ctx, "db_pool", None) if ctx else None
    if db_pool is None:
        raise HTTPException(status_code=503, detail="E2E seed service unavailable")

    from neura.db.sql_dialect import upsert_sql

    seed_id = str(args.get("seed_id") or scenario or "phase-1-profile")
    source_mix = ["teams", "outlook_calendar", "figma"]
    entities = [
        _seed_entity(
            tenant_id,
            "person",
            "sapna-g",
            "Sapna G",
            {
                "title": "Product Lead",
                "email": "sapna.g@abhirupghosh.com",
                "source_mix": source_mix,
                "timeline_entries": [
                    {"source_system": "teams", "label": "Teams planning thread"},
                    {"source_system": "outlook_calendar", "label": "Launch review"},
                    {"source_system": "figma", "label": "Profile mockup review"},
                ],
            },
            source="e2e_seed",
            source_id=seed_id,
        ),
        _seed_entity(
            tenant_id,
            "artifact",
            "teams-message-sapna-g-phase-1",
            "Teams planning thread",
            {"subtype": "teams_message", "source_system": "teams"},
            source="teams",
            source_id=f"{seed_id}:teams",
        ),
        _seed_entity(
            tenant_id,
            "meeting",
            "outlook-meeting-launch-review",
            "Launch review",
            {"subtype": "outlook_calendar_event", "source_system": "outlook_calendar"},
            source="outlook_calendar",
            source_id=f"{seed_id}:calendar",
        ),
        _seed_entity(
            tenant_id,
            "artifact",
            "figma-frame-profile-page",
            "Profile page mockup review",
            {"subtype": "figma_frame", "source_system": "figma"},
            source="figma",
            source_id=f"{seed_id}:figma",
        ),
    ]
    entity_sql = upsert_sql(
        table="entities",
        insert_columns=(
            "id",
            "tenant_id",
            "entity_type",
            "slug",
            "display_name",
            "aliases",
            "properties",
            "metadata",
            "source",
            "source_id",
            "source_ref",
            "visibility_scope",
            "compiled_truth_dirty",
        ),
        conflict_columns=("tenant_id", "entity_type", "slug"),
        update_columns=(
            "display_name",
            "aliases",
            "properties",
            "metadata",
            "source",
            "source_id",
            "source_ref",
            "visibility_scope",
            "compiled_truth_dirty",
        ),
        dialect=db_pool.dialect,
    )
    for entity in entities:
        await _execute_seed_sql(db_pool, entity_sql, entity, tenant_id=tenant_id)

    person_id = entities[0][0]
    edge_rows = [
        _seed_edge(tenant_id, person_id, entities[1][0], "TEAMS_TOUCHPOINT", "teams", seed_id),
        _seed_edge(
            tenant_id,
            person_id,
            entities[2][0],
            "CALENDAR_TOUCHPOINT",
            "outlook_calendar",
            seed_id,
        ),
        _seed_edge(tenant_id, person_id, entities[3][0], "FIGMA_TOUCHPOINT", "figma", seed_id),
    ]
    edge_sql = upsert_sql(
        table="edges",
        insert_columns=(
            "id",
            "tenant_id",
            "from_entity_id",
            "to_entity_id",
            "edge_type",
            "confidence",
            "source",
            "source_id",
            "source_ref",
            "properties",
            "metadata",
        ),
        conflict_columns=(
            "tenant_id",
            "source",
            "source_id",
            "from_entity_id",
            "to_entity_id",
            "edge_type",
        ),
        update_columns=("confidence", "source_ref", "properties", "metadata"),
        dialect=db_pool.dialect,
    )
    for edge in edge_rows:
        await _execute_seed_sql(db_pool, edge_sql, edge, tenant_id=tenant_id)

    return {
        "seed_id": seed_id,
        "created": {"persons": 1, "artifacts": 2, "meetings": 1, "edges": 3},
        "profile_slug": "sapna-g",
        "source_mix": source_mix,
    }


def _seed_entity(
    tenant_id: str,
    entity_type: str,
    slug: str,
    display_name: str,
    properties: dict[str, Any],
    *,
    source: str,
    source_id: str,
) -> tuple[Any, ...]:
    entity_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{tenant_id}:entity:{entity_type}:{slug}"))
    return (
        entity_id,
        tenant_id,
        entity_type,
        slug,
        display_name,
        json.dumps(["sapna"] if slug == "sapna-g" else []),
        json.dumps(properties, sort_keys=True),
        json.dumps({"seed": "e2e", "source_mix": properties.get("source_mix", [source])}),
        source,
        source_id,
        f"seed:{source_id}",
        json.dumps({"scope": "workspace"}),
        False,
    )


def _seed_edge(
    tenant_id: str,
    from_entity_id: str,
    to_entity_id: str,
    edge_type: str,
    source: str,
    seed_id: str,
) -> tuple[Any, ...]:
    source_id = f"{seed_id}:{edge_type}:{to_entity_id}"
    edge_id = str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"{tenant_id}:edge:{from_entity_id}:{to_entity_id}:{edge_type}",
        )
    )
    return (
        edge_id,
        tenant_id,
        from_entity_id,
        to_entity_id,
        edge_type,
        "1.0000",
        source,
        source_id,
        f"seed:{source_id}",
        json.dumps({"seed": "e2e", "source_system": source}),
        json.dumps({"seed": "e2e"}),
    )


async def _execute_seed_sql(
    db_pool: Any,
    query: str,
    args: tuple[Any, ...],
    *,
    tenant_id: str,
) -> None:
    if getattr(db_pool, "dialect", None) != "postgres":
        await db_pool.execute(query, args)
        return

    from neura.db.connection import translate_placeholders
    from neura.db.tenant_context import with_tenant

    async with with_tenant(db_pool, tenant_id) as conn:
        if conn is None:
            raise HTTPException(status_code=503, detail="E2E seed service unavailable")
        await conn.execute(translate_placeholders(query, len(args)), *args)


async def _call_ctx_service(
    request: Request,
    *,
    service_attrs: tuple[str, ...],
    method_names: tuple[str, ...],
    unavailable_detail: str,
    **kwargs: Any,
) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    if ctx is None:
        raise HTTPException(status_code=503, detail=unavailable_detail)

    for service_attr in service_attrs:
        service = getattr(ctx, service_attr, None)
        if service is None:
            continue
        for method_name in method_names:
            method = getattr(service, method_name, None)
            if method is None:
                continue
            return await _invoke(method, kwargs)

    raise HTTPException(status_code=503, detail=unavailable_detail)


async def _invoke(method: Callable[..., Any], kwargs: dict[str, Any]) -> Any:
    accepted_kwargs = _accepted_kwargs(method, kwargs)
    result = method(**accepted_kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


def _accepted_kwargs(method: Callable[..., Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    signature = inspect.signature(method)
    parameters = signature.parameters.values()
    if any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters):
        return kwargs

    accepted_names = {
        parameter.name
        for parameter in parameters
        if parameter.kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    return {name: value for name, value in kwargs.items() if name in accepted_names}


def _as_mapping(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, BaseModel):
        return value.model_dump()
    if is_dataclass(value):
        return asdict(value)
    return dict(vars(value))
