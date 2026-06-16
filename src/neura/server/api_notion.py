"""Notion integration API: page/database picker, sync status, manual resync.

These endpoints build on the multi-binding project-integration contract
(ADR 0026): a project may hold N ``notion`` bindings, each its own
``project_integrations`` row addressable by ``integration_id``. The
settings UI drives this router to:

- browse the pages/databases a workspace token can see (``/search``), so a
  user can multi-select what to ingest instead of pasting raw page IDs;
- read the ingest sync status for a binding (``/sync-status``);
- trigger a manual resync (``/resync``) that re-enqueues the workspace's
  pages into the org-brain ingest queue.

The stored ``notion_token`` is **never** returned to the client — the
response models expose only workspace metadata and ingest counts, and the
token is used server-side solely to authenticate proxied Notion calls.
"""

from __future__ import annotations

import json
from typing import Any

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from neura.errors import CredentialDecryptionError
from neura.notion.client import NotionClient, NotionError
from neura.notion.crypto import decrypt_token as decrypt_notion_token
from neura.notion.ingestion import NotionIngestionRunner, NotionRestIngestionClient
from neura.projects.integrations import NotionIntegrationConfig, parse_integration_config
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.dependencies import require_project_role_for_request

logger = structlog.get_logger(__name__)

notion_router = APIRouter(
    prefix="/api/projects/{project_id}/notion",
    tags=["notion"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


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


class NotionSyncStatusResponse(BaseModel):
    """Ingest activity summary for one Notion workspace binding."""

    integration_id: str
    workspace_id: str
    workspace_name: str = ""
    selected_page_ids: list[str] = []
    total_events: int = 0
    processed_events: int = 0
    pending_events: int = 0
    failed_events: int = 0
    last_enqueued_at: str | None = None
    last_processed_at: str | None = None


class NotionResyncResponse(BaseModel):
    """Acknowledgement that a resync was scheduled."""

    integration_id: str
    workspace_id: str
    status: str = "scheduled"
    scope: str = "all"  # "all" | "selected"
    page_count: int = 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_integration_repo(request: Request) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "project_integration_repo", None) if ctx else None
    if not repo:
        raise HTTPException(503, "Project integration repository not available")
    return repo


def _get_ingest_repo(request: Request) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "ingest_event_repo", None) if ctx else None
    if not repo:
        raise HTTPException(503, "Ingest event repository not available")
    return repo


async def _load_notion_config(
    request: Request,
    project_id: str,
    integration_id: str,
) -> NotionIntegrationConfig:
    """Fetch + validate one Notion binding, scoped to its project.

    Raises 404 when the binding doesn't exist, belongs to a different
    project, or isn't a Notion integration.
    """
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


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    isoformat = getattr(value, "isoformat", None)
    return isoformat() if callable(isoformat) else str(value)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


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
    """Browse/search the pages & databases a workspace token can see.

    Proxies the Notion search API with the binding's stored token (which
    never leaves the server) so the picker can offer a multi-select list.
    Items already in ``page_ids`` are flagged ``selected=True``.
    """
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


@notion_router.get(
    "/{integration_id}/sync-status",
    response_model=NotionSyncStatusResponse,
)
async def sync_status(
    project_id: str,
    integration_id: str,
    request: Request,
    tenant_id: str = Query(default="platform"),
) -> NotionSyncStatusResponse:
    """Report ingest activity (counts + last sync times) for a binding."""
    await require_project_role_for_request(request, project_id, "viewer", not_found_on_denied=True)
    cfg = await _load_notion_config(request, project_id, integration_id)
    ingest_repo = _get_ingest_repo(request)

    summary = await ingest_repo.notion_workspace_sync_status(
        tenant_id=tenant_id,
        workspace_id=cfg.workspace_id,
    )
    return NotionSyncStatusResponse(
        integration_id=integration_id,
        workspace_id=cfg.workspace_id,
        workspace_name=cfg.workspace_name,
        selected_page_ids=cfg.page_ids,
        total_events=int(summary.get("total_events", 0)),
        processed_events=int(summary.get("processed_events", 0)),
        pending_events=int(summary.get("pending_events", 0)),
        failed_events=int(summary.get("failed_events", 0)),
        last_enqueued_at=_iso(summary.get("last_enqueued_at")),
        last_processed_at=_iso(summary.get("last_processed_at")),
    )


@notion_router.post(
    "/{integration_id}/resync",
    response_model=NotionResyncResponse,
    status_code=202,
)
async def resync_workspace(
    project_id: str,
    integration_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    tenant_id: str = Query(default="platform"),
) -> NotionResyncResponse:
    """Enqueue a Notion ingestion pass for a binding (background).

    When ``page_ids`` is set on the binding, only those pages (and their
    children) are re-ingested; otherwise every page the token can see is
    re-discovered. Returns immediately with ``202 scheduled`` — the actual
    enqueue runs in a background task.
    """
    await require_project_role_for_request(request, project_id, "editor", not_found_on_denied=True)
    cfg = await _load_notion_config(request, project_id, integration_id)
    ingest_repo = _get_ingest_repo(request)

    scope = "selected" if cfg.page_ids else "all"
    page_count = len(cfg.page_ids)

    background_tasks.add_task(
        _run_resync,
        notion_token=cfg.notion_token,
        workspace_id=cfg.workspace_id,
        page_ids=list(cfg.page_ids),
        ingest_repo=ingest_repo,
        tenant_id=tenant_id,
        project_id=project_id,
        integration_id=integration_id,
    )
    logger.info(
        "notion.resync_scheduled",
        project_id=project_id,
        integration_id=integration_id,
        workspace_id=cfg.workspace_id,
        scope=scope,
        page_count=page_count,
    )
    return NotionResyncResponse(
        integration_id=integration_id,
        workspace_id=cfg.workspace_id,
        status="scheduled",
        scope=scope,
        page_count=page_count,
    )


async def _run_resync(
    *,
    notion_token: str,
    workspace_id: str,
    page_ids: list[str],
    ingest_repo: Any,
    tenant_id: str,
    project_id: str,
    integration_id: str,
) -> None:
    """Background worker: discover pages and enqueue ingest events.

    Reuses :class:`NotionRestIngestionClient` for the unscoped (all pages)
    path and a small scoped client for the selected-pages path so a single
    code path feeds :class:`NotionIngestionRunner`.
    """
    if page_ids:
        client: Any = _ScopedNotionPageClient(
            notion_token=notion_token,
            workspace_id=workspace_id,
            page_ids=page_ids,
        )
    else:
        client = NotionRestIngestionClient(notion_token=notion_token, workspace_id=workspace_id)
    runner = NotionIngestionRunner(client, ingest_repo)
    try:
        summary = await runner.run_once(tenant_id=tenant_id)
        logger.info(
            "notion.resync_complete",
            project_id=project_id,
            integration_id=integration_id,
            workspace_id=workspace_id,
            pages_seen=summary.pages_seen,
            pages_enqueued=summary.pages_enqueued,
        )
    except Exception:  # noqa: BLE001 — best-effort background job
        logger.exception(
            "notion.resync_failed",
            project_id=project_id,
            integration_id=integration_id,
            workspace_id=workspace_id,
        )
    finally:
        aclose = getattr(client, "aclose", None)
        if callable(aclose):
            await aclose()


class _ScopedNotionPageClient:
    """A :class:`NotionPageClient` that returns only the selected pages.

    Wraps :class:`NotionRestIngestionClient`'s block reader but replaces
    page discovery with a direct fetch of each chosen page so ingestion is
    scoped to the user's picker selection.
    """

    def __init__(
        self,
        *,
        notion_token: str,
        workspace_id: str,
        page_ids: list[str],
    ) -> None:
        self._workspace_id = workspace_id
        self._page_ids = page_ids
        self._inner = NotionRestIngestionClient(
            notion_token=notion_token, workspace_id=workspace_id
        )

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def iter_accessible_pages(self) -> list[dict[str, Any]]:
        pages: list[dict[str, Any]] = []
        for page_id in self._page_ids:
            try:
                response = await self._inner._client.get(f"/pages/{page_id}")  # noqa: SLF001
                response.raise_for_status()
            except Exception:  # noqa: BLE001 — skip unreadable pages
                logger.warning(
                    "notion.scoped_page_fetch_failed",
                    workspace_id=self._workspace_id,
                    page_id=page_id,
                )
                continue
            page = response.json()
            if isinstance(page, dict):
                pages.append({**page, "workspace_id": self._workspace_id})
        return pages

    async def list_block_children(self, block_id: str) -> list[dict[str, Any]]:
        return await self._inner.list_block_children(block_id)
