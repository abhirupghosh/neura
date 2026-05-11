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
            "POSTGRES_HOST",
            "DATABASE_DIALECT",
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


class TestPostgresSettings:
    """Phase 0a — Postgres dialect support; see docs/designs/neura-postgres-cutover.md."""

    def test_postgres_settings_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Postgres settings have sensible defaults (port 5432, user/db 'neura')."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        for var in (
            "DATABASE_URL",
            "MYSQL_URL",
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
        monkeypatch.delenv("MYSQL_URL", raising=False)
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

    def test_postgres_url_does_not_clobber_mysql_fields(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A Postgres DATABASE_URL leaves MYSQL_* defaults intact."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h:5432/d")
        for var in ("MYSQL_HOST", "MYSQL_PORT", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_DATABASE"):
            monkeypatch.delenv(var, raising=False)
        settings = Settings(_env_file=None)
        assert settings.MYSQL_HOST == "localhost"
        assert settings.MYSQL_PORT == 3306
        assert settings.MYSQL_USER == "neura"

    def test_database_dialect_default_is_mysql(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """With no URL and no explicit dialect, the active dialect is 'mysql'."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        for var in ("DATABASE_URL", "MYSQL_URL", "DATABASE_DIALECT"):
            monkeypatch.delenv(var, raising=False)
        settings = Settings(_env_file=None)
        assert settings.database_dialect == "mysql"

    def test_database_dialect_inferred_from_mysql_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A `mysql://` URL resolves dialect to 'mysql'."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DATABASE_URL", "mysql://u:p@h:3306/d")
        monkeypatch.delenv("DATABASE_DIALECT", raising=False)
        settings = Settings(_env_file=None)
        assert settings.database_dialect == "mysql"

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
        """`DATABASE_DIALECT=postgres` overrides URL scheme inference."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DATABASE_URL", "mysql://u:p@h:3306/d")
        monkeypatch.setenv("DATABASE_DIALECT", "postgres")
        settings = Settings(_env_file=None)
        assert settings.database_dialect == "postgres"

    def test_database_url_sqlalchemy_for_mysql(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """For MySQL, database_url_sqlalchemy returns the sync pymysql URL."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("MYSQL_URL", raising=False)
        monkeypatch.delenv("DATABASE_DIALECT", raising=False)
        monkeypatch.setenv("MYSQL_HOST", "myhost")
        monkeypatch.setenv("MYSQL_PORT", "3306")
        monkeypatch.setenv("MYSQL_USER", "myuser")
        monkeypatch.setenv("MYSQL_PASSWORD", "mypass")
        monkeypatch.setenv("MYSQL_DATABASE", "mydb")
        settings = Settings(_env_file=None)
        assert settings.database_url_sqlalchemy.startswith("mysql+pymysql://")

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
            "MYSQL_URL",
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

    def test_mysql_url_ssl_does_not_bleed_into_postgres_ssl(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``MYSQL_URL`` with ``?ssl=require`` must NOT affect ``postgres_ssl_mode``."""
        self._clean_env(monkeypatch)
        # MYSQL_URL carries ?ssl=require but DATABASE_URL is unset.
        monkeypatch.setenv("MYSQL_URL", "mysql://u:p@db.railway.app:3306/d?ssl=require")
        # POSTGRES_HOST defaults to localhost → should yield None, not "require".
        settings = Settings(_env_file=None)
        assert settings.postgres_ssl_mode is None

    def test_postgres_ssl_valid_modes_accepted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """All documented asyncpg SSL mode strings are accepted without error."""
        self._clean_env(monkeypatch)
        for mode in ("require", "prefer", "allow", "disable", "verify-ca", "verify-full"):
            monkeypatch.setenv("POSTGRES_SSL", mode)
            settings = Settings(_env_file=None)
            assert settings.postgres_ssl_mode == mode
