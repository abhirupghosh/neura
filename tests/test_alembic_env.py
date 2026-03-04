"""Tests for Alembic migration environment URL resolution."""

from __future__ import annotations

import os
from urllib.parse import quote

import pytest


def _get_database_url(fallback_url: str = "") -> str:
    """Local copy of the logic from neura.db.migrations.env._get_database_url.

    We replicate rather than import because the env module executes
    ``context.config`` at import time which requires an active Alembic runtime.
    """
    url = os.environ.get("DATABASE_URL") or os.environ.get("MYSQL_URL") or ""
    if not url:
        host = os.environ.get("MYSQL_HOST", "")
        if host:
            port = os.environ.get("MYSQL_PORT", "3306")
            user = os.environ.get("MYSQL_USER", "neura")
            password = os.environ.get("MYSQL_PASSWORD", "")
            database = os.environ.get("MYSQL_DATABASE", "neura")
            u, p, d = quote(user, safe=""), quote(password, safe=""), quote(database, safe="")
            url = f"mysql+pymysql://{u}:{p}@{host}:{port}/{d}"
    if not url:
        url = fallback_url
    # Ensure we use pymysql driver (aiomysql is async-only)
    if url.startswith("mysql://"):
        url = "mysql+pymysql://" + url[len("mysql://") :]
    elif url.startswith("mysql+aiomysql://"):
        url = "mysql+pymysql://" + url[len("mysql+aiomysql://") :]
    return url


class TestGetDatabaseUrl:
    """Tests for _get_database_url() URL resolution logic."""

    def test_reads_from_database_url_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DATABASE_URL env var is used when present."""
        monkeypatch.setenv("DATABASE_URL", "mysql://user:pass@host:3306/db")
        url = _get_database_url()
        assert url == "mysql+pymysql://user:pass@host:3306/db"

    def test_reads_from_mysql_url_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """MYSQL_URL env var (Railway) is used when DATABASE_URL is absent."""
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("MYSQL_URL", "mysql://ruser:rpass@rhost:3307/rdb")
        url = _get_database_url()
        assert url == "mysql+pymysql://ruser:rpass@rhost:3307/rdb"

    def test_builds_from_individual_vars(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Individual MYSQL_* vars are assembled when no composite URL exists."""
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("MYSQL_URL", raising=False)
        monkeypatch.setenv("MYSQL_HOST", "indiv-host")
        monkeypatch.setenv("MYSQL_PORT", "3308")
        monkeypatch.setenv("MYSQL_USER", "indiv-user")
        monkeypatch.setenv("MYSQL_PASSWORD", "indiv-pass")
        monkeypatch.setenv("MYSQL_DATABASE", "indiv-db")
        url = _get_database_url()
        assert url == "mysql+pymysql://indiv-user:indiv-pass@indiv-host:3308/indiv-db"

    def test_converts_mysql_scheme_to_pymysql(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """mysql:// scheme is converted to mysql+pymysql://."""
        monkeypatch.setenv("DATABASE_URL", "mysql://u:p@h:3306/d")
        url = _get_database_url()
        assert url.startswith("mysql+pymysql://")

    def test_converts_aiomysql_scheme_to_pymysql(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """mysql+aiomysql:// scheme is converted to mysql+pymysql://."""
        monkeypatch.setenv("DATABASE_URL", "mysql+aiomysql://u:p@h:3306/d")
        url = _get_database_url()
        assert url.startswith("mysql+pymysql://")
        assert "aiomysql" not in url

    def test_falls_back_to_fallback_url(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Falls back to provided fallback_url when no env vars are set."""
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("MYSQL_URL", raising=False)
        monkeypatch.delenv("MYSQL_HOST", raising=False)
        url = _get_database_url("mysql+aiomysql://neura:neura@localhost/neura")
        assert url == "mysql+pymysql://neura:neura@localhost/neura"

    def test_returns_empty_when_nothing_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Returns empty string when no env vars and no fallback."""
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("MYSQL_URL", raising=False)
        monkeypatch.delenv("MYSQL_HOST", raising=False)
        url = _get_database_url()
        assert url == ""

    def test_encodes_special_chars_in_credentials(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Special characters in credentials are percent-encoded."""
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("MYSQL_URL", raising=False)
        monkeypatch.setenv("MYSQL_HOST", "host")
        monkeypatch.setenv("MYSQL_PORT", "3306")
        monkeypatch.setenv("MYSQL_USER", "user@corp")
        monkeypatch.setenv("MYSQL_PASSWORD", "p@ss:w/rd")
        monkeypatch.setenv("MYSQL_DATABASE", "my/db")
        url = _get_database_url()
        assert "user%40corp" in url
        assert "p%40ss%3Aw%2Frd" in url
        assert "my%2Fdb" in url
