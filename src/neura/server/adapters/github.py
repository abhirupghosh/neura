"""GitHub webhook event adapter.

Parses raw GitHub webhook payloads into a NormalizedEvent for
downstream processing.
"""

from __future__ import annotations

from typing import Any

from neura.events.normalized import NormalizedEvent
from neura.ingest.models import IngestEventDraft, payload_fingerprint, stable_event_id


def parse_github_event(headers: dict[str, str], payload: dict[str, Any]) -> NormalizedEvent:
    """Parse a GitHub webhook delivery into a NormalizedEvent.

    Handles:
      - pull_request events
      - pull_request_review_comment events
      - issue_comment events (on PRs)
    """
    event_type = headers.get("x-github-event", "unknown")
    action = payload.get("action", "")
    repo_full = payload.get("repository", {}).get("full_name", "")
    sender = payload.get("sender", {}).get("login", "")

    # Split "owner/repo" into separate fields
    if "/" in repo_full:
        repo_owner, repo_name = repo_full.split("/", 1)
    else:
        repo_owner = repo_full
        repo_name = ""

    pr_number: int | None = None
    issue_id: str | None = None
    comment_body: str | None = None

    if event_type == "pull_request":
        pr_number = payload.get("pull_request", {}).get("number")

    elif event_type == "pull_request_review_comment":
        pr_number = payload.get("pull_request", {}).get("number")
        comment_body = payload.get("comment", {}).get("body")

    elif event_type == "issue_comment":
        issue = payload.get("issue", {})
        if "pull_request" in issue:
            pr_number = issue.get("number")
        elif issue.get("number") is not None:
            issue_id = str(issue.get("number"))
        comment_body = payload.get("comment", {}).get("body")

    elif event_type == "issues":
        issue = payload.get("issue") or {}
        # Plain issues only — PRs that arrive on the issues event keep
        # issue_id unset so coding-session matching can skip them.
        if (
            isinstance(issue, dict)
            and issue.get("number") is not None
            and not isinstance(issue.get("pull_request"), dict)
        ):
            issue_id = str(issue.get("number"))

    # Store comment_body inside the payload for downstream access
    event_payload = dict(payload)
    if comment_body is not None:
        event_payload.setdefault("_comment_body", comment_body)

    return NormalizedEvent(
        source="github",
        event_type=event_type,
        action=action,
        repo_owner=repo_owner,
        repo_name=repo_name,
        pr_number=pr_number,
        issue_id=issue_id,
        sender=sender,
        payload=event_payload,
    )


def build_github_ingest_event(
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> IngestEventDraft:
    """Build the org-brain ingest queue row for a GitHub webhook signal."""
    normalized = normalized or parse_github_event(headers, payload)
    source_event_id = _github_source_event_id(headers, payload, normalized)
    source_ref = _github_source_ref(payload, normalized)
    return IngestEventDraft(
        tenant_id=tenant_id,
        source="github",
        source_event_id=source_event_id,
        source_ref=source_ref,
        event_type=normalized.event_type,
        payload={
            "normalized_event": normalized.model_dump(mode="json"),
            "raw_event": payload,
            "headers": {
                "x-github-event": headers.get("x-github-event", ""),
                "x-github-delivery": headers.get("x-github-delivery", ""),
            },
        },
        provenance={
            "adapter": "github",
            "source_event_id": source_event_id,
            "source_ref": source_ref,
            "delivery": headers.get("x-github-delivery", ""),
            "repo_owner": normalized.repo_owner,
            "repo_name": normalized.repo_name,
            "sender": normalized.sender,
        },
    )


async def record_github_ingest_event(
    headers: dict[str, str],
    payload: dict[str, Any],
    repository: Any,
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> Any:
    """Write a GitHub signal to ``ingest_events`` using the supplied repository."""
    return await repository.enqueue_event(
        build_github_ingest_event(headers, payload, normalized=normalized, tenant_id=tenant_id)
    )


def _github_source_event_id(
    headers: dict[str, str],
    payload: dict[str, Any],
    normalized: NormalizedEvent,
) -> str:
    delivery = headers.get("x-github-delivery")
    if delivery:
        return delivery
    repo_full = payload.get("repository", {}).get("full_name", "")
    object_id = (
        payload.get("comment", {}).get("id")
        or payload.get("pull_request", {}).get("id")
        or payload.get("issue", {}).get("id")
    )
    if repo_full or object_id:
        return stable_event_id(
            "github",
            normalized.event_type,
            normalized.action,
            repo_full,
            object_id or normalized.pr_number,
        )
    return payload_fingerprint("github", payload)


def _github_source_ref(payload: dict[str, Any], normalized: NormalizedEvent) -> str:
    html_url = (
        payload.get("comment", {}).get("html_url")
        or payload.get("pull_request", {}).get("html_url")
        or payload.get("issue", {}).get("html_url")
        or payload.get("repository", {}).get("html_url")
    )
    if html_url:
        return str(html_url)
    repo = f"{normalized.repo_owner}/{normalized.repo_name}".strip("/")
    if repo and normalized.pr_number:
        return f"https://github.com/{repo}/pull/{normalized.pr_number}"
    if repo:
        return f"https://github.com/{repo}"
    return stable_event_id("github", normalized.event_type, normalized.action)
