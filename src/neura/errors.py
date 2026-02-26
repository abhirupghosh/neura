"""Centralized error hierarchy for the Neura platform."""
from __future__ import annotations


class NeuraError(Exception):
    """Base exception for all Neura errors."""

    def __init__(self, message: str, *, code: str = "", details: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


class AgentError(NeuraError):
    """Error from agent execution."""


class ProviderError(NeuraError):
    """Error from a coding agent provider."""


class MCPError(NeuraError):
    """Error from MCP server communication."""


class WorktreeError(NeuraError):
    """Error from git worktree operations."""


class ConfigError(NeuraError):
    """Error from configuration loading or validation."""
