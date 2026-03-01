"""Provider registry and selection logic."""

from __future__ import annotations

from neura.agents.providers.base import CodingAgentProvider, CodingTask
from neura.agents.providers.browser_test_provider import BrowserTestProvider
from neura.agents.providers.claude_sdk_provider import ClaudeSDKProvider
from neura.agents.providers.codex_provider import CodexProvider
from neura.agents.providers.cursor_provider import CursorProvider

# Provider class mapping
PROVIDER_CLASSES: dict[str, type[CodingAgentProvider]] = {
    "claude-sdk": ClaudeSDKProvider,
    "codex": CodexProvider,
    "cursor": CursorProvider,
    "browser-test": BrowserTestProvider,
}

# Default provider if none specified
DEFAULT_PROVIDER = "claude-sdk"


def get_provider(name: str | None = None, **kwargs: object) -> CodingAgentProvider:
    """Get a provider instance by name.

    Args:
        name: Provider name. Uses DEFAULT_PROVIDER if None.
        **kwargs: Provider-specific constructor arguments.
    """
    name = name or DEFAULT_PROVIDER
    cls = PROVIDER_CLASSES.get(name)
    if cls is None:
        raise ValueError(f"Unknown provider: {name}")
    return cls(**kwargs)


def select_provider_for_task(
    task: CodingTask,
    repo_default: str | None = None,
    global_default: str | None = None,
) -> str:
    """Select the best provider for a task.

    Priority: task.provider_hint > repo config > global default > DEFAULT_PROVIDER
    """
    if task.provider_hint and task.provider_hint in PROVIDER_CLASSES:
        return task.provider_hint
    if repo_default and repo_default in PROVIDER_CLASSES:
        return repo_default
    if global_default and global_default in PROVIDER_CLASSES:
        return global_default
    return DEFAULT_PROVIDER
