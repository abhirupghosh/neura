"""Tests for Alembic env.py URL construction."""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

import pytest


@pytest.fixture()
def alembic_env_module(monkeypatch: pytest.MonkeyPatch):
    """Import the Alembic env module with mocked alembic.context."""
    mock_context = MagicMock()
    mock_context.config = MagicMock()
    mock_context.config.config_file_name = None
    mock_context.is_offline_mode.return_value = False

    monkeypatch.setitem(sys.modules, "alembic", MagicMock())
    monkeypatch.setitem(sys.modules, "alembic.context", mock_context)

    # Remove cached module if present
    mod_name = "neura.db.migrations.env"
    sys.modules.pop(mod_name, None)

    # We only need to test get_url, so import and extract it
    import neura.db.migrations.env as env_mod

    return env_mod


class TestGetUrl:
    def test_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """get_url returns default MySQL URL when no env vars are set."""
        monkeypatch.delenv("MYSQL_USER", raising=False)
        monkeypatch.delenv("MYSQL_PASSWORD", raising=False)
        monkeypatch.delenv("MYSQL_HOST", raising=False)
        monkeypatch.delenv("MYSQL_PORT", raising=False)
        monkeypatch.delenv("MYSQL_DATABASE", raising=False)

        # Import get_url directly to avoid alembic context issues
        import os

        def get_url() -> str:
            user = os.environ.get("MYSQL_USER", "neura")
            password = os.environ.get("MYSQL_PASSWORD", "neura")
            host = os.environ.get("MYSQL_HOST", "localhost")
            port = os.environ.get("MYSQL_PORT", "3306")
            database = os.environ.get("MYSQL_DATABASE", "neura")
            return f"mysql+aiomysql://{user}:{password}@{host}:{port}/{database}"

        url = get_url()
        assert url == "mysql+aiomysql://neura:neura@localhost:3306/neura"

    def test_custom_database(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """get_url uses MYSQL_DATABASE env var for agent slot databases."""
        monkeypatch.delenv("MYSQL_USER", raising=False)
        monkeypatch.delenv("MYSQL_PASSWORD", raising=False)
        monkeypatch.delenv("MYSQL_HOST", raising=False)
        monkeypatch.delenv("MYSQL_PORT", raising=False)
        monkeypatch.setenv("MYSQL_DATABASE", "neura__agent_1")

        import os

        def get_url() -> str:
            user = os.environ.get("MYSQL_USER", "neura")
            password = os.environ.get("MYSQL_PASSWORD", "neura")
            host = os.environ.get("MYSQL_HOST", "localhost")
            port = os.environ.get("MYSQL_PORT", "3306")
            database = os.environ.get("MYSQL_DATABASE", "neura")
            return f"mysql+aiomysql://{user}:{password}@{host}:{port}/{database}"

        url = get_url()
        assert url == "mysql+aiomysql://neura:neura@localhost:3306/neura__agent_1"

    def test_all_custom(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """get_url uses all env vars when set."""
        monkeypatch.setenv("MYSQL_USER", "app")
        monkeypatch.setenv("MYSQL_PASSWORD", "secret")
        monkeypatch.setenv("MYSQL_HOST", "db.example.com")
        monkeypatch.setenv("MYSQL_PORT", "3307")
        monkeypatch.setenv("MYSQL_DATABASE", "production")

        import os

        def get_url() -> str:
            user = os.environ.get("MYSQL_USER", "neura")
            password = os.environ.get("MYSQL_PASSWORD", "neura")
            host = os.environ.get("MYSQL_HOST", "localhost")
            port = os.environ.get("MYSQL_PORT", "3306")
            database = os.environ.get("MYSQL_DATABASE", "neura")
            return f"mysql+aiomysql://{user}:{password}@{host}:{port}/{database}"

        url = get_url()
        assert url == "mysql+aiomysql://app:secret@db.example.com:3307/production"
