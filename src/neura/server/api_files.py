"""File upload / blob storage API router (S3 / MinIO-backed)."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.dependencies import (
    get_current_user_id,
    require_project_role_for_request,
)

file_router = APIRouter(
    prefix="/api/files",
    tags=["files"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

FileScope = Literal["user", "project"]
FileVisibility = Literal["public", "private"]


class FileResponse(BaseModel):
    id: int
    scope: FileScope
    owner_user_id: str
    project_id: str | None = None
    name: str
    storage_key: str
    content_type: str
    size_bytes: int
    checksum_sha256: str | None = None
    visibility: FileVisibility
    public_url: str | None = None
    metadata: dict[str, Any] | None = None
    created_at: datetime | str | None = None
    updated_at: datetime | str | None = None
    download_url: str | None = None


def _ctx(request: Request):
    return getattr(request.app.state, "ctx", None)


def _file_repo(request: Request):
    repo = getattr(_ctx(request), "file_repo", None)
    if not repo:
        raise HTTPException(503, "File repository not available")
    return repo


def _s3_storage(request: Request):
    storage = getattr(_ctx(request), "s3_storage", None)
    if not storage:
        raise HTTPException(503, "Object storage not configured")
    return storage


def _safe_filename(name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._-") or "file"
    return base[:200]


def _make_storage_key(scope: str, owner_id: str, project_id: str | None, filename: str) -> str:
    bucket_dir = project_id if scope == "project" else owner_id
    return f"{scope}/{bucket_dir}/{uuid.uuid4().hex}/{_safe_filename(filename)}"


async def _require_file_editor(request: Request, file_row: dict) -> None:
    if file_row.get("scope") == "project":
        await require_project_role_for_request(
            request,
            str(file_row["project_id"]),
            "editor",
            not_found_on_denied=True,
        )
        return
    user_id = get_current_user_id(request)
    if file_row.get("owner_user_id") != user_id:
        raise HTTPException(404, "File not found")


async def _require_file_viewer(request: Request, file_row: dict) -> None:
    if file_row.get("scope") == "user":
        if file_row.get("owner_user_id") != get_current_user_id(request):
            raise HTTPException(404, "File not found")
        return
    await require_project_role_for_request(
        request,
        str(file_row["project_id"]),
        "viewer",
        not_found_on_denied=True,
    )


async def _build_response_with_download(request: Request, row: dict) -> FileResponse:
    """Hydrate `download_url` on a file row using public_url or a presigned URL."""
    response = FileResponse.model_validate(row)
    if row.get("visibility") == "public" and row.get("public_url"):
        response.download_url = row["public_url"]
    else:
        storage = _s3_storage(request)
        response.download_url = await storage.presign_get(row["storage_key"])
    return response


@file_router.post("", response_model=FileResponse, status_code=201)
async def upload_file(
    request: Request,
    upload: Annotated[UploadFile, File(...)],
    project_id: Annotated[str | None, Form()] = None,
    visibility: Annotated[FileVisibility, Form()] = "private",
) -> FileResponse:
    from neura.config import get_settings

    settings = get_settings()
    repo = _file_repo(request)
    storage = _s3_storage(request)

    scope: FileScope = "project" if project_id else "user"
    owner_id = get_current_user_id(request)

    if scope == "project":
        await require_project_role_for_request(
            request,
            project_id or "",
            "editor",
            not_found_on_denied=True,
        )

    data = await upload.read()
    if len(data) > settings.S3_MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Uploaded file exceeds maximum allowed size")
    if not data:
        raise HTTPException(422, "Uploaded file is empty")

    filename = upload.filename or "file"
    content_type = upload.content_type or "application/octet-stream"
    storage_key = _make_storage_key(scope, owner_id, project_id, filename)

    stored = await storage.upload(
        storage_key=storage_key,
        data=data,
        content_type=content_type,
        public=(visibility == "public"),
    )

    row = await repo.create(
        scope=scope,
        owner_user_id=owner_id,
        project_id=project_id,
        name=_safe_filename(filename),
        storage_key=stored.storage_key,
        content_type=stored.content_type,
        size_bytes=stored.size_bytes,
        checksum_sha256=stored.checksum_sha256,
        visibility=visibility,
        public_url=stored.public_url,
        metadata=None,
    )
    return FileResponse.model_validate(row)


@file_router.get("", response_model=list[FileResponse])
async def list_files(
    request: Request,
    scope: FileScope = "user",
    project_id: str | None = None,
) -> list[FileResponse]:
    repo = _file_repo(request)
    if scope == "user":
        rows = await repo.list_for_user(get_current_user_id(request), None)
    else:
        if not project_id:
            raise HTTPException(422, "project_id is required for project files")
        await require_project_role_for_request(
            request,
            project_id,
            "viewer",
            not_found_on_denied=True,
        )
        rows = await repo.list_for_project(project_id)
    return [FileResponse.model_validate(row) for row in rows]


@file_router.get("/{file_id}", response_model=FileResponse)
async def get_file(file_id: int, request: Request) -> FileResponse:
    repo = _file_repo(request)
    row = await repo.get(file_id)
    if not row:
        raise HTTPException(404, "File not found")
    await _require_file_viewer(request, row)
    return await _build_response_with_download(request, row)


@file_router.delete("/{file_id}", status_code=204)
async def delete_file(file_id: int, request: Request) -> None:
    repo = _file_repo(request)
    row = await repo.get(file_id)
    if not row:
        raise HTTPException(404, "File not found")
    await _require_file_editor(request, row)
    storage = _s3_storage(request)
    await storage.delete(row["storage_key"])
    await repo.delete(file_id)
