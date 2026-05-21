"""Server adapters for normalizing external webhook payloads."""

from neura.server.adapters.github import NormalizedEvent, parse_github_event
from neura.server.adapters.linear import parse_linear_webhook
from neura.server.adapters.notion import parse_notion_page
from neura.server.adapters.slack import parse_slack_event
from neura.server.adapters.teams import parse_teams_notification

__all__ = [
    "NormalizedEvent",
    "parse_github_event",
    "parse_linear_webhook",
    "parse_notion_page",
    "parse_slack_event",
    "parse_teams_notification",
]
