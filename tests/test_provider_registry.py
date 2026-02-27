"""Tests for provider registry and selection (NEURA-280)."""

from __future__ import annotations

import pytest

from neura.agents.providers.base import CodingTask
from neura.agents.providers.claude_sdk_provider import ClaudeSDKProvider
from neura.agents.providers.codex_provider import CodexProvider
from neura.agents.providers.cursor_provider import CursorProvider
from neura.agents.providers.registry import (
    DEFAULT_PROVIDER,
    PROVIDER_CLASSES,
    get_provider,
    select_provider_for_task,
)


class TestProviderClasses:
    def test_has_claude_sdk(self) -> None:
        assert "claude-sdk" in PROVIDER_CLASSES

    def test_has_codex(self) -> None:
        assert "codex" in PROVIDER_CLASSES

    def test_has_cursor(self) -> None:
        assert "cursor" in PROVIDER_CLASSES

    def test_default_is_claude_sdk(self) -> None:
        assert DEFAULT_PROVIDER == "claude-sdk"


class TestGetProvider:
    def test_get_claude_sdk(self) -> None:
        provider = get_provider("claude-sdk")
        assert isinstance(provider, ClaudeSDKProvider)

    def test_get_codex(self) -> None:
        provider = get_provider("codex")
        assert isinstance(provider, CodexProvider)

    def test_get_cursor(self) -> None:
        provider = get_provider("cursor")
        assert isinstance(provider, CursorProvider)

    def test_default_returns_claude_sdk(self) -> None:
        provider = get_provider()
        assert isinstance(provider, ClaudeSDKProvider)

    def test_raises_for_unknown(self) -> None:
        with pytest.raises(ValueError, match="Unknown provider"):
            get_provider("nonexistent")


class TestSelectProviderForTask:
    def test_provider_hint_takes_priority(self) -> None:
        task = CodingTask(task_id="t-1", title="Test", provider_hint="codex")
        result = select_provider_for_task(
            task,
            repo_default="claude-sdk",
            global_default="claude-sdk",
        )
        assert result == "codex"

    def test_repo_default_when_no_hint(self) -> None:
        task = CodingTask(task_id="t-1", title="Test")
        result = select_provider_for_task(task, repo_default="codex")
        assert result == "codex"

    def test_global_default_when_no_hint_or_repo(self) -> None:
        task = CodingTask(task_id="t-1", title="Test")
        result = select_provider_for_task(task, global_default="codex")
        assert result == "codex"

    def test_falls_back_to_default(self) -> None:
        task = CodingTask(task_id="t-1", title="Test")
        result = select_provider_for_task(task)
        assert result == DEFAULT_PROVIDER

    def test_invalid_hint_ignored(self) -> None:
        task = CodingTask(task_id="t-1", title="Test", provider_hint="nonexistent")
        result = select_provider_for_task(task)
        assert result == DEFAULT_PROVIDER

    def test_invalid_repo_default_ignored(self) -> None:
        task = CodingTask(task_id="t-1", title="Test")
        result = select_provider_for_task(task, repo_default="nonexistent")
        assert result == DEFAULT_PROVIDER
