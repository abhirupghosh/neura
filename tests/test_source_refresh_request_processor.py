"""Tests for bounded manual source-refresh request processing."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from neura.errors import CredentialDecryptionError
from neura.ingest.models import IngestEventRecord
from neura.ingest.source_refresh_processor import SourceRefreshRequestProcessor


class _FakeStore:
    def __init__(self, events: list[IngestEventRecord]) -> None:
        self.events = events
        self.leases: list[dict[str, Any]] = []
        self.processed: list[dict[str, Any]] = []
        self.failed: list[dict[str, Any]] = []
        self.enqueued: list[Any] = []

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

    async def enqueue_event(self, event: Any) -> object:
        self.enqueued.append(event)
        return SimpleNamespace(id=len(self.enqueued))


class _FakeIntegrationRepo:
    def __init__(
        self,
        repo_full_names: list[str] | None = None,
        linear_bindings: list[tuple[str, str]] | None = None,
        notion_bindings: list[dict[str, Any]] | None = None,
    ) -> None:
        repo_full_names = repo_full_names or []
        linear_bindings = linear_bindings or []
        notion_bindings = notion_bindings or []
        self.repo_full_names = repo_full_names
        self.linear_bindings = linear_bindings
        self.notion_bindings = notion_bindings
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
        if integration_type == "notion":
            return [
                {
                    "id": f"notion-int-{idx}",
                    "project_id": project_id,
                    "integration_type": "notion",
                    "config": json.dumps(
                        {
                            "type": "notion",
                            "workspace_id": binding.get("workspace_id", f"ws-{idx}"),
                            "workspace_name": binding.get("workspace_name", ""),
                            "notion_token": binding.get("notion_token", ""),
                            "page_ids": binding.get("page_ids", []),
                        }
                    ),
                    "notion_token_encrypted": binding.get("notion_token_encrypted"),
                }
                for idx, binding in enumerate(self.notion_bindings, start=1)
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


class _FakeNotionClient:
    def __init__(self, *, notion_token: str, workspace_id: str, page_ids: list[str]) -> None:
        self.notion_token = notion_token
        self.workspace_id = workspace_id
        self.page_ids = page_ids
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class _FakeNotionRunner:
    calls: list[dict[str, Any]] = []

    def __init__(self, client: _FakeNotionClient, repository: object) -> None:
        self.client = client
        self.repository = repository

    async def run_once(
        self,
        *,
        tenant_id: str,
        provenance_extra: dict[str, Any] | None = None,
    ) -> SimpleNamespace:
        self.calls.append(
            {
                "tenant_id": tenant_id,
                "workspace_id": self.client.workspace_id,
                "page_ids": list(self.client.page_ids),
                "token": self.client.notion_token,
                "provenance_extra": provenance_extra,
            }
        )
        return SimpleNamespace(
            pages_seen=len(self.client.page_ids),
            pages_enqueued=len(self.client.page_ids),
        )


class _FakeSlackClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def conversations_list(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(dict(kwargs))
        return {
            "channels": [
                {"id": "C1", "name": "general", "is_member": True},
                {"id": "C2", "name": "secret-channel", "is_member": False},
            ],
            "response_metadata": {"next_cursor": "next"},
        }


class _FakeCalendarClient:
    def __init__(self) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class _FakeCalendarRunner:
    calls: list[dict[str, Any]] = []

    def __init__(self, client: _FakeCalendarClient, repository: object, *, tenant_id: str) -> None:
        self.client = client
        self.repository = repository
        self.tenant_id = tenant_id

    async def run(self, window: object, *, dry_run: bool, limit: int) -> SimpleNamespace:
        self.calls.append(
            {
                "tenant_id": self.tenant_id,
                "user_id": window.user_id,
                "window_days": window.window_days,
                "dry_run": dry_run,
                "limit": limit,
            }
        )
        return SimpleNamespace(fetched_events=2, enqueued_events=2)


class _FakeCirclebackClient:
    def __init__(self) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class _FakeCirclebackRunner:
    calls: list[dict[str, Any]] = []

    def __init__(
        self,
        client: _FakeCirclebackClient,
        repository: object,
        *,
        tenant_id: str,
    ) -> None:
        self.client = client
        self.repository = repository
        self.tenant_id = tenant_id

    async def run(
        self,
        window: object,
        *,
        dry_run: bool,
        limit: int,
        meeting_participant_domains: tuple[str, ...] = (),
    ) -> SimpleNamespace:
        self.calls.append(
            {
                "tenant_id": self.tenant_id,
                "window_days": window.window_days,
                "dry_run": dry_run,
                "limit": limit,
                "meeting_participant_domains": meeting_participant_domains,
            }
        )
        return SimpleNamespace(fetched_meetings=2, enqueued_meetings=2)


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


def _notion_event(
    *,
    project_id: str | None = "project-1",
    max_bindings: int = 1,
    max_pages: int = 25,
) -> IngestEventRecord:
    request = {
        "source_key": "notion",
        "managed_schedule_key": "notion-refresh",
        "project_id": project_id,
        "max_bindings": max_bindings,
        "max_pages": max_pages,
        "requested_at": "2026-06-16T10:00:00Z",
    }
    return IngestEventRecord(
        id=9,
        tenant_id="platform",
        source="notion",
        source_event_id="notion:manual_refresh_request:run-1:notion",
        source_ref="neura:source_refresh:notion",
        event_type="manual_refresh_request",
        idempotency_key="notion:manual_refresh_request:run-1:notion",
        payload={"request": request},
        provenance={"adapter": "source_refresh", "data_classification": "metadata_only"},
        status="manual_processing",
    )


def _slack_event(*, max_conversations: int = 100) -> IngestEventRecord:
    request = {
        "source_key": "slack",
        "managed_schedule_key": "slack-refresh",
        "max_conversations": max_conversations,
        "requested_at": "2026-06-16T10:00:00Z",
    }
    return IngestEventRecord(
        id=10,
        tenant_id="platform",
        source="slack",
        source_event_id="slack:manual_refresh_request:run-1:slack",
        source_ref="neura:source_refresh:slack",
        event_type="manual_refresh_request",
        idempotency_key="slack:manual_refresh_request:run-1:slack",
        payload={"request": request},
        provenance={"adapter": "source_refresh", "data_classification": "metadata_only"},
        status="manual_processing",
    )


def _calendar_event(
    *,
    calendar_user_id: str | None = "calendar-user@abhirupghosh.com",
    calendar_window_days: int = 14,
    max_events: int = 20,
) -> IngestEventRecord:
    request = {
        "source_key": "calendar",
        "managed_schedule_key": "calendar-refresh",
        "calendar_user_id": calendar_user_id,
        "calendar_window_days": calendar_window_days,
        "max_events": max_events,
        "requested_at": "2026-06-16T10:00:00Z",
    }
    return IngestEventRecord(
        id=11,
        tenant_id="platform",
        source="calendar",
        source_event_id="calendar:manual_refresh_request:run-1:calendar",
        source_ref="neura:source_refresh:calendar",
        event_type="manual_refresh_request",
        idempotency_key="calendar:manual_refresh_request:run-1:calendar",
        payload={"request": request},
        provenance={"adapter": "source_refresh", "data_classification": "metadata_only"},
        status="manual_processing",
    )


def _circleback_event(
    *,
    circleback_window_days: int = 7,
    max_meetings: int = 10,
    meeting_participant_domains: list[str] | None = None,
) -> IngestEventRecord:
    request = {
        "source_key": "circleback",
        "managed_schedule_key": "circleback-incremental-import",
        "circleback_window_days": circleback_window_days,
        "max_meetings": max_meetings,
        "requested_at": "2026-06-16T10:00:00Z",
    }
    if meeting_participant_domains is not None:
        request["meeting_participant_domains"] = meeting_participant_domains
    return IngestEventRecord(
        id=12,
        tenant_id="platform",
        source="circleback",
        source_event_id="circleback:manual_refresh_request:run-1:circleback",
        source_ref="neura:source_refresh:circleback",
        event_type="manual_refresh_request",
        idempotency_key="circleback:manual_refresh_request:run-1:circleback",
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
        {"tenant_id": "platform", "worker_id": "worker-1", "source": "notion", "limit": 5},
        {"tenant_id": "platform", "worker_id": "worker-1", "source": "slack", "limit": 5},
        {"tenant_id": "platform", "worker_id": "worker-1", "source": "calendar", "limit": 5},
        {"tenant_id": "platform", "worker_id": "worker-1", "source": "circleback", "limit": 5},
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
    assert result.synced_pages == 0
    assert result.synced_calendar_events == 0
    assert result.synced_meetings == 0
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


async def test_processor_syncs_bounded_calendar_events() -> None:
    store = _FakeStore([_calendar_event()])
    calendar_client = _FakeCalendarClient()
    _FakeCalendarRunner.calls = []

    async def new_calendar_client() -> _FakeCalendarClient:
        return calendar_client

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=_FakeIntegrationRepo(),
        outlook_calendar_client_factory=new_calendar_client,
        outlook_calendar_runner_cls=_FakeCalendarRunner,
        sources=("calendar",),
        worker_id="worker-1",
    )

    result = await processor.process_once()

    assert store.leases == [
        {"tenant_id": "platform", "worker_id": "worker-1", "source": "calendar", "limit": 5}
    ]
    assert _FakeCalendarRunner.calls == [
        {
            "tenant_id": "platform",
            "user_id": "calendar-user@abhirupghosh.com",
            "window_days": 14,
            "dry_run": False,
            "limit": 20,
        }
    ]
    assert calendar_client.closed is True
    assert result.leased == 1
    assert result.processed == 1
    assert result.failed == 0
    assert result.synced_calendar_events == 2
    assert store.processed[0]["result"] == {
        "status": "processed",
        "source": "calendar",
        "event_type": "manual_refresh_request",
        "calendar_user_id": "calendar-user@abhirupghosh.com",
        "calendar_window_days": 14,
        "max_events": 20,
        "fetched_events": 2,
        "enqueued_events": 2,
        "synced_calendar_events": 2,
        "content_scope": "calendar_participants",
        "data_classification": "selected_source_content",
    }
    assert "event_ids" not in store.processed[0]["result"]
    assert store.failed == []


async def test_processor_rejects_calendar_refresh_without_user_scope() -> None:
    store = _FakeStore([_calendar_event(calendar_user_id=None)])
    calendar_clients_created = 0

    async def new_calendar_client() -> _FakeCalendarClient:
        nonlocal calendar_clients_created
        calendar_clients_created += 1
        return _FakeCalendarClient()

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=_FakeIntegrationRepo(),
        outlook_calendar_client_factory=new_calendar_client,
        outlook_calendar_runner_cls=_FakeCalendarRunner,
        sources=("calendar",),
    )

    result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert calendar_clients_created == 0
    assert store.processed == []
    assert "calendar_user_id" in store.failed[0]["error_message"]


async def test_processor_rejects_invalid_calendar_user_scope_before_graph_call() -> None:
    store = _FakeStore([_calendar_event(calendar_user_id="users/private")])
    calendar_clients_created = 0

    async def new_calendar_client() -> _FakeCalendarClient:
        nonlocal calendar_clients_created
        calendar_clients_created += 1
        return _FakeCalendarClient()

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=_FakeIntegrationRepo(),
        outlook_calendar_client_factory=new_calendar_client,
        outlook_calendar_runner_cls=_FakeCalendarRunner,
        sources=("calendar",),
    )

    result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert calendar_clients_created == 0
    assert store.processed == []
    assert "user scope" in store.failed[0]["error_message"]


async def test_processor_rejects_calendar_me_scope_before_graph_call() -> None:
    store = _FakeStore([_calendar_event(calendar_user_id="me")])
    calendar_clients_created = 0

    async def new_calendar_client() -> _FakeCalendarClient:
        nonlocal calendar_clients_created
        calendar_clients_created += 1
        return _FakeCalendarClient()

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=_FakeIntegrationRepo(),
        outlook_calendar_client_factory=new_calendar_client,
        outlook_calendar_runner_cls=_FakeCalendarRunner,
        sources=("calendar",),
    )

    result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert calendar_clients_created == 0
    assert store.processed == []
    assert "explicit user scope" in store.failed[0]["error_message"]


async def test_processor_rejects_unbounded_calendar_refresh_before_graph_call() -> None:
    store = _FakeStore([_calendar_event(max_events=1001)])
    calendar_clients_created = 0

    async def new_calendar_client() -> _FakeCalendarClient:
        nonlocal calendar_clients_created
        calendar_clients_created += 1
        return _FakeCalendarClient()

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=_FakeIntegrationRepo(),
        outlook_calendar_client_factory=new_calendar_client,
        outlook_calendar_runner_cls=_FakeCalendarRunner,
        sources=("calendar",),
    )

    result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert calendar_clients_created == 0
    assert store.processed == []
    assert "max_events" in store.failed[0]["error_message"]


async def test_processor_syncs_bounded_circleback_meetings() -> None:
    store = _FakeStore([_circleback_event(circleback_window_days=5, max_meetings=3)])
    circleback_client = _FakeCirclebackClient()
    _FakeCirclebackRunner.calls = []

    async def new_circleback_client() -> _FakeCirclebackClient:
        return circleback_client

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=_FakeIntegrationRepo(),
        circleback_client_factory=new_circleback_client,
        circleback_runner_cls=_FakeCirclebackRunner,
        sources=("circleback",),
        worker_id="worker-1",
    )

    result = await processor.process_once()

    assert store.leases == [
        {"tenant_id": "platform", "worker_id": "worker-1", "source": "circleback", "limit": 5}
    ]
    assert _FakeCirclebackRunner.calls == [
        {
            "tenant_id": "platform",
            "window_days": 5,
            "dry_run": False,
            "limit": 3,
            "meeting_participant_domains": (),
        }
    ]
    assert circleback_client.closed is True
    assert result.leased == 1
    assert result.processed == 1
    assert result.failed == 0
    assert result.synced_meetings == 2
    assert store.processed[0]["result"] == {
        "status": "processed",
        "source": "circleback",
        "event_type": "manual_refresh_request",
        "circleback_window_days": 5,
        "max_meetings": 3,
        "fetched_meetings": 2,
        "enqueued_meetings": 2,
        "synced_meetings": 2,
        "meeting_participant_domain_count": 0,
        "content_scope": "meeting_metadata",
        "data_classification": "metadata_only",
    }
    assert "meeting_ids" not in store.processed[0]["result"]
    assert store.failed == []


async def test_processor_rejects_unbounded_circleback_refresh_before_api_call() -> None:
    store = _FakeStore([_circleback_event(max_meetings=101)])
    circleback_clients_created = 0

    async def new_circleback_client() -> _FakeCirclebackClient:
        nonlocal circleback_clients_created
        circleback_clients_created += 1
        return _FakeCirclebackClient()

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=_FakeIntegrationRepo(),
        circleback_client_factory=new_circleback_client,
        circleback_runner_cls=_FakeCirclebackRunner,
        sources=("circleback",),
    )

    result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert circleback_clients_created == 0
    assert store.processed == []
    assert "max_meetings" in store.failed[0]["error_message"]


async def test_processor_scopes_circleback_meetings_by_participant_domain() -> None:
    store = _FakeStore(
        [
            _circleback_event(
                circleback_window_days=5,
                max_meetings=3,
                meeting_participant_domains=["Neura.AI", "abhirupghosh.com"],
            )
        ]
    )
    circleback_client = _FakeCirclebackClient()
    _FakeCirclebackRunner.calls = []

    async def new_circleback_client() -> _FakeCirclebackClient:
        return circleback_client

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=_FakeIntegrationRepo(),
        circleback_client_factory=new_circleback_client,
        circleback_runner_cls=_FakeCirclebackRunner,
        sources=("circleback",),
    )

    result = await processor.process_once()

    assert _FakeCirclebackRunner.calls == [
        {
            "tenant_id": "platform",
            "window_days": 5,
            "dry_run": False,
            "limit": 3,
            "meeting_participant_domains": ("abhirupghosh.com",),
        }
    ]
    assert circleback_client.closed is True
    assert result.processed == 1
    assert result.failed == 0
    processed_result = store.processed[0]["result"]
    assert processed_result["meeting_participant_domain_count"] == 1
    assert processed_result["content_scope"] == "scoped_meeting_metadata"
    assert "abhirupghosh.com" not in json.dumps(processed_result)


async def test_processor_rejects_invalid_circleback_participant_domain_before_api_call() -> None:
    store = _FakeStore([_circleback_event(meeting_participant_domains=["/home/abhirup/private"])])
    circleback_clients_created = 0

    async def new_circleback_client() -> _FakeCirclebackClient:
        nonlocal circleback_clients_created
        circleback_clients_created += 1
        return _FakeCirclebackClient()

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=_FakeIntegrationRepo(),
        circleback_client_factory=new_circleback_client,
        circleback_runner_cls=_FakeCirclebackRunner,
        sources=("circleback",),
    )

    result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert circleback_clients_created == 0
    assert store.processed == []
    assert "participant domain scope" in store.failed[0]["error_message"]
    assert "/home/abhirup/private" not in store.failed[0]["error_message"]


async def test_processor_discovers_bounded_slack_conversation_access() -> None:
    store = _FakeStore([_slack_event(max_conversations=2)])
    slack_client = _FakeSlackClient()
    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=_FakeIntegrationRepo(),
        slack_client=slack_client,
        sources=("slack",),
        worker_id="worker-1",
    )

    result = await processor.process_once()

    assert store.leases == [
        {"tenant_id": "platform", "worker_id": "worker-1", "source": "slack", "limit": 5}
    ]
    assert slack_client.calls == [
        {
            "types": "public_channel,private_channel,im,mpim",
            "exclude_archived": True,
            "limit": 2,
        }
    ]
    assert result.leased == 1
    assert result.processed == 1
    assert result.failed == 0
    assert result.synced_conversations == 1
    assert store.processed[0]["result"] == {
        "status": "processed",
        "source": "slack",
        "event_type": "manual_refresh_request",
        "conversations_seen": 2,
        "ingestible_conversations": 1,
        "synced_conversations": 1,
        "max_conversations": 2,
        "truncated": True,
        "content_scope": "conversation_access_metadata",
        "data_classification": "metadata_only",
    }
    assert "C1" not in str(store.processed[0]["result"])
    assert "secret-channel" not in str(store.processed[0]["result"])
    assert store.failed == []


async def test_processor_retries_slack_refresh_when_client_is_missing() -> None:
    store = _FakeStore([_slack_event()])
    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=_FakeIntegrationRepo(),
        slack_client=None,
        sources=("slack",),
        max_retries=4,
    )

    result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert store.processed == []
    assert store.failed[0]["max_retries"] == 4
    assert store.failed[0]["error_message"] == "Slack access is not configured"
    assert store.failed[0]["result"] == {
        "status": "failed",
        "source": "slack",
        "event_type": "manual_refresh_request",
        "error_type": "SourceRefreshRequestError",
    }


async def test_processor_rejects_unbounded_slack_refresh_before_api_call() -> None:
    store = _FakeStore([_slack_event(max_conversations=1001)])
    slack_client = _FakeSlackClient()
    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=_FakeIntegrationRepo(),
        slack_client=slack_client,
        sources=("slack",),
    )

    result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert slack_client.calls == []
    assert store.processed == []
    assert "max_conversations" in store.failed[0]["error_message"]


async def test_processor_retries_github_repo_level_sync_abort() -> None:
    class AbortSync(_FakeSync):
        calls: list[dict[str, Any]] = []

        async def sync_repo(self, project_id: str, repo_full_name: str) -> SimpleNamespace:
            self.calls.append(
                {
                    "project_id": project_id,
                    "repo_full_name": repo_full_name,
                    "owner": self.client.owner,
                }
            )
            return SimpleNamespace(
                prs=0,
                comments=0,
                errors=["sync aborted: GitHubAPIError: private provider detail"],
            )

    store = _FakeStore([_event()])
    integration_repo = _FakeIntegrationRepo(["owner-a/repo"])
    resolved_clients: list[_FakeClient] = []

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
        sync_cls=AbortSync,
        sources=("github",),
        max_retries=4,
    )

    result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert result.errors == ["GitHub refresh aborted"]
    assert [client.closed for client in resolved_clients] == [True]
    assert store.processed == []
    assert store.failed[0]["max_retries"] == 4
    assert store.failed[0]["error_message"] == "GitHub refresh aborted"
    assert store.failed[0]["result"] == {
        "status": "failed",
        "source": "github",
        "event_type": "manual_refresh_request",
        "error_type": "SourceRefreshRequestError",
    }


async def test_processor_completes_github_refresh_with_per_pr_errors() -> None:
    class PerPrErrorSync(_FakeSync):
        calls: list[dict[str, Any]] = []

        async def sync_repo(self, project_id: str, repo_full_name: str) -> SimpleNamespace:
            self.calls.append(
                {
                    "project_id": project_id,
                    "repo_full_name": repo_full_name,
                    "owner": self.client.owner,
                }
            )
            return SimpleNamespace(
                prs=2,
                comments=3,
                errors=["PR #4: RuntimeError: deleted review"],
            )

    store = _FakeStore([_event()])
    integration_repo = _FakeIntegrationRepo(["owner-a/repo"])
    resolved_clients: list[_FakeClient] = []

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
        sync_cls=PerPrErrorSync,
        sources=("github",),
    )

    result = await processor.process_once()

    assert result.failed == 0
    assert result.processed == 1
    assert [client.closed for client in resolved_clients] == [True]
    assert store.failed == []
    assert store.processed[0]["result"] == {
        "status": "processed",
        "source": "github",
        "event_type": "manual_refresh_request",
        "project_id": "project-1",
        "requested_repo_count": 1,
        "synced_repos": 1,
        "synced_prs": 2,
        "synced_comments": 3,
        "sync_errors": 1,
        "data_classification": "metadata_only",
    }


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


async def test_processor_syncs_selected_notion_pages() -> None:
    store = _FakeStore([_notion_event(max_bindings=1, max_pages=2)])
    integration_repo = _FakeIntegrationRepo(
        notion_bindings=[
            {
                "workspace_id": "ws-1",
                "page_ids": ["page-1", "page-2"],
                "notion_token_encrypted": "ciphertext",
            }
        ]
    )
    clients: list[_FakeNotionClient] = []
    _FakeNotionRunner.calls = []

    def new_notion_client(
        *,
        notion_token: str,
        workspace_id: str,
        page_ids: list[str],
    ) -> _FakeNotionClient:
        client = _FakeNotionClient(
            notion_token=notion_token,
            workspace_id=workspace_id,
            page_ids=page_ids,
        )
        clients.append(client)
        return client

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=integration_repo,
        notion_client_factory=new_notion_client,
        notion_runner_cls=_FakeNotionRunner,
        sources=("notion",),
        worker_id="worker-1",
    )

    with patch(
        "neura.ingest.source_refresh_processor.decrypt_notion_token",
        return_value="decrypted-token",
    ) as decrypt:
        result = await processor.process_once()

    assert store.leases == [
        {"tenant_id": "platform", "worker_id": "worker-1", "source": "notion", "limit": 5}
    ]
    assert integration_repo.calls == [{"project_id": "project-1", "integration_type": "notion"}]
    decrypt.assert_called_once_with("ciphertext")
    assert _FakeNotionRunner.calls == [
        {
            "tenant_id": "platform",
            "workspace_id": "ws-1",
            "page_ids": ["page-1", "page-2"],
            "token": "decrypted-token",
            "provenance_extra": {
                "data_classification": "selected_source_content",
                "content_scope": "selected_page_ids",
                "source_refresh_request": {
                    "ingest_event_id": 9,
                    "source_event_id": "notion:manual_refresh_request:run-1:notion",
                    "idempotency_key": "notion:manual_refresh_request:run-1:notion",
                    "project_id": "project-1",
                    "managed_schedule_key": "notion-refresh",
                    "automation_id": None,
                    "automation_run_id": None,
                    "max_bindings": 1,
                    "max_pages": 2,
                },
            },
        }
    ]
    assert [client.closed for client in clients] == [True]
    assert result.leased == 1
    assert result.processed == 1
    assert result.failed == 0
    assert result.synced_pages == 2
    assert store.processed[0]["result"] == {
        "status": "processed",
        "source": "notion",
        "event_type": "manual_refresh_request",
        "project_id": "project-1",
        "requested_binding_count": 1,
        "pages_seen": 2,
        "pages_enqueued": 2,
        "synced_pages": 2,
        "selected_page_refresh": True,
        "selected_page_count": 2,
        "max_pages": 2,
        "content_scope": "selected_page_ids",
        "data_classification": "selected_source_content",
    }
    assert store.failed == []


async def test_processor_rejects_unselected_notion_binding_before_decrypt() -> None:
    store = _FakeStore([_notion_event(max_bindings=1)])
    integration_repo = _FakeIntegrationRepo(
        notion_bindings=[
            {
                "workspace_id": "ws-1",
                "page_ids": [],
                "notion_token_encrypted": "ciphertext",
            }
        ]
    )
    clients_created = 0

    def new_notion_client(**_kwargs: Any) -> _FakeNotionClient:
        nonlocal clients_created
        clients_created += 1
        return _FakeNotionClient(notion_token="x", workspace_id="ws-1", page_ids=[])

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=integration_repo,
        notion_client_factory=new_notion_client,
        notion_runner_cls=_FakeNotionRunner,
        sources=("notion",),
    )

    with patch("neura.ingest.source_refresh_processor.decrypt_notion_token") as decrypt:
        result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert clients_created == 0
    decrypt.assert_not_called()
    assert store.processed == []
    assert "selected page_ids" in store.failed[0]["error_message"]


async def test_processor_rejects_notion_page_fanout_before_decrypt() -> None:
    store = _FakeStore([_notion_event(max_bindings=1, max_pages=1)])
    integration_repo = _FakeIntegrationRepo(
        notion_bindings=[
            {
                "workspace_id": "ws-1",
                "page_ids": ["page-1", "page-2"],
                "notion_token_encrypted": "ciphertext",
            }
        ]
    )
    clients_created = 0

    def new_notion_client(**_kwargs: Any) -> _FakeNotionClient:
        nonlocal clients_created
        clients_created += 1
        return _FakeNotionClient(notion_token="x", workspace_id="ws-1", page_ids=[])

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=integration_repo,
        notion_client_factory=new_notion_client,
        notion_runner_cls=_FakeNotionRunner,
        sources=("notion",),
    )

    with patch("neura.ingest.source_refresh_processor.decrypt_notion_token") as decrypt:
        result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert clients_created == 0
    decrypt.assert_not_called()
    assert store.processed == []
    assert "max_pages" in store.failed[0]["error_message"]


async def test_processor_retries_notion_decrypt_failure_before_client_creation() -> None:
    store = _FakeStore([_notion_event(max_bindings=1, max_pages=1)])
    integration_repo = _FakeIntegrationRepo(
        notion_bindings=[
            {
                "workspace_id": "ws-1",
                "page_ids": ["page-1"],
                "notion_token_encrypted": "ciphertext",
            }
        ]
    )
    clients_created = 0

    def new_notion_client(**_kwargs: Any) -> _FakeNotionClient:
        nonlocal clients_created
        clients_created += 1
        return _FakeNotionClient(notion_token="x", workspace_id="ws-1", page_ids=[])

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=integration_repo,
        notion_client_factory=new_notion_client,
        notion_runner_cls=_FakeNotionRunner,
        sources=("notion",),
        max_retries=4,
    )

    with patch(
        "neura.ingest.source_refresh_processor.decrypt_notion_token",
        side_effect=CredentialDecryptionError("private failure"),
    ) as decrypt:
        result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert clients_created == 0
    decrypt.assert_called_once_with("ciphertext")
    assert store.processed == []
    assert store.failed[0]["max_retries"] == 4
    assert store.failed[0]["error_message"] == "Notion integration credential is unavailable"


async def test_processor_retries_notion_refresh_that_enqueues_zero_pages() -> None:
    class EmptyNotionRunner:
        def __init__(self, client: _FakeNotionClient, repository: object) -> None:
            self.client = client
            self.repository = repository

        async def run_once(
            self,
            *,
            tenant_id: str,
            provenance_extra: dict[str, Any] | None = None,
        ) -> SimpleNamespace:
            return SimpleNamespace(pages_seen=0, pages_enqueued=0)

    store = _FakeStore([_notion_event(max_bindings=1, max_pages=1)])
    integration_repo = _FakeIntegrationRepo(
        notion_bindings=[
            {
                "workspace_id": "ws-1",
                "page_ids": ["page-1"],
                "notion_token_encrypted": "ciphertext",
            }
        ]
    )
    clients: list[_FakeNotionClient] = []

    def new_notion_client(
        *,
        notion_token: str,
        workspace_id: str,
        page_ids: list[str],
    ) -> _FakeNotionClient:
        client = _FakeNotionClient(
            notion_token=notion_token,
            workspace_id=workspace_id,
            page_ids=page_ids,
        )
        clients.append(client)
        return client

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=integration_repo,
        notion_client_factory=new_notion_client,
        notion_runner_cls=EmptyNotionRunner,
        sources=("notion",),
    )

    with patch(
        "neura.ingest.source_refresh_processor.decrypt_notion_token",
        return_value="decrypted-token",
    ):
        result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert [client.closed for client in clients] == [True]
    assert store.processed == []
    assert "no Notion pages" in store.failed[0]["error_message"]


async def test_processor_retries_notion_refresh_after_partial_enqueue_failure() -> None:
    class PartialFailStore(_FakeStore):
        async def enqueue_event(self, event: Any) -> object:
            if self.enqueued:
                raise RuntimeError("queue unavailable")
            return await super().enqueue_event(event)

    class PartialEnqueueNotionRunner:
        def __init__(self, client: _FakeNotionClient, repository: PartialFailStore) -> None:
            self.client = client
            self.repository = repository

        async def run_once(
            self,
            *,
            tenant_id: str,
            provenance_extra: dict[str, Any] | None = None,
        ) -> SimpleNamespace:
            for page_id in self.client.page_ids:
                await self.repository.enqueue_event(
                    SimpleNamespace(
                        tenant_id=tenant_id,
                        source="notion",
                        idempotency_key=f"notion:{self.client.workspace_id}:{page_id}",
                        provenance=provenance_extra,
                    )
                )
            return SimpleNamespace(
                pages_seen=len(self.client.page_ids),
                pages_enqueued=len(self.client.page_ids),
            )

    store = PartialFailStore([_notion_event(max_bindings=1, max_pages=2)])
    integration_repo = _FakeIntegrationRepo(
        notion_bindings=[
            {
                "workspace_id": "ws-1",
                "page_ids": ["page-1", "page-2"],
                "notion_token_encrypted": "ciphertext",
            }
        ]
    )
    clients: list[_FakeNotionClient] = []

    def new_notion_client(
        *,
        notion_token: str,
        workspace_id: str,
        page_ids: list[str],
    ) -> _FakeNotionClient:
        client = _FakeNotionClient(
            notion_token=notion_token,
            workspace_id=workspace_id,
            page_ids=page_ids,
        )
        clients.append(client)
        return client

    processor = SourceRefreshRequestProcessor(
        store,
        github_pr_repo=object(),
        github_comment_repo=object(),
        project_integration_repo=integration_repo,
        notion_client_factory=new_notion_client,
        notion_runner_cls=PartialEnqueueNotionRunner,
        sources=("notion",),
        max_retries=4,
    )

    with patch(
        "neura.ingest.source_refresh_processor.decrypt_notion_token",
        return_value="decrypted-token",
    ):
        result = await processor.process_once()

    assert result.failed == 1
    assert result.processed == 0
    assert len(store.enqueued) == 1
    assert [client.closed for client in clients] == [True]
    assert store.processed == []
    assert store.failed[0]["max_retries"] == 4
    assert store.failed[0]["error_message"] == "RuntimeError"
    assert store.failed[0]["result"] == {
        "status": "failed",
        "source": "notion",
        "event_type": "manual_refresh_request",
        "error_type": "RuntimeError",
    }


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
