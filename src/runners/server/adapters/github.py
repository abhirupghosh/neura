"""GitHub webhook event adapter.

Parses raw GitHub webhook payloads into a NormalizedEvent for
downstream processing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class NormalizedEvent:
    """Normalized representation of a webhook event."""

    source: str
    event_type: str
    action: str
    repo: str
    pr_number: int | None = None
    comment_body: str | None = None
    sender: str = ""
    raw_payload: dict[str, Any] = field(default_factory=dict)


def parse_github_event(headers: dict[str, str], payload: dict[str, Any]) -> NormalizedEvent:
    """Parse a GitHub webhook delivery into a NormalizedEvent.

    Handles:
      - pull_request events
      - pull_request_review_comment events
      - issue_comment events (on PRs)
    """
    event_type = headers.get("x-github-event", "unknown")
    action = payload.get("action", "")
    repo = payload.get("repository", {}).get("full_name", "")
    sender = payload.get("sender", {}).get("login", "")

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

    return NormalizedEvent(
        source="github",
        event_type=event_type,
        action=action,
        repo=repo,
        pr_number=pr_number,
        comment_body=comment_body,
        sender=sender,
        raw_payload=payload,
    )
