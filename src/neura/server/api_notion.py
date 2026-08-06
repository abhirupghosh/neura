"""Notion integration API: page/database picker for project bindings.

Product surface for multi-binding project integrations (ADR 0026). Org-brain
ingestion/resync has been removed; this router only browses the workspace so
operators can select pages for project configuration.
"""

from __future__ import annotations

import json
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from neura.errors import CredentialDecryptionError
from neura.notion.client import NotionClient, NotionError
from neura.notion.crypto import decrypt_token as decrypt_notion_token
from neura.projects.integrations import NotionIntegrationConfig, parse_integration_config
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.dependencies import require_project_role_for_request

logger = structlog.get_logger(__name__)

notion_router = APIRouter(
    prefix="/api/projects/{project_id}/notion",
    tags=["notion"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


class NotionPickerItem(BaseModel):
    """One browseable page or database in a Notion workspace."""

    id: str
    object: str  # "page" | "database"
    title: str
    url: str | None = None
    last_edited_time: str | None = None
    selected: bool = False


class NotionPickerResponse(BaseModel):
    """Result of a workspace browse/search for the picker."""

    integration_id: str
    workspace_id: str
    query: str = ""
    results: list[NotionPickerItem] = []


def _get_integration_repo(request: Request) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "project_integration_repo", None) if ctx else None
    if not repo:
        raise HTTPException(503, "Project integration repository not available")
    return repo


async def _load_notion_config(
    request: Request,
    project_id: str,
    integration_id: str,
) -> NotionIntegrationConfig:
    """Fetch + validate one Notion binding, scoped to its project."""
    int_repo = _get_integration_repo(request)
    row = await int_repo.get_by_id(integration_id)
    if not row or row.get("project_id") != project_id:
        raise HTTPException(404, "Notion integration not found")
    if row.get("integration_type") != "notion":
        raise HTTPException(404, "Integration is not a Notion workspace")
    raw_config = row.get("config")
    if isinstance(raw_config, str):
        try:
            raw_config = json.loads(raw_config)
        except (json.JSONDecodeError, TypeError) as exc:
            raise HTTPException(500, "Notion integration config is corrupt") from exc
    if not isinstance(raw_config, dict):
        raise HTTPException(500, "Notion integration config is corrupt")
    try:
        parsed = parse_integration_config(raw_config)
    except Exception as exc:
        raise HTTPException(500, f"Notion integration config is invalid: {exc}") from exc
    if not isinstance(parsed, NotionIntegrationConfig):
        raise HTTPException(404, "Integration is not a Notion workspace")
    token_encrypted = row.get("notion_token_encrypted")
    if token_encrypted:
        try:
            notion_token = decrypt_notion_token(str(token_encrypted))
        except CredentialDecryptionError as exc:
            raise HTTPException(503, "Notion integration credential is unavailable") from exc
    else:
        notion_token = parsed.notion_token
    if not notion_token:
        raise HTTPException(503, "Notion integration credential is unavailable")
    return parsed.model_copy(update={"notion_token": notion_token})


@notion_router.get(
    "/{integration_id}/search",
    response_model=NotionPickerResponse,
)
async def search_workspace(
    project_id: str,
    integration_id: str,
    request: Request,
    q: str = Query(default="", description="Search query; empty browses recent items"),
    kind: str | None = Query(
        default=None, description="Filter by object kind: 'page' or 'database'"
    ),
    page_size: int = Query(default=25, ge=1, le=50),
) -> NotionPickerResponse:
    """Browse/search the pages & databases a workspace token can see."""
    await require_project_role_for_request(request, project_id, "viewer", not_found_on_denied=True)
    cfg = await _load_notion_config(request, project_id, integration_id)

    object_type = kind if kind in {"page", "database"} else None
    client = NotionClient(cfg.notion_token)
    try:
        raw = await client.search(q, page_size=page_size, object_type=object_type)
    except NotionError as exc:
        logger.warning(
            "notion.picker_search_failed",
            project_id=project_id,
            integration_id=integration_id,
            status=exc.status_code,
        )
        raise HTTPException(502, f"Notion search failed ({exc.status_code or 'unknown'})") from exc

    selected = set(cfg.page_ids)
    items = [
        NotionPickerItem(
            id=str(item.get("id", "")),
            object=str(item.get("object", "page")),
            title=str(item.get("title") or "Untitled"),
            url=item.get("url"),
            last_edited_time=item.get("last_edited_time"),
            selected=str(item.get("id", "")) in selected,
        )
        for item in raw.get("results", [])
        if item.get("id")
    ]
    return NotionPickerResponse(
        integration_id=integration_id,
        workspace_id=cfg.workspace_id,
        query=q,
        results=items,
    )
