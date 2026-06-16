"""Tests for Linear sync service."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.linear.sync import LinearSyncService


@pytest.fixture
def issue_repo() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def state_repo() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def team_repo() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def sync_service(
    issue_repo: AsyncMock,
    state_repo: AsyncMock,
    team_repo: AsyncMock,
) -> LinearSyncService:
    return LinearSyncService(
        issue_repo=issue_repo,
        state_repo=state_repo,
        team_repo=team_repo,
    )


class TestSyncProject:
    async def test_no_team_id_returns_zero(self, sync_service: LinearSyncService) -> None:
        client = AsyncMock()
        count = await sync_service.sync_project(
            project={"project_id": "p1", "linear_team_id": ""},
            client=client,
        )
        assert count == 0
        client.get_teams.assert_not_called()

    async def test_syncs_teams_and_states(
        self,
        sync_service: LinearSyncService,
        team_repo: AsyncMock,
        state_repo: AsyncMock,
    ) -> None:
        client = AsyncMock()
        client.get_teams.return_value = [{"id": "t1", "name": "Engineering", "key": "ENG"}]
        client.get_workflow_states.return_value = [
            {"id": "s1", "name": "Todo", "type": "unstarted", "position": 0, "color": "#ccc"}
        ]

        # Mock paginate to yield one page of issues
        async def _paginate(*args, **kwargs):
            yield [
                {
                    "id": "i1",
                    "identifier": "ENG-1",
                    "title": "Issue 1",
                    "state": {"id": "s1"},
                    "assignee": {"id": "u1", "name": "Alice"},
                    "team": {"id": "t1"},
                    "project": {"id": "lp1"},
                    "labels": {"nodes": []},
                    "url": "https://linear.app/ENG-1",
                    "sortOrder": 1.0,
                    "priority": 2,
                }
            ]

        client.paginate = _paginate

        count = await sync_service.sync_project(
            project={
                "project_id": "p1",
                "linear_team_id": "t1",
                "linear_project_id": "lp1",
            },
            client=client,
        )

        assert count == 1
        team_repo.upsert.assert_called_once_with(team_id="t1", name="Engineering", key="ENG")
        state_repo.bulk_upsert.assert_called_once()
        assert sync_service._issue_repo.upsert.call_count == 1

    async def test_uses_scoped_issue_query(
        self,
        sync_service: LinearSyncService,
    ) -> None:
        client = AsyncMock()
        client.get_teams.return_value = []
        client.get_workflow_states.return_value = []

        captured: dict[str, object] = {}

        async def _paginate(query: str, variables: dict[str, object], **kwargs):
            captured["query"] = query
            captured["variables"] = variables
            if False:
                yield []

        client.paginate = _paginate

        count = await sync_service.sync_project(
            project={
                "project_id": "p1",
                "linear_team_id": "t1",
                "linear_project_id": "lp1",
            },
            client=client,
        )

        assert count == 0
        assert "$teamId: ID!" in str(captured["query"])
        assert "$projectId: ID!" in str(captured["query"])
        assert captured["variables"] == {"first": 50, "teamId": "t1", "projectId": "lp1"}

    async def test_default_sync_persists_issue_description(
        self,
        sync_service: LinearSyncService,
        issue_repo: AsyncMock,
    ) -> None:
        client = AsyncMock()
        client.get_teams.return_value = []
        client.get_workflow_states.return_value = []

        async def _paginate(*args, **kwargs):
            yield [
                {
                    "id": "i1",
                    "identifier": "ENG-1",
                    "title": "Issue 1",
                    "description": "Raw issue body",
                    "state": {"id": "s1"},
                    "assignee": {"id": "u1", "name": "Alice"},
                    "team": {"id": "t1"},
                    "project": {"id": "lp1"},
                    "labels": {"nodes": []},
                    "url": "https://linear.app/ENG-1",
                    "sortOrder": 1.0,
                    "priority": 2,
                }
            ]

        client.paginate = _paginate

        count = await sync_service.sync_project(
            project={
                "project_id": "p1",
                "linear_team_id": "t1",
                "linear_project_id": "lp1",
            },
            client=client,
        )

        assert count == 1
        assert issue_repo.upsert.await_args.kwargs["description"] == "Raw issue body"

    async def test_metadata_only_sync_omits_issue_description_query_and_upsert(
        self,
        sync_service: LinearSyncService,
        issue_repo: AsyncMock,
    ) -> None:
        client = AsyncMock()
        client.get_teams.return_value = []
        client.get_workflow_states.return_value = []
        captured: dict[str, object] = {}

        async def _paginate(query: str, variables: dict[str, object], **kwargs):
            captured["query"] = query
            captured["variables"] = variables
            yield [
                {
                    "id": "i1",
                    "identifier": "ENG-1",
                    "title": "Issue 1",
                    "description": "Should not be persisted",
                    "state": {"id": "s1"},
                    "assignee": {"id": "u1", "name": "Alice"},
                    "team": {"id": "t1"},
                    "project": {"id": "lp1"},
                    "labels": {"nodes": []},
                    "url": "https://linear.app/ENG-1",
                    "sortOrder": 1.0,
                    "priority": 2,
                }
            ]

        client.paginate = _paginate

        count = await sync_service.sync_project(
            project={
                "project_id": "p1",
                "linear_team_id": "t1",
                "linear_project_id": "lp1",
            },
            client=client,
            include_issue_descriptions=False,
        )

        assert count == 1
        assert "description" not in str(captured["query"])
        assert captured["variables"] == {"first": 50, "teamId": "t1", "projectId": "lp1"}
        assert "description" not in issue_repo.upsert.await_args.kwargs

    async def test_handles_empty_issues(
        self,
        sync_service: LinearSyncService,
    ) -> None:
        client = AsyncMock()
        client.get_teams.return_value = []
        client.get_workflow_states.return_value = []

        async def _paginate(*args, **kwargs):
            return
            yield  # Make it an async generator that yields nothing

        client.paginate = _paginate

        count = await sync_service.sync_project(
            project={
                "project_id": "p1",
                "linear_team_id": "t1",
                "linear_project_id": "lp1",
            },
            client=client,
        )
        assert count == 0
