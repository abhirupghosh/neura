"""Bounded read-only provider receipts; callable reconciliation, never scheduling.

Credentials must be injected by the caller from its authorized secret store. The
legacy clients' reads lack either bounded completeness or minimal responses, so
these adapters reuse the Railway partition contract, not their fetch methods.
No provider URL, redirect, variable value, log or arbitrary metadata is followed
or persisted. A provider timestamp is mandatory for immutable source receipts.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, TypeVar
from uuid import UUID

import httpx
from pydantic import AwareDatetime, Field, TypeAdapter, ValidationError

from neura.db.repositories.deployment_plane_repo import DeploymentPlaneRepository
from neura.db.repositories.project_integration_repo import ProjectIntegrationRepository
from neura.deployment_plane.models import (
    CIPayload,
    CommitSHA,
    DeploymentPayload,
    EvidenceTarget,
    Identifier,
    ObservationInput,
    PlaneModel,
    ProducerIdentity,
    ProviderSyncPayload,
    RepositoryName,
    SafeURL,
    ServiceBinding,
    canonical_json,
)
from neura.railway.client import RailwayPollingPartition

_REPO = TypeAdapter(RepositoryName)
_SHA = TypeAdapter(CommitSHA)
_ID = TypeAdapter(Identifier)
_URL = TypeAdapter(SafeURL)
_TIME = TypeAdapter(AwareDatetime)
_USER_AGENT = "Neura-read-only-verification"
_RAILWAY_QUERY = """
query NeuraEvidenceDeployments($projectId: String!, $environmentId: String!,
  $serviceId: String!, $first: Int!, $after: String) {
  deployments(input: {projectId: $projectId, environmentId: $environmentId,
    serviceId: $serviceId}, first: $first, after: $after) {
    edges { node { id status createdAt updatedAt statusUpdatedAt url meta
      projectId environmentId serviceId } }
    pageInfo { hasNextPage endCursor }
  }
}
"""
RailwayStatus = Literal[
    "queued", "building", "deploying", "success", "failed", "removed", "unknown"
]
_RAILWAY_STATUS: dict[str, RailwayStatus] = {
    "QUEUED": "queued",
    "WAITING": "queued",
    "INITIALIZING": "queued",
    "BUILDING": "building",
    "DEPLOYING": "deploying",
    "SUCCESS": "success",
    "FAILED": "failed",
    "CRASHED": "failed",
    "REMOVED": "removed",
}
SyncOutcome = Literal["complete", "partial", "unavailable", "unauthorized", "rate_limited"]
ReceiptPayload = TypeVar("ReceiptPayload", bound=DeploymentPayload | CIPayload, covariant=True)


class CollectionLimits(PlaneModel):
    page_size: int = Field(default=100, ge=1, le=100)
    max_pages: int = Field(default=5, ge=1, le=20)
    network_timeout_seconds: int = Field(default=10, ge=1, le=30)
    total_timeout_seconds: int = Field(default=60, ge=1, le=120)
    max_response_bytes: int = Field(default=1048576, ge=1024, le=2097152)


_DEFAULT_LIMITS = CollectionLimits()


@dataclass(frozen=True)
class ProviderReceipt[ReceiptPayload: DeploymentPayload | CIPayload]:
    payload: ReceiptPayload
    observed_at: datetime
    source_event_id: str
    repository: str | None


@dataclass(frozen=True)
class ProviderBatch:
    provider: Literal["railway", "github"]
    resource: str
    receipts: tuple[ProviderReceipt[DeploymentPayload | CIPayload], ...]
    outcome: SyncOutcome
    records_seen: int
    error_code: str | None = None


class ProviderReadError(Exception):
    def __init__(self, outcome: SyncOutcome, code: str):
        self.outcome: SyncOutcome = outcome
        self.code = code
        super().__init__(code)


def _digest(value: object) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def _repository(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 201:
        return None
    try:
        result = _REPO.validate_python(value.lower())
    except ValidationError:
        return None
    return result if all(p not in {".", ".."} for p in result.split("/")) else None


def _sha(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return _SHA.validate_python(value.lower())
    except ValidationError:
        return None


def _identifier(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return _ID.validate_python(value)
    except ValidationError:
        return None


def _url(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return _URL.validate_python(value)
    except (ValidationError, ValueError):
        return None


def _time(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        result = _TIME.validate_python(value).astimezone(UTC)
    except ValidationError:
        return None
    return result if result <= datetime.now(UTC) + timedelta(minutes=5) else None


def _receipt[ReceiptPayload: DeploymentPayload | CIPayload](
    payload: ReceiptPayload, observed_at: datetime, repository: str | None
) -> ProviderReceipt[ReceiptPayload]:
    # Transitions may share a coarse provider timestamp; fingerprint only typed facts.
    event = _digest([payload.model_dump(mode="json"), observed_at.isoformat(), repository])
    return ProviderReceipt(payload, observed_at, event, repository)


class _ProviderHTTP:
    def __init__(
        self,
        *,
        base_url: str,
        headers: dict[str, str],
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={**headers, "User-Agent": _USER_AGENT},
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _read(
        self,
        method: Literal["GET", "POST"],
        path: str,
        *,
        limits: CollectionLimits,
        params: dict[str, str | int] | None = None,
        body: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], httpx.Headers]:
        try:
            async with asyncio.timeout(limits.network_timeout_seconds):
                async with self._client.stream(
                    method,
                    path,
                    params=params,
                    json=body,
                    timeout=limits.network_timeout_seconds,
                ) as response:
                    if response.status_code == 429 or (
                        response.status_code == 403
                        and (
                            response.headers.get("x-ratelimit-remaining") == "0"
                            or "retry-after" in response.headers
                        )
                    ):
                        raise ProviderReadError("rate_limited", "rate_limited")
                    if response.status_code in {401, 403}:
                        raise ProviderReadError("unauthorized", "access_denied")
                    if response.status_code != 200:
                        raise ProviderReadError("unavailable", "http_error")
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > limits.max_response_bytes:
                            raise ProviderReadError("unavailable", "response_too_large")
                    try:
                        payload = json.loads(data)
                    except (ValueError, UnicodeError, RecursionError):
                        raise ProviderReadError("unavailable", "invalid_response") from None
                    if not isinstance(payload, dict):
                        raise ProviderReadError("unavailable", "invalid_response")
                    return payload, response.headers
        except (httpx.HTTPError, TimeoutError):
            raise ProviderReadError("unavailable", "network_error") from None


def _railway_receipt(
    node: object, binding: ServiceBinding
) -> ProviderReceipt[DeploymentPayload] | None:
    if not isinstance(node, dict):
        return None
    expected = {
        "projectId": binding.railway_project_id,
        "environmentId": binding.railway_environment_id,
        "serviceId": binding.railway_service_id,
    }
    try:
        if any(UUID(node.get(key, "")) != value for key, value in expected.items()):
            return None
    except (ValueError, TypeError, AttributeError):
        return None
    deployment_id = _identifier(node.get("id"))
    times = [time for key in ("statusUpdatedAt", "updatedAt") if (time := _time(node.get(key)))]
    observed = max(times) if times else None
    if deployment_id is None or observed is None:
        return None
    meta = node.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    payload = DeploymentPayload(
        deployment_id=deployment_id,
        status=_RAILWAY_STATUS.get(str(node.get("status")), "unknown"),
        provider_project_id=binding.railway_project_id,
        provider_environment_id=binding.railway_environment_id,
        provider_service_id=binding.railway_service_id,
        reported_commit_sha=_sha(meta.get("commitHash")),
        reported_repository=_repository(meta.get("repo")),
        reported_ref=_identifier(meta.get("branch")),
        provider_created_at=_time(node.get("createdAt")),
        provider_updated_at=_time(node.get("updatedAt")),
        provider_status_updated_at=_time(node.get("statusUpdatedAt")),
        url=_url(node.get("url")),
    )
    return _receipt(payload, observed, _repository(meta.get("repo")))


class RailwayEvidenceClient(_ProviderHTTP):
    def __init__(
        self,
        *,
        token: str,
        token_kind: Literal["account", "workspace", "project"] = "account",
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not token or token_kind not in {"account", "workspace", "project"}:
            raise ValueError("Injected token and explicit supported token kind required")
        headers = (
            {"Project-Access-Token": token}
            if token_kind == "project"
            else {"Authorization": f"Bearer {token}"}
        )
        super().__init__(
            base_url="https://backboard.railway.com/graphql/v2",
            headers=headers,
            transport=transport,
        )

    async def collect(
        self, binding: ServiceBinding, *, limits: CollectionLimits = _DEFAULT_LIMITS
    ) -> ProviderBatch:
        ids = (
            binding.railway_project_id,
            binding.railway_environment_id,
            binding.railway_service_id,
        )
        resource = railway_source_id(binding)
        if any(value is None for value in ids):
            return ProviderBatch("railway", resource, (), "partial", 0, "missing_binding")
        partition = RailwayPollingPartition(*(str(value) for value in ids))
        partition.validate()
        receipts: dict[str, ProviderReceipt[DeploymentPayload]] = {}
        seen = 0
        after = None
        cursors = set()
        issue = None
        try:
            async with asyncio.timeout(limits.total_timeout_seconds):
                for _ in range(limits.max_pages):
                    payload, _ = await self._read(
                        "POST",
                        "",
                        limits=limits,
                        body={
                            "query": _RAILWAY_QUERY,
                            "variables": {
                                "projectId": partition.project_id,
                                "environmentId": partition.environment_id,
                                "serviceId": partition.service_id,
                                "first": limits.page_size,
                                "after": after,
                            },
                        },
                    )
                    if payload.get("errors"):
                        errors = payload["errors"]
                        if not isinstance(errors, list):
                            raise ProviderReadError("unavailable", "graphql_error")
                        codes = [
                            e.get("extensions", {}).get("code")
                            for e in errors
                            if isinstance(e, dict) and isinstance(e.get("extensions", {}), dict)
                        ]
                        if "RATE_LIMITED" in codes:
                            raise ProviderReadError("rate_limited", "rate_limited")
                        if any(
                            code in ("UNAUTHORIZED", "FORBIDDEN", "UNAUTHENTICATED")
                            for code in codes
                        ):
                            raise ProviderReadError("unauthorized", "access_denied")
                        raise ProviderReadError("unavailable", "graphql_error")
                    data = payload.get("data")
                    connection = data.get("deployments") if isinstance(data, dict) else None
                    if not isinstance(connection, dict):
                        raise ProviderReadError("unavailable", "invalid_response")
                    edges, info = connection.get("edges"), connection.get("pageInfo")
                    if (
                        not isinstance(edges, list)
                        or len(edges) > limits.page_size
                        or not isinstance(info, dict)
                    ):
                        raise ProviderReadError("unavailable", "invalid_response")
                    if type(info.get("hasNextPage")) is not bool:
                        raise ProviderReadError("unavailable", "invalid_pagination")
                    for edge in edges:
                        seen += 1
                        item = _railway_receipt(
                            edge.get("node") if isinstance(edge, dict) else None, binding
                        )
                        if item is None:
                            issue = "source_ambiguous"
                            continue
                        receipts[item.source_event_id] = item
                        if (
                            item.repository != binding.repository
                            or item.payload.reported_commit_sha is None
                        ):
                            issue = "source_ambiguous"
                    if not info["hasNextPage"]:
                        return ProviderBatch(
                            "railway",
                            resource,
                            tuple(receipts.values()),
                            "partial" if issue else "complete",
                            seen,
                            issue,
                        )
                    after = info.get("endCursor")
                    if (
                        not isinstance(after, str)
                        or not after
                        or len(after) > 2048
                        or after in cursors
                    ):
                        raise ProviderReadError("partial", "invalid_pagination")
                    cursors.add(after)
        except ProviderReadError as exc:
            return ProviderBatch(
                "railway", resource, tuple(receipts.values()), exc.outcome, seen, exc.code
            )
        except TimeoutError:
            return ProviderBatch(
                "railway",
                resource,
                tuple(receipts.values()),
                "unavailable",
                seen,
                "collection_timeout",
            )
        return ProviderBatch(
            "railway", resource, tuple(receipts.values()), "partial", seen, "page_limit"
        )


def _numeric_id(value: object) -> int | None:
    return value if type(value) is int and 0 < value < 10**20 else None


def github_check_workflow(app_id: int, check_name: str) -> str:
    """Resolve an explicitly inventoried app/check into its persisted safe label."""
    if (
        _numeric_id(app_id) is None
        or not isinstance(check_name, str)
        or not 1 <= len(check_name) <= 1024
    ):
        raise ValueError("Bounded check name and positive app ID required")
    return "check:" + _digest([app_id, check_name])


def github_source_ids(repository: str, commit_sha: str) -> tuple[str, str]:
    """Stable check/status sources for explicit policy inventory, not branch identity."""
    if _repository(repository) != repository or _sha(commit_sha) != commit_sha:
        raise ValueError("Canonical repository and exact full SHA required")
    scope = _digest([repository, commit_sha])
    return "github:checks:" + scope, "github:statuses:" + scope


def railway_source_id(binding: ServiceBinding) -> str:
    return "railway:" + _digest(
        [
            str(value)
            for value in (
                binding.railway_project_id,
                binding.railway_environment_id,
                binding.railway_service_id,
            )
        ]
    )


def _check_receipt(node: object, repository: str, sha: str) -> ProviderReceipt[CIPayload] | None:
    if not isinstance(node, dict) or _sha(node.get("head_sha")) != sha:
        return None
    run_id = _numeric_id(node.get("id"))
    name, app = node.get("name"), node.get("app")
    if run_id is None or not isinstance(name, str) or not name or len(name) > 1024:
        return None
    app_id = _numeric_id(app.get("id")) if isinstance(app, dict) else None
    if app_id is None:
        return None
    status = node.get("status")
    status = status if status in ("queued", "in_progress", "completed") else "unknown"
    conclusion = node.get("conclusion")
    if status != "completed" or conclusion not in (
        "success",
        "failure",
        "cancelled",
        "skipped",
        "neutral",
        "timed_out",
        "action_required",
        "stale",
    ):
        conclusion = "unknown"
    observed = (
        _time(node.get("completed_at"))
        if status == "completed"
        else (_time(node.get("started_at")) or _time(node.get("created_at")))
    )
    if observed is None:
        return None
    return _receipt(
        CIPayload(
            run_id=f"check:{run_id}",
            workflow=github_check_workflow(app_id, name),
            status=status,
            conclusion=conclusion,
            reported_commit_sha=sha,
            url=_url(node.get("html_url")),
        ),
        observed,
        repository,
    )


def _status_receipt(node: object, repository: str, sha: str) -> ProviderReceipt[CIPayload] | None:
    if not isinstance(node, dict):
        return None
    run_id, context = _numeric_id(node.get("id")), node.get("context")
    observed = _time(node.get("updated_at")) or _time(node.get("created_at"))
    if (
        run_id is None
        or observed is None
        or not isinstance(context, str)
        or not context
        or len(context) > 1024
    ):
        return None
    state = node.get("state")
    conclusion = (
        "success"
        if state == "success"
        else ("failure" if state in ("error", "failure") else "unknown")
    )
    status = (
        "in_progress"
        if state == "pending"
        else ("completed" if conclusion != "unknown" else "unknown")
    )
    return _receipt(
        CIPayload(
            run_id=f"status:{run_id}",
            workflow="status:" + _digest(context),
            status=status,
            conclusion=conclusion,
            reported_commit_sha=sha,
            url=_url(node.get("target_url")),
        ),
        observed,
        repository,
    )


class GitHubEvidenceClient(_ProviderHTTP):
    """Exact full-SHA check-runs plus paginated combined commit-status reads.

    Status summary is emitted only with original constituent timestamps. Empty
    checks/statuses is not success. Partial status summary is always unknown.
    Link URLs are inspected for completeness, never followed with credentials.
    """

    def __init__(self, *, token: str, transport: httpx.AsyncBaseTransport | None = None):
        if not token:
            raise ValueError("Injected GitHub token required")
        super().__init__(
            base_url="https://api.github.com",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            transport=transport,
        )

    async def collect(
        self, repository: str, commit_sha: str, *, limits: CollectionLimits = _DEFAULT_LIMITS
    ) -> tuple[ProviderBatch, ProviderBatch]:
        if _repository(repository) != repository or _sha(commit_sha) != commit_sha:
            raise ValueError("Canonical repository and exact full SHA required")
        checks = await self._collect_resource(repository, commit_sha, checks=True, limits=limits)
        statuses = await self._collect_resource(repository, commit_sha, checks=False, limits=limits)
        return checks, statuses

    async def _collect_resource(
        self, repository: str, sha: str, *, checks: bool, limits: CollectionLimits
    ) -> ProviderBatch:
        resource = github_source_ids(repository, sha)[0 if checks else 1]
        path = f"/repos/{repository}/commits/{sha}/" + ("check-runs" if checks else "status")
        field = "check_runs" if checks else "statuses"
        receipts: dict[str, ProviderReceipt[CIPayload]] = {}
        records_seen = 0
        ids = set()
        contexts = set()
        total = None
        issue = None
        provider_state = None
        outcome: SyncOutcome = "partial"
        try:
            async with asyncio.timeout(limits.total_timeout_seconds):
                for page in range(1, limits.max_pages + 1):
                    params: dict[str, str | int] = {"per_page": limits.page_size, "page": page}
                    if checks:
                        params["filter"] = "latest"
                    data, headers = await self._read("GET", path, params=params, limits=limits)
                    nodes, count = data.get(field), data.get("total_count")
                    if (
                        not isinstance(nodes, list)
                        or len(nodes) > limits.page_size
                        or type(count) is not int
                        or not 0 <= count <= 10000
                    ):
                        raise ProviderReadError("unavailable", "invalid_response")
                    if not checks:
                        repo = data.get("repository")
                        if (
                            _sha(data.get("sha")) != sha
                            or not isinstance(repo, dict)
                            or _repository(repo.get("full_name")) != repository
                        ):
                            raise ProviderReadError("partial", "source_ambiguous")
                        state = data.get("state")
                        if state not in ("success", "failure", "pending"):
                            issue = "source_ambiguous"
                        elif provider_state is not None and provider_state != state:
                            issue = "moving_pagination"
                        provider_state = state
                    if total is not None and total != count:
                        issue = "moving_pagination"
                    total = count
                    records_seen += len(nodes)
                    for node in nodes:
                        normalizer = _check_receipt if checks else _status_receipt
                        item = normalizer(node, repository, sha)
                        if item is None:
                            issue = "source_ambiguous"
                            continue
                        if item.payload.run_id in ids:
                            issue = "duplicate_page_record"
                        if not checks and item.payload.workflow in contexts:
                            issue = "duplicate_status_context"
                        ids.add(item.payload.run_id)
                        contexts.add(item.payload.workflow)
                        receipts[item.source_event_id] = item
                    link = headers.get("link", "")
                    has_next = bool(re.search(r'rel="?next(?:"|\s|;|$)', link))
                    if records_seen >= total and not has_next:
                        if records_seen != total or len(ids) != total:
                            issue = issue or "count_mismatch"
                        outcome = "partial" if issue else "complete"
                        break
                    if not nodes:
                        issue = issue or "invalid_pagination"
                        break
                else:
                    issue = "page_limit"
        except ProviderReadError as exc:
            outcome, issue = exc.outcome, exc.code
        except TimeoutError:
            outcome, issue = "unavailable", "collection_timeout"
        values = list(receipts.values())
        if not checks and values:
            expected_state = (
                "failure"
                if any(r.payload.conclusion == "failure" for r in values)
                else (
                    "success"
                    if all(r.payload.conclusion == "success" for r in values)
                    else "pending"
                )
            )
            if outcome == "complete" and provider_state != expected_state:
                outcome, issue = "partial", "combined_state_conflict"
            passing = outcome == "complete" and all(
                r.payload.conclusion == "success" for r in values
            )
            failing = outcome == "complete" and any(
                r.payload.conclusion == "failure" for r in values
            )
            pending = outcome == "complete" and any(
                r.payload.status == "in_progress" for r in values
            )
            summary = CIPayload(
                run_id="combined:" + sha,
                workflow="github.combined-status",
                reported_commit_sha=sha,
                status="completed"
                if passing or failing
                else ("in_progress" if pending else "unknown"),
                conclusion="success" if passing else ("failure" if failing else "unknown"),
            )
            timestamp = max(r.observed_at for r in values)
            aggregate = _receipt(summary, timestamp, repository)
            # Summary identity includes constituent typed facts, not a poll timestamp.
            aggregate = ProviderReceipt(
                summary,
                timestamp,
                _digest(
                    [
                        aggregate.source_event_id,
                        sorted(receipts),
                        outcome,
                        issue,
                    ]
                ),
                repository,
            )
            values.append(aggregate)
        return ProviderBatch("github", resource, tuple(values), outcome, records_seen, issue)


class PollContext(PlaneModel):
    project_id: str = Field(min_length=1, max_length=128)
    actor_user_id: str = Field(min_length=1, max_length=36)
    release_id: UUID
    target: EvidenceTarget
    run_id: Identifier
    started_at: AwareDatetime


@dataclass(frozen=True)
class ReconciliationResult:
    enabled: bool
    batches: tuple[ProviderBatch, ...] = ()
    observation_ids: tuple[UUID, ...] = ()


def _integration_repository(row: dict) -> str | None:
    config = row.get("config")
    if isinstance(config, str):
        if len(config.encode()) > 65536:
            return None
        try:
            config = json.loads(config)
        except (ValueError, RecursionError):
            return None
    if not isinstance(config, dict):
        return None
    return _repository(config.get("repo_full_name"))


async def reconcile_release_target(
    plane: DeploymentPlaneRepository,
    integrations: ProjectIntegrationRepository,
    context: PollContext,
    *,
    collection_enabled: bool = False,
    railway: RailwayEvidenceClient | None = None,
    github: GitHubEvidenceClient | None = None,
    limits: CollectionLimits = _DEFAULT_LIMITS,
) -> ReconciliationResult:
    """Reconcile one stored release target; caller owns job registration/credentials.

    Both process and persisted project switches must be enabled. Authorize the
    active stored actor for writes before reading bindings or contacting providers.
    A retry must reuse run_id/started_at; changed poll results on that same identity
    conflict at the repository boundary. A new poll uses a new identity. Individual
    source receipts use original provider times and content fingerprints, so replay
    across poll runs is idempotent. Completeness remains a separate sync fact:
    callers must never interpret individual successful receipts as aggregate CI.
    """
    project, actor = context.project_id, context.actor_user_id
    if context.started_at > datetime.now(UTC) + timedelta(minutes=5):
        raise ValueError("Poll time is in the future")
    await plane.authorize(project, actor, write=True)
    config = (await plane.get_config(project, actor)).config
    if not collection_enabled or not config.collection_enabled:
        return ReconciliationResult(False)
    release = await plane.get_release(project, actor, context.release_id)
    if release.project_id != project or context.target not in release.manifest.services:
        raise ValueError("Target must exactly match the stored project release manifest")
    matches = [
        item
        for item in config.services
        if (
            item.repository == context.target.repository
            and item.service == context.target.service
            and item.environment == context.target.environment
        )
    ]
    binding = matches[0] if len(matches) == 1 else None
    limits = limits.model_copy(
        update={
            "network_timeout_seconds": min(
                limits.network_timeout_seconds, config.network_timeout_seconds
            )
        }
    )
    batches = []
    scope = _digest(context.target.model_dump(mode="json"))
    if railway is None:
        batches.append(
            ProviderBatch(
                "railway",
                railway_source_id(binding) if binding else "railway:missing:" + scope,
                (),
                "unavailable",
                0,
                "client_unavailable",
            )
        )
    elif binding is None:
        batches.append(
            ProviderBatch(
                "railway", "railway:missing:" + scope, (), "partial", 0, "missing_binding"
            )
        )
    else:
        batches.append(await railway.collect(binding, limits=limits))
    if github is None:
        batches.extend(
            ProviderBatch("github", source, (), "unavailable", 0, "client_unavailable")
            for source in github_source_ids(context.target.repository, context.target.commit_sha)
        )
    else:
        rows = await integrations.list_by_type(project, "github")
        repos = [
            row
            for row in rows
            if (
                row.get("project_id") == project
                and _integration_repository(row) == context.target.repository
            )
        ]
        if binding is None or len(repos) != 1:
            batches.extend(
                ProviderBatch("github", source, (), "partial", 0, "ambiguous_binding")
                for source in github_source_ids(
                    context.target.repository, context.target.commit_sha
                )
            )
        else:
            batches.extend(
                await github.collect(
                    context.target.repository, context.target.commit_sha, limits=limits
                )
            )
    observation_ids = []
    for batch in batches:
        producer = ProducerIdentity(
            producer_id=f"deployment-provider:{batch.provider}",
            trust="provider_authenticated",
            actor_user_id=actor,
        )
        for item in batch.receipts:
            exact = (
                item.repository == context.target.repository
                and item.payload.reported_commit_sha == context.target.commit_sha
            )
            receipt = ObservationInput(
                release_id=context.release_id if exact else None,
                target=context.target if exact else None,
                source_id=batch.resource,
                source_event_id=item.source_event_id,
                observed_at=item.observed_at,
                payload=item.payload,
            )
            record = await plane.append_observation(project, actor, receipt, producer=producer)
            observation_ids.append(record.id)
        sync = ObservationInput(
            release_id=context.release_id,
            target=context.target,
            source_id=batch.resource,
            source_event_id=context.run_id,
            observed_at=context.started_at,
            payload=ProviderSyncPayload(
                provider=batch.provider,
                outcome=batch.outcome,
                records_seen=batch.records_seen,
                error_code=batch.error_code,
            ),
        )
        record = await plane.append_observation(project, actor, sync, producer=producer)
        observation_ids.append(record.id)
    return ReconciliationResult(True, tuple(batches), tuple(observation_ids))
