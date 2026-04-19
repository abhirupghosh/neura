"""Tests for configuration loading."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from neura.config import Settings, get_settings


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
        # Clear stale .env file interference for path defaults
        monkeypatch.setenv("WORK_DIR", "/tmp/neura-work")
        monkeypatch.setenv("BARE_CLONE_PATH", "/tmp/neura-work/bare")
        monkeypatch.setenv("WORKTREES_PATH", "/tmp/neura-work/worktrees")
        settings = Settings()
        assert settings.BARE_CLONE_PATH is not None
        assert settings.WORKTREES_PATH is not None
        assert settings.CLAUDE_CLI_PATH == "claude"
        assert settings.LOG_LEVEL == "INFO"
        assert Path("/tmp/neura-work") == settings.WORK_DIR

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
            "MYSQL_HOST",
            "LINEAR_API_KEY",
            "SENTRY_DSN",
        ]:
            assert field in env_example

    def test_mysql_settings_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """MySQL settings have sensible defaults."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        for var in (
            "DATABASE_URL",
            "MYSQL_URL",
            "MYSQL_HOST",
            "MYSQL_PORT",
            "MYSQL_USER",
            "MYSQL_PASSWORD",
            "MYSQL_DATABASE",
        ):
            monkeypatch.delenv(var, raising=False)
        settings = Settings(_env_file=None)
        assert settings.MYSQL_HOST == "localhost"
        assert settings.MYSQL_PORT == 3306
        assert settings.MYSQL_USER == "neura"
        assert settings.MYSQL_PASSWORD == ""
        assert settings.MYSQL_DATABASE == "neura"

    def test_mysql_settings_env_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """MySQL settings can be overridden via environment variables."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("MYSQL_URL", raising=False)
        monkeypatch.setenv("MYSQL_HOST", "db.example.com")
        monkeypatch.setenv("MYSQL_PORT", "3307")
        monkeypatch.setenv("MYSQL_USER", "app_user")
        monkeypatch.setenv("MYSQL_PASSWORD", "secret-pass")
        monkeypatch.setenv("MYSQL_DATABASE", "production")
        settings = Settings(_env_file=None)
        assert settings.MYSQL_HOST == "db.example.com"
        assert settings.MYSQL_PORT == 3307
        assert settings.MYSQL_USER == "app_user"
        assert settings.MYSQL_PASSWORD == "secret-pass"
        assert settings.MYSQL_DATABASE == "production"

    def test_linear_settings_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Linear settings default to empty strings."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("LINEAR_API_KEY", raising=False)
        monkeypatch.delenv("LINEAR_TEAM_ID", raising=False)
        monkeypatch.delenv("LINEAR_WEBHOOK_SECRET", raising=False)
        settings = Settings(_env_file=None)
        assert settings.LINEAR_API_KEY == ""
        assert settings.LINEAR_TEAM_ID == ""
        assert settings.LINEAR_WEBHOOK_SECRET == ""

    def test_sentry_settings_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Sentry settings default to empty strings."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("SENTRY_DSN", raising=False)
        monkeypatch.delenv("SENTRY_ORG", raising=False)
        monkeypatch.delenv("SENTRY_AUTH_TOKEN", raising=False)
        settings = Settings(_env_file=None)
        assert settings.SENTRY_DSN == ""
        assert settings.SENTRY_ORG == ""
        assert settings.SENTRY_AUTH_TOKEN == ""

    def test_openrouter_settings_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """OpenRouter settings have sensible defaults."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
        monkeypatch.delenv("DEFAULT_AGENT_MODEL", raising=False)
        settings = Settings(_env_file=None)
        assert settings.OPENROUTER_API_KEY == ""
        assert settings.DEFAULT_AGENT_MODEL == "minimax/minimax-m2.5"

    def test_openrouter_model_env_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """OpenRouter default model can be overridden."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DEFAULT_AGENT_MODEL", "x-ai/grok-4.1-fast")
        settings = Settings()
        assert settings.DEFAULT_AGENT_MODEL == "x-ai/grok-4.1-fast"

    def test_database_url_parsing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DATABASE_URL is decomposed into individual MYSQL_* fields."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DATABASE_URL", "mysql://admin:s3cret@db.example.com:3307/prod_db")
        settings = Settings(_env_file=None)
        assert settings.MYSQL_HOST == "db.example.com"
        assert settings.MYSQL_PORT == 3307
        assert settings.MYSQL_USER == "admin"
        assert settings.MYSQL_PASSWORD == "s3cret"
        assert settings.MYSQL_DATABASE == "prod_db"

    def test_mysql_url_alias(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """MYSQL_URL (Railway's name) works the same as DATABASE_URL."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("MYSQL_URL", "mysql://railuser:railpass@railway.host:5432/railway")
        settings = Settings(_env_file=None)
        assert settings.MYSQL_HOST == "railway.host"
        assert settings.MYSQL_PORT == 5432
        assert settings.MYSQL_USER == "railuser"
        assert settings.MYSQL_PASSWORD == "railpass"
        assert settings.MYSQL_DATABASE == "railway"

    def test_database_url_overrides_individual_fields(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """DATABASE_URL takes full precedence over individual MYSQL_* fields."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DATABASE_URL", "mysql://urluser:urlpass@urlhost:3307/urldb")
        monkeypatch.setenv("MYSQL_PASSWORD", "explicit-pass")
        settings = Settings(_env_file=None)
        # DATABASE_URL wins — this is the standard Railway/Heroku pattern
        assert settings.MYSQL_PASSWORD == "urlpass"
        assert settings.MYSQL_HOST == "urlhost"
        assert settings.MYSQL_USER == "urluser"

    def test_database_url_sqlalchemy_property(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """database_url_sqlalchemy property builds a valid pymysql URL."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("MYSQL_URL", raising=False)
        monkeypatch.setenv("MYSQL_HOST", "myhost")
        monkeypatch.setenv("MYSQL_PORT", "3306")
        monkeypatch.setenv("MYSQL_USER", "myuser")
        monkeypatch.setenv("MYSQL_PASSWORD", "mypass")
        monkeypatch.setenv("MYSQL_DATABASE", "mydb")
        settings = Settings(_env_file=None)
        assert settings.database_url_sqlalchemy == "mysql+pymysql://myuser:mypass@myhost:3306/mydb"

    def test_database_url_sqlalchemy_encodes_special_chars(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """database_url_sqlalchemy percent-encodes special characters in credentials."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("MYSQL_URL", raising=False)
        monkeypatch.setenv("MYSQL_HOST", "host")
        monkeypatch.setenv("MYSQL_PORT", "3306")
        monkeypatch.setenv("MYSQL_USER", "user@corp")
        monkeypatch.setenv("MYSQL_PASSWORD", "p@ss:w/rd")
        monkeypatch.setenv("MYSQL_DATABASE", "my/db")
        settings = Settings(_env_file=None)
        assert "user%40corp" in settings.database_url_sqlalchemy
        assert "p%40ss%3Aw%2Frd" in settings.database_url_sqlalchemy
        assert "my%2Fdb" in settings.database_url_sqlalchemy
