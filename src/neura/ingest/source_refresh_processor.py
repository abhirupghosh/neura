"""Bounded workers for Neura-owned source refresh requests."""

from __future__ import annotations

import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import structlog

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.ingest.models import IngestEventRecord
from neura.projects.integrations import list_github_integrations, list_linear_integrations

logger = structlog.get_logger(__name__)

_MAX_REPOS_CAP = 10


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


@dataclass(frozen=True)
class SourceRefreshRequestProcessorResult:
    leased: int = 0
    processed: int = 0
    failed: int = 0
    synced_repos: int = 0
    synced_prs: int = 0
    synced_comments: int = 0
    synced_issues: int = 0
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
        sources: tuple[str, ...] = ("github", "linear"),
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
            errors=errors,
        )

    async def _process_request(self, event: IngestEventRecord) -> dict[str, Any]:
        if event.source == "github":
            return await self._process_github_request(event)
        if event.source == "linear":
            return await self._process_linear_request(event)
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
            sync_errors += len(getattr(stats, "errors", []) or [])

        if synced_repos == 0:
            raise SourceRefreshRequestError("no GitHub repositories were refreshed")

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


def _safe_error(exc: Exception) -> str:
    if isinstance(exc, SourceRefreshRequestError):
        text = str(exc).strip() or type(exc).__name__
        return text[:240]
    return type(exc).__name__


__all__ = [
    "SourceRefreshRequestError",
    "SourceRefreshRequestProcessor",
    "SourceRefreshRequestProcessorResult",
]
