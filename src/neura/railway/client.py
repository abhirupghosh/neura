"""Injectable Railway deployment polling client."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

from neura.railway.polling import RailwayPollingPartition

_RAILWAY_GRAPHQL_URL = "https://backboard.railway.app/graphql/v2"

_DEPLOYMENTS_QUERY = """
query NeuraRailwayDeployments(
  $projectId: String!
  $environmentId: String
  $serviceId: String
  $first: Int!
) {
  deployments(
    input: {
      projectId: $projectId
      environmentId: $environmentId
      serviceId: $serviceId
    }
    first: $first
  ) {
    edges {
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
  }
}
"""


class RailwayDeployClient(Protocol):
    """Client contract consumed by :class:`RailwayDeployPoller`."""

    async def fetch_deployments(
        self,
        partition: RailwayPollingPartition,
        *,
        updated_since: datetime,
        limit: int,
    ) -> list[dict[str, Any]]: ...

    async def aclose(self) -> None: ...


class RailwayGraphQLDeployClient:
    """Small Railway GraphQL client for deployment polling."""

    def __init__(
        self,
        *,
        api_token: str,
        base_url: str = _RAILWAY_GRAPHQL_URL,
        timeout: float = 30.0,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout,
            headers={"Authorization": f"Bearer {api_token}"},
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

        response = await self._client.post(
            "",
            json={
                "query": _DEPLOYMENTS_QUERY,
                "variables": {
                    "projectId": partition.project_id,
                    "environmentId": partition.environment_id or None,
                    "serviceId": partition.service_id or None,
                    "first": limit,
                },
            },
        )
        response.raise_for_status()
        payload = response.json()
        errors = payload.get("errors")
        if errors:
            raise RuntimeError("Railway GraphQL request failed")

        deployments = _deployment_nodes(payload)
        return [
            deployment
            for deployment in deployments
            if _deployment_updated_at(deployment) >= updated_since
        ][:limit]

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
