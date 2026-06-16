"""Tests for bounded manual source-refresh request processing."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from neura.ingest.models import IngestEventRecord
from neura.ingest.source_refresh_processor import SourceRefreshRequestProcessor


class _FakeStore:
    def __init__(self, events: list[IngestEventRecord]) -> None:
        self.events = events
        self.leases: list[dict[str, Any]] = []
        self.processed: list[dict[str, Any]] = []
        self.failed: list[dict[str, Any]] = []

    async def lease_manual_refresh_requests(
        self,
        *,
        tenant_id: str,
        worker_id: str,
        source: str = "github",
        limit: int = 5,
    ) -> list[IngestEventRecord]:
        self.leases.append(
            {
                "tenant_id": tenant_id,
                "worker_id": worker_id,
                "source": source,
                "limit": limit,
            }
        )
        return [event for event in self.events if event.source == source][:limit]

    async def mark_manual_refresh_processed(
        self,
        event: IngestEventRecord,
        *,
        result: dict[str, Any],
    ) -> None:
        self.processed.append({"event": event, "result": result})

    async def mark_manual_refresh_failed_or_retry(
        self,
        event: IngestEventRecord,
        *,
        error_message: str,
        max_retries: int,
        result: dict[str, Any] | None = None,
    ) -> None:
        self.failed.append(
            {
                "event": event,
                "error_message": error_message,
                "max_retries": max_retries,
                "result": result,
            }
        )


class _FakeIntegrationRepo:
    def __init__(
        self,
        repo_full_names: list[str] | None = None,
        linear_bindings: list[tuple[str, str]] | None = None,
    ) -> None:
        repo_full_names = repo_full_names or []
        linear_bindings = linear_bindings or []
        self.repo_full_names = repo_full_names
        self.linear_bindings = linear_bindings
        self.calls: list[dict[str, str]] = []

    async def list_by_type(self, project_id: str, integration_type: str) -> list[dict[str, Any]]:
        self.calls.append({"project_id": project_id, "integration_type": integration_type})
        if integration_type == "linear":
            return [
                {
                    "id": f"linear-int-{idx}",
                    "project_id": project_id,
                    "integration_type": "linear",
                    "config": json.dumps(
                        {
                            "type": "linear",
                            "linear_project_id": linear_project_id,
                            "linear_team_id": linear_team_id,
                        }
                    ),
                }
                for idx, (linear_project_id, linear_team_id) in enumerate(
                    self.linear_bindings, start=1
                )
            ]
        return [
            {
                "id": f"int-{idx}",
                "project_id": project_id,
                "integration_type": "github",
                "config": json.dumps(
                    {
                        "type": "github",
                        "repo_full_name": repo_full_name,
                        "repo_id": idx,
                    }
                ),
            }
            for idx, repo_full_name in enumerate(self.repo_full_names, start=1)
        ]


class _FakeClient:
    def __init__(self, owner: str) -> None:
        self.owner = owner
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class _FakeSync:
    calls: list[dict[str, Any]] = []

    def __init__(
        self,
        *,
        client: _FakeClient,
        pr_repo: object,
        comment_repo: object,
        project_integration_repo: object,
    ) -> None:
        self.client = client
        self.pr_repo = pr_repo
        self.comment_repo = comment_repo
        self.project_integration_repo = project_integration_repo

    async def sync_repo(self, project_id: str, repo_full_name: str) -> SimpleNamespace:
        self.calls.append(
            {
                "project_id": project_id,
                "repo_full_name": repo_full_name,
                "owner": self.client.owner,
            }
        )
        return SimpleNamespace(prs=2, comments=3, errors=[])


class _FakeLinearClient:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class _FakeLinearSync:
    calls: list[dict[str, Any]] = []

    def __init__(
        self,
        *,
        issue_repo: object,
        state_repo: object,
        team_repo: object | None = None,
    ) -> None:
        self.issue_repo = issue_repo
        self.state_repo = state_repo
        self.team_repo = team_repo

    async def sync_project(
        self,
        *,
        project: dict[str, Any],
        client: _FakeLinearClient,
        bindings: list[tuple[str, str]] | None = None,
        include_issue_descriptions: bool = True,
    ) -> int:
        self.calls.append(
            {
                "project": project,
                "bindings": bindings,
                "include_issue_descriptions": include_issue_descriptions,
                "client_closed": client.closed,
            }
        )
        return 5


def _event(
    *,
    project_id: str | None = "project-1",
    repo_full_name: str | None = "owner-a/repo",
    max_repos: int = 1,
) -> IngestEventRecord:
    request = {
        "source_key": "github",
        "managed_schedule_key": "github-refresh",
        "project_id": project_id,
        "repo_full_name": repo_full_name,
        "max_repos": max_repos,
        "requested_at": "2026-06-16T10:00:00Z",
    }
    return IngestEventRecord(
        id=7,
        tenant_id="platform",
        source="github",
        source_event_id="github:manual_refresh_request:run-1:github",
        source_ref="neura:source_refresh:github",
        event_type="manual_refresh_request",
        idempotency_key="github:manual_refresh_request:run-1:github",
        payload={"request": request},
        provenance={"adapter": "source_refresh", "data_classification": "metadata_only"},
        status="manual_processing",
    )


def _linear_event(
    *,
    project_id: str | None = "project-1",
    max_bindings: int = 1,
) -> IngestEventRecord:
    request = {
        "source_key": "linear",
        "managed_schedule_key": "linear-refresh",
        "project_id": project_id,
        "max_bindings": max_bindings,
        "requested_at": "2026-06-16T10:00:00Z",
    }
    return IngestEventRecord(
        id=8,
        tenant_id="platform",
        source="linear",
        source_event_id="linear:manual_refresh_request:run-1:linear",
        source_ref="neura:source_refresh:linear",
        event_type="manual_refresh_request",
        idempotency_key="linear:manual_refresh_request:run-1:linear",
        payload={"request": request},
        provenance={"adapter": "source_refresh", "data_classification": "metadata_only"},
        status="manual_processing",
    )


async def test_processor_syncs_bounded_github_repo() -> None:
    store = _FakeStore([_event()])
    integration_repo = _FakeIntegrationRepo(["owner-a/repo", "owner-b/other"])
    resolved_clients: list[_FakeClient] = []
    _FakeSync.calls = []

    async def resolve(owner: str) -> _FakeClient:
        client = _FakeClient(owner)
        resolved_clients.append(client)
        return client

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=integration_repo,
        client_resolver=resolve,
        sync_cls=_FakeSync,
        worker_id="worker-1",
    )

    result = await processor.process_once()

    assert store.leases == [
        {"tenant_id": "platform", "worker_id": "worker-1", "source": "github", "limit": 5},
        {"tenant_id": "platform", "worker_id": "worker-1", "source": "linear", "limit": 5},
    ]
    assert integration_repo.calls == [{"project_id": "project-1", "integration_type": "github"}]
    assert _FakeSync.calls == [
        {"project_id": "project-1", "repo_full_name": "owner-a/repo", "owner": "owner-a"}
    ]
    assert [client.closed for client in resolved_clients] == [True]
    assert result.leased == 1
    assert result.processed == 1
    assert result.failed == 0
    assert result.synced_repos == 1
    assert result.synced_prs == 2
    assert result.synced_comments == 3
    assert result.synced_issues == 0
    assert store.processed[0]["result"] == {
        "status": "processed",
        "source": "github",
        "event_type": "manual_refresh_request",
        "project_id": "project-1",
        "requested_repo_count": 1,
        "synced_repos": 1,
        "synced_prs": 2,
        "synced_comments": 3,
        "sync_errors": 0,
        "data_classification": "metadata_only",
    }
    assert store.failed == []


async def test_processor_syncs_bounded_linear_project_binding() -> None:
    store = _FakeStore([_linear_event(max_bindings=1)])
    integration_repo = _FakeIntegrationRepo(linear_bindings=[("linear-project-1", "team-1")])
    linear_client = _FakeLinearClient()
    _FakeLinearSync.calls = []

    async def new_linear_client() -> _FakeLinearClient:
        return linear_client

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=integration_repo,
        linear_issue_repo=object(),
        linear_state_repo=object(),
        linear_team_repo=object(),
        linear_client_factory=new_linear_client,
        linear_sync_cls=_FakeLinearSync,
        worker_id="worker-1",
    )

    result = await processor.process_once()

    assert integration_repo.calls == [{"project_id": "project-1", "integration_type": "linear"}]
    assert _FakeLinearSync.calls == [
        {
            "project": {"project_id": "project-1"},
            "bindings": [("linear-project-1", "team-1")],
            "include_issue_descriptions": False,
            "client_closed": False,
        }
    ]
    assert linear_client.closed is True
    assert result.leased == 1
    assert result.processed == 1
    assert result.failed == 0
    assert result.synced_issues == 5
    assert store.processed[0]["result"] == {
        "status": "processed",
        "source": "linear",
        "event_type": "manual_refresh_request",
        "project_id": "project-1",
        "requested_binding_count": 1,
        "synced_issues": 5,
        "data_classification": "metadata_only",
        "issue_descriptions_persisted": False,
    }
    assert store.failed == []


async def test_processor_retries_request_without_project_scope() -> None:
    store = _FakeStore([_event(project_id=None)])
    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=_FakeIntegrationRepo(["owner-a/repo"]),
        client_resolver=lambda _owner: None,  # type: ignore[arg-type]
        sync_cls=_FakeSync,
        max_retries=4,
    )

    result = await processor.process_once()

    assert result.leased == 1
    assert result.processed == 0
    assert result.failed == 1
    assert store.processed == []
    assert store.failed[0]["max_retries"] == 4
    assert "project_id" in store.failed[0]["error_message"]
    assert store.failed[0]["result"] == {
        "status": "failed",
        "source": "github",
        "event_type": "manual_refresh_request",
        "error_type": "SourceRefreshRequestError",
    }


async def test_processor_rejects_unbounded_multi_repo_project() -> None:
    store = _FakeStore([_event(repo_full_name=None, max_repos=1)])
    integration_repo = _FakeIntegrationRepo(["owner-a/repo", "owner-b/other"])
    resolved_owners: list[str] = []

    async def resolve(owner: str) -> _FakeClient:
        resolved_owners.append(owner)
        return _FakeClient(owner)

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=integration_repo,
        client_resolver=resolve,
        sync_cls=_FakeSync,
    )

    result = await processor.process_once()

    assert result.failed == 1
    assert resolved_owners == []
    assert store.processed == []
    assert "max_repos" in store.failed[0]["error_message"]


async def test_processor_rejects_unbounded_multi_linear_binding_project() -> None:
    store = _FakeStore([_linear_event(max_bindings=1)])
    integration_repo = _FakeIntegrationRepo(
        linear_bindings=[("linear-project-1", "team-1"), ("linear-project-2", "team-2")]
    )
    linear_clients_created = 0

    async def new_linear_client() -> _FakeLinearClient:
        nonlocal linear_clients_created
        linear_clients_created += 1
        return _FakeLinearClient()

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=integration_repo,
        linear_issue_repo=object(),
        linear_state_repo=object(),
        linear_team_repo=object(),
        linear_client_factory=new_linear_client,
        linear_sync_cls=_FakeLinearSync,
    )

    result = await processor.process_once()

    assert result.failed == 1
    assert linear_clients_created == 0
    assert store.processed == []
    assert "max_bindings" in store.failed[0]["error_message"]


async def test_processor_rejects_team_only_linear_binding_before_client_creation() -> None:
    store = _FakeStore([_linear_event(max_bindings=1)])
    integration_repo = _FakeIntegrationRepo(linear_bindings=[("", "team-1")])
    linear_clients_created = 0

    async def new_linear_client() -> _FakeLinearClient:
        nonlocal linear_clients_created
        linear_clients_created += 1
        return _FakeLinearClient()

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=integration_repo,
        linear_issue_repo=object(),
        linear_state_repo=object(),
        linear_team_repo=object(),
        linear_client_factory=new_linear_client,
        linear_sync_cls=_FakeLinearSync,
    )

    result = await processor.process_once()

    assert result.failed == 1
    assert linear_clients_created == 0
    assert store.processed == []
    assert "linear_project_id" in store.failed[0]["error_message"]
