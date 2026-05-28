"""Unit tests for the native Parallel.ai web-search client and tool descriptors."""

from __future__ import annotations

import httpx
import pytest
import respx

from neura.parallel import ParallelClient, ParallelError, build_parallel_tools

API_BASE = "https://api.parallel.ai/v1beta"


@pytest.fixture
def api_key() -> str:
    return "test-key"


def _search_response() -> dict:
    return {
        "search_id": "search_abc",
        "results": [
            {
                "url": "https://example.com/python",
                "title": "Python 3.14 release",
                "publish_date": "2026-05-01",
                "excerpts": ["Python 3.14 is the latest stable release."],
            },
            {
                "url": "https://example.com/blog",
                "title": "Blog",
                "excerpts": [],
            },
        ],
        "usage": [{"name": "sku_search", "count": 1}],
    }


@pytest.mark.asyncio
async def test_search_returns_trimmed_results(api_key: str) -> None:
    with respx.mock(base_url=API_BASE) as router:
        route = router.post("/search").mock(
            return_value=httpx.Response(200, json=_search_response())
        )
        client = ParallelClient(api_key)
        result = await client.search("latest python release")

    assert route.called
    assert route.calls.last.request.headers["x-api-key"] == api_key
    assert result["query"] == "latest python release"
    assert result["depth"] == "quick"
    assert result["results"][0]["url"] == "https://example.com/python"
    assert result["results"][0]["title"] == "Python 3.14 release"
    assert result["results"][0]["excerpts"] == ["Python 3.14 is the latest stable release."]
    assert result["results"][1]["excerpts"] == []


@pytest.mark.asyncio
async def test_quick_depth_maps_to_fast_mode(api_key: str) -> None:
    import json

    with respx.mock(base_url=API_BASE) as router:
        route = router.post("/search").mock(
            return_value=httpx.Response(200, json=_search_response())
        )
        client = ParallelClient(api_key)
        await client.search("q", depth="quick")

    body = json.loads(route.calls.last.request.content)
    assert body["mode"] == "fast"
    assert body["search_queries"] == ["q"]
    assert body["objective"] == "q"
    assert body["excerpts"]["max_chars_per_result"] >= 100


@pytest.mark.asyncio
async def test_deep_depth_maps_to_agentic_mode(api_key: str) -> None:
    import json

    with respx.mock(base_url=API_BASE) as router:
        route = router.post("/search").mock(
            return_value=httpx.Response(200, json=_search_response())
        )
        client = ParallelClient(api_key)
        result = await client.search("q", depth="deep")

    body = json.loads(route.calls.last.request.content)
    assert body["mode"] == "agentic"
    assert result["depth"] == "deep"


@pytest.mark.asyncio
async def test_unknown_depth_falls_back_to_quick(api_key: str) -> None:
    import json

    with respx.mock(base_url=API_BASE) as router:
        route = router.post("/search").mock(
            return_value=httpx.Response(200, json=_search_response())
        )
        client = ParallelClient(api_key)
        result = await client.search("q", depth="nonsense")

    body = json.loads(route.calls.last.request.content)
    assert body["mode"] == "fast"
    assert result["depth"] == "quick"


@pytest.mark.asyncio
async def test_query_truncated_to_200_chars(api_key: str) -> None:
    import json

    long_query = "x" * 500
    with respx.mock(base_url=API_BASE) as router:
        route = router.post("/search").mock(
            return_value=httpx.Response(200, json=_search_response())
        )
        client = ParallelClient(api_key)
        await client.search(long_query)

    body = json.loads(route.calls.last.request.content)
    assert len(body["search_queries"][0]) == 200


@pytest.mark.asyncio
async def test_empty_query_short_circuits(api_key: str) -> None:
    with respx.mock(base_url=API_BASE, assert_all_called=False) as router:
        route = router.post("/search").mock(
            return_value=httpx.Response(200, json=_search_response())
        )
        client = ParallelClient(api_key)
        result = await client.search("   ")

    assert not route.called
    assert result["results"] == []


@pytest.mark.asyncio
async def test_error_status_raises(api_key: str) -> None:
    with respx.mock(base_url=API_BASE) as router:
        router.post("/search").mock(
            return_value=httpx.Response(422, json={"error": {"message": "bad"}})
        )
        client = ParallelClient(api_key)
        with pytest.raises(ParallelError) as exc:
            await client.search("q")

    assert exc.value.status_code == 422


def test_empty_api_key_rejected() -> None:
    with pytest.raises(ValueError):
        ParallelClient("")


@pytest.mark.asyncio
async def test_build_parallel_tools_shape_and_invoke(api_key: str) -> None:
    client = ParallelClient(api_key)
    tools = build_parallel_tools(client)

    assert len(tools) == 1
    tool = tools[0]
    assert tool["name"] == "web_search"
    assert set(tool["parameters"]["properties"]) == {"query", "depth", "max_results"}
    assert tool["parameters"]["required"] == ["query"]
    assert tool["parameters"]["properties"]["depth"]["enum"] == ["quick", "deep"]

    with respx.mock(base_url=API_BASE) as router:
        router.post("/search").mock(return_value=httpx.Response(200, json=_search_response()))
        result = await tool["invoke"]({"query": "hello", "depth": "deep"})

    assert result["depth"] == "deep"
    assert result["results"][0]["url"] == "https://example.com/python"
