"""Hosted documents API — upload, list, render, manage (project-scoped).

Authenticated dashboard surface. Every route is gated by project RBAC via
:func:`require_project_role_for_request` (editor to write, viewer to read),
exactly like :mod:`neura.server.api_files`. Raw bytes ride the shared
``ctx.s3_storage``; the ``documents`` row is the metadata + access spine.

The ``/content`` routes render a document to sanitized HTML behind a strict
CSP for in-app viewing (same-origin, ``frame-ancestors 'self'`` so the
dashboard can frame it). ``public`` documents are *also* served — without
auth — by the separate origin-isolated share service
(:mod:`neura.share.app`); see :func:`neura.documents.service.share_url`.
"""

from __future__ import annotations

import contextlib
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from neura.documents.service import (
    CONTENT_TYPE,
    infer_doc_type,
    load_and_render_response,
    make_storage_key,
    safe_name,
    share_url,
)
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.dependencies import (
    get_current_user_id,
    require_project_role_for_request,
)

document_router = APIRouter(
    prefix="/api/documents",
    tags=["documents"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

DocType = Literal["markdown", "html"]
Visibility = Literal["project", "public"]


class DocumentResponse(BaseModel):
    id: str
    project_id: str
    owner_user_id: str
    repo_full_name: str | None = None
    name: str
    doc_type: DocType
    visibility: Visibility
    share_token: str
    storage_key: str
    content_type: str
    size_bytes: int
    checksum_sha256: str | None = None
    metadata: dict[str, Any] | None = None
    created_at: datetime | str | None = None
    updated_at: datetime | str | None = None
    share_url: str | None = None


class DocumentUpdateRequest(BaseModel):
    name: str | None = None
    visibility: Visibility | None = None
    repo_full_name: str | None = None


def _ctx(request: Request):
    return getattr(request.app.state, "ctx", None)


def _document_repo(request: Request):
    repo = getattr(_ctx(request), "document_repo", None)
    if not repo:
        raise HTTPException(503, "Document repository not available")
    return repo


def _s3_storage(request: Request):
    storage = getattr(_ctx(request), "s3_storage", None)
    if not storage:
        raise HTTPException(503, "Object storage not configured")
    return storage


def _to_response(row: dict) -> DocumentResponse:
    from neura.config import get_settings

    settings = get_settings()
    response = DocumentResponse.model_validate(row)
    response.share_url = share_url(
        row,
        public_docs_base=settings.PUBLIC_DOCS_BASE_URL,
        app_base=settings.APP_PUBLIC_BASE_URL,
    )
    return response


@document_router.post("", response_model=DocumentResponse, status_code=201)
async def upload_document(
    request: Request,
    project_id: Annotated[str, Form()],
    file: Annotated[UploadFile, File(...)],
    name: Annotated[str | None, Form()] = None,
    repo_full_name: Annotated[str | None, Form()] = None,
    visibility: Annotated[Visibility, Form()] = "project",
) -> DocumentResponse:
    from neura.config import get_settings

    settings = get_settings()
    repo = _document_repo(request)
    storage = _s3_storage(request)

    await require_project_role_for_request(request, project_id, "editor", not_found_on_denied=True)

    doc_type = infer_doc_type(file.filename, file.content_type)
    if doc_type is None:
        raise HTTPException(422, "Only markdown (.md) or HTML (.html) documents can be hosted")

    data = await file.read()
    if not data:
        raise HTTPException(422, "Uploaded document is empty")
    if len(data) > settings.DOCUMENTS_MAX_BYTES:
        raise HTTPException(413, "Document exceeds the maximum allowed size")

    display_name = (name or file.filename or "document").strip() or "document"
    storage_key = make_storage_key(project_id, file.filename or display_name)
    content_type = CONTENT_TYPE[doc_type]

    stored = await storage.upload(
        storage_key=storage_key,
        data=data,
        content_type=content_type,
        public=False,  # never world-readable on the blob store; we gate access
    )

    row = await repo.create(
        project_id=project_id,
        owner_user_id=get_current_user_id(request),
        name=display_name,
        doc_type=doc_type,
        storage_key=stored.storage_key,
        content_type=content_type,
        size_bytes=stored.size_bytes,
        checksum_sha256=stored.checksum_sha256,
        repo_full_name=repo_full_name,
        visibility=visibility,
    )
    return _to_response(row)


@document_router.get("", response_model=list[DocumentResponse])
async def list_documents(request: Request, project_id: str) -> list[DocumentResponse]:
    repo = _document_repo(request)
    await require_project_role_for_request(request, project_id, "viewer", not_found_on_denied=True)
    rows = await repo.list_for_project(project_id)
    return [_to_response(row) for row in rows]


async def _get_or_404(request: Request, doc_id: str, min_role: str) -> dict:
    repo = _document_repo(request)
    row = await repo.get(doc_id)
    if not row:
        raise HTTPException(404, "Document not found")
    await require_project_role_for_request(
        request, str(row["project_id"]), min_role, not_found_on_denied=True
    )
    return row


@document_router.get("/{doc_id}", response_model=DocumentResponse)
async def get_document(doc_id: str, request: Request) -> DocumentResponse:
    row = await _get_or_404(request, doc_id, "viewer")
    return _to_response(row)


@document_router.get("/{doc_id}/content")
async def get_document_content(doc_id: str, request: Request) -> HTMLResponse:
    row = await _get_or_404(request, doc_id, "viewer")
    html, headers = await load_and_render_response(
        _s3_storage(request), row, frame_ancestors="'self'"
    )
    return HTMLResponse(html, headers=headers)


@document_router.get("/by-token/{share_token}/content")
async def get_document_content_by_token(share_token: str, request: Request) -> HTMLResponse:
    """Render a document by share token (membership-checked).

    Backs the dashboard ``/d/{token}`` viewer for ``project`` documents.
    Resolution by token (not id) lets the share link be the single identifier
    across both visibility modes.
    """
    repo = _document_repo(request)
    row = await repo.get_by_share_token(share_token)
    if not row:
        raise HTTPException(404, "Document not found")
    await require_project_role_for_request(
        request, str(row["project_id"]), "viewer", not_found_on_denied=True
    )
    html, headers = await load_and_render_response(
        _s3_storage(request), row, frame_ancestors="'self'"
    )
    return HTMLResponse(html, headers=headers)


@document_router.patch("/{doc_id}", response_model=DocumentResponse)
async def update_document(
    doc_id: str, request: Request, body: DocumentUpdateRequest
) -> DocumentResponse:
    repo = _document_repo(request)
    await _get_or_404(request, doc_id, "editor")
    name = body.name.strip() if body.name is not None else None
    if name == "":
        raise HTTPException(422, "name cannot be empty")
    row = await repo.update_meta(
        doc_id,
        name=name,
        visibility=body.visibility,
        repo_full_name=body.repo_full_name,
        repo_full_name_set=body.repo_full_name is not None,
    )
    if not row:
        raise HTTPException(404, "Document not found")
    return _to_response(row)


@document_router.delete("/{doc_id}", status_code=204)
async def delete_document(doc_id: str, request: Request) -> None:
    repo = _document_repo(request)
    row = await _get_or_404(request, doc_id, "editor")
    storage = _s3_storage(request)
    # An orphaned blob is acceptable; the row must be removed regardless.
    with contextlib.suppress(Exception):
        await storage.delete(row["storage_key"])
    await repo.delete(doc_id)


# Re-export safe_name so callers/tests can reach the shared sanitizer via the
# router module without importing the service layer directly.
__all__ = ["document_router", "safe_name"]
