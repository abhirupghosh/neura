"""GitHub webhook event adapter.

Parses raw GitHub webhook payloads into a NormalizedEvent for
downstream processing.
"""

from __future__ import annotations

from typing import Any

from neura.events.normalized import NormalizedEvent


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
        comment_body = payload.get("comment", {}).get("body")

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
        sender=sender,
        payload=event_payload,
    )
