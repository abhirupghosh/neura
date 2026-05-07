"""Artifact library API router."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.dependencies import (
    get_current_user_id,
    require_project_role_for_request,
)

artifact_router = APIRouter(
    prefix="/api/artifacts",
    tags=["artifacts"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

ArtifactScope = Literal["user", "project"]
ArtifactKind = Literal["file", "prompt"]
ARTIFACT_CONTENT_MAX_LENGTH = 100_000


class ArtifactResponse(BaseModel):
    id: int
    scope: ArtifactScope
    owner_user_id: str
    project_id: str | None = None
    kind: ArtifactKind
    name: str
    content: str
    metadata: dict[str, Any] | None = None
    created_at: datetime | str | None = None
    updated_at: datetime | str | None = None


class ArtifactCreateRequest(BaseModel):
    scope: ArtifactScope
    kind: ArtifactKind
    name: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=ARTIFACT_CONTENT_MAX_LENGTH)
    metadata: dict[str, Any] | None = None
    project_id: str | None = None

    @model_validator(mode="after")
    def validate_scope(self) -> ArtifactCreateRequest:
        if self.scope == "user" and self.project_id is not None:
            raise ValueError("project_id must be omitted for user-scope artifacts")
        if self.scope == "project" and not self.project_id:
            raise ValueError("project_id is required for project-scope artifacts")
        return self


class ArtifactPatchRequest(BaseModel):
    scope: ArtifactScope | None = None
    project_id: str | None = None
    name: str | None = Field(default=None, min_length=1, max_length=255)
    content: str | None = Field(default=None, min_length=1, max_length=ARTIFACT_CONTENT_MAX_LENGTH)
    metadata: dict[str, Any] | None = None


def _ctx(request: Request):
    return getattr(request.app.state, "ctx", None)


def _artifact_repo(request: Request):
    repo = getattr(_ctx(request), "artifact_repo", None)
    if not repo:
        raise HTTPException(503, "Artifact repository not available")
    return repo


async def _require_artifact_editor(request: Request, artifact: dict) -> None:
    if artifact.get("scope") == "project":
        await require_project_role_for_request(
            request,
            str(artifact["project_id"]),
            "editor",
            not_found_on_denied=True,
        )
        return
    user_id = get_current_user_id(request)
    if artifact.get("owner_user_id") != user_id:
        raise HTTPException(404, "Artifact not found")


async def _require_artifact_viewer(request: Request, artifact: dict) -> None:
    if artifact.get("scope") == "user":
        if artifact.get("owner_user_id") != get_current_user_id(request):
            raise HTTPException(404, "Artifact not found")
        return
    await require_project_role_for_request(
        request,
        str(artifact["project_id"]),
        "viewer",
        not_found_on_denied=True,
    )


@artifact_router.get("", response_model=list[ArtifactResponse])
async def list_artifacts(
    request: Request,
    scope: ArtifactScope = "user",
    project_id: str | None = None,
    kind: ArtifactKind | None = None,
) -> list[ArtifactResponse]:
    repo = _artifact_repo(request)
    if scope == "user":
        rows = await repo.list_for_user(get_current_user_id(request), kind)
    else:
        if not project_id:
            raise HTTPException(422, "project_id is required for project artifacts")
        await require_project_role_for_request(
            request,
            project_id,
            "viewer",
            not_found_on_denied=True,
        )
        rows = await repo.list_for_project(project_id, kind)
    return [ArtifactResponse.model_validate(row) for row in rows]


@artifact_router.get("/{artifact_id}", response_model=ArtifactResponse)
async def get_artifact(artifact_id: int, request: Request) -> ArtifactResponse:
    artifact = await _artifact_repo(request).get(artifact_id)
    if not artifact:
        raise HTTPException(404, "Artifact not found")
    await _require_artifact_viewer(request, artifact)
    return ArtifactResponse.model_validate(artifact)


@artifact_router.post("", response_model=ArtifactResponse, status_code=201)
async def create_artifact(
    body: ArtifactCreateRequest,
    request: Request,
) -> ArtifactResponse:
    if body.scope == "project":
        await require_project_role_for_request(
            request,
            body.project_id or "",
            "editor",
            not_found_on_denied=True,
        )
    row = await _artifact_repo(request).create(
        scope=body.scope,
        owner_user_id=get_current_user_id(request),
        project_id=body.project_id,
        kind=body.kind,
        name=body.name,
        content=body.content,
        metadata=body.metadata,
    )
    return ArtifactResponse.model_validate(row)


@artifact_router.patch("/{artifact_id}", response_model=ArtifactResponse)
async def patch_artifact(
    artifact_id: int,
    body: ArtifactPatchRequest,
    request: Request,
) -> ArtifactResponse:
    repo = _artifact_repo(request)
    artifact = await repo.get(artifact_id)
    if not artifact:
        raise HTTPException(404, "Artifact not found")
    await _require_artifact_editor(request, artifact)

    target_scope = body.scope
    if target_scope is not None and target_scope != artifact.get("scope"):
        if target_scope == "project":
            if not body.project_id:
                raise HTTPException(422, "project_id is required when promoting to project")
            await require_project_role_for_request(
                request,
                body.project_id,
                "editor",
                not_found_on_denied=True,
            )
            copied = await repo.copy_with_scope(
                artifact_id,
                scope="project",
                project_id=body.project_id,
                owner_user_id=get_current_user_id(request),
            )
        else:
            copied = await repo.copy_with_scope(
                artifact_id,
                scope="user",
                project_id=None,
                owner_user_id=get_current_user_id(request),
            )
        if not copied:
            raise HTTPException(404, "Artifact not found")
        return ArtifactResponse.model_validate(copied)

    updated = await repo.update(
        artifact_id,
        name=body.name,
        content=body.content,
        metadata=body.metadata,
    )
    if not updated:
        raise HTTPException(404, "Artifact not found")
    return ArtifactResponse.model_validate(updated)


@artifact_router.delete("/{artifact_id}", status_code=204)
async def delete_artifact(artifact_id: int, request: Request) -> None:
    repo = _artifact_repo(request)
    artifact = await repo.get(artifact_id)
    if not artifact:
        raise HTTPException(404, "Artifact not found")
    await _require_artifact_editor(request, artifact)
    referenced_ids = await repo.referenced_conversation_ids(artifact_id)
    if referenced_ids:
        raise HTTPException(
            409,
            {
                "message": "Artifact is referenced by chat messages",
                "referenced_in_chat_ids": referenced_ids,
            },
        )
    await repo.delete(artifact_id)
