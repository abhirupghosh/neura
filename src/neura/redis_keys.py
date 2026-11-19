"""Redis key namespace management with optional prefix for agent isolation.

When REDIS_KEY_PREFIX is set (e.g., "agent-1"), all keys are prefixed:
    "session:abc" -> "agent-1:session:abc"

When REDIS_KEY_PREFIX is empty (production), keys are returned unchanged.
"""

from __future__ import annotations

from neura.config import get_settings


def _prefix(key: str) -> str:
    """Apply the agent slot prefix to a Redis key.

    When REDIS_KEY_PREFIX is set (e.g., "agent-1"), transforms:
        "session:abc" -> "agent-1:session:abc"

    When REDIS_KEY_PREFIX is empty (production), returns key unchanged.
    """
    prefix = get_settings().REDIS_KEY_PREFIX
    if prefix:
        return f"{prefix}:{key}"
    return key


def _prefix_pattern(pattern: str) -> str:
    """Apply prefix to a SCAN/KEYS glob pattern.

    When REDIS_KEY_PREFIX is set (e.g., "agent-1"), transforms:
        "session:*" -> "agent-1:session:*"

    When REDIS_KEY_PREFIX is empty (production), returns pattern unchanged.
    """
    prefix = get_settings().REDIS_KEY_PREFIX
    if prefix:
        return f"{prefix}:{pattern}"
    return pattern


def session_key(session_id: str) -> str:
    """Key for agent session state."""
    return _prefix(f"session:{session_id}")


def stream_key(session_id: str) -> str:
    """Key for SSE streaming pub/sub channel."""
    return _prefix(f"stream:{session_id}")


def pr_lock_key(repo: str, pr_number: int) -> str:
    """Key for per-PR exclusive lock."""
    return _prefix(f"pr_lock:{repo}:{pr_number}")


def dedup_key(event_type: str, source_id: str) -> str:
    """Key for event deduplication."""
    return _prefix(f"dedup:{event_type}:{source_id}")


def mcp_health_key(server_name: str) -> str:
    """Key for MCP server health status."""
    return _prefix(f"mcp:{server_name}:health")


def mcp_tools_key(server_name: str) -> str:
    """Key for cached MCP server tool list."""
    return _prefix(f"mcp:{server_name}:tools")


def tool_loaded_key(session_id: str, tool_name: str) -> str:
    """Key tracking whether a tool is loaded in a session."""
    return _prefix(f"tool:loaded:{session_id}:{tool_name}")


def tool_lru_key(session_id: str) -> str:
    """Key for per-session tool LRU ordering."""
    return _prefix(f"tool:lru:{session_id}")


def throttle_key(scope: str, identifier: str) -> str:
    """Key for rate limiting / throttling."""
    return _prefix(f"throttle:{scope}:{identifier}")


def tool_category_key(category: str) -> str:
    """Key for cached tools in a category."""
    return _prefix(f"tool:category:{category}")


def token_usage_key(session_id: str) -> str:
    """Key for accumulated token usage per session."""
    return _prefix(f"token:usage:{session_id}")


def memory_chat_key(chat_id: str) -> str:
    """Key for chat-scoped memory hash."""
    return _prefix(f"memory:chat:{chat_id}")


def memory_user_key(user_id: str) -> str:
    """Key for user-scoped memory cache."""
    return _prefix(f"memory:user:{user_id}")


def memory_repo_key(owner: str, repo: str) -> str:
    """Key for repo-scoped memory cache."""
    return _prefix(f"memory:repo:{owner}/{repo}")


def browser_test_run_key(run_id: str) -> str:
    """Key for browser test run state."""
    return _prefix(f"browser_test:run:{run_id}")


def browser_test_stream_key(run_id: str) -> str:
    """Key for browser test run SSE streaming channel."""
    return _prefix(f"browser_test:stream:{run_id}")


def agent_mailbox_key(agent_name: str) -> str:
    """Key for an agent's message queue."""
    return _prefix(f"agent:mailbox:{agent_name}")


def taskboard_task_key(task_id: str) -> str:
    """Key for a task on the shared task board."""
    return _prefix(f"taskboard:task:{task_id}")


def taskboard_agent_key(agent_name: str) -> str:
    """Key for the set of task IDs assigned to an agent."""
    return _prefix(f"taskboard:agent:{agent_name}")


def flow_run_key(flow_run_id: str) -> str:
    """Key for a flow run context."""
    return _prefix(f"flow:run:{flow_run_id}")


def queue_dedup_key(
    repo_full: str,
    pr_number: int | str,
    event_type: str,
    action: str,
) -> str:
    """Key for queue event deduplication."""
    return _prefix(f"dedup:{repo_full}:{pr_number}:{event_type}:{action}")


def queue_pr_lock_key(pr_key: str) -> str:
    """Key for per-PR exclusive lock in the queue manager."""
    return _prefix(f"prlock:{pr_key}")


def identity_oauth_state(state: str) -> str:
    """CSRF state for Slack/GitHub identity-link popups (TTL 10 min)."""
    return _prefix(f"identity:oauth:state:{state}")


def linear_oauth_state(state: str) -> str:
    """Key for Linear OAuth CSRF state token (TTL 10 min)."""
    return _prefix(f"linear:oauth:state:{state}")


def linear_oauth_confirm(code: str) -> str:
    """Key for Linear OAuth confirmation code (TTL 5 min)."""
    return _prefix(f"linear:oauth:confirm:{code}")


def linear_cache_channel(project_id: str) -> str:
    """Key for Linear cache update pub/sub channel."""
    return _prefix(f"linear:cache:{project_id}")


def github_app_install_token(installation_id: int) -> str:
    """Key for cached GitHub App installation access token (TTL 45 min)."""
    return _prefix(f"github:app:install_token:{installation_id}")


def repos_installation_list() -> str:
    """Key for the cached union of repos across every GitHub App installation.

    Used by the org-wide ``GET /api/repos`` endpoint (NEURA-620). TTL 5 min
    — short enough that a newly-installed repo surfaces within a coffee
    break, long enough that the page does not re-fetch on every reload.
    The ``v1`` suffix lets us bust the cache by bumping the version
    without touching Redis directly.
    """
    return _prefix("repos:installation_list:v1")


def github_app_manifest_state(state: str) -> str:
    """Key for GitHub App manifest CSRF state token (TTL 10 min)."""
    return _prefix(f"github:app:manifest:state:{state}")


def github_app_install_state(state: str) -> str:
    """Key for GitHub App install CSRF state token (TTL 10 min)."""
    return _prefix(f"github:app:install:state:{state}")


def github_user_oauth_state(state: str) -> str:
    """CSRF state + PKCE verifier for the GitHub App user-authorization popup (TTL 10 min)."""
    return _prefix(f"github:user:oauth:state:{state}")


def github_user_oauth_pending(token: str) -> str:
    """Encrypted, not-yet-bound GitHub user tokens awaiting ``/complete`` (TTL 10 min)."""
    return _prefix(f"github:user:oauth:pending:{token}")


def github_user_oauth_disconnected(user_id: str) -> str:
    """When the user last disconnected GitHub: pending connections minted earlier are refused."""
    return _prefix(f"github:user:oauth:disconnected:{user_id}")


def codex_token_refresh_response(user_id: str) -> str:
    """Key for Codex token refresh response (BLPOP with 10s timeout)."""
    return _prefix(f"codex:refresh:resp:{user_id}")
