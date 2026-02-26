"""Server adapters for normalizing external webhook payloads."""

from neura.server.adapters.github import NormalizedEvent, parse_github_event

__all__ = ["NormalizedEvent", "parse_github_event"]
