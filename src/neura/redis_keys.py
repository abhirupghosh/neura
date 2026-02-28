"""Redis key pattern helpers for consistent key naming across the application."""

from __future__ import annotations


def session_key(session_id: str) -> str:
    """Key for agent session state."""
    return f"session:{session_id}"


def stream_key(session_id: str) -> str:
    """Key for SSE streaming pub/sub channel."""
    return f"stream:{session_id}"


def pr_lock_key(repo: str, pr_number: int) -> str:
    """Key for per-PR exclusive lock."""
    return f"pr_lock:{repo}:{pr_number}"


def dedup_key(event_type: str, source_id: str) -> str:
    """Key for event deduplication."""
    return f"dedup:{event_type}:{source_id}"


def mcp_health_key(server_name: str) -> str:
    """Key for MCP server health status."""
    return f"mcp:{server_name}:health"


def mcp_tools_key(server_name: str) -> str:
    """Key for cached MCP server tool list."""
    return f"mcp:{server_name}:tools"


def tool_loaded_key(session_id: str, tool_name: str) -> str:
    """Key tracking whether a tool is loaded in a session."""
    return f"tool:loaded:{session_id}:{tool_name}"


def tool_lru_key(session_id: str) -> str:
    """Key for per-session tool LRU ordering."""
    return f"tool:lru:{session_id}"


def throttle_key(scope: str, identifier: str) -> str:
    """Key for rate limiting / throttling."""
    return f"throttle:{scope}:{identifier}"


def tool_category_key(category: str) -> str:
    """Key for cached tools in a category."""
    return f"tool:category:{category}"


def token_usage_key(session_id: str) -> str:
    """Key for accumulated token usage per session."""
    return f"token:usage:{session_id}"


def memory_chat_key(chat_id: str) -> str:
    """Key for chat-scoped memory hash."""
    return f"memory:chat:{chat_id}"


def memory_user_key(user_id: str) -> str:
    """Key for user-scoped memory cache."""
    return f"memory:user:{user_id}"


def memory_repo_key(owner: str, repo: str) -> str:
    """Key for repo-scoped memory cache."""
    return f"memory:repo:{owner}/{repo}"


def browser_test_run_key(run_id: str) -> str:
    """Key for browser test run state."""
    return f"browser_test:run:{run_id}"


def browser_test_stream_key(run_id: str) -> str:
    """Key for browser test run SSE streaming channel."""
    return f"browser_test:stream:{run_id}"
