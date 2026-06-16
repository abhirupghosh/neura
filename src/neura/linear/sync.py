"""Linear sync service — fetches all data from Linear API into cache tables."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import structlog

if TYPE_CHECKING:
    from neura.db.repositories.linear_issue_repo import LinearIssueRepository
    from neura.db.repositories.linear_team_repo import LinearTeamRepository
    from neura.db.repositories.linear_workflow_state_repo import LinearWorkflowStateRepository
    from neura.linear.client import LinearGraphQLClient

logger = structlog.get_logger(__name__)


class LinearSyncService:
    """Synchronize Linear data into local cache tables."""

    def __init__(
        self,
        *,
        issue_repo: LinearIssueRepository,
        state_repo: LinearWorkflowStateRepository,
        team_repo: LinearTeamRepository | None = None,
    ) -> None:
        self._issue_repo = issue_repo
        self._state_repo = state_repo
        self._team_repo = team_repo

    async def sync_project(
        self,
        *,
        project: dict[str, Any],
        client: LinearGraphQLClient,
        bindings: list[tuple[str, str]] | None = None,
        include_issue_descriptions: bool = True,
    ) -> int:
        """Sync issues + workflow states for a project from the Linear API.

        Multi-binding (ADR 0026): pass ``bindings`` as a list of
        ``(linear_project_id, linear_team_id)`` pairs to sync EVERY linked
        Linear project/team. When ``bindings`` is omitted, falls back to the
        single binding on the ``project`` dict's legacy columns (back-compat).
        Source-refresh workers pass ``include_issue_descriptions=False`` to
        avoid fetching or writing issue body content into the cache.

        Returns the total number of issues synced across all bindings.
        """
        if bindings is None:
            bindings = [(project.get("linear_project_id", ""), project.get("linear_team_id", ""))]
        total = 0
        for linear_project_id, team_id in bindings:
            total += await self._sync_binding(
                linear_project_id=linear_project_id,
                team_id=team_id,
                client=client,
                project_id=project.get("project_id"),
                include_issue_descriptions=include_issue_descriptions,
            )
        return total

    async def _sync_binding(
        self,
        *,
        linear_project_id: str,
        team_id: str,
        client: LinearGraphQLClient,
        project_id: str | None = None,
        include_issue_descriptions: bool = True,
    ) -> int:
        """Sync a single (linear_project_id, team_id) binding. Returns count."""
        if not team_id:
            logger.warning("linear.sync_no_team_id", project_id=project_id)
            return 0

        logger.info(
            "linear.sync_start",
            team_id=team_id,
            linear_project_id=linear_project_id,
        )

        # Sync teams
        if self._team_repo:
            try:
                teams = await client.get_teams()
                for t in teams:
                    await self._team_repo.upsert(
                        team_id=t["id"],
                        name=t["name"],
                        key=t.get("key", ""),
                    )
            except Exception:
                logger.warning("linear.sync_teams_failed", exc_info=True)

        # Sync workflow states
        try:
            states = await client.get_workflow_states(team_id)
            await self._state_repo.bulk_upsert(
                [
                    {
                        "id": s["id"],
                        "team_id": team_id,
                        "name": s["name"],
                        "type": s.get("type", "unstarted"),
                        "position": s.get("position", 0),
                        "color": s.get("color", ""),
                    }
                    for s in states
                ]
            )
            logger.info("linear.sync_states", count=len(states))
        except Exception:
            logger.warning("linear.sync_states_failed", exc_info=True)

        # Sync issues (paginated)
        now = datetime.now(UTC).isoformat()
        total_issues = 0

        try:
            from neura.linear.queries import build_issues_query

            variables: dict[str, Any] = {"first": 50}
            if team_id:
                variables["teamId"] = team_id
            if linear_project_id:
                variables["projectId"] = linear_project_id
            issues_query = build_issues_query(
                team_id=bool(team_id),
                project_id=bool(linear_project_id),
                include_description=include_issue_descriptions,
            )

            async for page in client.paginate(
                issues_query,
                variables,
                collection_key="issues",
            ):
                for issue_data in page:
                    await self._sync_issue(
                        issue_data,
                        now,
                        include_description=include_issue_descriptions,
                    )
                    total_issues += 1

        except Exception:
            logger.warning("linear.sync_issues_failed", exc_info=True)

        logger.info("linear.sync_complete", issues=total_issues)
        return total_issues

    async def _sync_issue(
        self,
        issue_data: dict[str, Any],
        synced_at: str,
        *,
        include_description: bool = True,
    ) -> None:
        """Sync a single issue from API response into the cache."""
        state = issue_data.get("state", {}) or {}
        assignee = issue_data.get("assignee", {}) or {}
        team = issue_data.get("team", {}) or {}
        project = issue_data.get("project", {}) or {}

        labels = issue_data.get("labels", {})
        if isinstance(labels, dict):
            labels = labels.get("nodes", [])
        labels_json = json.dumps(
            [
                {"id": lb.get("id", ""), "name": lb.get("name", ""), "color": lb.get("color", "")}
                for lb in (labels or [])
            ]
        )

        fields: dict[str, Any] = {
            "identifier": issue_data.get("identifier", ""),
            "title": issue_data.get("title", ""),
            "state_id": state.get("id", ""),
            "state_name": state.get("name", ""),
            "state_type": state.get("type", ""),
            "assignee_id": assignee.get("id", ""),
            "assignee_name": assignee.get("name", ""),
            "priority": issue_data.get("priority", 0),
            "project_id": project.get("id", ""),
            "team_id": team.get("id", ""),
            "labels_json": labels_json,
            "url": issue_data.get("url", ""),
            "sort_order": issue_data.get("sortOrder", 0),
            "synced_at": synced_at,
        }
        if include_description:
            fields["description"] = issue_data.get("description")
        await self._issue_repo.upsert(issue_id=issue_data["id"], **fields)
