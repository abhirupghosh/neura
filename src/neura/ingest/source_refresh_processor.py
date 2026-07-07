"""Bounded workers for Neura-owned source refresh requests."""

from __future__ import annotations

import json
import os
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import structlog

from neura.circleback.client import CirclebackRefreshRunner, CirclebackRefreshWindow
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.errors import CredentialDecryptionError
from neura.ingest.models import IngestEventRecord
from neura.notion.crypto import decrypt_token as decrypt_notion_token
from neura.notion.ingestion import NotionIngestionRunner, ScopedNotionPageClient
from neura.outlook.calendar_backfill import (
    OutlookCalendarBackfillRunner,
    OutlookCalendarBackfillWindow,
)
from neura.projects.integrations import (
    NotionIntegrationConfig,
    list_github_integrations,
    list_linear_integrations,
    parse_integration_config,
)
from neura.slack.ingestion import SlackAccessDiscoveryRunner

logger = structlog.get_logger(__name__)

_MAX_REPOS_CAP = 10
_DEFAULT_NOTION_PAGES_LIMIT = 25
_MAX_NOTION_PAGES_CAP = 100
_DEFAULT_SLACK_CONVERSATIONS_LIMIT = 100
_MAX_SLACK_CONVERSATIONS_CAP = 1000
_DEFAULT_CIRCLEBACK_WINDOW_DAYS = 7
_MAX_CIRCLEBACK_WINDOW_DAYS = 30
_DEFAULT_CIRCLEBACK_MEETINGS_LIMIT = 25
_MAX_CIRCLEBACK_MEETINGS_CAP = 100
_MAX_MEETING_PARTICIPANT_DOMAINS = 10
_SAFE_CALENDAR_USER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@:+-]{0,199}$")
_SAFE_MEETING_PARTICIPANT_DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)


class SourceRefreshRequestStore(Protocol):
    """Repository contract consumed by :class:`SourceRefreshRequestProcessor`."""

    async def lease_manual_refresh_requests(
        self,
        *,
        tenant_id: str,
        worker_id: str,
        source: str = "github",
        limit: int = 5,
    ) -> list[IngestEventRecord]: ...

    async def mark_manual_refresh_processed(
        self,
        event: IngestEventRecord,
        *,
        result: dict[str, Any],
    ) -> None: ...

    async def mark_manual_refresh_failed_or_retry(
        self,
        event: IngestEventRecord,
        *,
        error_message: str,
        max_retries: int,
        result: dict[str, Any] | None = None,
    ) -> None: ...

    async def enqueue_event(self, event: Any) -> Any: ...


@dataclass(frozen=True)
class SourceRefreshRequestProcessorResult:
    leased: int = 0
    processed: int = 0
    failed: int = 0
    synced_repos: int = 0
    synced_prs: int = 0
    synced_comments: int = 0
    synced_issues: int = 0
    synced_pages: int = 0
    synced_conversations: int = 0
    synced_calendar_events: int = 0
    synced_meetings: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _GitHubManualRefreshScope:
    project_id: str
    repo_full_name: str | None
    max_repos: int


@dataclass(frozen=True)
class _LinearManualRefreshScope:
    project_id: str
    max_bindings: int


@dataclass(frozen=True)
class _NotionManualRefreshScope:
    project_id: str
    max_bindings: int
    max_pages: int


@dataclass(frozen=True)
class _SlackManualRefreshScope:
    max_conversations: int


@dataclass(frozen=True)
class _CalendarManualRefreshScope:
    calendar_user_id: str
    calendar_window_days: int
    max_events: int


@dataclass(frozen=True)
class _CirclebackManualRefreshScope:
    circleback_window_days: int
    max_meetings: int
    meeting_participant_domains: tuple[str, ...] = ()


@dataclass(frozen=True)
class _NotionManualRefreshBinding:
    workspace_id: str
    page_ids: list[str]
    notion_token: str


class SourceRefreshRequestError(ValueError):
    """Raised when a manual source-refresh request is invalid or too broad."""


class SourceRefreshRequestProcessor:
    """Lease manual refresh requests and run bounded source-specific fetches."""

    def __init__(
        self,
        store: SourceRefreshRequestStore,
        *,
        github_pr_repo: Any,
        github_comment_repo: Any,
        project_integration_repo: Any,
        linear_issue_repo: Any | None = None,
        linear_state_repo: Any | None = None,
        linear_team_repo: Any | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
        worker_id: str | None = None,
        batch_size: int = 5,
        max_retries: int = 3,
        client_resolver: Callable[[str], Awaitable[Any | None]] | None = None,
        sync_cls: type[Any] | None = None,
        linear_client_factory: Callable[[], Awaitable[Any]] | None = None,
        linear_sync_cls: type[Any] | None = None,
        notion_client_factory: Callable[..., Any] | None = None,
        notion_runner_cls: type[Any] | None = None,
        slack_client: Any | None = None,
        slack_runner_cls: type[Any] | None = None,
        outlook_calendar_client_factory: Callable[[], Awaitable[Any]] | None = None,
        outlook_calendar_runner_cls: type[Any] | None = None,
        circleback_client_factory: Callable[[], Awaitable[Any]] | None = None,
        circleback_runner_cls: type[Any] | None = None,
        sources: tuple[str, ...] = (
            "github",
            "linear",
            "notion",
            "slack",
            "calendar",
            "circleback",
        ),
    ) -> None:
        self._store = store
        self._github_pr_repo = github_pr_repo
        self._github_comment_repo = github_comment_repo
        self._project_integration_repo = project_integration_repo
        self._linear_issue_repo = linear_issue_repo
        self._linear_state_repo = linear_state_repo
        self._linear_team_repo = linear_team_repo
        self._tenant_id = tenant_id
        self._worker_id = worker_id or f"source-refresh-{socket.gethostname()}"
        self._batch_size = batch_size
        self._max_retries = max_retries
        self._client_resolver = client_resolver or _resolve_github_client_for_repo
        self._sync_cls = sync_cls
        self._linear_client_factory = linear_client_factory or _new_linear_client
        self._linear_sync_cls = linear_sync_cls
        self._notion_client_factory = notion_client_factory or _new_scoped_notion_client
        self._notion_runner_cls = notion_runner_cls or NotionIngestionRunner
        self._slack_client = slack_client
        self._slack_runner_cls = slack_runner_cls or SlackAccessDiscoveryRunner
        self._outlook_calendar_client_factory = (
            outlook_calendar_client_factory or _new_outlook_calendar_client
        )
        self._outlook_calendar_runner_cls = (
            outlook_calendar_runner_cls or OutlookCalendarBackfillRunner
        )
        self._circleback_client_factory = circleback_client_factory or _new_circleback_client
        self._circleback_runner_cls = circleback_runner_cls or CirclebackRefreshRunner
        self._sources = tuple(dict.fromkeys(sources))

    async def process_once(self) -> SourceRefreshRequestProcessorResult:
        """Process one batch of bounded manual source-refresh requests."""
        events: list[IngestEventRecord] = []
        for source in self._sources:
            events.extend(
                await self._store.lease_manual_refresh_requests(
                    tenant_id=self._tenant_id,
                    worker_id=self._worker_id,
                    source=source,
                    limit=self._batch_size,
                )
            )
        processed = 0
        failed = 0
        synced_repos = 0
        synced_prs = 0
        synced_comments = 0
        synced_issues = 0
        synced_pages = 0
        synced_conversations = 0
        synced_calendar_events = 0
        synced_meetings = 0
        errors: list[str] = []
        for event in events:
            try:
                result = await self._process_request(event)
                await self._store.mark_manual_refresh_processed(event, result=result)
                processed += 1
                synced_repos += int(result.get("synced_repos") or 0)
                synced_prs += int(result.get("synced_prs") or 0)
                synced_comments += int(result.get("synced_comments") or 0)
                synced_issues += int(result.get("synced_issues") or 0)
                synced_pages += int(result.get("synced_pages") or 0)
                synced_conversations += int(result.get("synced_conversations") or 0)
                synced_calendar_events += int(result.get("synced_calendar_events") or 0)
                synced_meetings += int(result.get("synced_meetings") or 0)
            except Exception as exc:  # noqa: BLE001 - keep processing other requests
                failed += 1
                safe_error = _safe_error(exc)
                errors.append(safe_error)
                logger.warning(
                    "source_refresh.request_failed",
                    ingest_event_id=event.id,
                    source=event.source,
                    event_type=event.event_type,
                    attempts=event.attempts + 1,
                    error=safe_error,
                )
                await self._store.mark_manual_refresh_failed_or_retry(
                    event,
                    error_message=safe_error,
                    max_retries=self._max_retries,
                    result={
                        "status": "failed",
                        "source": event.source,
                        "event_type": event.event_type,
                        "error_type": type(exc).__name__,
                    },
                )
        return SourceRefreshRequestProcessorResult(
            leased=len(events),
            processed=processed,
            failed=failed,
            synced_repos=synced_repos,
            synced_prs=synced_prs,
            synced_comments=synced_comments,
            synced_issues=synced_issues,
            synced_pages=synced_pages,
            synced_conversations=synced_conversations,
            synced_calendar_events=synced_calendar_events,
            synced_meetings=synced_meetings,
            errors=errors,
        )

    async def _process_request(self, event: IngestEventRecord) -> dict[str, Any]:
        if event.source == "github":
            return await self._process_github_request(event)
        if event.source == "linear":
            return await self._process_linear_request(event)
        if event.source == "notion":
            return await self._process_notion_request(event)
        if event.source == "slack":
            return await self._process_slack_request(event)
        if event.source == "calendar":
            return await self._process_calendar_request(event)
        if event.source == "circleback":
            return await self._process_circleback_request(event)
        raise SourceRefreshRequestError("unsupported manual source-refresh source")

    async def _process_github_request(self, event: IngestEventRecord) -> dict[str, Any]:
        scope = _github_scope_from_event(event)
        cfgs = await list_github_integrations(self._project_integration_repo, scope.project_id)
        if scope.repo_full_name is not None:
            cfgs = [cfg for cfg in cfgs if cfg.repo_full_name == scope.repo_full_name]
        if not cfgs:
            raise SourceRefreshRequestError("no matching GitHub project integration")
        if len(cfgs) > scope.max_repos:
            raise SourceRefreshRequestError("manual GitHub refresh scope exceeds max_repos")

        sync_cls = self._sync_cls
        if sync_cls is None:
            from neura.github.sync import GitHubRepoSync

            sync_cls = GitHubRepoSync

        synced_repos = 0
        synced_prs = 0
        synced_comments = 0
        sync_errors = 0
        fatal_sync_errors = 0
        for cfg in cfgs:
            owner_login = cfg.repo_full_name.split("/", 1)[0]
            client = await self._client_resolver(owner_login)
            if client is None:
                sync_errors += 1
                logger.warning(
                    "source_refresh.github_client_missing",
                    project_id=scope.project_id,
                    owner=owner_login,
                )
                continue
            try:
                sync = sync_cls(
                    client=client,
                    pr_repo=self._github_pr_repo,
                    comment_repo=self._github_comment_repo,
                    project_integration_repo=self._project_integration_repo,
                )
                stats = await sync.sync_repo(scope.project_id, cfg.repo_full_name)
            finally:
                close = getattr(client, "close", None)
                if close is not None:
                    await close()
            synced_repos += 1
            synced_prs += int(getattr(stats, "prs", 0) or 0)
            synced_comments += int(getattr(stats, "comments", 0) or 0)
            repo_errors = list(getattr(stats, "errors", []) or [])
            sync_errors += len(repo_errors)
            fatal_sync_errors += sum(
                1 for error in repo_errors if _github_sync_error_requires_retry(error)
            )

        if synced_repos == 0:
            raise SourceRefreshRequestError("no GitHub repositories were refreshed")
        if fatal_sync_errors:
            raise SourceRefreshRequestError("GitHub refresh aborted")

        return {
            "status": "processed",
            "source": "github",
            "event_type": event.event_type,
            "project_id": scope.project_id,
            "requested_repo_count": len(cfgs),
            "synced_repos": synced_repos,
            "synced_prs": synced_prs,
            "synced_comments": synced_comments,
            "sync_errors": sync_errors,
            "data_classification": "metadata_only",
        }

    async def _process_linear_request(self, event: IngestEventRecord) -> dict[str, Any]:
        scope = _linear_scope_from_event(event)
        if self._linear_issue_repo is None or self._linear_state_repo is None:
            raise SourceRefreshRequestError("Linear refresh repositories are not configured")

        cfgs = await list_linear_integrations(self._project_integration_repo, scope.project_id)
        if not cfgs:
            raise SourceRefreshRequestError("no matching Linear project integration")
        if len(cfgs) > scope.max_bindings:
            raise SourceRefreshRequestError("manual Linear refresh scope exceeds max_bindings")
        if any(not cfg.linear_project_id.strip() for cfg in cfgs):
            raise SourceRefreshRequestError("manual Linear refresh requires linear_project_id")

        sync_cls = self._linear_sync_cls
        if sync_cls is None:
            from neura.linear.sync import LinearSyncService

            sync_cls = LinearSyncService

        client = await self._linear_client_factory()
        try:
            sync = sync_cls(
                issue_repo=self._linear_issue_repo,
                state_repo=self._linear_state_repo,
                team_repo=self._linear_team_repo,
            )
            synced_issues = await sync.sync_project(
                project={"project_id": scope.project_id},
                client=client,
                bindings=[(cfg.linear_project_id, cfg.linear_team_id) for cfg in cfgs],
                include_issue_descriptions=False,
            )
        finally:
            close = getattr(client, "close", None)
            if close is not None:
                await close()

        return {
            "status": "processed",
            "source": "linear",
            "event_type": event.event_type,
            "project_id": scope.project_id,
            "requested_binding_count": len(cfgs),
            "synced_issues": int(synced_issues or 0),
            "data_classification": "metadata_only",
            "issue_descriptions_persisted": False,
        }

    async def _process_notion_request(self, event: IngestEventRecord) -> dict[str, Any]:
        scope = _notion_scope_from_event(event)
        bindings = await _list_notion_manual_refresh_bindings(
            self._project_integration_repo,
            scope.project_id,
            max_bindings=scope.max_bindings,
            max_pages=scope.max_pages,
        )
        if not bindings:
            raise SourceRefreshRequestError("no matching Notion project integration")

        enqueue_event = getattr(self._store, "enqueue_event", None)
        if not callable(enqueue_event):
            raise SourceRefreshRequestError("Notion ingest repository is not configured")

        pages_seen = 0
        pages_enqueued = 0
        selected_page_count = 0
        for binding in bindings:
            selected_page_count += len(binding.page_ids)
            client = self._notion_client_factory(
                notion_token=binding.notion_token,
                workspace_id=binding.workspace_id,
                page_ids=list(binding.page_ids),
            )
            try:
                runner = self._notion_runner_cls(client, self._store)
                summary = await runner.run_once(
                    tenant_id=event.tenant_id,
                    provenance_extra=_notion_source_refresh_provenance(event, scope),
                )
            finally:
                aclose = getattr(client, "aclose", None)
                if callable(aclose):
                    await aclose()
            pages_seen += int(getattr(summary, "pages_seen", 0) or 0)
            pages_enqueued += int(getattr(summary, "pages_enqueued", 0) or 0)

        if pages_seen == 0 or pages_enqueued == 0:
            raise SourceRefreshRequestError("no Notion pages were refreshed")

        return {
            "status": "processed",
            "source": "notion",
            "event_type": event.event_type,
            "project_id": scope.project_id,
            "requested_binding_count": len(bindings),
            "pages_seen": pages_seen,
            "pages_enqueued": pages_enqueued,
            "synced_pages": pages_enqueued,
            "selected_page_refresh": True,
            "selected_page_count": selected_page_count,
            "max_pages": scope.max_pages,
            "content_scope": "selected_page_ids",
            "data_classification": "selected_source_content",
        }

    async def _process_slack_request(self, event: IngestEventRecord) -> dict[str, Any]:
        scope = _slack_scope_from_event(event)
        if self._slack_client is None:
            raise SourceRefreshRequestError("Slack access is not configured")

        runner = self._slack_runner_cls(self._slack_client)
        summary = await runner.run_once(max_conversations=scope.max_conversations)
        ingestible_count = int(getattr(summary, "ingestible_conversations", 0) or 0)
        return {
            "status": "processed",
            "source": "slack",
            "event_type": event.event_type,
            "conversations_seen": int(getattr(summary, "conversations_seen", 0) or 0),
            "ingestible_conversations": ingestible_count,
            "synced_conversations": ingestible_count,
            "max_conversations": scope.max_conversations,
            "truncated": bool(getattr(summary, "truncated", False)),
            "content_scope": "conversation_access_metadata",
            "data_classification": "metadata_only",
        }

    async def _process_calendar_request(self, event: IngestEventRecord) -> dict[str, Any]:
        scope = _calendar_scope_from_event(event)
        client = await self._outlook_calendar_client_factory()
        try:
            runner = self._outlook_calendar_runner_cls(
                client,
                self._store,
                tenant_id=event.tenant_id,
            )
            summary = await runner.run(
                OutlookCalendarBackfillWindow(
                    user_id=scope.calendar_user_id,
                    window_days=scope.calendar_window_days,
                ),
                dry_run=False,
                limit=scope.max_events,
            )
        finally:
            aclose = getattr(client, "aclose", None)
            if callable(aclose):
                await aclose()

        fetched_events = int(getattr(summary, "fetched_events", 0) or 0)
        enqueued_events = int(getattr(summary, "enqueued_events", 0) or 0)
        return {
            "status": "processed",
            "source": "calendar",
            "event_type": event.event_type,
            "calendar_user_id": scope.calendar_user_id,
            "calendar_window_days": scope.calendar_window_days,
            "max_events": scope.max_events,
            "fetched_events": fetched_events,
            "enqueued_events": enqueued_events,
            "synced_calendar_events": enqueued_events,
            "content_scope": "calendar_participants",
            "data_classification": "selected_source_content",
        }

    async def _process_circleback_request(self, event: IngestEventRecord) -> dict[str, Any]:
        scope = _circleback_scope_from_event(event)
        client = await self._circleback_client_factory()
        try:
            runner = self._circleback_runner_cls(
                client,
                self._store,
                tenant_id=event.tenant_id,
            )
            summary = await runner.run(
                CirclebackRefreshWindow(window_days=scope.circleback_window_days),
                dry_run=False,
                limit=scope.max_meetings,
                meeting_participant_domains=scope.meeting_participant_domains,
            )
        finally:
            aclose = getattr(client, "aclose", None)
            if callable(aclose):
                await aclose()

        fetched_meetings = int(getattr(summary, "fetched_meetings", 0) or 0)
        enqueued_meetings = int(getattr(summary, "enqueued_meetings", 0) or 0)
        return {
            "status": "processed",
            "source": "circleback",
            "event_type": event.event_type,
            "circleback_window_days": scope.circleback_window_days,
            "max_meetings": scope.max_meetings,
            "fetched_meetings": fetched_meetings,
            "enqueued_meetings": enqueued_meetings,
            "synced_meetings": enqueued_meetings,
            "meeting_participant_domain_count": len(scope.meeting_participant_domains),
            "content_scope": (
                "scoped_meeting_metadata"
                if scope.meeting_participant_domains
                else "meeting_metadata"
            ),
            "data_classification": "metadata_only",
        }


async def _resolve_github_client_for_repo(owner_login: str) -> Any | None:
    from neura.github.app_auth import resolve_github_client_for_repo

    return await resolve_github_client_for_repo(owner_login)


async def _new_linear_client() -> Any:
    from neura.config import get_settings
    from neura.linear.client import LinearGraphQLClient

    api_key = (get_settings().LINEAR_API_KEY or "").strip()
    if not api_key:
        raise SourceRefreshRequestError("Linear access is not configured")
    return LinearGraphQLClient(api_key, authorization_scheme="raw")


async def _new_outlook_calendar_client() -> Any:
    from neura.outlook.calendar_backfill import OutlookCalendarGraphBackfillClient

    access_token = os.environ.get("OUTLOOK_GRAPH_ACCESS_TOKEN", "").strip()
    if not access_token:
        raise SourceRefreshRequestError("Calendar access is not configured")
    return OutlookCalendarGraphBackfillClient(access_token=access_token)


async def _new_circleback_client() -> Any:
    from neura.circleback.client import CirclebackMCPClient

    access_token = (
        os.environ.get("CIRCLEBACK_MCP_ACCESS_TOKEN", "").strip()
        or os.environ.get("CIRCLEBACK_ACCESS_TOKEN", "").strip()
    )
    if not access_token:
        raise SourceRefreshRequestError("Circleback access is not configured")
    base_url = os.environ.get("CIRCLEBACK_MCP_URL", "").strip() or "https://circleback.ai/api/mcp"
    return CirclebackMCPClient(access_token=access_token, base_url=base_url)


def _new_scoped_notion_client(
    *,
    notion_token: str,
    workspace_id: str,
    page_ids: list[str],
) -> ScopedNotionPageClient:
    return ScopedNotionPageClient(
        notion_token=notion_token,
        workspace_id=workspace_id,
        page_ids=page_ids,
    )


def _github_scope_from_event(event: IngestEventRecord) -> _GitHubManualRefreshScope:
    if event.source != "github" or event.event_type != "manual_refresh_request":
        raise SourceRefreshRequestError("unsupported manual source-refresh event")
    request = event.payload.get("request")
    if not isinstance(request, dict):
        raise SourceRefreshRequestError("manual source-refresh request payload missing")
    if request.get("source_key") != "github":
        raise SourceRefreshRequestError("manual source-refresh source mismatch")

    project_id = str(request.get("project_id") or "").strip()
    if not project_id:
        raise SourceRefreshRequestError("manual GitHub refresh requires project_id")

    repo_full_name = str(request.get("repo_full_name") or "").strip() or None
    if repo_full_name is not None and "/" not in repo_full_name:
        raise SourceRefreshRequestError("manual GitHub refresh repo scope is invalid")

    max_repos_raw = request.get("max_repos", 1)
    try:
        max_repos = int(max_repos_raw)
    except (TypeError, ValueError) as exc:
        raise SourceRefreshRequestError("manual GitHub refresh max_repos is invalid") from exc
    if max_repos < 1 or max_repos > _MAX_REPOS_CAP:
        raise SourceRefreshRequestError("manual GitHub refresh max_repos is out of range")

    return _GitHubManualRefreshScope(
        project_id=project_id,
        repo_full_name=repo_full_name,
        max_repos=max_repos,
    )


def _linear_scope_from_event(event: IngestEventRecord) -> _LinearManualRefreshScope:
    if event.source != "linear" or event.event_type != "manual_refresh_request":
        raise SourceRefreshRequestError("unsupported manual source-refresh event")
    request = event.payload.get("request")
    if not isinstance(request, dict):
        raise SourceRefreshRequestError("manual source-refresh request payload missing")
    if request.get("source_key") != "linear":
        raise SourceRefreshRequestError("manual source-refresh source mismatch")

    project_id = str(request.get("project_id") or "").strip()
    if not project_id:
        raise SourceRefreshRequestError("manual Linear refresh requires project_id")

    max_bindings_raw = request.get("max_bindings", 1)
    try:
        max_bindings = int(max_bindings_raw)
    except (TypeError, ValueError) as exc:
        raise SourceRefreshRequestError("manual Linear refresh max_bindings is invalid") from exc
    if max_bindings < 1 or max_bindings > _MAX_REPOS_CAP:
        raise SourceRefreshRequestError("manual Linear refresh max_bindings is out of range")

    return _LinearManualRefreshScope(project_id=project_id, max_bindings=max_bindings)


def _notion_scope_from_event(event: IngestEventRecord) -> _NotionManualRefreshScope:
    if event.source != "notion" or event.event_type != "manual_refresh_request":
        raise SourceRefreshRequestError("unsupported manual source-refresh event")
    request = event.payload.get("request")
    if not isinstance(request, dict):
        raise SourceRefreshRequestError("manual source-refresh request payload missing")
    if request.get("source_key") != "notion":
        raise SourceRefreshRequestError("manual source-refresh source mismatch")

    project_id = str(request.get("project_id") or "").strip()
    if not project_id:
        raise SourceRefreshRequestError("manual Notion refresh requires project_id")

    max_bindings_raw = request.get("max_bindings", 1)
    try:
        max_bindings = int(max_bindings_raw)
    except (TypeError, ValueError) as exc:
        raise SourceRefreshRequestError("manual Notion refresh max_bindings is invalid") from exc
    if max_bindings < 1 or max_bindings > _MAX_REPOS_CAP:
        raise SourceRefreshRequestError("manual Notion refresh max_bindings is out of range")

    max_pages_raw = request.get("max_pages", _DEFAULT_NOTION_PAGES_LIMIT)
    try:
        max_pages = int(max_pages_raw)
    except (TypeError, ValueError) as exc:
        raise SourceRefreshRequestError("manual Notion refresh max_pages is invalid") from exc
    if max_pages < 1 or max_pages > _MAX_NOTION_PAGES_CAP:
        raise SourceRefreshRequestError("manual Notion refresh max_pages is out of range")

    return _NotionManualRefreshScope(
        project_id=project_id,
        max_bindings=max_bindings,
        max_pages=max_pages,
    )


def _slack_scope_from_event(event: IngestEventRecord) -> _SlackManualRefreshScope:
    if event.source != "slack" or event.event_type != "manual_refresh_request":
        raise SourceRefreshRequestError("unsupported manual source-refresh event")
    request = event.payload.get("request")
    if not isinstance(request, dict):
        raise SourceRefreshRequestError("manual source-refresh request payload missing")
    if request.get("source_key") != "slack":
        raise SourceRefreshRequestError("manual source-refresh source mismatch")

    max_conversations_raw = request.get(
        "max_conversations",
        _DEFAULT_SLACK_CONVERSATIONS_LIMIT,
    )
    try:
        max_conversations = int(max_conversations_raw)
    except (TypeError, ValueError) as exc:
        raise SourceRefreshRequestError(
            "manual Slack refresh max_conversations is invalid"
        ) from exc
    if max_conversations < 1 or max_conversations > _MAX_SLACK_CONVERSATIONS_CAP:
        raise SourceRefreshRequestError("manual Slack refresh max_conversations is out of range")

    return _SlackManualRefreshScope(max_conversations=max_conversations)


def _calendar_scope_from_event(event: IngestEventRecord) -> _CalendarManualRefreshScope:
    if event.source != "calendar" or event.event_type != "manual_refresh_request":
        raise SourceRefreshRequestError("unsupported manual source-refresh event")
    request = event.payload.get("request")
    if not isinstance(request, dict):
        raise SourceRefreshRequestError("manual source-refresh request payload missing")
    if request.get("source_key") != "calendar":
        raise SourceRefreshRequestError("manual source-refresh source mismatch")

    calendar_user_id = str(request.get("calendar_user_id") or "").strip()
    if not calendar_user_id:
        raise SourceRefreshRequestError("manual Calendar refresh requires calendar_user_id")
    if not _SAFE_CALENDAR_USER_ID_RE.fullmatch(calendar_user_id):
        raise SourceRefreshRequestError("manual Calendar refresh user scope is invalid")
    if calendar_user_id.lower() == "me":
        raise SourceRefreshRequestError("manual Calendar refresh requires explicit user scope")

    calendar_window_days_raw = request.get("calendar_window_days", 90)
    try:
        calendar_window_days = int(calendar_window_days_raw)
    except (TypeError, ValueError) as exc:
        raise SourceRefreshRequestError(
            "manual Calendar refresh calendar_window_days is invalid"
        ) from exc
    if calendar_window_days < 1 or calendar_window_days > 365:
        raise SourceRefreshRequestError(
            "manual Calendar refresh calendar_window_days is out of range"
        )

    max_events_raw = request.get("max_events", 100)
    try:
        max_events = int(max_events_raw)
    except (TypeError, ValueError) as exc:
        raise SourceRefreshRequestError("manual Calendar refresh max_events is invalid") from exc
    if max_events < 1 or max_events > 1000:
        raise SourceRefreshRequestError("manual Calendar refresh max_events is out of range")

    return _CalendarManualRefreshScope(
        calendar_user_id=calendar_user_id,
        calendar_window_days=calendar_window_days,
        max_events=max_events,
    )


def _circleback_scope_from_event(event: IngestEventRecord) -> _CirclebackManualRefreshScope:
    if event.source != "circleback" or event.event_type != "manual_refresh_request":
        raise SourceRefreshRequestError("unsupported manual source-refresh event")
    request = event.payload.get("request")
    if not isinstance(request, dict):
        raise SourceRefreshRequestError("manual source-refresh request payload missing")
    if request.get("source_key") != "circleback":
        raise SourceRefreshRequestError("manual source-refresh source mismatch")

    circleback_window_days_raw = request.get(
        "circleback_window_days",
        _DEFAULT_CIRCLEBACK_WINDOW_DAYS,
    )
    try:
        circleback_window_days = int(circleback_window_days_raw)
    except (TypeError, ValueError) as exc:
        raise SourceRefreshRequestError(
            "manual meeting refresh circleback_window_days is invalid"
        ) from exc
    if circleback_window_days < 1 or circleback_window_days > _MAX_CIRCLEBACK_WINDOW_DAYS:
        raise SourceRefreshRequestError(
            "manual meeting refresh circleback_window_days is out of range"
        )

    max_meetings_raw = request.get("max_meetings", _DEFAULT_CIRCLEBACK_MEETINGS_LIMIT)
    try:
        max_meetings = int(max_meetings_raw)
    except (TypeError, ValueError) as exc:
        raise SourceRefreshRequestError("manual meeting refresh max_meetings is invalid") from exc
    if max_meetings < 1 or max_meetings > _MAX_CIRCLEBACK_MEETINGS_CAP:
        raise SourceRefreshRequestError("manual meeting refresh max_meetings is out of range")

    meeting_participant_domains = _meeting_participant_domains_from_request(
        request.get("meeting_participant_domains", [])
    )

    return _CirclebackManualRefreshScope(
        circleback_window_days=circleback_window_days,
        max_meetings=max_meetings,
        meeting_participant_domains=meeting_participant_domains,
    )


def _meeting_participant_domains_from_request(raw_value: object) -> tuple[str, ...]:
    if raw_value in (None, ""):
        return ()
    if not isinstance(raw_value, list):
        raise SourceRefreshRequestError(
            "manual meeting refresh participant domain scope is invalid"
        )
    if len(raw_value) > _MAX_MEETING_PARTICIPANT_DOMAINS:
        raise SourceRefreshRequestError(
            "manual meeting refresh participant domain scope is too broad"
        )

    domains: list[str] = []
    for item in raw_value:
        if not isinstance(item, str):
            raise SourceRefreshRequestError(
                "manual meeting refresh participant domain scope is invalid"
            )
        domain = item.strip().lower()
        if (
            not domain
            or len(domain) > 253
            or not _SAFE_MEETING_PARTICIPANT_DOMAIN_RE.fullmatch(domain)
        ):
            raise SourceRefreshRequestError(
                "manual meeting refresh participant domain scope is invalid"
            )
        domains.append(domain)
    return tuple(dict.fromkeys(domains))


async def _list_notion_manual_refresh_bindings(
    repo: Any,
    project_id: str,
    *,
    max_bindings: int,
    max_pages: int,
) -> list[_NotionManualRefreshBinding]:
    rows = await repo.list_by_type(project_id, "notion")
    parsed_rows: list[tuple[NotionIntegrationConfig, dict[str, Any]]] = []
    for row in rows:
        cfg = _coerce_config_dict(row.get("config"))
        if cfg is None:
            continue
        try:
            parsed = parse_integration_config(cfg)
        except Exception:
            continue
        if isinstance(parsed, NotionIntegrationConfig):
            parsed_rows.append((parsed, row))
    if not parsed_rows:
        return []
    if len(parsed_rows) > max_bindings:
        raise SourceRefreshRequestError("manual Notion refresh scope exceeds max_bindings")
    if any(not cfg.page_ids for cfg, _row in parsed_rows):
        raise SourceRefreshRequestError("manual Notion refresh requires selected page_ids")
    selected_page_count = sum(len(cfg.page_ids) for cfg, _row in parsed_rows)
    if selected_page_count > max_pages:
        raise SourceRefreshRequestError("manual Notion refresh scope exceeds max_pages")

    bindings: list[_NotionManualRefreshBinding] = []
    for cfg, row in parsed_rows:
        bindings.append(
            _NotionManualRefreshBinding(
                workspace_id=cfg.workspace_id,
                page_ids=list(cfg.page_ids),
                notion_token=_notion_token_for_row(row, cfg),
            )
        )
    return bindings


def _notion_source_refresh_provenance(
    event: IngestEventRecord,
    scope: _NotionManualRefreshScope,
) -> dict[str, Any]:
    request = event.payload.get("request")
    if not isinstance(request, dict):
        request = {}
    return {
        "data_classification": "selected_source_content",
        "content_scope": "selected_page_ids",
        "source_refresh_request": {
            "ingest_event_id": event.id,
            "source_event_id": event.source_event_id,
            "idempotency_key": event.idempotency_key,
            "project_id": scope.project_id,
            "managed_schedule_key": request.get("managed_schedule_key"),
            "automation_id": event.provenance.get("automation_id"),
            "automation_run_id": event.provenance.get("automation_run_id"),
            "max_bindings": scope.max_bindings,
            "max_pages": scope.max_pages,
        },
    }


def _notion_token_for_row(
    row: dict[str, Any],
    cfg: NotionIntegrationConfig,
) -> str:
    encrypted = row.get("notion_token_encrypted")
    if encrypted:
        try:
            token = decrypt_notion_token(str(encrypted))
        except CredentialDecryptionError as exc:
            raise SourceRefreshRequestError("Notion integration credential is unavailable") from exc
    else:
        token = cfg.notion_token
    if not token:
        raise SourceRefreshRequestError("Notion integration credential is unavailable")
    return token


def _coerce_config_dict(raw_config: Any) -> dict[str, Any] | None:
    if isinstance(raw_config, str):
        try:
            raw_config = json.loads(raw_config)
        except (json.JSONDecodeError, TypeError):
            return None
    return raw_config if isinstance(raw_config, dict) else None


def _safe_error(exc: Exception) -> str:
    if isinstance(exc, SourceRefreshRequestError):
        text = str(exc).strip() or type(exc).__name__
        return text[:240]
    return type(exc).__name__


def _github_sync_error_requires_retry(error: object) -> bool:
    text = str(error or "").strip().lower()
    return text.startswith("sync aborted:")


__all__ = [
    "SourceRefreshRequestError",
    "SourceRefreshRequestProcessor",
    "SourceRefreshRequestProcessorResult",
]
