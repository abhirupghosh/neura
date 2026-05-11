"""Linear GraphQL API client."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any, Literal

import httpx
import structlog

from neura.linear.errors import LinearAPIError, LinearAuthError, LinearRateLimitError

logger = structlog.get_logger(__name__)

_LINEAR_API_URL = "https://api.linear.app/graphql"
_DEFAULT_TIMEOUT = 30.0
_MAX_RETRIES = 3
_RETRY_BACKOFF = 1.0


class LinearGraphQLClient:
    """Async client for the Linear GraphQL API.

    Uses httpx for HTTP transport with automatic retry and rate limit handling.
    """

    def __init__(
        self,
        access_token: str,
        *,
        base_url: str = _LINEAR_API_URL,
        timeout: float = _DEFAULT_TIMEOUT,
        authorization_scheme: Literal["bearer", "raw"] = "bearer",
    ) -> None:
        self._access_token = access_token
        if authorization_scheme == "bearer":
            authorization = f"Bearer {access_token}"
        elif authorization_scheme == "raw":
            authorization = access_token
        else:
            raise ValueError("authorization_scheme must be 'bearer' or 'raw'")
        self._base_url = base_url
        self._client = httpx.AsyncClient(
            headers={
                "Authorization": authorization,
                "Content-Type": "application/json",
            },
            timeout=timeout,
        )

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    async def __aenter__(self) -> LinearGraphQLClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def _request(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute a GraphQL request with retry and rate limit handling."""
        last_exc: Exception | None = None

        for attempt in range(_MAX_RETRIES):
            try:
                response = await self._client.post(self._base_url, json=payload)

                # Handle rate limiting
                if response.status_code == 429:
                    retry_after = float(response.headers.get("Retry-After", "60"))
                    # Raise immediately if the backoff is too long to avoid
                    # blocking the event loop.  Let the caller/job queue retry.
                    if retry_after > 10:
                        raise LinearRateLimitError(retry_after=retry_after)
                    wait = min(retry_after, 10)
                    logger.warning(
                        "linear.rate_limited",
                        attempt=attempt + 1,
                        wait_seconds=wait,
                    )
                    if attempt < _MAX_RETRIES - 1:
                        await asyncio.sleep(wait)
                        continue
                    raise LinearRateLimitError(retry_after=retry_after)

                # Handle auth errors
                if response.status_code == 401:
                    raise LinearAuthError()

                # Handle other HTTP errors
                if response.status_code >= 400:
                    raise LinearAPIError(
                        f"Linear API error: {response.text}",
                        status_code=response.status_code,
                    )

                data = response.json()

                # Handle GraphQL errors
                if "errors" in data:
                    errors = data["errors"]
                    msg = errors[0].get("message", "Unknown GraphQL error") if errors else ""
                    raise LinearAPIError(
                        f"GraphQL error: {msg}",
                        details={"errors": errors},
                    )

                return data.get("data", {})

            except (LinearRateLimitError, LinearAuthError):
                raise
            except LinearAPIError:
                raise
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < _MAX_RETRIES - 1:
                    logger.warning(
                        "linear.request_retry",
                        attempt=attempt + 1,
                        error=str(exc),
                    )
                    await asyncio.sleep(_RETRY_BACKOFF * (attempt + 1))
                    continue
                raise LinearAPIError(
                    f"Linear API request failed: {exc}",
                    status_code=0,
                ) from exc

        msg = f"Linear API request failed after {_MAX_RETRIES} retries"
        raise LinearAPIError(msg) if last_exc is None else LinearAPIError(msg) from last_exc

    async def query(
        self,
        query_str: str,
        variables: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute a GraphQL query."""
        payload: dict[str, Any] = {"query": query_str}
        if variables:
            payload["variables"] = variables
        return await self._request(payload)

    async def mutate(
        self,
        mutation_str: str,
        variables: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute a GraphQL mutation."""
        return await self.query(mutation_str, variables)

    async def paginate(
        self,
        query_str: str,
        variables: dict[str, Any] | None = None,
        *,
        page_size: int = 50,
        collection_key: str = "",
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """Paginate through a GraphQL connection, yielding pages of nodes.

        Args:
            query_str: GraphQL query with $first and $after variables.
            variables: Initial variables (first/after will be managed).
            page_size: Number of items per page.
            collection_key: Top-level key in the response containing nodes/pageInfo.
                            If empty, auto-detects the first key in the response.
        """
        vars_ = dict(variables or {})
        vars_["first"] = page_size
        cursor: str | None = None

        while True:
            if cursor:
                vars_["after"] = cursor
            else:
                vars_.pop("after", None)

            data = await self.query(query_str, vars_)

            # Auto-detect collection key
            key = collection_key
            if not key:
                for k, v in data.items():
                    if isinstance(v, dict) and "nodes" in v:
                        key = k
                        break
                if not key:
                    return

            collection = data.get(key, {})
            nodes = collection.get("nodes", [])
            if not nodes:
                return

            yield nodes

            page_info = collection.get("pageInfo", {})
            if not page_info.get("hasNextPage", False):
                return
            cursor = page_info.get("endCursor")
            if not cursor:
                return

    # -----------------------------------------------------------------
    # Convenience methods
    # -----------------------------------------------------------------

    async def get_viewer(self) -> dict[str, Any]:
        """Get the authenticated user's profile."""
        from neura.linear.queries import VIEWER_QUERY

        data = await self.query(VIEWER_QUERY)
        return data.get("viewer", {})

    async def get_teams(self) -> list[dict[str, Any]]:
        """Get all teams the authenticated user belongs to."""
        from neura.linear.queries import TEAMS_QUERY

        data = await self.query(TEAMS_QUERY)
        return data.get("teams", {}).get("nodes", [])

    async def get_projects(self) -> list[dict[str, Any]]:
        """Get all accessible projects for the authenticated user."""
        from neura.linear.queries import PROJECTS_QUERY

        projects: list[dict[str, Any]] = []
        async for page in self.paginate(PROJECTS_QUERY, collection_key="projects"):
            projects.extend(page)
        return projects

    async def get_project(self, project_id: str) -> dict[str, Any]:
        """Get a single project by ID."""
        from neura.linear.queries import PROJECT_DETAIL_QUERY

        data = await self.query(PROJECT_DETAIL_QUERY, {"projectId": project_id})
        return data.get("project", {})

    async def get_workflow_states(self, team_id: str) -> list[dict[str, Any]]:
        """Get workflow states for a team."""
        from neura.linear.queries import WORKFLOW_STATES_QUERY

        data = await self.query(WORKFLOW_STATES_QUERY, {"teamId": team_id})
        return data.get("workflowStates", {}).get("nodes", [])

    async def get_users(self) -> list[dict[str, Any]]:
        """Get all accessible users for the authenticated user."""
        from neura.linear.queries import USERS_QUERY

        data = await self.query(USERS_QUERY)
        return data.get("users", {}).get("nodes", [])

    async def get_labels(self, team_id: str) -> list[dict[str, Any]]:
        """Get issue labels for a team."""
        from neura.linear.queries import LABELS_QUERY

        data = await self.query(LABELS_QUERY, {"teamId": team_id})
        return data.get("issueLabels", {}).get("nodes", [])

    async def get_issue(self, issue_id: str) -> dict[str, Any]:
        """Get a single issue by ID."""
        from neura.linear.queries import ISSUE_DETAIL_QUERY

        data = await self.query(ISSUE_DETAIL_QUERY, {"issueId": issue_id})
        return data.get("issue", {})

    async def get_issues(
        self,
        *,
        team_id: str | None = None,
        project_id: str | None = None,
        first: int = 50,
    ) -> list[dict[str, Any]]:
        """Get issues, optionally filtered by team/project."""
        from neura.linear.queries import build_issues_query

        variables: dict[str, Any] = {"first": first}
        if team_id:
            variables["teamId"] = team_id
        if project_id:
            variables["projectId"] = project_id

        query = build_issues_query(team_id=bool(team_id), project_id=bool(project_id))
        data = await self.query(query, variables)
        return data.get("issues", {}).get("nodes", [])

    async def create_issue(self, input_data: dict[str, Any]) -> dict[str, Any]:
        """Create a new issue."""
        from neura.linear.queries import ISSUE_CREATE_MUTATION

        data = await self.mutate(ISSUE_CREATE_MUTATION, {"input": input_data})
        return data.get("issueCreate", {})

    async def create_project(self, input_data: dict[str, Any]) -> dict[str, Any]:
        """Create a new project.

        Linear's API historically used different team linkage field names.
        Try ``teamIds`` first, then retry with ``teamId`` if necessary.
        """
        from neura.linear.queries import PROJECT_CREATE_MUTATION

        payload = {"input": input_data}
        try:
            data = await self.mutate(PROJECT_CREATE_MUTATION, payload)
            return data.get("projectCreate", {})
        except LinearAPIError as exc:
            team_ids = input_data.get("teamIds")
            if not team_ids or "teamId" in input_data:
                raise

            retry_input = dict(input_data)
            retry_input["teamId"] = team_ids[0]
            retry_input.pop("teamIds", None)
            logger.warning(
                "linear.project_create_retry_team_id",
                reason=str(exc),
            )
            data = await self.mutate(PROJECT_CREATE_MUTATION, {"input": retry_input})
            return data.get("projectCreate", {})

    async def update_issue(self, issue_id: str, input_data: dict[str, Any]) -> dict[str, Any]:
        """Update an existing issue."""
        from neura.linear.queries import ISSUE_UPDATE_MUTATION

        data = await self.mutate(ISSUE_UPDATE_MUTATION, {"id": issue_id, "input": input_data})
        return data.get("issueUpdate", {})

    async def create_comment(self, issue_id: str, body: str) -> dict[str, Any]:
        """Create a comment on a Linear issue."""
        from neura.linear.queries import COMMENT_CREATE_MUTATION

        data = await self.mutate(
            COMMENT_CREATE_MUTATION,
            {"input": {"issueId": issue_id, "body": body}},
        )
        return data.get("commentCreate", {})
