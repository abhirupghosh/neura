"""Notion Scope Guard: validates page IDs against project scope (NEURA-336)."""

from __future__ import annotations

import json
from typing import Any

import structlog

from neura.projects.context import ProjectContext

log = structlog.get_logger(__name__)


class NotionScopeGuard:
    """Validates that Notion page IDs are within project scope.

    Scope check order:
    1. Direct match: page_id == notion_root_page_id
    2. Allowlist: page_id in allowed_notion_page_ids
    3. Ancestry: walk parent chain via Notion API (cached)
    4. Otherwise: out of scope
    """

    def __init__(
        self,
        project_context: ProjectContext,
        notion_client: Any | None = None,
    ) -> None:
        self._ctx = project_context
        self._client = notion_client
        self._parent_cache: dict[str, str | None] = {}

    async def is_in_scope(self, page_id: str) -> bool:
        """Check if a Notion page is within project scope.

        Args:
            page_id: The Notion page ID to check.

        Returns:
            True if the page is in scope, False otherwise.
        """
        # 1. Direct match
        if page_id == self._ctx.notion_root_page_id:
            log.debug("notion_scope_check", page_id=page_id, result="root_match")
            return True

        # 2. Allowlist
        if page_id in self._ctx.allowed_notion_page_ids:
            log.debug(
                "notion_scope_check", page_id=page_id, result="allowlist_match"
            )
            return True

        # 3. Ancestry check (walk parent chain)
        if self._client is not None:
            try:
                return await self._check_ancestry(page_id)
            except Exception:
                log.warning(
                    "notion_scope_ancestry_error",
                    page_id=page_id,
                    exc_info=True,
                )
                return False

        # No client available, can't check ancestry
        log.debug(
            "notion_scope_check", page_id=page_id, result="no_client_deny"
        )
        return False

    async def _check_ancestry(
        self, page_id: str, max_depth: int = 10
    ) -> bool:
        """Walk parent chain to check if page descends from root.

        Uses cached parent lookups to avoid redundant API calls.
        """
        current = page_id
        for _ in range(max_depth):
            parent_id = await self._get_parent_id(current)

            if parent_id is None:
                return False

            if parent_id == self._ctx.notion_root_page_id:
                log.debug(
                    "notion_scope_check",
                    page_id=page_id,
                    result="ancestry_match",
                )
                return True

            if parent_id in self._ctx.allowed_notion_page_ids:
                return True

            current = parent_id

        log.warning("notion_scope_max_depth", page_id=page_id)
        return False

    async def _get_parent_id(self, page_id: str) -> str | None:
        """Get the parent page ID for a Notion page, with caching."""
        if page_id in self._parent_cache:
            return self._parent_cache[page_id]

        try:
            # Call Notion API to get page details
            result = await self._client.call_tool(
                server_name="notion",
                tool_name="get_page",
                arguments={"page_id": page_id},
            )

            # Parse parent from response
            parent_id = self._extract_parent_id(result)
            self._parent_cache[page_id] = parent_id
            return parent_id
        except Exception:
            log.warning(
                "notion_parent_lookup_failed",
                page_id=page_id,
                exc_info=True,
            )
            self._parent_cache[page_id] = None
            return None

    @staticmethod
    def _extract_parent_id(api_response: Any) -> str | None:
        """Extract parent page ID from Notion API response."""
        if isinstance(api_response, dict):
            parent = api_response.get("parent", {})
            return parent.get("page_id") or parent.get("block_id")
        # If response is a string, try to parse it
        if isinstance(api_response, str):
            try:
                data = json.loads(api_response)
                parent = data.get("parent", {})
                return parent.get("page_id") or parent.get("block_id")
            except (json.JSONDecodeError, AttributeError):
                pass
        return None
