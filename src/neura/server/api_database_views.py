"""FastAPI routes for Neura database saved views."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from neura.database_views.field_catalog import (
    FieldValidationError,
    get_field_catalog,
    validate_annotation_write,
    validate_view_config,
)
from neura.database_views.query_compiler import CURSOR_MAX_LENGTH
from neura.db.repositories.database_views import reject_source_field_write
from neura.db.repositories.database_views_telemetry import (
    DatabaseViewTimeoutError,
    DatabaseViewUnavailableError,
)
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.dependencies import get_current_user_id, require_project_role_for_request

database_view_router = APIRouter(
    prefix="/api",
    tags=["database-views"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)
RESOURCE_FAMILIES_QUERY = Query(default=[])
_UNAVAILABLE_DETAIL = "The telemetry database is unavailable right now; try again shortly"
_TIMEOUT_DETAIL = (
    "This view took too long to load; narrow it with a filter (a date, a repository "
    "or a session) and try again"
)


class SavedViewRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    resource_families: list[str] = Field(default_factory=list)
    filters: dict[str, Any] = Field(default_factory=dict)
    sorts: list[dict[str, Any]] = Field(default_factory=list)
    grouping: dict[str, Any] = Field(default_factory=dict)
    display: dict[str, Any] = Field(default_factory=dict)
    layout: Literal["table", "board"] = "table"


class SavedViewPatchRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    resource_families: list[str] | None = None
    filters: dict[str, Any] | None = None
    sorts: list[dict[str, Any]] | None = None
    grouping: dict[str, Any] | None = None
    display: dict[str, Any] | None = None
    layout: Literal["table", "board"] | None = None


class OverrideRequest(BaseModel):
    filters: dict[str, Any] | None = None
    sorts: list[dict[str, Any]] | None = None
    grouping: dict[str, Any] | None = None
    display: dict[str, Any] | None = None
    layout: Literal["table", "board"] | None = None


class TransientRowsRequest(BaseModel):
    resource_families: list[str] = Field(default_factory=list)
    filters: dict[str, Any] = Field(default_factory=dict)
    sorts: list[dict[str, Any]] = Field(default_factory=list)
    grouping: dict[str, Any] = Field(default_factory=dict)
    display: dict[str, Any] = Field(default_factory=dict)
    project_id: str | None = None
    limit: int = Field(default=100, ge=1, le=500)
    # Keyset position from a previous page's ``next_cursor`` (same sort).
    cursor: str | None = Field(default=None, max_length=CURSOR_MAX_LENGTH)


class AnnotationFieldRequest(BaseModel):
    scope: Literal["personal", "project"] = "personal"
    project_id: str | None = None
    resource_family: str
    slug: str = Field(min_length=1, max_length=100)
    label: str = Field(min_length=1, max_length=200)
    value_type: str
    validation: dict[str, Any] = Field(default_factory=dict)


class AnnotationValueRequest(BaseModel):
    resource_family: str
    resource_id: str = Field(min_length=1)
    value: Any = None


def _ctx_repo(request: Request):
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "database_view_repo", None) if ctx else None
    if repo is None:
        raise HTTPException(503, "Database-view repository not available")
    return repo


def _saved_view_response(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "scope": row.get("scope"),
        "project_id": row.get("project_id"),
        "owner_user_id": row.get("owner_user_id"),
        "name": row.get("name"),
        "description": row.get("description") or "",
        "resource_families": row.get("resource_families") or [],
        "filters": row.get("filter_json") or {},
        "sorts": row.get("sort_json") or [],
        "grouping": row.get("group_json") or {},
        "display": row.get("display_json") or {},
        "layout": row.get("layout") or "table",
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "override": row.get("override"),
    }


async def _annotation_fields_for_config(
    repo: Any,
    *,
    user_id: str,
    project_id: str | None,
    resource_families: list[str],
    shared_baseline: bool = False,
) -> list[dict[str, Any]]:
    return await repo.list_annotation_fields(
        owner_user_id=None if shared_baseline else user_id,
        project_id=project_id,
        resource_families=resource_families or None,
    )


def _field_catalog_response(
    resource_families: list[str],
    annotation_fields: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    return [
        field.to_dict()
        for field in get_field_catalog(
            resource_families or None,
            annotation_fields=annotation_fields,
        )
    ]


async def _authorize_saved_view(
    request: Request,
    row: dict[str, Any],
    *,
    mutate: bool = False,
) -> str:
    user_id = get_current_user_id(request)
    if row.get("scope") == "personal":
        if row.get("owner_user_id") != user_id:
            raise HTTPException(404, "Saved view not found")
        return user_id
    project_id = row.get("project_id")
    if not project_id:
        raise HTTPException(500, "Project saved view is missing project_id")
    await require_project_role_for_request(
        request,
        str(project_id),
        "editor" if mutate else "viewer",
        not_found_on_denied=True,
    )
    return user_id


async def _validate_saved_view_payload(
    body: SavedViewRequest | SavedViewPatchRequest,
    *,
    repo: Any,
    user_id: str,
    project_id: str | None = None,
    shared_baseline: bool = False,
) -> None:
    resource_families = getattr(body, "resource_families", None)
    if resource_families is None:
        return
    annotation_fields = await _annotation_fields_for_config(
        repo,
        user_id=user_id,
        project_id=project_id,
        resource_families=resource_families,
        shared_baseline=shared_baseline,
    )
    try:
        validate_view_config(
            resource_families=resource_families,
            filters=getattr(body, "filters", None) or {},
            sorts=getattr(body, "sorts", None) or [],
            grouping=getattr(body, "grouping", None) or {},
            display=getattr(body, "display", None) or {},
            annotation_fields=annotation_fields,
        )
    except FieldValidationError as exc:
        raise HTTPException(422, str(exc)) from exc


@database_view_router.get("/database-views/field-catalog")
async def get_database_field_catalog(
    request: Request,
    resource_families: list[str] = RESOURCE_FAMILIES_QUERY,
    project_id: str | None = None,
) -> dict[str, Any]:
    repo = _ctx_repo(request)
    user_id = get_current_user_id(request)
    if project_id:
        await require_project_role_for_request(
            request,
            project_id,
            "viewer",
            not_found_on_denied=True,
        )
    annotation_fields = await _annotation_fields_for_config(
        repo,
        user_id=user_id,
        project_id=project_id,
        resource_families=resource_families or [],
    )
    try:
        fields = _field_catalog_response(resource_families or [], annotation_fields)
    except FieldValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {
        "resource_families": resource_families,
        "fields": fields,
        "annotation_fields": annotation_fields,
    }


@database_view_router.get("/database-views")
async def list_personal_database_views(request: Request) -> dict[str, Any]:
    repo = _ctx_repo(request)
    user_id = get_current_user_id(request)
    rows = await repo.list_personal_saved_views(user_id)
    return {"views": [_saved_view_response(row) for row in rows]}


@database_view_router.post("/database-views", status_code=201)
async def create_personal_database_view(
    body: SavedViewRequest,
    request: Request,
) -> dict[str, Any]:
    repo = _ctx_repo(request)
    user_id = get_current_user_id(request)
    await _validate_saved_view_payload(body, repo=repo, user_id=user_id)
    row = await repo.create_saved_view(
        scope="personal",
        owner_user_id=user_id,
        created_by_user_id=user_id,
        name=body.name,
        description=body.description,
        resource_families=body.resource_families,
        filter_json=body.filters,
        sort_json=body.sorts,
        group_json=body.grouping,
        display_json=body.display,
        layout=body.layout,
    )
    return _saved_view_response(row)


@database_view_router.get("/projects/{project_id}/database-views")
async def list_project_database_views(project_id: str, request: Request) -> dict[str, Any]:
    await require_project_role_for_request(request, project_id, "viewer", not_found_on_denied=True)
    repo = _ctx_repo(request)
    rows = await repo.list_project_saved_views(project_id)
    return {"views": [_saved_view_response(row) for row in rows]}


@database_view_router.post("/projects/{project_id}/database-views", status_code=201)
async def create_project_database_view(
    project_id: str,
    body: SavedViewRequest,
    request: Request,
) -> dict[str, Any]:
    await require_project_role_for_request(request, project_id, "editor", not_found_on_denied=True)
    repo = _ctx_repo(request)
    user_id = get_current_user_id(request)
    await _validate_saved_view_payload(
        body,
        repo=repo,
        user_id=user_id,
        project_id=project_id,
        shared_baseline=True,
    )
    row = await repo.create_saved_view(
        scope="project",
        project_id=project_id,
        created_by_user_id=user_id,
        name=body.name,
        description=body.description,
        resource_families=body.resource_families,
        filter_json=body.filters,
        sort_json=body.sorts,
        group_json=body.grouping,
        display_json=body.display,
        layout=body.layout,
    )
    return _saved_view_response(row)


@database_view_router.get("/database-views/{saved_view_id}")
async def get_database_view(saved_view_id: str, request: Request) -> dict[str, Any]:
    repo = _ctx_repo(request)
    row = await repo.get_saved_view(saved_view_id)
    if row is None:
        raise HTTPException(404, "Saved view not found")
    user_id = await _authorize_saved_view(request, row)
    override = await repo.get_override(saved_view_id, user_id)
    return _saved_view_response({**row, "override": override})


@database_view_router.patch("/database-views/{saved_view_id}")
async def update_database_view(
    saved_view_id: str,
    body: SavedViewPatchRequest,
    request: Request,
) -> dict[str, Any]:
    repo = _ctx_repo(request)
    row = await repo.get_saved_view(saved_view_id)
    if row is None:
        raise HTTPException(404, "Saved view not found")
    user_id = await _authorize_saved_view(request, row, mutate=True)
    fields: dict[str, Any] = {}
    if body.name is not None:
        fields["name"] = body.name
    if body.description is not None:
        fields["description"] = body.description
    if body.resource_families is not None:
        fields["resource_families"] = body.resource_families
    if body.filters is not None:
        fields["filter_json"] = body.filters
    if body.sorts is not None:
        fields["sort_json"] = body.sorts
    if body.grouping is not None:
        fields["group_json"] = body.grouping
    if body.display is not None:
        fields["display_json"] = body.display
    if body.layout is not None:
        fields["layout"] = body.layout
    try:
        updated = await repo.update_saved_view(saved_view_id, updated_by_user_id=user_id, **fields)
    except FieldValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    if updated is None:
        raise HTTPException(404, "Saved view not found")
    return _saved_view_response(updated)


@database_view_router.delete("/database-views/{saved_view_id}", status_code=204)
async def delete_database_view(saved_view_id: str, request: Request) -> None:
    repo = _ctx_repo(request)
    row = await repo.get_saved_view(saved_view_id)
    if row is None:
        raise HTTPException(404, "Saved view not found")
    await _authorize_saved_view(request, row, mutate=True)
    await repo.delete_saved_view(saved_view_id)


@database_view_router.put("/database-views/{saved_view_id}/override")
async def upsert_database_view_override(
    saved_view_id: str,
    body: OverrideRequest,
    request: Request,
) -> dict[str, Any]:
    repo = _ctx_repo(request)
    row = await repo.get_saved_view(saved_view_id)
    if row is None:
        raise HTTPException(404, "Saved view not found")
    user_id = await _authorize_saved_view(request, row)
    try:
        override = await repo.upsert_override(
            saved_view_id,
            user_id,
            filter_json=body.filters,
            sort_json=body.sorts,
            group_json=body.grouping,
            display_json=body.display,
            layout=body.layout,
        )
    except (FieldValidationError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"override": override}


@database_view_router.delete("/database-views/{saved_view_id}/override", status_code=204)
async def delete_database_view_override(saved_view_id: str, request: Request) -> None:
    repo = _ctx_repo(request)
    row = await repo.get_saved_view(saved_view_id)
    if row is None:
        raise HTTPException(404, "Saved view not found")
    user_id = await _authorize_saved_view(request, row)
    await repo.delete_override(saved_view_id, user_id)


@database_view_router.get("/database-views/{saved_view_id}/rows")
async def get_database_view_rows(
    saved_view_id: str,
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    cursor: str | None = Query(default=None, max_length=CURSOR_MAX_LENGTH),
) -> dict[str, Any]:
    repo = _ctx_repo(request)
    base_row = await repo.get_saved_view(saved_view_id)
    if base_row is None:
        raise HTTPException(404, "Saved view not found")
    user_id = await _authorize_saved_view(request, base_row)
    effective = await repo.effective_saved_view(saved_view_id, user_id)
    if effective is None:
        raise HTTPException(404, "Saved view not found")
    try:
        result = await repo.list_execution_rows(
            user_id=user_id,
            project_id=effective.get("project_id") if effective.get("scope") == "project" else None,
            resource_families=effective.get("resource_families") or [],
            filters=effective.get("filter_json") or {},
            sorts=effective.get("sort_json") or [],
            grouping=effective.get("group_json") or {},
            display=effective.get("display_json") or {},
            limit=limit,
            cursor=cursor,
        )
    except FieldValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    except DatabaseViewTimeoutError as exc:
        raise HTTPException(503, _TIMEOUT_DETAIL) from exc
    annotation_fields = result.get("annotation_fields") or []
    return {
        "view": _saved_view_response(effective),
        "field_catalog": _field_catalog_response(
            effective.get("resource_families") or [],
            annotation_fields,
        ),
        "annotation_fields": annotation_fields,
        **result,
    }


@database_view_router.post("/database-rows/query")
async def query_database_rows(body: TransientRowsRequest, request: Request) -> dict[str, Any]:
    repo = _ctx_repo(request)
    user_id = get_current_user_id(request)
    if body.project_id:
        await require_project_role_for_request(
            request,
            body.project_id,
            "viewer",
            not_found_on_denied=True,
        )
    annotation_fields = await _annotation_fields_for_config(
        repo,
        user_id=user_id,
        project_id=body.project_id,
        resource_families=body.resource_families,
    )
    try:
        validate_view_config(
            resource_families=body.resource_families,
            filters=body.filters,
            sorts=body.sorts,
            grouping=body.grouping,
            display=body.display,
            annotation_fields=annotation_fields,
        )
        result = await repo.list_execution_rows(
            user_id=user_id,
            project_id=body.project_id,
            resource_families=body.resource_families,
            filters=body.filters,
            sorts=body.sorts,
            grouping=body.grouping,
            display=body.display,
            limit=body.limit,
            cursor=body.cursor,
        )
    except FieldValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    except DatabaseViewTimeoutError as exc:
        raise HTTPException(503, _TIMEOUT_DETAIL) from exc
    annotation_fields = result.get("annotation_fields") or annotation_fields
    return {
        "field_catalog": _field_catalog_response(body.resource_families or [], annotation_fields),
        "annotation_fields": annotation_fields,
        **result,
    }


@database_view_router.get("/database-rows/{resource_family}/{resource_id}/evidence")
async def get_database_row_evidence(
    resource_family: str,
    resource_id: str,
    request: Request,
    project_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    repo = _ctx_repo(request)
    user_id = get_current_user_id(request)
    if project_id:
        await require_project_role_for_request(
            request,
            project_id,
            "viewer",
            not_found_on_denied=True,
        )
    try:
        evidence = await repo.get_execution_row_evidence(
            user_id=user_id,
            resource_family=resource_family,
            resource_id=resource_id,
            project_id=project_id,
            limit=limit,
        )
    except DatabaseViewUnavailableError as exc:
        raise HTTPException(503, _UNAVAILABLE_DETAIL) from exc
    except DatabaseViewTimeoutError as exc:
        raise HTTPException(503, _TIMEOUT_DETAIL) from exc
    if evidence is None:
        raise HTTPException(404, "Database row evidence not found")
    return evidence


@database_view_router.get("/database-annotation-fields")
async def list_annotation_fields(
    request: Request,
    project_id: str | None = None,
    resource_families: list[str] = RESOURCE_FAMILIES_QUERY,
) -> dict[str, Any]:
    repo = _ctx_repo(request)
    user_id = get_current_user_id(request)
    if project_id:
        await require_project_role_for_request(
            request, project_id, "viewer", not_found_on_denied=True
        )
    rows = await repo.list_annotation_fields(
        owner_user_id=user_id,
        project_id=project_id,
        resource_families=resource_families or None,
    )
    return {"fields": rows}


@database_view_router.post("/database-annotation-fields", status_code=201)
async def create_annotation_field(
    body: AnnotationFieldRequest,
    request: Request,
) -> dict[str, Any]:
    repo = _ctx_repo(request)
    user_id = get_current_user_id(request)
    if body.scope == "project":
        if not body.project_id:
            raise HTTPException(422, "project_id is required for project annotation fields")
        await require_project_role_for_request(
            request,
            body.project_id,
            "editor",
            not_found_on_denied=True,
        )
    try:
        validate_annotation_write(
            resource_family=body.resource_family,
            value_type=body.value_type,
            value=None,
            validation={},
        )
    except FieldValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    row = await repo.create_annotation_field(
        scope=body.scope,
        project_id=body.project_id if body.scope == "project" else None,
        owner_user_id=user_id if body.scope == "personal" else None,
        resource_family=body.resource_family,
        slug=body.slug,
        label=body.label,
        value_type=body.value_type,
        validation_json=body.validation,
        created_by_user_id=user_id,
    )
    return row


@database_view_router.put("/database-annotation-values/{field_id}")
async def upsert_annotation_value(
    field_id: str,
    body: AnnotationValueRequest,
    request: Request,
) -> dict[str, Any]:
    repo = _ctx_repo(request)
    user_id = get_current_user_id(request)
    field = await repo.get_annotation_field(field_id)
    if field is None:
        raise HTTPException(404, "Annotation field not found")
    if field.get("scope") == "personal":
        if field.get("owner_user_id") != user_id:
            raise HTTPException(404, "Annotation field not found")
        project_id = None
    else:
        project_id = field.get("project_id")
        if not project_id:
            raise HTTPException(500, "Project annotation field is missing project_id")
        await require_project_role_for_request(
            request,
            str(project_id),
            "editor",
            not_found_on_denied=True,
        )
    if body.resource_family != field.get("resource_family"):
        raise HTTPException(422, "Annotation value resource_family does not match field")
    try:
        validate_annotation_write(
            resource_family=body.resource_family,
            value_type=str(field.get("value_type")),
            value=body.value,
            validation=field.get("validation_json") or {},
        )
    except FieldValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    try:
        visible_row = await repo.get_execution_row_evidence(
            user_id=user_id,
            resource_family=body.resource_family,
            resource_id=body.resource_id,
            project_id=str(project_id) if project_id else None,
            limit=1,
        )
    except DatabaseViewUnavailableError as exc:
        raise HTTPException(503, _UNAVAILABLE_DETAIL) from exc
    except DatabaseViewTimeoutError as exc:
        raise HTTPException(503, _TIMEOUT_DETAIL) from exc
    if visible_row is None:
        raise HTTPException(404, "Annotation target row not found")
    row = await repo.upsert_annotation_value(
        field_id=field_id,
        resource_family=body.resource_family,
        # The id the visibility check resolved (the canonical UUID spelling for
        # telemetry rows), so a value always lands on the row it annotates.
        resource_id=str(visible_row.get("resource_id") or body.resource_id),
        value=body.value,
        updated_by_user_id=user_id,
    )
    return row


@database_view_router.patch(
    "/database-rows/{resource_family}/{resource_id}/source-fields/{field_slug}"
)
async def update_source_owned_field(
    resource_family: str,  # noqa: ARG001 - future adapter lookup key.
    resource_id: str,  # noqa: ARG001 - future adapter lookup key.
    field_slug: str,
    request: Request,  # noqa: ARG001 - kept for auth symmetry with future adapters.
) -> None:
    try:
        reject_source_field_write(field_slug)
    except FieldValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
