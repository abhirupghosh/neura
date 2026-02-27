"""Tests for bootstrap AppContext memory_store field (NEURA-303)."""

from __future__ import annotations

import pytest

from neura.agents.registry import AgentRegistry
from neura.bootstrap import AppContext, create_app_context
from neura.config import Settings


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test-token")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", "test-signing-secret")
    return Settings()


@pytest.fixture(autouse=True)
def _reset_registry():
    AgentRegistry.reset()
    yield
    AgentRegistry.reset()


class TestAppContextMemoryStore:
    def test_memory_store_defaults_to_none(
        self,
        settings: Settings,
    ) -> None:
        ctx = create_app_context(settings)
        assert ctx.memory_store is None

    def test_memory_store_field_exists(self) -> None:
        """AppContext has a memory_store field."""
        fields = {f.name for f in AppContext.__dataclass_fields__.values()}
        assert "memory_store" in fields
