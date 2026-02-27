"""Server adapters for normalizing external webhook payloads."""

from neura.server.adapters.github import NormalizedEvent, parse_github_event
from neura.server.adapters.linear import parse_linear_webhook
from neura.server.adapters.slack import parse_slack_event

__all__ = [
    "NormalizedEvent",
    "parse_github_event",
    "parse_linear_webhook",
    "parse_slack_event",
]
