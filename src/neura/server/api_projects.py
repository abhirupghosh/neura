"""Project CRUD API router."""

from __future__ import annotations

from typing import Any, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

logger = structlog.get_logger(__name__)

project_router = APIRouter(
    prefix="/api/projects",
    tags=["projects"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class ProjectResponse(BaseModel):
    """A project."""

    project_id: str
    project_slug: str = ""
    linear_project_id: str = ""
    linear_team_id: str = ""
    notion_root_page_id: str = ""
    workspace_root: str = ""
    branch_name: str = ""
    created_at: str | None = None
    updated_at: str | None = None


class ProjectCreateRequest(BaseModel):
    """Request to create a project."""

    project_slug: str
    linear_binding_mode: Literal["none", "attach", "create"] = "none"
    linear_project_id: str = ""
    linear_project_name: str = ""
    linear_project_description: str = ""
    linear_team_id: str = ""
    notion_root_page_id: str = ""
    workspace_root: str = ""
    branch_name: str = ""


class ProjectUpdateRequest(BaseModel):
    """Request to update a project."""

    project_slug: str | None = None
    linear_binding_mode: Literal["none", "attach", "create"] | None = None
    linear_project_id: str | None = None
    linear_project_name: str | None = None
    linear_project_description: str | None = None
    linear_team_id: str | None = None
    notion_root_page_id: str | None = None
    workspace_root: str | None = None
    branch_name: str | None = None


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def _get_project_repo(request: Request) -> Any:
    """Extract the project repo from app context."""
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "project_repo", None) if ctx else None
    if not repo:
        raise HTTPException(503, "Project repository not available")
    return repo


async def _get_linear_client(request: Request) -> Any:
    """Get a LinearGraphQLClient for the current user."""
    from neura.db.repositories.linear_oauth_config_repo import LinearOAuthConfigRepository
    from neura.db.repositories.user_linear_tokens_repo import UserLinearTokensRepository
    from neura.linear.client import LinearGraphQLClient
    from neura.linear.token_manager import TokenManager

    ctx = getattr(request.app.state, "ctx", None)
    db_pool = getattr(ctx, "db_pool", None) if ctx else None
    if not db_pool:
        raise HTTPException(503, "Database not available")

    config_repo = getattr(ctx, "linear_oauth_config_repo", None) if ctx else None
    token_repo = getattr(ctx, "user_linear_tokens_repo", None) if ctx else None
    if not config_repo or not token_repo:
        config_repo = LinearOAuthConfigRepository(db_pool)
        token_repo = UserLinearTokensRepository(db_pool)

    user = getattr(request.state, "user", None)
    user_id = getattr(user, "id", None) or (user.get("id") if isinstance(user, dict) else None)
    if not user_id:
        raise HTTPException(401, "Not authenticated")

    token_mgr = TokenManager(token_repo=token_repo, config_repo=config_repo)
    try:
        access_token = await token_mgr.get_valid_token(user_id)
    except Exception as exc:
        logger.warning("project.linear_token_unavailable", user_id=user_id, exc_info=True)
        raise HTTPException(401, "Linear not connected") from exc

    return LinearGraphQLClient(access_token)


def _extract_team_ids(project: dict[str, Any]) -> list[str]:
    teams = (project.get("teams") or {}).get("nodes") or []
    return [team.get("id", "") for team in teams if team.get("id")]


async def _resolve_linear_binding(
    request: Request,
    *,
    binding_mode: Literal["none", "attach", "create"],
    linear_team_id: str,
    linear_project_id: str,
    linear_project_name: str,
    linear_project_description: str,
) -> tuple[str, str]:
    """Resolve the desired Linear binding, creating or validating a project as needed."""
    if binding_mode == "none":
        return "", ""

    if not linear_team_id:
        raise HTTPException(400, "linear_team_id is required when binding a Linear project")

    client = await _get_linear_client(request)
    try:
        if binding_mode == "create":
            input_data: dict[str, Any] = {
                "name": linear_project_name or linear_project_id or linear_team_id,
                "teamIds": [linear_team_id],
            }
            if linear_project_description:
                input_data["description"] = linear_project_description
            result = await client.create_project(input_data)
            project = result.get("project", {})
            if not result.get("success") or not project.get("id"):
                raise HTTPException(502, "Linear project creation failed")
            return project["id"], linear_team_id

        if not linear_project_id:
            raise HTTPException(
                400,
                "linear_project_id is required when attaching a Linear project",
            )

        project = await client.get_project(linear_project_id)
        if not project:
            raise HTTPException(404, "Linear project not found")
        team_ids = _extract_team_ids(project)
        if team_ids and linear_team_id not in team_ids:
            raise HTTPException(400, "Linear project does not belong to the selected team")
        return project.get("id", linear_project_id), linear_team_id
    finally:
        await client.close()


def _row_to_response(row: dict) -> ProjectResponse:
    created = row.get("created_at")
    updated = row.get("updated_at")
    return ProjectResponse(
        project_id=row.get("project_id", ""),
        project_slug=row.get("project_slug", ""),
        linear_project_id=row.get("linear_project_id", ""),
        linear_team_id=row.get("linear_team_id", ""),
        notion_root_page_id=row.get("notion_root_page_id", ""),
        workspace_root=row.get("workspace_root", ""),
        branch_name=row.get("branch_name", ""),
        created_at=str(created) if created else None,
        updated_at=str(updated) if updated else None,
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@project_router.get("/", response_model=list[ProjectResponse])
async def list_projects(request: Request) -> list[ProjectResponse]:
    """List all projects."""
    repo = _get_project_repo(request)
    rows = await repo.list_all()
    return [_row_to_response(r) for r in rows]


@project_router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(project_id: str, request: Request) -> ProjectResponse:
    """Get a single project by ID."""
    repo = _get_project_repo(request)
    row = await repo.get(project_id)
    if not row:
        raise HTTPException(404, "Project not found")
    return _row_to_response(row)


@project_router.post("/", response_model=ProjectResponse, status_code=201)
async def create_project(
    body: ProjectCreateRequest,
    request: Request,
) -> ProjectResponse:
    """Create a new project."""
    repo = _get_project_repo(request)

    existing = await repo.get_by_slug(body.project_slug)
    if existing:
        raise HTTPException(409, "Project slug already exists")

    linear_project_id = body.linear_project_id
    linear_team_id = body.linear_team_id
    if body.linear_binding_mode != "none":
        linear_project_name = body.linear_project_name.strip() or body.project_slug
        linear_project_id, linear_team_id = await _resolve_linear_binding(
            request,
            binding_mode=body.linear_binding_mode,
            linear_team_id=body.linear_team_id,
            linear_project_id=body.linear_project_id,
            linear_project_name=linear_project_name,
            linear_project_description=body.linear_project_description,
        )

    row = await repo.create(
        project_slug=body.project_slug,
        linear_project_id=linear_project_id,
        linear_team_id=linear_team_id,
        notion_root_page_id=body.notion_root_page_id,
        workspace_root=body.workspace_root,
        branch_name=body.branch_name,
    )
    logger.info(
        "project.created",
        slug=body.project_slug,
        linear_binding_mode=body.linear_binding_mode,
        linear_project_id=linear_project_id,
    )
    return _row_to_response(row)


@project_router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: str,
    body: ProjectUpdateRequest,
    request: Request,
) -> ProjectResponse:
    """Update a project (bind Linear project/team, etc.)."""
    repo = _get_project_repo(request)
    existing = await repo.get(project_id)
    if not existing:
        raise HTTPException(404, "Project not found")

    if body.project_slug is not None and body.project_slug != existing.get("project_slug", ""):
        slug_match = await repo.get_by_slug(body.project_slug)
        if slug_match and slug_match.get("project_id") != project_id:
            raise HTTPException(409, "Project slug already exists")

    current_linear_project_id = existing.get("linear_project_id", "")
    current_linear_team_id = existing.get("linear_team_id", "")

    if (
        current_linear_project_id
        and body.linear_project_id is not None
        and body.linear_project_id != current_linear_project_id
    ):
        raise HTTPException(400, "Linear project binding is immutable after initial bind")
    if (
        current_linear_project_id
        and body.linear_team_id is not None
        and body.linear_team_id != current_linear_team_id
    ):
        raise HTTPException(400, "Linear team binding is immutable after initial bind")
    if (
        existing.get("notion_root_page_id")
        and body.notion_root_page_id is not None
        and body.notion_root_page_id != existing.get("notion_root_page_id")
    ):
        raise HTTPException(400, "notion_root_page_id is immutable after initial bind")

    fields: dict[str, Any] = {}
    if body.project_slug is not None:
        fields["project_slug"] = body.project_slug
    if body.notion_root_page_id is not None:
        fields["notion_root_page_id"] = body.notion_root_page_id
    if body.workspace_root is not None:
        fields["workspace_root"] = body.workspace_root
    if body.branch_name is not None:
        fields["branch_name"] = body.branch_name

    if body.linear_binding_mode:
        if current_linear_project_id:
            raise HTTPException(400, "Linear project binding is immutable after initial bind")

        linear_project_id, linear_team_id = await _resolve_linear_binding(
            request,
            binding_mode=body.linear_binding_mode,
            linear_team_id=body.linear_team_id or "",
            linear_project_id=body.linear_project_id or "",
            linear_project_name=(
                body.linear_project_name or body.project_slug or existing["project_slug"]
            ),
            linear_project_description=body.linear_project_description or "",
        )
        fields["linear_project_id"] = linear_project_id
        fields["linear_team_id"] = linear_team_id
    else:
        if body.linear_project_id is not None:
            fields["linear_project_id"] = body.linear_project_id
        if body.linear_team_id is not None:
            fields["linear_team_id"] = body.linear_team_id

    row = await repo.update(project_id, **fields)
    logger.info("project.updated", project_id=project_id)
    return _row_to_response(row or existing)
