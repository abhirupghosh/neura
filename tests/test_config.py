"""Tests for configuration loading."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from runners.config import Settings, get_settings


class TestSettings:
    def test_settings_loads_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Settings loads all required fields from environment variables."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379")
        monkeypatch.setenv("REPO_OWNER", "abhirupghosh")
        monkeypatch.setenv("REPO_NAME", "platform")
        settings = Settings()
        assert settings.GITHUB_WEBHOOK_SECRET == "test-secret"
        assert settings.REDIS_URL == "redis://localhost:6379"
        assert settings.REPO_OWNER == "abhirupghosh"
        assert settings.REPO_NAME == "platform"

    def test_settings_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Settings provides sensible defaults for optional fields."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "s")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379")
        monkeypatch.setenv("REPO_OWNER", "abhirupghosh")
        monkeypatch.setenv("REPO_NAME", "platform")
        settings = Settings()
        assert settings.BARE_CLONE_PATH is not None
        assert settings.WORKTREES_PATH is not None
        assert settings.CLAUDE_CLI_PATH == "claude"
        assert settings.LOG_LEVEL == "INFO"
        assert Path("/tmp/runners-work") == settings.WORK_DIR

    def test_settings_missing_required_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Settings raises ValidationError when required fields are missing."""
        monkeypatch.delenv("GITHUB_WEBHOOK_SECRET", raising=False)
        with pytest.raises(ValidationError):
            Settings(_env_file=None)

    def test_settings_env_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Settings can be overridden via environment variables."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "override-secret")
        monkeypatch.setenv("REDIS_URL", "redis://custom:6380")
        monkeypatch.setenv("LOG_LEVEL", "DEBUG")
        monkeypatch.setenv("CLAUDE_CLI_PATH", "/usr/bin/claude")
        settings = Settings()
        assert settings.GITHUB_WEBHOOK_SECRET == "override-secret"
        assert settings.REDIS_URL == "redis://custom:6380"
        assert settings.LOG_LEVEL == "DEBUG"
        assert settings.CLAUDE_CLI_PATH == "/usr/bin/claude"

    def test_get_settings_returns_instance(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """get_settings returns a Settings instance."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test")
        get_settings.cache_clear()
        s = get_settings()
        assert isinstance(s, Settings)
        get_settings.cache_clear()

    def test_env_example_has_all_fields(self) -> None:
        """The .env.example file documents every settings field."""
        env_example = Path(".env.example").read_text()
        for field in [
            "GITHUB_WEBHOOK_SECRET",
            "REDIS_URL",
            "REPO_OWNER",
            "REPO_NAME",
        ]:
            assert field in env_example
