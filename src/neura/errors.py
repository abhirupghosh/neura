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


class ToolNotFoundError(NeuraError):
    """Requested tool does not exist in the registry."""


class ToolBudgetExceededError(NeuraError):
    """Loading a tool would exceed the session token budget."""


class ToolExecutionError(NeuraError):
    """Error during tool execution."""


class SessionNotFoundError(NeuraError):
    """Referenced session does not exist."""


class BrowserTestError(NeuraError):
    """Error from browser testing operations."""


class CredentialDecryptionError(NeuraError):
    """Failed to decrypt stored credentials."""


class CodexAuthError(NeuraError):
    """Error from Codex/ChatGPT authentication."""


class CodexTokenRefreshTimeoutError(NeuraError):
    """Token refresh request timed out waiting for the client."""
