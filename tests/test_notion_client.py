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
async def test_get_page_content_recurses_and_calls_out_subpages(notion_token: str) -> None:
    """One call should pull nested block text and leave sub-pages as links."""
    # assert_all_called is off because the sub-page route is registered only
    # to prove it is NOT fetched (sub-pages stay links, never expanded).
    with respx.mock(base_url="https://api.notion.com/v1", assert_all_called=False) as router:
        router.get("/pages/page-1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "page",
                    "id": "page-1",
                    "url": "https://www.notion.so/page-1",
                    "last_edited_time": "2026-05-01T00:00:00Z",
                    "properties": {"Name": {"type": "title", "title": [{"plain_text": "Standup"}]}},
                },
            )
        )
        # Top level: a heading, a toggle container (empty text, has_children),
        # and a child page. The toggle's text lives one level down.
        router.get("/blocks/page-1/children").mock(
            return_value=httpx.Response(
                200,
                json={
                    "has_more": False,
                    "results": [
                        {
                            "id": "h1",
                            "type": "heading_2",
                            "has_children": False,
                            "heading_2": {"rich_text": [{"plain_text": "Action Items"}]},
                        },
                        {
                            "id": "toggle-1",
                            "type": "toggle",
                            "has_children": True,
                            "toggle": {"rich_text": [{"plain_text": "Details"}]},
                        },
                        {
                            "id": "cp-1",
                            "type": "child_page",
                            "has_children": True,
                            "child_page": {"title": "Sub Notes"},
                        },
                    ],
                },
            )
        )
        toggle_route = router.get("/blocks/toggle-1/children").mock(
            return_value=httpx.Response(
                200,
                json={
                    "has_more": False,
                    "results": [
                        {
                            "id": "td-1",
                            "type": "to_do",
                            "has_children": False,
                            "to_do": {
                                "checked": True,
                                "rich_text": [{"plain_text": "Ship it"}],
                            },
                        }
                    ],
                },
            )
        )
        subpage_route = router.get("/blocks/cp-1/children").mock(
            return_value=httpx.Response(200, json={"has_more": False, "results": []})
        )

        client = NotionClient(notion_token)
        result = await client.get_page_content("page-1")

    assert result["title"] == "Standup"
    assert result["truncated"] is False
    assert result["block_count"] == 4  # heading + toggle + child_page + nested to_do
    text = result["text"]
    assert "## Action Items" in text
    assert "Details" in text
    # Nested to-do is indented under the toggle and checked.
    assert "  - [x] Ship it" in text
    # Sub-page is called out as a link, not expanded.
    assert "[sub-page] Sub Notes (cp-1)" in text
    assert toggle_route.called
    assert not subpage_route.called


@pytest.mark.asyncio
async def test_get_page_content_paginates_children(notion_token: str) -> None:
    """A body longer than one page is fully retrieved via next_cursor."""
    with respx.mock(base_url="https://api.notion.com/v1") as router:
        router.get("/pages/page-2").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "page",
                    "id": "page-2",
                    "url": "https://www.notion.so/page-2",
                    "last_edited_time": "2026-05-01T00:00:00Z",
                    "properties": {"Name": {"type": "title", "title": [{"plain_text": "Long"}]}},
                },
            )
        )
        route = router.get("/blocks/page-2/children").mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "has_more": True,
                        "next_cursor": "cur-2",
                        "results": [
                            {
                                "id": "p1",
                                "type": "paragraph",
                                "has_children": False,
                                "paragraph": {"rich_text": [{"plain_text": "page one"}]},
                            }
                        ],
                    },
                ),
                httpx.Response(
                    200,
                    json={
                        "has_more": False,
                        "results": [
                            {
                                "id": "p2",
                                "type": "paragraph",
                                "has_children": False,
                                "paragraph": {"rich_text": [{"plain_text": "page two"}]},
                            }
                        ],
                    },
                ),
            ]
        )

        client = NotionClient(notion_token)
        result = await client.get_page_content("page-2")

    assert route.call_count == 2
    assert "start_cursor=cur-2" in str(route.calls.last.request.url)
    assert "page one" in result["text"]
    assert "page two" in result["text"]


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
        "notion_read_page",
        "notion_get_page",
        "notion_get_block_children",
        "notion_get_database",
        "notion_query_database",
    ]
    # Every tool has an object-schema and an `invoke` coroutine factory.
    for tool in tools:
        assert tool["parameters"]["type"] == "object"
        assert callable(tool["invoke"])
