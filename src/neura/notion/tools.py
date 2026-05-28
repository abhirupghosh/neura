"""Notion chat tool descriptors.

Maps the LLM-facing tool names exposed to the chat agent onto methods on
`NotionClient`. The schemas are intentionally narrow — only the fields a
chat agent actually picks for read-only Q&A — so the model spends fewer
tokens reasoning about the surface area.
"""

from __future__ import annotations

from typing import Any

from neura.notion.client import NotionClient


def build_notion_tools(client: NotionClient) -> list[dict[str, Any]]:
    """Return chat tool definitions bound to a NotionClient.

    Each entry is `{"name", "description", "parameters", "invoke"}` — the
    same shape the toolset selector consumes when wrapping into
    `ToolDescriptor`.
    """

    async def _search(args: dict[str, Any]) -> dict[str, Any]:
        return await client.search(
            query=str(args.get("query", "")),
            page_size=int(args.get("page_size", 10)),
            object_type=_optional_str(args.get("object_type")),
        )

    async def _get_page(args: dict[str, Any]) -> dict[str, Any]:
        return await client.get_page(str(args["page_id"]))

    async def _read_page(args: dict[str, Any]) -> dict[str, Any]:
        return await client.get_page_content(str(args["page_id"]))

    async def _get_block_children(args: dict[str, Any]) -> dict[str, Any]:
        return await client.get_block_children(
            str(args["block_id"]),
            page_size=int(args.get("page_size", 50)),
        )

    async def _get_database(args: dict[str, Any]) -> dict[str, Any]:
        return await client.get_database(str(args["database_id"]))

    async def _query_database(args: dict[str, Any]) -> dict[str, Any]:
        return await client.query_database(
            str(args["database_id"]),
            page_size=int(args.get("page_size", 10)),
            filter=_optional_dict(args.get("filter")),
            sorts=_optional_list(args.get("sorts")),
        )

    return [
        {
            "name": "notion_query",
            "description": (
                "Search the connected Notion workspace for pages or databases "
                "matching a free-text query. Returns the top matches with id, "
                "title, url, and last edit time."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Free-text search query.",
                    },
                    "page_size": {
                        "type": "integer",
                        "description": "Max results to return (1-50, default 10).",
                    },
                    "object_type": {
                        "type": "string",
                        "enum": ["page", "database"],
                        "description": (
                            "Restrict results to a single object type. Omit to search across both."
                        ),
                    },
                },
                "required": ["query"],
            },
            "invoke": _search,
        },
        {
            "name": "notion_read_page",
            "description": (
                "Read the FULL body of a Notion page in a single call. "
                "Recursively walks every nested block (toggles, columns, "
                "lists, to-dos, transcripts) and paginates automatically, "
                "returning the page rendered as markdown text plus its title "
                "and url. Sub-pages and sub-databases are listed as "
                "'[sub-page]' / '[sub-database]' links (with their id) rather "
                "than expanded inline — read those separately if needed. "
                "Prefer this over notion_get_block_children whenever you want "
                "to read what a page says."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "page_id": {
                        "type": "string",
                        "description": "Notion page UUID (with or without hyphens).",
                    },
                },
                "required": ["page_id"],
            },
            "invoke": _read_page,
        },
        {
            "name": "notion_get_page",
            "description": (
                "Fetch a Notion page's metadata only (title, url, parent, last "
                "edit time) by page id. To read the page's actual content, use "
                "notion_read_page instead — it returns the full rendered body "
                "in one call."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "page_id": {
                        "type": "string",
                        "description": "Notion page UUID (with or without hyphens).",
                    },
                },
                "required": ["page_id"],
            },
            "invoke": _get_page,
        },
        {
            "name": "notion_get_block_children",
            "description": (
                "Fetch only ONE level of child blocks of a Notion page or "
                "block (no recursion into nested blocks, no auto-pagination "
                "past the page size). Each block is trimmed to id, type, "
                "has_children, and plain text. For reading a page's content "
                "prefer notion_read_page, which fetches the whole body in one "
                "call; use this only when you need raw block-level detail or a "
                "specific block's direct children."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "block_id": {
                        "type": "string",
                        "description": "Page id or block id whose children to fetch.",
                    },
                    "page_size": {
                        "type": "integer",
                        "description": "Max blocks to return (1-100, default 50).",
                    },
                },
                "required": ["block_id"],
            },
            "invoke": _get_block_children,
        },
        {
            "name": "notion_get_database",
            "description": (
                "Fetch a Notion database's metadata (title, url, parent). "
                "To list rows, use notion_query_database."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "database_id": {
                        "type": "string",
                        "description": "Notion database id.",
                    },
                },
                "required": ["database_id"],
            },
            "invoke": _get_database,
        },
        {
            "name": "notion_query_database",
            "description": (
                "Query a Notion database, returning rows as trimmed pages. "
                "Supports Notion filter and sort payloads."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "database_id": {
                        "type": "string",
                        "description": "Notion database id to query.",
                    },
                    "page_size": {
                        "type": "integer",
                        "description": "Max rows to return (1-50, default 10).",
                    },
                    "filter": {
                        "type": "object",
                        "description": "Notion filter object (passed through).",
                    },
                    "sorts": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "Notion sorts array (passed through).",
                    },
                },
                "required": ["database_id"],
            },
            "invoke": _query_database,
        },
    ]


def _optional_str(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def _optional_dict(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict) and value:
        return value
    return None


def _optional_list(value: Any) -> list[dict[str, Any]] | None:
    if isinstance(value, list) and value:
        return [v for v in value if isinstance(v, dict)]
    return None


__all__ = ["build_notion_tools"]
