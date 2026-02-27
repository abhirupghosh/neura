"""Linear webhook event adapter.

Parses raw Linear webhook payloads into a NormalizedEvent for
downstream flow processing.  Follows the same pattern as the GitHub
and Slack adapters.

Linear webhook payload reference:
  https://developers.linear.app/docs/graphql/webhooks
"""

from __future__ import annotations

from typing import Any

from neura.flows.base import NormalizedEvent


def parse_linear_webhook(payload: dict[str, Any]) -> NormalizedEvent:
    """Parse a Linear webhook delivery into a NormalizedEvent.

    Handles:
      - Issue create / update events (``type == "Issue"``)
      - Comment create events (``type == "Comment"``)
      - Project update events (``type == "Project"``)

    Args:
        payload: The raw JSON body from a Linear webhook POST.

    Returns:
        A NormalizedEvent with ``source="linear"``.
    """
    action = payload.get("action", "")
    data_type = payload.get("type", "unknown")
    data = payload.get("data", {})

    # Derive a meaningful event_type from the Linear object type
    event_type = _linear_type_to_event_type(data_type)

    # Extract repo/organization context from the team or organization
    team = data.get("team", {})
    organization = payload.get("organizationId", "")

    return NormalizedEvent(
        source="linear",
        event_type=event_type,
        action=action,
        repo_owner=organization,
        repo_name=team.get("key", ""),
        payload={
            "id": data.get("id", ""),
            "title": data.get("title", ""),
            "description": data.get("description", ""),
            "state": data.get("state", {}),
            "assignee": data.get("assignee", {}),
            "priority": data.get("priority", 0),
            "team_id": team.get("id", ""),
            "team_key": team.get("key", ""),
            "labels": data.get("labels", []),
            "url": data.get("url", ""),
            "creator_id": data.get("creatorId", ""),
            "data_type": data_type,
            "raw": payload,
        },
    )


def _linear_type_to_event_type(data_type: str) -> str:
    """Map Linear's ``type`` field to a normalized event type string."""
    mapping = {
        "Issue": "issue",
        "Comment": "comment",
        "Project": "project",
        "Cycle": "cycle",
        "IssueLabel": "label",
    }
    return mapping.get(data_type, data_type.lower())
