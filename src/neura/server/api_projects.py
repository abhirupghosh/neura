"""Project CRUD API router."""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from neura.server.api_auth import rate_limit_dependency

logger = structlog.get_logger(__name__)

project_router = APIRouter(
    prefix="/api/projects",
    tags=["projects"],
    dependencies=[Depends(rate_limit_dependency)],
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
    linear_project_id: str = ""
    linear_team_id: str = ""
    notion_root_page_id: str = ""
    workspace_root: str = ""
    branch_name: str = ""


class ProjectUpdateRequest(BaseModel):
    """Request to update a project."""

    project_slug: str | None = None
    linear_project_id: str | None = None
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
    row = await repo.create(
        project_slug=body.project_slug,
        linear_project_id=body.linear_project_id,
        linear_team_id=body.linear_team_id,
        notion_root_page_id=body.notion_root_page_id,
        workspace_root=body.workspace_root,
        branch_name=body.branch_name,
    )
    logger.info("project.created", slug=body.project_slug)
    return _row_to_response(row)


@project_router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: str,
    body: ProjectUpdateRequest,
    request: Request,
) -> ProjectResponse:
    """Update a project (bind Linear project/team, etc.)."""
    repo = _get_project_repo(request)

    fields: dict[str, Any] = {}
    if body.project_slug is not None:
        fields["project_slug"] = body.project_slug
    if body.linear_project_id is not None:
        fields["linear_project_id"] = body.linear_project_id
    if body.linear_team_id is not None:
        fields["linear_team_id"] = body.linear_team_id
    if body.notion_root_page_id is not None:
        fields["notion_root_page_id"] = body.notion_root_page_id
    if body.workspace_root is not None:
        fields["workspace_root"] = body.workspace_root
    if body.branch_name is not None:
        fields["branch_name"] = body.branch_name

    row = await repo.update(project_id, **fields)
    if not row:
        raise HTTPException(404, "Project not found")

    logger.info("project.updated", project_id=project_id)
    return _row_to_response(row)
