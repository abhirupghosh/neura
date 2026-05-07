"""Project member management API router."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, model_validator

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.dependencies import (
    get_current_user_id,
    require_project_role_for_request,
)

project_members_router = APIRouter(
    prefix="/api/projects",
    tags=["project-members"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

ProjectRole = Literal["owner", "editor", "viewer"]


class ProjectMemberResponse(BaseModel):
    project_id: str
    user_id: str
    role: ProjectRole
    added_by: str | None = None
    added_at: datetime | str | None = None
    email: str = ""
    name: str = ""


class ProjectMemberCreateRequest(BaseModel):
    user_id: str | None = None
    email: str | None = None
    role: ProjectRole

    @model_validator(mode="after")
    def validate_target(self) -> ProjectMemberCreateRequest:
        if not self.user_id and not self.email:
            raise ValueError("user_id or email is required")
        return self


class ProjectMemberCandidateResponse(BaseModel):
    id: str
    email: str
    name: str
    role: str = "agent"


def _ctx(request: Request):
    return getattr(request.app.state, "ctx", None)


def _member_repo(request: Request):
    repo = getattr(_ctx(request), "project_member_repo", None)
    if not repo:
        raise HTTPException(503, "Project membership repository not available")
    return repo


def _project_repo(request: Request):
    repo = getattr(_ctx(request), "project_repo", None)
    if not repo:
        raise HTTPException(503, "Project repository not available")
    return repo


def _user_repo(request: Request):
    repo = getattr(_ctx(request), "user_repo", None)
    if not repo:
        raise HTTPException(503, "User repository not available")
    return repo


async def _require_project_exists(request: Request, project_id: str) -> None:
    if not await _project_repo(request).get(project_id):
        raise HTTPException(404, "Project not found")


@project_members_router.get(
    "/{project_id}/members",
    response_model=list[ProjectMemberResponse],
)
async def list_project_members(project_id: str, request: Request) -> list[ProjectMemberResponse]:
    await _require_project_exists(request, project_id)
    await require_project_role_for_request(request, project_id, "viewer", not_found_on_denied=True)
    rows = await _member_repo(request).list_members(project_id)
    return [ProjectMemberResponse.model_validate(row) for row in rows]


@project_members_router.get(
    "/{project_id}/member-candidates",
    response_model=list[ProjectMemberCandidateResponse],
)
async def list_project_member_candidates(
    project_id: str,
    request: Request,
    q: str = Query(default="", max_length=100),
) -> list[ProjectMemberCandidateResponse]:
    await _require_project_exists(request, project_id)
    await require_project_role_for_request(request, project_id, "owner", not_found_on_denied=True)
    rows = await _user_repo(request).search_active(q, limit=20)
    return [ProjectMemberCandidateResponse.model_validate(row) for row in rows]


@project_members_router.post(
    "/{project_id}/members",
    response_model=ProjectMemberResponse,
    status_code=201,
)
async def add_project_member(
    project_id: str,
    body: ProjectMemberCreateRequest,
    request: Request,
) -> ProjectMemberResponse:
    await _require_project_exists(request, project_id)
    await require_project_role_for_request(request, project_id, "owner", not_found_on_denied=True)
    user_repo = _user_repo(request)
    target = (
        await user_repo.get_by_id(body.user_id)
        if body.user_id
        else await user_repo.get_by_email(body.email or "")
    )
    if not target:
        raise HTTPException(404, "User not found")

    row = await _member_repo(request).add_member_if_not_last_owner(
        project_id=project_id,
        user_id=target.id,
        role=body.role,
        added_by=get_current_user_id(request),
    )
    if not row:
        raise HTTPException(409, "Cannot demote the last project owner")
    return ProjectMemberResponse.model_validate(
        {
            **row,
            "email": target.email,
            "name": target.name,
        }
    )


@project_members_router.delete("/{project_id}/members/{user_id}", status_code=204)
async def delete_project_member(project_id: str, user_id: str, request: Request) -> None:
    await _require_project_exists(request, project_id)
    current_user_id = get_current_user_id(request)
    repo = _member_repo(request)
    target_role = await repo.get_role(project_id, user_id)
    if not target_role:
        raise HTTPException(404, "Project member not found")

    if current_user_id != user_id:
        await require_project_role_for_request(
            request,
            project_id,
            "owner",
            not_found_on_denied=True,
        )

    removed = await repo.remove_member_if_not_last_owner(project_id, user_id)
    if not removed:
        if target_role == "owner":
            raise HTTPException(409, "Cannot remove the last project owner")
        raise HTTPException(404, "Project member not found")
