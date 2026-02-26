"""Server adapters for normalizing external webhook payloads."""

from runners.server.adapters.github import NormalizedEvent, parse_github_event

__all__ = ["NormalizedEvent", "parse_github_event"]
