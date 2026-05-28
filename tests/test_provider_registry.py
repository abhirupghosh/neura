"""Tests for provider registry and selection (NEURA-280)."""

from __future__ import annotations

import pytest

from neura.agents.providers.base import CodingTask
from neura.agents.providers.browser_test_provider import BrowserTestProvider
from neura.agents.providers.cursor_provider import CursorProvider
from neura.agents.providers.registry import (
    DEFAULT_PROVIDER,
    PROVIDER_CLASSES,
    get_provider,
    select_provider_for_task,
)


class TestProviderClasses:
    def test_has_cursor(self) -> None:
        assert "cursor" in PROVIDER_CLASSES

    def test_has_browser_test(self) -> None:
        assert "browser-test" in PROVIDER_CLASSES

    def test_default_is_browser_test(self) -> None:
        assert DEFAULT_PROVIDER == "browser-test"


class TestGetProvider:
    def test_get_cursor(self) -> None:
        provider = get_provider("cursor")
        assert isinstance(provider, CursorProvider)

    def test_default_returns_browser_test(self) -> None:
        provider = get_provider()
        assert isinstance(provider, BrowserTestProvider)

    def test_raises_for_unknown(self) -> None:
        with pytest.raises(ValueError, match="Unknown provider"):
            get_provider("nonexistent")


class TestSelectProviderForTask:
    def test_provider_hint_takes_priority(self) -> None:
        task = CodingTask(task_id="t-1", title="Test", provider_hint="cursor")
        result = select_provider_for_task(
            task,
            repo_default="browser-test",
            global_default="browser-test",
        )
        assert result == "cursor"

    def test_repo_default_when_no_hint(self) -> None:
        task = CodingTask(task_id="t-1", title="Test")
        result = select_provider_for_task(task, repo_default="cursor")
        assert result == "cursor"

    def test_global_default_when_no_hint_or_repo(self) -> None:
        task = CodingTask(task_id="t-1", title="Test")
        result = select_provider_for_task(task, global_default="cursor")
        assert result == "cursor"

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
