"""Tests for _get_database_url in src/neura/db/migrations/env.py.

Covers the DATABASE_DIALECT override logic added in the PR-66 review fix.
"""

from __future__ import annotations

import sys
from unittest.mock import MagicMock, patch

import pytest


def _import_get_database_url():
    """Import _get_database_url without executing Alembic's top-level migration call.

    Alembic's env.py runs migrations at import time. We stub the ``alembic``
    package so the top-level dispatch resolves to no-op mocks while
    ``_get_database_url`` is still importable for unit testing.
    """
    mock_context = MagicMock()
    # Send the bottom-of-module dispatch down the offline path, whose calls
    # (``context.configure``, ``context.begin_transaction``, ``context.run_migrations``)
    # are all routed through the mock and are therefore harmless no-ops.
    mock_context.is_offline_mode.return_value = True
    mock_context.config.config_file_name = None
    mock_context.config.get_main_option.return_value = ""

    mock_alembic = MagicMock()
    mock_alembic.context = mock_context

    with patch.dict(
        sys.modules,
        {"alembic": mock_alembic, "alembic.context": mock_context},
    ):
        # Force a fresh import each time so the env-var monkeypatches take effect.
        mod_name = "neura.db.migrations.env"
        if mod_name in sys.modules:
            del sys.modules[mod_name]

        import neura.db.migrations.env as env_mod

        return env_mod._get_database_url


class TestGetDatabaseUrlDialectOverride:
    """DATABASE_DIALECT takes highest priority over the host-presence heuristic."""

    def test_dialect_postgres_routes_to_postgres(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When DATABASE_DIALECT=postgres, Postgres URL is returned."""
        monkeypatch.setenv("DATABASE_DIALECT", "postgres")
        monkeypatch.setenv("POSTGRES_HOST", "pg.example.com")
        monkeypatch.setenv("POSTGRES_PORT", "5432")
        monkeypatch.setenv("POSTGRES_USER", "pguser")
        monkeypatch.setenv("POSTGRES_PASSWORD", "pgpass")
        monkeypatch.setenv("POSTGRES_DATABASE", "pgdb")
        monkeypatch.delenv("DATABASE_URL", raising=False)

        get_url = _import_get_database_url()
        url = get_url()

        assert url.startswith("postgresql+asyncpg://"), f"Expected Postgres URL, got: {url}"
        assert "pg.example.com" in url
        assert "pg.example.com" in url

    def test_dialect_mysql_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DATABASE_DIALECT=mysql is rejected."""
        monkeypatch.setenv("DATABASE_DIALECT", "mysql")
        monkeypatch.setenv("POSTGRES_HOST", "pg.example.com")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        with pytest.raises(RuntimeError, match="DATABASE_DIALECT"):
            _import_get_database_url()

    def test_no_dialect_heuristic_postgres_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Without DATABASE_DIALECT, POSTGRES_HOST set → Postgres."""
        monkeypatch.delenv("DATABASE_DIALECT", raising=False)
        monkeypatch.setenv("POSTGRES_HOST", "pg.host")
        monkeypatch.delenv("DATABASE_URL", raising=False)

        get_url = _import_get_database_url()
        url = get_url()

        assert url.startswith("postgresql+asyncpg://"), f"Expected Postgres URL, got: {url}"

    def test_database_url_env_takes_precedence_over_dialect(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An explicit DATABASE_URL short-circuits the dialect logic entirely."""
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@explicit.host/db")
        monkeypatch.setenv("DATABASE_DIALECT", "postgres")

        get_url = _import_get_database_url()
        url = get_url()

        assert url.startswith("postgresql+asyncpg://")
        assert "explicit.host" in url

    def test_fallback_url_used_when_no_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """With no env vars, the fallback_url argument is returned (normalized)."""
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("DATABASE_DIALECT", raising=False)
        monkeypatch.delenv("POSTGRES_HOST", raising=False)

        get_url = _import_get_database_url()
        fallback = "postgres://u:p@fallback.host/db"
        url = get_url(fallback)

        assert url == "postgresql+asyncpg://u:p@fallback.host/db"

    def test_explicit_postgres_without_host_returns_empty(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """DATABASE_DIALECT=postgres with no URL/host returns no URL."""
        monkeypatch.setenv("DATABASE_DIALECT", "postgres")
        monkeypatch.delenv("POSTGRES_HOST", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)

        get_url = _import_get_database_url()
        assert get_url() == ""

    def test_explicit_mysql_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DATABASE_DIALECT=mysql raises."""
        monkeypatch.setenv("DATABASE_DIALECT", "mysql")
        monkeypatch.setenv("POSTGRES_HOST", "pg.local")
        monkeypatch.delenv("DATABASE_URL", raising=False)

        with pytest.raises(RuntimeError, match="DATABASE_DIALECT"):
            _import_get_database_url()
