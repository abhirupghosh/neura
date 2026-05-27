"""Unit tests for the native Notion REST client and tool descriptors."""

from __future__ import annotations

import httpx
import pytest
import respx

from neura.notion import NotionClient, NotionError, build_notion_tools


@pytest.fixture
def notion_token() -> str:
    return "secret-token"


@pytest.mark.asyncio
async def test_search_returns_trimmed_results(notion_token: str) -> None:
    with respx.mock(base_url="https://api.notion.com/v1") as router:
        route = router.post("/search").mock(
            return_value=httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "object": "page",
                            "id": "page-1",
                            "url": "https://www.notion.so/page-1",
                            "last_edited_time": "2026-05-01T00:00:00Z",
                            "created_time": "2026-04-01T00:00:00Z",
                            "parent": {"type": "workspace", "workspace": True},
                            "properties": {
                                "Name": {
                                    "type": "title",
                                    "title": [{"plain_text": "Q2 OKRs"}],
                                }
                            },
                        },
                        {
                            "object": "database",
                            "id": "db-1",
                            "url": "https://www.notion.so/db-1",
                            "title": [{"plain_text": "Roadmap"}],
                            "last_edited_time": "2026-05-02T00:00:00Z",
                        },
                    ]
                },
            )
        )

        client = NotionClient(notion_token)
        result = await client.search("okr")

    assert route.called
    assert route.calls.last.request.headers["authorization"] == f"Bearer {notion_token}"
    assert route.calls.last.request.headers["notion-version"] == "2022-06-28"
    assert result["results"][0]["title"] == "Q2 OKRs"
    assert result["results"][0]["object"] == "page"
    assert result["results"][1]["title"] == "Roadmap"
    assert result["results"][1]["object"] == "database"


@pytest.mark.asyncio
async def test_search_filters_by_object_type(notion_token: str) -> None:
    with respx.mock(base_url="https://api.notion.com/v1") as router:
        route = router.post("/search").mock(return_value=httpx.Response(200, json={"results": []}))

        client = NotionClient(notion_token)
        await client.search("roadmap", object_type="database", page_size=5)

    body = route.calls.last.request.read()
    assert b'"filter"' in body
    assert b'"database"' in body
    assert b'"page_size":5' in body


@pytest.mark.asyncio
async def test_get_page_trims_payload(notion_token: str) -> None:
    with respx.mock(base_url="https://api.notion.com/v1") as router:
        router.get("/pages/abc").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "page",
                    "id": "abc",
                    "url": "https://www.notion.so/abc",
                    "last_edited_time": "2026-05-01T00:00:00Z",
                    "parent": {"type": "database_id", "database_id": "db-1"},
                    "properties": {
                        "Title": {
                            "type": "title",
                            "title": [{"plain_text": "Launch plan"}],
                        }
                    },
                },
            )
        )

        client = NotionClient(notion_token)
        result = await client.get_page("abc")

    assert result["title"] == "Launch plan"
    assert result["parent"] == {"type": "database_id", "id": "db-1"}


@pytest.mark.asyncio
async def test_get_block_children_trims_to_text(notion_token: str) -> None:
    with respx.mock(base_url="https://api.notion.com/v1") as router:
        router.get("/blocks/abc/children").mock(
            return_value=httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "b1",
                            "type": "paragraph",
                            "has_children": False,
                            "paragraph": {
                                "rich_text": [{"plain_text": "Hello "}, {"plain_text": "world"}]
                            },
                        },
                        {
                            "id": "b2",
                            "type": "heading_1",
                            "has_children": True,
                            "heading_1": {"rich_text": [{"plain_text": "Section"}]},
                        },
                    ]
                },
            )
        )

        client = NotionClient(notion_token)
        result = await client.get_block_children("abc")

    assert result["results"] == [
        {"id": "b1", "type": "paragraph", "has_children": False, "text": "Hello world"},
        {"id": "b2", "type": "heading_1", "has_children": True, "text": "Section"},
    ]


@pytest.mark.asyncio
async def test_query_database_passes_filter_and_sorts(notion_token: str) -> None:
    with respx.mock(base_url="https://api.notion.com/v1") as router:
        route = router.post("/databases/db-1/query").mock(
            return_value=httpx.Response(200, json={"results": []})
        )

        client = NotionClient(notion_token)
        await client.query_database(
            "db-1",
            filter={"property": "Status", "select": {"equals": "Done"}},
            sorts=[{"property": "Created", "direction": "descending"}],
            page_size=3,
        )

    body = route.calls.last.request.read()
    assert b'"filter"' in body
    assert b'"sorts"' in body
    assert b'"page_size":3' in body


@pytest.mark.asyncio
async def test_non_2xx_response_raises_notion_error(notion_token: str) -> None:
    with respx.mock(base_url="https://api.notion.com/v1") as router:
        router.post("/search").mock(
            return_value=httpx.Response(401, json={"message": "Unauthorized"})
        )

        client = NotionClient(notion_token)
        with pytest.raises(NotionError) as excinfo:
            await client.search("anything")

    assert excinfo.value.status_code == 401


def test_empty_token_rejected() -> None:
    with pytest.raises(ValueError):
        NotionClient("")


@pytest.mark.asyncio
async def test_workspace_parent_drops_boolean_marker(notion_token: str) -> None:
    # Notion encodes workspace-rooted parents as {"type": "workspace",
    # "workspace": true}. The trimmer must not surface the boolean as an id.
    with respx.mock(base_url="https://api.notion.com/v1") as router:
        router.get("/databases/db-1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "database",
                    "id": "db-1",
                    "url": "https://www.notion.so/db-1",
                    "title": [{"plain_text": "Product Meetings"}],
                    "parent": {"type": "workspace", "workspace": True},
                },
            )
        )

        client = NotionClient(notion_token)
        result = await client.get_database("db-1")

    assert result["parent"] == {"type": "workspace"}


@pytest.mark.asyncio
async def test_build_notion_tools_exposes_curated_set(notion_token: str) -> None:
    client = NotionClient(notion_token)
    tools = build_notion_tools(client)
    names = [tool["name"] for tool in tools]

    assert names == [
        "notion_query",
        "notion_get_page",
        "notion_get_block_children",
        "notion_get_database",
        "notion_query_database",
    ]
    # Every tool has an object-schema and an `invoke` coroutine factory.
    for tool in tools:
        assert tool["parameters"]["type"] == "object"
        assert callable(tool["invoke"])
