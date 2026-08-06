"""Injectable Railway deployment polling client."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

_RAILWAY_GRAPHQL_URL = "https://backboard.railway.app/graphql/v2"

_DEPLOYMENTS_QUERY = """
query NeuraRailwayDeployments(
  $projectId: String!
  $environmentId: String
  $serviceId: String
  $first: Int!
  $after: String
) {
  deployments(
    input: {
      projectId: $projectId
      environmentId: $environmentId
      serviceId: $serviceId
    }
    first: $first
    after: $after
  ) {
    edges {
      cursor
      node {
        id
        status
        createdAt
        updatedAt
        url
        meta
        project {
          id
          name
        }
        environment {
          id
          name
        }
        service {
          id
          name
        }
        creator {
          id
          name
          email
          avatar
        }
      }
    }
    pageInfo {
      hasNextPage
      endCursor
    }
  }
}
"""


@dataclass(frozen=True)
class RailwayPollingPartition:
    """Scope for Railway deploy listing (kept for future deploy-status use)."""

    project_id: str
    environment_id: str = ""
    service_id: str = ""

    def validate(self) -> None:
        if not self.project_id.strip():
            raise ValueError("project_id is required")


class RailwayDeployClient(Protocol):
    """Client contract consumed by :class:`RailwayDeployPoller`."""

    async def fetch_deployments(
        self,
        partition: RailwayPollingPartition,
        *,
        updated_since: datetime,
        limit: int,
    ) -> list[dict[str, Any]]:
        pass

    async def aclose(self) -> None:
        pass


class RailwayGraphQLDeployClient:
    """Small Railway GraphQL client for deployment polling."""

    def __init__(
        self,
        *,
        api_token: str,
        base_url: str = _RAILWAY_GRAPHQL_URL,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout,
            headers={"Authorization": f"Bearer {api_token}"},
            transport=transport,
        )

    async def fetch_deployments(
        self,
        partition: RailwayPollingPartition,
        *,
        updated_since: datetime,
        limit: int,
    ) -> list[dict[str, Any]]:
        partition.validate()
        if limit <= 0:
            return []

        matching: list[dict[str, Any]] = []
        after: str | None = None
        response = await self._client.post(
            "",
            json={
                "query": _DEPLOYMENTS_QUERY,
                "variables": {
                    "projectId": partition.project_id,
                    "environmentId": partition.environment_id or None,
                    "serviceId": partition.service_id or None,
                    "first": limit,
                    "after": after,
                },
            },
        )
        while True:
            response.raise_for_status()
            payload = response.json()
            errors = payload.get("errors")
            if errors:
                raise RuntimeError("Railway GraphQL request failed")

            deployments = _deployment_nodes(payload)
            matching.extend(
                deployment
                for deployment in deployments
                if _deployment_updated_at(deployment) >= updated_since
            )
            if not _has_next_page(payload):
                return matching
            after = _end_cursor(payload)
            if not after:
                return matching
            response = await self._client.post(
                "",
                json={
                    "query": _DEPLOYMENTS_QUERY,
                    "variables": {
                        "projectId": partition.project_id,
                        "environmentId": partition.environment_id or None,
                        "serviceId": partition.service_id or None,
                        "first": limit,
                        "after": after,
                    },
                },
            )

    async def aclose(self) -> None:
        await self._client.aclose()


def _deployment_nodes(payload: dict[str, Any]) -> list[dict[str, Any]]:
    deployments = payload.get("data", {}).get("deployments", {})
    if isinstance(deployments, list):
        return [item for item in deployments if isinstance(item, dict)]

    edges = deployments.get("edges", []) if isinstance(deployments, dict) else []
    nodes: list[dict[str, Any]] = []
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        node = edge.get("node")
        if isinstance(node, dict):
            nodes.append(node)
    return nodes


def _deployments_payload(payload: dict[str, Any]) -> Any:
    return payload.get("data", {}).get("deployments", {})


def _has_next_page(payload: dict[str, Any]) -> bool:
    deployments = _deployments_payload(payload)
    if not isinstance(deployments, dict):
        return False
    page_info = deployments.get("pageInfo")
    return isinstance(page_info, dict) and page_info.get("hasNextPage") is True


def _end_cursor(payload: dict[str, Any]) -> str | None:
    deployments = _deployments_payload(payload)
    if not isinstance(deployments, dict):
        return None
    page_info = deployments.get("pageInfo")
    if isinstance(page_info, dict) and page_info.get("endCursor"):
        return str(page_info["endCursor"])
    edges = deployments.get("edges", [])
    if not isinstance(edges, list) or not edges:
        return None
    last_edge = edges[-1]
    if isinstance(last_edge, dict) and last_edge.get("cursor"):
        return str(last_edge["cursor"])
    return None


def _deployment_updated_at(deployment: dict[str, Any]) -> datetime:
    value = str(deployment.get("updatedAt") or deployment.get("updated_at") or "")
    if not value:
        return datetime.min.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    if parsed.tzinfo is not None:
        return parsed.astimezone(UTC)
    return parsed.replace(tzinfo=UTC)
