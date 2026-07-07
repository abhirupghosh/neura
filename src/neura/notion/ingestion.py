"""Notion access discovery and ingestion runner."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
import structlog

from neura.ingest.models import IngestEventDraft
from neura.server.adapters.notion import build_notion_ingest_event

NOTION_VERSION = "2022-06-28"
logger = structlog.get_logger(__name__)


class NotionPageClient(Protocol):
    """Client contract used by :class:`NotionIngestionRunner`."""

    async def iter_accessible_pages(self) -> list[dict[str, Any]]: ...

    async def list_block_children(self, block_id: str) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class NotionIngestionSummary:
    pages_seen: int = 0
    pages_enqueued: int = 0
    accessible_pages: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pages_seen": self.pages_seen,
            "pages_enqueued": self.pages_enqueued,
            "accessible_pages": self.accessible_pages,
        }


class NotionRestIngestionClient:
    """Small Notion REST client for pages shared with the integration."""

    def __init__(self, *, notion_token: str, workspace_id: str = "") -> None:
        self._workspace_id = workspace_id
        self._client = httpx.AsyncClient(
            base_url="https://api.notion.com/v1",
            headers={
                "Authorization": f"Bearer {notion_token}",
                "Notion-Version": NOTION_VERSION,
                "Content-Type": "application/json",
            },
            timeout=30.0,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def iter_accessible_pages(self) -> list[dict[str, Any]]:
        pages: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            body: dict[str, Any] = {
                "filter": {"property": "object", "value": "page"},
                "page_size": 100,
            }
            if cursor:
                body["start_cursor"] = cursor
            response = await self._client.post("/search", json=body)
            response.raise_for_status()
            data = response.json()
            for page in data.get("results", []):
                if isinstance(page, dict):
                    pages.append({**page, "workspace_id": self._workspace_id})
            cursor = data.get("next_cursor") if data.get("has_more") else None
            if not cursor:
                return pages

    async def list_block_children(self, block_id: str) -> list[dict[str, Any]]:
        blocks: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            params = {"page_size": 100}
            if cursor:
                params["start_cursor"] = cursor
            response = await self._client.get(f"/blocks/{block_id}/children", params=params)
            response.raise_for_status()
            data = response.json()
            blocks.extend(block for block in data.get("results", []) if isinstance(block, dict))
            cursor = data.get("next_cursor") if data.get("has_more") else None
            if not cursor:
                return blocks


class ScopedNotionPageClient:
    """A :class:`NotionPageClient` that returns only selected pages.

    Wraps :class:`NotionRestIngestionClient`'s block reader but replaces
    page discovery with a direct fetch of each chosen page so ingestion is
    scoped to an explicit picker selection.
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
            notion_token=notion_token,
            workspace_id=workspace_id,
        )

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def iter_accessible_pages(self) -> list[dict[str, Any]]:
        pages: list[dict[str, Any]] = []
        for page_id in self._page_ids:
            try:
                response = await self._inner._client.get(f"/pages/{page_id}")  # noqa: SLF001
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                logger.warning(
                    "notion.scoped_page_fetch_failed",
                    workspace_id=self._workspace_id,
                    page_id=page_id,
                    status_code=exc.response.status_code,
                )
                raise
            except httpx.HTTPError:
                logger.warning(
                    "notion.scoped_page_fetch_failed",
                    workspace_id=self._workspace_id,
                    page_id=page_id,
                )
                raise
            page = response.json()
            if isinstance(page, dict):
                pages.append({**page, "workspace_id": self._workspace_id})
        return pages

    async def list_block_children(self, block_id: str) -> list[dict[str, Any]]:
        return await self._inner.list_block_children(block_id)


class NotionIngestionRunner:
    """Discover pages the Notion integration can see and enqueue them."""

    def __init__(self, client: NotionPageClient, repository: Any) -> None:
        self._client = client
        self._repository = repository

    async def run_once(
        self,
        *,
        tenant_id: str = "platform",
        dry_run: bool = False,
        provenance_extra: dict[str, Any] | None = None,
    ) -> NotionIngestionSummary:
        pages = await self._client.iter_accessible_pages()
        drafts: list[IngestEventDraft] = []
        accessible_pages: list[dict[str, str]] = []
        for page in pages:
            page_id = str(page.get("id") or "")
            if not page_id:
                continue
            blocks = await self._client.list_block_children(page_id)
            draft = build_notion_ingest_event(
                page,
                blocks=blocks,
                tenant_id=tenant_id,
                provenance_extra=provenance_extra,
            )
            drafts.append(draft)
            payload = draft.payload["normalized_event"]["payload"]
            accessible_pages.append(
                {
                    "page_id": page_id,
                    "title": str(payload.get("title") or ""),
                    "url": str(payload.get("url") or draft.source_ref or ""),
                }
            )

        if not dry_run:
            for draft in drafts:
                await self._repository.enqueue_event(draft)

        return NotionIngestionSummary(
            pages_seen=len(pages),
            pages_enqueued=0 if dry_run else len(drafts),
            accessible_pages=accessible_pages,
        )
