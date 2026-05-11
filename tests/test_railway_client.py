"""Tests for Railway GraphQL deployment client pagination."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from neura.railway.client import RailwayGraphQLDeployClient
from neura.railway.polling import RailwayPollingPartition


def _deployment(deployment_id: str, updated_at: str) -> dict[str, Any]:
    return {
        "id": deployment_id,
        "status": "SUCCESS",
        "updatedAt": updated_at,
        "project": {"id": "project-1", "name": "Neura"},
        "environment": {"id": "env-1", "name": "production"},
        "service": {"id": "service-1", "name": "api"},
    }


def _page(
    deployments: list[dict[str, Any]],
    *,
    has_next_page: bool,
    end_cursor: str | None,
) -> dict[str, Any]:
    return {
        "data": {
            "deployments": {
                "edges": [
                    {"cursor": f"cursor-{deployment['id']}", "node": deployment}
                    for deployment in deployments
                ],
                "pageInfo": {
                    "hasNextPage": has_next_page,
                    "endCursor": end_cursor,
                },
            }
        }
    }


@pytest.mark.asyncio
async def test_railway_graphql_client_paginates_until_response_is_exhausted() -> None:
    requests: list[dict[str, Any]] = []
    pages = [
        _page(
            [
                _deployment("deploy-1", "2026-05-10T12:05:00Z"),
                _deployment("deploy-2", "2026-05-10T12:04:00Z"),
            ],
            has_next_page=True,
            end_cursor="cursor-deploy-2",
        ),
        _page(
            [_deployment("deploy-3", "2026-05-10T12:03:00Z")],
            has_next_page=False,
            end_cursor=None,
        ),
    ]

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload["variables"])
        return httpx.Response(200, json=pages.pop(0))

    client = RailwayGraphQLDeployClient(
        api_token="test-token",
        base_url="https://railway.test/graphql",
        transport=httpx.MockTransport(handler),
    )
    try:
        deployments = await client.fetch_deployments(
            RailwayPollingPartition(
                project_id="project-1",
                environment_id="env-1",
                service_id="service-1",
            ),
            updated_since=datetime(2026, 5, 10, 12, 0, tzinfo=UTC),
            limit=2,
        )
    finally:
        await client.aclose()

    assert [deployment["id"] for deployment in deployments] == ["deploy-1", "deploy-2", "deploy-3"]
    assert [request["after"] for request in requests] == [None, "cursor-deploy-2"]
    assert all(request["first"] == 2 for request in requests)


@pytest.mark.asyncio
async def test_railway_graphql_client_does_not_stop_after_old_page() -> None:
    requests: list[dict[str, Any]] = []
    pages = [
        _page(
            [_deployment("deploy-old", "2026-05-10T11:59:00Z")],
            has_next_page=True,
            end_cursor="cursor-deploy-old",
        ),
        _page(
            [_deployment("deploy-recent", "2026-05-10T12:05:00Z")],
            has_next_page=False,
            end_cursor=None,
        ),
    ]

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload["variables"])
        return httpx.Response(200, json=pages.pop(0))

    client = RailwayGraphQLDeployClient(
        api_token="test-token",
        base_url="https://railway.test/graphql",
        transport=httpx.MockTransport(handler),
    )
    try:
        deployments = await client.fetch_deployments(
            RailwayPollingPartition(
                project_id="project-1",
                environment_id="env-1",
                service_id="service-1",
            ),
            updated_since=datetime(2026, 5, 10, 12, 0, tzinfo=UTC),
            limit=1,
        )
    finally:
        await client.aclose()

    assert [deployment["id"] for deployment in deployments] == ["deploy-recent"]
    assert [request["after"] for request in requests] == [None, "cursor-deploy-old"]
