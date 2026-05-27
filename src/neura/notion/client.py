"""Native async Notion REST client for chat tools.

Replaces the upstream `@notionhq/notion-mcp-server` stdio MCP for chat use.
Only implements the read endpoints we expose to the LLM:

- search                       (POST /v1/search)
- get_page                     (GET  /v1/pages/{id})
- get_block_children           (GET  /v1/blocks/{id}/children)
- get_database                 (GET  /v1/databases/{id})
- query_database               (POST /v1/databases/{id}/query)

Responses are trimmed to LLM-friendly shapes (id + url + title + excerpt)
rather than the raw Notion API payload, which is heavy on nested objects
the model doesn't need.
"""

from __future__ import annotations

from typing import Any

import httpx
import structlog

log = structlog.get_logger(__name__)

NOTION_API_BASE = "https://api.notion.com/v1"
NOTION_API_VERSION = "2022-06-28"
DEFAULT_TIMEOUT_SECONDS = 20.0


class NotionError(Exception):
    """Raised when the Notion REST API returns a non-2xx response."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class NotionClient:
    """Thin async wrapper around the Notion REST API.

    A single client instance is bound to one bearer token. Pass a shared
    httpx.AsyncClient to reuse connections across calls; otherwise a per-call
    client is created. The trimming helpers below return chat-friendly dicts
    rather than raw Notion payloads.
    """

    def __init__(
        self,
        token: str,
        *,
        http_client: httpx.AsyncClient | None = None,
        notion_version: str = NOTION_API_VERSION,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        if not token:
            raise ValueError("Notion client requires a non-empty token")
        self._token = token
        self._notion_version = notion_version
        self._timeout = timeout
        self._external_client = http_client

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Notion-Version": self._notion_version,
            "Content-Type": "application/json",
        }

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{NOTION_API_BASE}{path}"
        client = self._external_client or httpx.AsyncClient(timeout=self._timeout)
        try:
            response = await client.request(
                method,
                url,
                headers=self._headers(),
                json=json,
                params=params,
            )
        finally:
            if self._external_client is None:
                await client.aclose()
        if response.status_code >= 400:
            body_text = response.text[:500]
            log.warning(
                "notion.request_failed",
                method=method,
                path=path,
                status=response.status_code,
                body=body_text,
            )
            raise NotionError(
                f"Notion API {response.status_code}: {body_text}",
                status_code=response.status_code,
            )
        return response.json()

    async def search(
        self,
        query: str,
        *,
        page_size: int = 10,
        object_type: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"query": query, "page_size": max(1, min(page_size, 50))}
        if object_type in {"page", "database"}:
            body["filter"] = {"value": object_type, "property": "object"}
        raw = await self._request("POST", "/search", json=body)
        return {"results": [_trim_search_result(item) for item in raw.get("results", [])]}

    async def get_page(self, page_id: str) -> dict[str, Any]:
        raw = await self._request("GET", f"/pages/{page_id}")
        return _trim_page(raw)

    async def get_block_children(
        self,
        block_id: str,
        *,
        page_size: int = 50,
    ) -> dict[str, Any]:
        raw = await self._request(
            "GET",
            f"/blocks/{block_id}/children",
            params={"page_size": max(1, min(page_size, 100))},
        )
        return {"results": [_trim_block(b) for b in raw.get("results", [])]}

    async def get_database(self, database_id: str) -> dict[str, Any]:
        raw = await self._request("GET", f"/databases/{database_id}")
        return _trim_database(raw)

    async def query_database(
        self,
        database_id: str,
        *,
        page_size: int = 10,
        filter: dict[str, Any] | None = None,
        sorts: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"page_size": max(1, min(page_size, 50))}
        if filter:
            body["filter"] = filter
        if sorts:
            body["sorts"] = sorts
        raw = await self._request("POST", f"/databases/{database_id}/query", json=body)
        return {"results": [_trim_page(item) for item in raw.get("results", [])]}

    async def list_users(
        self,
        *,
        page_size: int = 100,
        start_cursor: str | None = None,
    ) -> dict[str, Any]:
        """List users in the connected Notion workspace.

        Used by the Phase 4a identity-link flow (project 014, NEURA-615)
        to translate the authenticated Neura user's email into a Notion
        person UUID via a server-side scan. The Notion API caps a single
        page at 100; the caller drives pagination via ``start_cursor``.

        Returns ``{results, next_cursor, has_more}``. Each entry in
        ``results`` carries ``id``, ``name``, ``type``, and — for
        ``type == 'person'`` — ``email``. Bots have no email.
        """
        params: dict[str, Any] = {"page_size": max(1, min(int(page_size), 100))}
        if start_cursor:
            params["start_cursor"] = start_cursor
        raw = await self._request("GET", "/users", params=params)
        return {
            "results": [_trim_user(u) for u in raw.get("results", [])],
            "next_cursor": raw.get("next_cursor"),
            "has_more": bool(raw.get("has_more")),
        }


def _trim_search_result(item: dict[str, Any]) -> dict[str, Any]:
    object_kind = item.get("object")
    if object_kind == "database":
        return _trim_database(item)
    return _trim_page(item)


def _trim_page(page: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": page.get("id", ""),
        "object": page.get("object", "page"),
        "url": page.get("url"),
        "title": _extract_title(page),
        "last_edited_time": page.get("last_edited_time"),
        "created_time": page.get("created_time"),
        "parent": _trim_parent(page.get("parent")),
    }


def _trim_database(db: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": db.get("id", ""),
        "object": "database",
        "url": db.get("url"),
        "title": _extract_title(db),
        "last_edited_time": db.get("last_edited_time"),
        "parent": _trim_parent(db.get("parent")),
    }


def _trim_parent(parent: Any) -> dict[str, Any] | None:
    if not isinstance(parent, dict):
        return None
    kind = parent.get("type")
    # Notion returns {"type": "workspace", "workspace": true} for top-level
    # parents — there is no id, the boolean is just a marker.
    if kind == "workspace":
        return {"type": "workspace"}
    if kind in {"page_id", "database_id", "block_id"}:
        return {"type": kind, "id": parent.get(kind)}
    return {"type": kind} if kind else None


def _extract_title(obj: dict[str, Any]) -> str:
    # Database titles live at `title`; page titles live at `properties.{Name}.title`.
    raw_title = obj.get("title")
    if isinstance(raw_title, list):
        joined = _join_rich_text(raw_title)
        if joined:
            return joined
    properties = obj.get("properties") or {}
    if isinstance(properties, dict):
        for prop in properties.values():
            if isinstance(prop, dict) and prop.get("type") == "title":
                title_list = prop.get("title") or []
                joined = _join_rich_text(title_list)
                if joined:
                    return joined
    return ""


def _join_rich_text(items: list[Any]) -> str:
    parts: list[str] = []
    for piece in items:
        if isinstance(piece, dict):
            text = piece.get("plain_text") or (piece.get("text") or {}).get("content") or ""
            if text:
                parts.append(text)
    return "".join(parts).strip()


def _trim_user(user: dict[str, Any]) -> dict[str, Any]:
    """Trim a ``/users`` entry to the fields the identity-link flow uses.

    For ``type == 'person'`` the email lives at ``person.email``. Bots
    expose no email. ``name`` is the Notion display name.
    """
    user_type = user.get("type")
    out: dict[str, Any] = {
        "id": user.get("id", ""),
        "name": user.get("name"),
        "type": user_type,
    }
    if user_type == "person":
        person = user.get("person") or {}
        if isinstance(person, dict):
            email = person.get("email")
            if isinstance(email, str):
                out["email"] = email
    return out


def _trim_block(block: dict[str, Any]) -> dict[str, Any]:
    block_type = block.get("type", "")
    payload = block.get(block_type) or {}
    text = ""
    if isinstance(payload, dict):
        rich = payload.get("rich_text") or payload.get("text") or []
        if isinstance(rich, list):
            text = _join_rich_text(rich)
    return {
        "id": block.get("id", ""),
        "type": block_type,
        "has_children": bool(block.get("has_children")),
        "text": text,
    }
