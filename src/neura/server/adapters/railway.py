"""Railway deployment event adapter."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from neura.events.normalized import NormalizedEvent
from neura.ingest.models import IngestEventDraft, payload_fingerprint, stable_event_id


def parse_railway_deployment_event(event: dict[str, Any]) -> NormalizedEvent:
    """Parse a Railway deployment/build payload into a normalized event."""
    deployment = _deployment_payload(event)
    project = _object_payload(event, deployment, key="project")
    environment = _object_payload(event, deployment, key="environment")
    service = _object_payload(event, deployment, key="service")
    actor = _actor_payload(event, deployment)
    commit = _commit_payload(event, deployment)
    repository = _repository_payload(event, deployment, commit)

    project_id = _scoped_id(
        event,
        deployment,
        project,
        explicit_keys=("projectId", "project_id"),
    )
    environment_id = _first_string(
        event,
        deployment,
        keys=("environmentId", "environment_id"),
    ) or _first_string(environment, keys=("id",))
    service_id = _first_string(
        event,
        deployment,
        keys=("serviceId", "service_id"),
    ) or _first_string(service, keys=("id",))
    deployment_id = _first_string(
        event,
        deployment,
        keys=("deploymentId", "deployment_id", "id"),
    )
    status = _first_string(event, deployment, keys=("status", "deploymentStatus")) or "unknown"
    updated_at = _first_string(
        event,
        deployment,
        keys=("updatedAt", "updated_at", "lastUpdatedAt", "completedAt", "createdAt"),
    )
    source_ref = _source_ref(
        event,
        deployment,
        project_id=project_id,
        environment_id=environment_id,
        service_id=service_id,
        deployment_id=deployment_id,
    )
    visibility_scope = railway_visibility_scope(
        project_id=project_id,
        environment_id=environment_id,
        service_id=service_id,
    )
    repo_owner, repo_name = _split_repo(repository)

    payload = {
        "project_id": project_id,
        "project_name": _first_string(project, deployment, keys=("name", "projectName")),
        "environment_id": environment_id,
        "environment_name": _first_string(
            environment, deployment, keys=("name", "environmentName")
        ),
        "service_id": service_id,
        "service_name": _first_string(service, deployment, keys=("name", "serviceName")),
        "deployment_id": deployment_id,
        "build_id": _first_string(event, deployment, keys=("buildId", "build_id")),
        "status": status,
        "created_at": _first_string(event, deployment, keys=("createdAt", "created_at")),
        "updated_at": updated_at,
        "source_ref": source_ref,
        "commit": commit,
        "repository": repository,
        "actor": actor,
        "visibility_scope": visibility_scope,
    }

    return NormalizedEvent(
        source="railway",
        event_type="deployment",
        action=status.lower(),
        repo_owner=repo_owner,
        repo_name=repo_name,
        sender=_actor_name(actor),
        payload=payload,
        timestamp=_parse_timestamp(updated_at),
    )


def build_railway_ingest_event(
    event: dict[str, Any],
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> IngestEventDraft:
    """Build the org-brain ingest queue row for a Railway deployment signal."""
    normalized = normalized or parse_railway_deployment_event(event)
    source_event_id = _railway_source_event_id(event, normalized)
    source_ref = str(normalized.payload.get("source_ref") or source_event_id)
    visibility_scope = normalized.payload.get("visibility_scope", {})
    return IngestEventDraft(
        tenant_id=tenant_id,
        source="railway",
        source_event_id=source_event_id,
        source_ref=source_ref,
        event_type=normalized.event_type,
        payload={
            "normalized_event": normalized.model_dump(mode="json"),
            "raw_event": event,
        },
        provenance={
            "adapter": "railway",
            "source_event_id": source_event_id,
            "source_ref": source_ref,
            "project_id": normalized.payload.get("project_id", ""),
            "environment_id": normalized.payload.get("environment_id", ""),
            "service_id": normalized.payload.get("service_id", ""),
            "deployment_id": normalized.payload.get("deployment_id", ""),
            "status": normalized.payload.get("status", ""),
            "updated_at": normalized.payload.get("updated_at", ""),
            "commit": normalized.payload.get("commit", {}),
            "repository": normalized.payload.get("repository", {}),
            "actor": normalized.payload.get("actor", {}),
            "visibility_scope": visibility_scope,
        },
    )


async def record_railway_ingest_event(
    event: dict[str, Any],
    repository: Any,
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> Any:
    """Write a Railway deployment signal to ``ingest_events``."""
    return await repository.enqueue_event(
        build_railway_ingest_event(event, normalized=normalized, tenant_id=tenant_id)
    )


def railway_visibility_scope(
    *,
    project_id: str,
    environment_id: str,
    service_id: str = "",
) -> dict[str, Any]:
    """Return the narrowest Railway visibility scope available in the payload."""
    return {
        "scope": "railway_project_environment",
        "source": "railway",
        "project_id": project_id,
        "environment_id": environment_id,
        "service_id": service_id,
        "restricted": True,
    }


def _railway_source_event_id(event: dict[str, Any], normalized: NormalizedEvent) -> str:
    payload = normalized.payload
    source_id = stable_event_id(
        "railway",
        payload.get("project_id"),
        payload.get("environment_id"),
        payload.get("service_id"),
        payload.get("deployment_id"),
        payload.get("status"),
        payload.get("updated_at"),
    )
    if source_id != "railway:unknown":
        return source_id
    return payload_fingerprint("railway", event)


def _deployment_payload(event: dict[str, Any]) -> dict[str, Any]:
    deployment = event.get("deployment") or event.get("node")
    return deployment if isinstance(deployment, dict) else event


def _object_payload(*containers: dict[str, Any], key: str) -> dict[str, Any]:
    for container in containers:
        value = container.get(key)
        if isinstance(value, dict):
            return value
    return {}


def _actor_payload(event: dict[str, Any], deployment: dict[str, Any]) -> dict[str, Any]:
    for key in ("actor", "creator", "user", "deployer"):
        actor = event.get(key) or deployment.get(key)
        if isinstance(actor, dict):
            return {
                "id": _string(actor.get("id")),
                "name": _string(actor.get("name") or actor.get("displayName")),
                "username": _string(actor.get("username") or actor.get("login")),
                "email": _string(actor.get("email")),
                "avatar_url": _string(actor.get("avatar") or actor.get("avatarUrl")),
            }
    return {}


def _commit_payload(
    event: dict[str, Any],
    deployment: dict[str, Any],
) -> dict[str, Any]:
    meta = _object_payload(event, deployment, key="meta")
    commit = _object_payload(event, deployment, meta, key="commit")
    return {
        key: value
        for key, value in {
            "sha": _first_string(
                commit,
                meta,
                deployment,
                event,
                keys=("sha", "commitSha", "commitSHA", "commitHash", "revision"),
            ),
            "message": _first_string(
                commit, meta, deployment, event, keys=("message", "commitMessage")
            ),
            "branch": _first_string(commit, meta, deployment, event, keys=("branch", "branchName")),
            "url": _first_string(commit, keys=("url", "commitUrl"))
            or _first_string(meta, keys=("commitUrl",)),
        }.items()
        if value
    }


def _repository_payload(
    event: dict[str, Any],
    deployment: dict[str, Any],
    commit: dict[str, Any],
) -> dict[str, Any]:
    meta = _object_payload(event, deployment, key="meta")
    repository = _object_payload(event, deployment, meta, key="repository")
    full_name = _first_string(
        repository,
        meta,
        deployment,
        event,
        keys=("fullName", "repo", "repoName", "repository", "repositoryName"),
    )
    branch = _first_string(
        repository, meta, deployment, event, commit, keys=("branch", "branchName")
    )
    return {
        key: value
        for key, value in {
            "full_name": full_name,
            "owner": _first_string(repository, meta, keys=("owner", "ownerName")),
            "name": _first_string(repository, meta, keys=("name",)),
            "branch": branch,
            "url": _first_string(repository, keys=("url", "repoUrl", "repositoryUrl"))
            or _first_string(meta, keys=("repoUrl", "repositoryUrl")),
        }.items()
        if value
    }


def _source_ref(
    event: dict[str, Any],
    deployment: dict[str, Any],
    *,
    project_id: str,
    environment_id: str,
    service_id: str,
    deployment_id: str,
) -> str:
    explicit = _first_string(
        event,
        deployment,
        keys=("url", "deploymentUrl", "railwayUrl", "staticUrl"),
    )
    if explicit:
        return explicit
    return (
        "railway://projects/"
        f"{project_id or 'unknown'}/environments/{environment_id or 'unknown'}"
        f"/services/{service_id or 'unknown'}/deployments/{deployment_id or 'unknown'}"
    )


def _split_repo(repository: dict[str, Any]) -> tuple[str, str]:
    owner = _string(repository.get("owner"))
    name = _string(repository.get("name"))
    full_name = _string(repository.get("full_name"))
    if full_name and "/" in full_name:
        full_owner, full_repo = full_name.split("/", 1)
        return owner or full_owner, name or full_repo
    return owner, name or full_name


def _scoped_id(
    event: dict[str, Any],
    deployment: dict[str, Any],
    scoped_object: dict[str, Any],
    *,
    explicit_keys: tuple[str, ...],
) -> str:
    return _first_string(event, deployment, keys=explicit_keys) or _first_string(
        scoped_object,
        keys=("id",),
    )


def _actor_name(actor: dict[str, Any]) -> str:
    return _string(actor.get("username") or actor.get("email") or actor.get("name"))


def _parse_timestamp(value: str) -> datetime:
    if not value:
        return datetime.now(UTC)
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(UTC)


def _first_string(*containers: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        for container in containers:
            value = container.get(key)
            if value not in (None, ""):
                return str(value)
    return ""


def _string(value: Any) -> str:
    if value in (None, ""):
        return ""
    return str(value)
