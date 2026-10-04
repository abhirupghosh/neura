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

    def test_workbench_presign_cap_defaults_to_100mb(self) -> None:
        settings = Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="s")
        assert settings.AGENT_WORKBENCH_MAX_UPLOAD_BYTES == 25 * 1024 * 1024
        assert settings.AGENT_WORKBENCH_MAX_PRESIGN_BYTES == 100 * 1024 * 1024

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
            "POSTGRES_HOST",
            "DATABASE_DIALECT",
            "SENTRY_DSN",
        ]:
            assert field in env_example

    def test_postgres_database_dialect_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Postgres is the default and only app database dialect."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("DATABASE_DIALECT", raising=False)
        settings = Settings(_env_file=None)
        assert settings.database_dialect == "postgres"

    def test_linear_settings_removed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Linear settings were removed in Phase D (GitHub Issues cutover)."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        settings = Settings(_env_file=None)
        assert "LINEAR_API_KEY" not in Settings.model_fields
        assert "LINEAR_WEBHOOK_SECRET" not in Settings.model_fields
        assert "CODING_AGENT_LINEAR_USER_ID" not in Settings.model_fields
        assert not hasattr(settings, "LINEAR_API_KEY")

    def test_neura_memory_query_defaults_on(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Knowledge reads default on and point at the tailnet host."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("NEURA_SLACK_AUTOMATION_CONTROL_ENABLED", raising=False)
        monkeypatch.delenv("NEURA_SLACK_SOURCE_REFRESH_ENABLED", raising=False)
        monkeypatch.delenv("NEURA_SLACK_REVIEW_CONTROL_ENABLED", raising=False)
        monkeypatch.delenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", raising=False)
        monkeypatch.delenv("NEURA_SCHEDULE_ADOPTION_ENABLED", raising=False)
        monkeypatch.delenv("NEURA_SCHEDULE_HANDOFF_ENABLED", raising=False)
        monkeypatch.delenv("NEURA_MEMORY_QUERY_ENABLED", raising=False)
        monkeypatch.delenv("NEURA_MEMORY_CREDENTIALS_ENABLED", raising=False)
        monkeypatch.delenv("NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY", raising=False)
        monkeypatch.delenv("NEURA_MEMORY_MCP_SERVER_NAME", raising=False)
        monkeypatch.delenv("NEURA_MEMORY_MCP_TOOL_NAME", raising=False)
        monkeypatch.delenv("NEURA_MEMORY_MCP_URL", raising=False)
        monkeypatch.delenv("NEURA_MEMORY_MCP_TOKEN_URL", raising=False)
        monkeypatch.delenv("COMPANY_AGENT_BASE_URL", raising=False)
        monkeypatch.delenv("COMPANY_AGENT_API_KEY", raising=False)
        monkeypatch.delenv("COMPANY_KNOWLEDGE_LOOP_TOKEN_HASH", raising=False)
        settings = Settings(_env_file=None)
        assert settings.NEURA_SLACK_AUTOMATION_CONTROL_ENABLED is False
        assert settings.NEURA_SLACK_SOURCE_REFRESH_ENABLED is False
        assert settings.NEURA_SLACK_REVIEW_CONTROL_ENABLED is False
        assert settings.NEURA_SCHEDULE_RECONCILIATION_ENABLED is False
        assert settings.NEURA_SCHEDULE_ADOPTION_ENABLED is False
        assert settings.NEURA_SCHEDULE_HANDOFF_ENABLED is False
        assert settings.NEURA_MEMORY_QUERY_ENABLED is True
        assert settings.NEURA_MEMORY_CREDENTIALS_ENABLED is False
        assert settings.NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY == ""
        assert settings.NEURA_MEMORY_MCP_SERVER_NAME == "neura-memory"
        assert settings.NEURA_MEMORY_MCP_TOOL_NAME == ""
        assert settings.NEURA_MEMORY_MCP_URL == ""
        assert settings.NEURA_MEMORY_MCP_TOKEN_URL == ""
        assert settings.COMPANY_AGENT_BASE_URL == "https://brain.neura.abhirupghosh.com"
        assert settings.COMPANY_AGENT_API_KEY == ""
        assert settings.COMPANY_KNOWLEDGE_LOOP_TOKEN_HASH == ""

    def test_notion_token_uses_canonical_env_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Notion uses NOTION_TOKEN as the canonical environment variable."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("NOTION_TOKEN", "ntn_test")
        monkeypatch.delenv("NOTION_TOKEN_ENCRYPTION_KEY", raising=False)
        monkeypatch.setenv("NOTION_API_KEY", "legacy")
        monkeypatch.delenv("LINEAR_WEBHOOK_SECRET", raising=False)
        settings = Settings(_env_file=None)
        assert settings.NOTION_TOKEN == "ntn_test"
        assert settings.NOTION_TOKEN_ENCRYPTION_KEY == ""
        assert "NOTION_API_KEY" not in Settings.model_fields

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

    def test_langfuse_settings_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Langfuse defaults are disabled until credentials and a host are configured."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        for var in (
            "LANGFUSE_ENABLED",
            "LANGFUSE_PUBLIC_KEY",
            "LANGFUSE_SECRET_KEY",
            "LANGFUSE_HOST",
            "LANGFUSE_BASE_URL",
            "LANGFUSE_TRACING_ENVIRONMENT",
            "LANGFUSE_RELEASE",
            "LANGFUSE_SAMPLE_RATE",
            "LANGFUSE_TIMEOUT_SECONDS",
        ):
            monkeypatch.delenv(var, raising=False)
        settings = Settings(_env_file=None)
        assert settings.LANGFUSE_ENABLED is True
        assert settings.LANGFUSE_PUBLIC_KEY == ""
        assert settings.LANGFUSE_SECRET_KEY == ""
        assert settings.langfuse_base_url == ""
        assert settings.LANGFUSE_TRACING_ENVIRONMENT == "development"
        assert settings.LANGFUSE_SAMPLE_RATE == 1.0
        assert settings.langfuse_configured is False

    def test_langfuse_settings_configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Langfuse is configured when keys and host are present."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
        monkeypatch.setenv("LANGFUSE_BASE_URL", "https://langfuse.neura.internal")
        monkeypatch.setenv("LANGFUSE_TRACING_ENVIRONMENT", "production")
        monkeypatch.setenv("LANGFUSE_RELEASE", "abc123")
        settings = Settings(_env_file=None)
        assert settings.langfuse_base_url == "https://langfuse.neura.internal"
        assert settings.LANGFUSE_TRACING_ENVIRONMENT == "production"
        assert settings.LANGFUSE_RELEASE == "abc123"
        assert settings.langfuse_configured is True

    def test_langfuse_host_fallback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """LANGFUSE_HOST remains accepted as a compatibility alias."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("LANGFUSE_BASE_URL", raising=False)
        monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
        monkeypatch.setenv("LANGFUSE_HOST", "https://langfuse.example.com")
        settings = Settings(_env_file=None)
        assert settings.langfuse_base_url == "https://langfuse.example.com"
        assert settings.langfuse_configured is True

    def test_langfuse_disabled_overrides_credentials(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """LANGFUSE_ENABLED=false prevents runtime initialization."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("LANGFUSE_ENABLED", "false")
        monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
        monkeypatch.setenv("LANGFUSE_HOST", "https://langfuse.example.com")
        settings = Settings(_env_file=None)
        assert settings.langfuse_configured is False

    def test_gateway_model_settings_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Background LLM work defaults to GPT-6 Luna on the Vercel AI Gateway."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        for key in (
            "AI_GATEWAY_API_KEY",
            "AI_GATEWAY_ZERO_DATA_RETENTION",
            "CHAT_TITLE_MODEL",
            "TODO_CAPTURE_MODEL",
            "SALES_EXTRACT_MODEL",
        ):
            monkeypatch.delenv(key, raising=False)
        settings = Settings(_env_file=None)
        assert settings.AI_GATEWAY_API_KEY == ""
        assert settings.AI_GATEWAY_ZERO_DATA_RETENTION is False
        assert settings.chat_title_model == "openai/gpt-6-luna"
        assert settings.TODO_CAPTURE_MODEL == "openai/gpt-6-luna"
        assert settings.SALES_EXTRACT_MODEL == "openai/gpt-6-luna"

    def test_openrouter_settings_are_gone(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """OpenRouter keys are no longer settings; a stale env value is ignored."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-stale")
        monkeypatch.setenv("DEFAULT_AGENT_MODEL", "minimax/minimax-m2.5")
        settings = Settings(_env_file=None)
        assert not hasattr(settings, "OPENROUTER_API_KEY")
        assert not hasattr(settings, "DEFAULT_AGENT_MODEL")
        assert not hasattr(settings, "SALES_KIMI_MODEL")

    def test_mysql_database_url_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DATABASE_URL no longer accepts MySQL schemes."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DATABASE_URL", "mysql://admin:s3cret@db.example.com:3307/prod_db")
        with pytest.raises(ValidationError, match="Postgres URL scheme"):
            Settings(_env_file=None)

    def test_database_url_overrides_individual_fields(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """DATABASE_URL takes full precedence over individual POSTGRES_* fields."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DATABASE_URL", "postgresql://urluser:urlpass@urlhost:5433/urldb")
        monkeypatch.setenv("POSTGRES_PASSWORD", "explicit-pass")
        settings = Settings(_env_file=None)
        # DATABASE_URL wins — this is the standard Railway/Heroku pattern
        assert settings.POSTGRES_PASSWORD == "urlpass"
        assert settings.POSTGRES_HOST == "urlhost"
        assert settings.POSTGRES_USER == "urluser"

    def test_database_url_sqlalchemy_property(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """database_url_sqlalchemy property builds a valid asyncpg URL."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("POSTGRES_HOST", "pghost")
        monkeypatch.setenv("POSTGRES_PORT", "5432")
        monkeypatch.setenv("POSTGRES_USER", "pguser")
        monkeypatch.setenv("POSTGRES_PASSWORD", "pgpass")
        monkeypatch.setenv("POSTGRES_DATABASE", "pgdb")
        settings = Settings(_env_file=None)
        assert (
            settings.database_url_sqlalchemy
            == "postgresql+asyncpg://pguser:pgpass@pghost:5432/pgdb"
        )

    def test_database_url_sqlalchemy_encodes_special_chars(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """database_url_sqlalchemy percent-encodes special characters in credentials."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("POSTGRES_HOST", "host")
        monkeypatch.setenv("POSTGRES_PORT", "5432")
        monkeypatch.setenv("POSTGRES_USER", "user@corp")
        monkeypatch.setenv("POSTGRES_PASSWORD", "p@ss:w/rd")
        monkeypatch.setenv("POSTGRES_DATABASE", "my/db")
        settings = Settings(_env_file=None)
        assert "user%40corp" in settings.database_url_sqlalchemy
        assert "p%40ss%3Aw%2Frd" in settings.database_url_sqlalchemy
        assert "my%2Fdb" in settings.database_url_sqlalchemy


class TestPostgresSettings:
    """Phase 0a — Postgres dialect support; see docs/designs/neura-postgres-cutover.md."""

    def test_postgres_settings_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Postgres settings have sensible defaults (port 5432, user/db 'neura')."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        for var in (
            "DATABASE_URL",
            "POSTGRES_HOST",
            "POSTGRES_PORT",
            "POSTGRES_USER",
            "POSTGRES_PASSWORD",
            "POSTGRES_DATABASE",
        ):
            monkeypatch.delenv(var, raising=False)
        settings = Settings(_env_file=None)
        assert settings.POSTGRES_HOST == "localhost"
        assert settings.POSTGRES_PORT == 5432
        assert settings.POSTGRES_USER == "neura"
        assert settings.POSTGRES_PASSWORD == ""
        assert settings.POSTGRES_DATABASE == "neura"

    def test_postgres_settings_env_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Postgres settings can be overridden via individual env vars."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("POSTGRES_HOST", "pg.example.com")
        monkeypatch.setenv("POSTGRES_PORT", "5433")
        monkeypatch.setenv("POSTGRES_USER", "pg_user")
        monkeypatch.setenv("POSTGRES_PASSWORD", "pg-secret")
        monkeypatch.setenv("POSTGRES_DATABASE", "pg_prod")
        settings = Settings(_env_file=None)
        assert settings.POSTGRES_HOST == "pg.example.com"
        assert settings.POSTGRES_PORT == 5433
        assert settings.POSTGRES_USER == "pg_user"
        assert settings.POSTGRES_PASSWORD == "pg-secret"
        assert settings.POSTGRES_DATABASE == "pg_prod"

    def test_postgres_database_url_parsing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A postgresql+asyncpg DATABASE_URL populates POSTGRES_* fields."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv(
            "DATABASE_URL",
            "postgresql+asyncpg://pg_user:pg_pass@pg.host:5433/pg_db",
        )
        settings = Settings(_env_file=None)
        assert settings.POSTGRES_HOST == "pg.host"
        assert settings.POSTGRES_PORT == 5433
        assert settings.POSTGRES_USER == "pg_user"
        assert settings.POSTGRES_PASSWORD == "pg_pass"
        assert settings.POSTGRES_DATABASE == "pg_db"

    def test_bare_postgresql_scheme_parses_to_postgres(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both `postgresql://` and `postgres://` are recognised as Postgres URLs."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DATABASE_URL", "postgres://u:p@h:5432/d")
        settings = Settings(_env_file=None)
        assert settings.database_dialect == "postgres"
        assert settings.POSTGRES_HOST == "h"
        assert settings.POSTGRES_USER == "u"

    def test_database_dialect_default_is_postgres(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """With no URL and no explicit dialect, the active dialect is Postgres."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        for var in ("DATABASE_URL", "DATABASE_DIALECT"):
            monkeypatch.delenv(var, raising=False)
        settings = Settings(_env_file=None)
        assert settings.database_dialect == "postgres"

    def test_database_dialect_rejects_mysql_url(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A `mysql://` URL is rejected."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DATABASE_URL", "mysql://u:p@h:3306/d")
        monkeypatch.delenv("DATABASE_DIALECT", raising=False)
        with pytest.raises(ValidationError, match="Postgres URL scheme"):
            Settings(_env_file=None)

    def test_database_dialect_inferred_from_postgres_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A `postgresql+asyncpg://` URL resolves dialect to 'postgres'."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h:5432/d")
        monkeypatch.delenv("DATABASE_DIALECT", raising=False)
        settings = Settings(_env_file=None)
        assert settings.database_dialect == "postgres"

    def test_database_dialect_explicit_override_wins(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """`DATABASE_DIALECT=postgres` is accepted with a Postgres URL."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h:5432/d")
        monkeypatch.setenv("DATABASE_DIALECT", "postgres")
        settings = Settings(_env_file=None)
        assert settings.database_dialect == "postgres"

    def test_database_dialect_rejects_mysql_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """`DATABASE_DIALECT=mysql` is rejected."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("DATABASE_DIALECT", "mysql")
        with pytest.raises(ValidationError, match="DATABASE_DIALECT"):
            Settings(_env_file=None)

    def test_database_url_sqlalchemy_for_postgres(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """For Postgres, database_url_sqlalchemy returns the async asyncpg URL."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://pg:pass@pghost:5432/pgdb")
        settings = Settings(_env_file=None)
        assert settings.database_url_sqlalchemy == "postgresql+asyncpg://pg:pass@pghost:5432/pgdb"

    def test_database_url_postgres_async_encodes_special_chars(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """database_url_postgres_async percent-encodes credentials."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("POSTGRES_HOST", "host")
        monkeypatch.setenv("POSTGRES_PORT", "5432")
        monkeypatch.setenv("POSTGRES_USER", "user@corp")
        monkeypatch.setenv("POSTGRES_PASSWORD", "p@ss:w/rd")
        monkeypatch.setenv("POSTGRES_DATABASE", "my/db")
        settings = Settings(_env_file=None)
        url = settings.database_url_postgres_async
        assert url.startswith("postgresql+asyncpg://")
        assert "user%40corp" in url
        assert "p%40ss%3Aw%2Frd" in url
        assert "my%2Fdb" in url


class TestPostgresSslMode:
    """Resolution rules for ``Settings.postgres_ssl_mode``."""

    def _clean_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        for var in (
            "DATABASE_URL",
            "DATABASE_DIALECT",
            "POSTGRES_SSL",
            "POSTGRES_HOST",
        ):
            monkeypatch.delenv(var, raising=False)

    def test_explicit_postgres_ssl_env_wins(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``POSTGRES_SSL`` env value is returned as-is."""
        self._clean_env(monkeypatch)
        monkeypatch.setenv("POSTGRES_SSL", "verify-full")
        monkeypatch.setenv("POSTGRES_HOST", "neura.railway.app")
        settings = Settings(_env_file=None)
        assert settings.postgres_ssl_mode == "verify-full"

    def test_query_string_ssl_param(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``?ssl=require`` in the URL falls through to the resolved mode."""
        self._clean_env(monkeypatch)
        monkeypatch.setenv(
            "DATABASE_URL", "postgresql+asyncpg://u:p@db.railway.app:5432/d?ssl=require"
        )
        settings = Settings(_env_file=None)
        assert settings.postgres_ssl_mode == "require"

    def test_query_string_sslmode_param(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``?sslmode=verify-ca`` (libpq style) is honoured."""
        self._clean_env(monkeypatch)
        monkeypatch.setenv(
            "DATABASE_URL",
            "postgresql+asyncpg://u:p@db.railway.app:5432/d?sslmode=verify-ca",
        )
        settings = Settings(_env_file=None)
        assert settings.postgres_ssl_mode == "verify-ca"

    def test_auto_require_for_remote_host(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Non-localhost POSTGRES_HOST defaults to ``"require"``."""
        self._clean_env(monkeypatch)
        monkeypatch.setenv("POSTGRES_HOST", "containers-us-west-1.railway.app")
        settings = Settings(_env_file=None)
        assert settings.postgres_ssl_mode == "require"

    def test_auto_none_for_localhost(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Localhost gets no SSL by default — local docker doesn't run TLS."""
        self._clean_env(monkeypatch)
        monkeypatch.setenv("POSTGRES_HOST", "localhost")
        settings = Settings(_env_file=None)
        assert settings.postgres_ssl_mode is None

    def test_auto_none_for_127001(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._clean_env(monkeypatch)
        monkeypatch.setenv("POSTGRES_HOST", "127.0.0.1")
        settings = Settings(_env_file=None)
        assert settings.postgres_ssl_mode is None

    def test_explicit_postgres_ssl_overrides_url_query(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Explicit env wins even when URL also carries ``?ssl=``."""
        self._clean_env(monkeypatch)
        monkeypatch.setenv("POSTGRES_SSL", "disable")
        monkeypatch.setenv(
            "DATABASE_URL", "postgresql+asyncpg://u:p@db.railway.app:5432/d?ssl=require"
        )
        settings = Settings(_env_file=None)
        assert settings.postgres_ssl_mode == "disable"

    def test_invalid_postgres_ssl_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """An unrecognised ``POSTGRES_SSL`` value raises ``ValueError`` on access."""
        self._clean_env(monkeypatch)
        monkeypatch.setenv("POSTGRES_SSL", "not-a-valid-mode")
        settings = Settings(_env_file=None)
        with pytest.raises(ValueError, match="POSTGRES_SSL must be one of"):
            _ = settings.postgres_ssl_mode

    def test_postgres_ssl_valid_modes_accepted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """All documented asyncpg SSL mode strings are accepted without error."""
        self._clean_env(monkeypatch)
        for mode in ("require", "prefer", "allow", "disable", "verify-ca", "verify-full"):
            monkeypatch.setenv("POSTGRES_SSL", mode)
            settings = Settings(_env_file=None)
            assert settings.postgres_ssl_mode == mode
