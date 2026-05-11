"""Tests for the SSL helpers in ``src/neura/db/migrations/env.py``.

These helpers can't be imported the usual way because Alembic's env.py runs
top-level code that requires ``alembic.context``. We load the module via
``importlib`` with a fake ``alembic.context`` stand-in, then exercise the
private helpers directly.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ENV_PATH = Path(__file__).resolve().parents[1] / "src/neura/db/migrations/env.py"


@pytest.fixture
def env_module(monkeypatch: pytest.MonkeyPatch):
    """Load env.py with a stub for ``alembic.context`` so top-level code can run."""
    fake_context = MagicMock()
    fake_context.is_offline_mode.return_value = True
    fake_config = MagicMock()
    fake_config.config_file_name = None
    fake_config.get_main_option.return_value = ""
    fake_context.config = fake_config

    fake_alembic = types.ModuleType("alembic")
    fake_alembic.context = fake_context  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "alembic", fake_alembic)
    monkeypatch.setitem(sys.modules, "alembic.context", fake_context)

    # Strip env vars that would bias _get_database_url so the helper tests
    # don't drift based on the dev's local shell.
    for var in (
        "DATABASE_URL",
        "MYSQL_URL",
        "MYSQL_HOST",
        "POSTGRES_HOST",
        "POSTGRES_SSL",
    ):
        monkeypatch.delenv(var, raising=False)

    spec = importlib.util.spec_from_file_location("alembic_env_under_test", ENV_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestResolvePostgresSsl:
    def test_explicit_postgres_ssl_env_wins(
        self, env_module, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("POSTGRES_SSL", "verify-full")
        assert (
            env_module._resolve_postgres_ssl("postgresql+asyncpg://u:p@db.example.com:5432/d")
            == "verify-full"
        )

    def test_url_ssl_query_param(self, env_module) -> None:
        assert (
            env_module._resolve_postgres_ssl(
                "postgresql+asyncpg://u:p@db.example.com:5432/d?ssl=require"
            )
            == "require"
        )

    def test_url_sslmode_query_param(self, env_module) -> None:
        assert (
            env_module._resolve_postgres_ssl(
                "postgresql+asyncpg://u:p@db.example.com:5432/d?sslmode=verify-ca"
            )
            == "verify-ca"
        )

    def test_remote_host_defaults_to_require(self, env_module) -> None:
        assert (
            env_module._resolve_postgres_ssl(
                "postgresql+asyncpg://u:p@containers-us-west-1.railway.app:5432/d"
            )
            == "require"
        )

    def test_localhost_no_ssl(self, env_module) -> None:
        assert env_module._resolve_postgres_ssl("postgresql+asyncpg://u:p@localhost:5432/d") is None

    def test_127001_no_ssl(self, env_module) -> None:
        assert env_module._resolve_postgres_ssl("postgresql+asyncpg://u:p@127.0.0.1:5432/d") is None


class TestStripQuery:
    def test_drops_only_ssl_params(self, env_module) -> None:
        # ssl=/sslmode= are passed via connect_args; non-SSL params (e.g.
        # application_name) must survive so asyncpg sees them.
        assert (
            env_module._strip_query(
                "postgresql+asyncpg://u:p@h:5432/d?ssl=require&application_name=neura"
            )
            == "postgresql+asyncpg://u:p@h:5432/d?application_name=neura"
        )

    def test_drops_sslmode_alias(self, env_module) -> None:
        assert (
            env_module._strip_query(
                "postgresql+asyncpg://u:p@h:5432/d?sslmode=require&connect_timeout=5"
            )
            == "postgresql+asyncpg://u:p@h:5432/d?connect_timeout=5"
        )

    def test_strips_trailing_question_mark_when_only_ssl(self, env_module) -> None:
        assert (
            env_module._strip_query("postgresql+asyncpg://u:p@h:5432/d?ssl=require")
            == "postgresql+asyncpg://u:p@h:5432/d"
        )

    def test_no_op_when_no_query(self, env_module) -> None:
        assert (
            env_module._strip_query("postgresql+asyncpg://u:p@h:5432/d")
            == "postgresql+asyncpg://u:p@h:5432/d"
        )
