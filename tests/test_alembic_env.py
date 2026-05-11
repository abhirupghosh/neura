"""Tests for Alembic migration environment URL resolution."""

from __future__ import annotations

import logging
import os
from urllib.parse import quote, urlparse

import pytest

from neura.db._dialects import _MYSQL_SCHEMES, _POSTGRES_SCHEMES


def _normalize_url(url: str) -> str:
    if not url:
        return url
    scheme = urlparse(url).scheme
    if scheme in _MYSQL_SCHEMES:
        rest = url.split("://", 1)[1]
        return f"mysql+pymysql://{rest}"
    if scheme in _POSTGRES_SCHEMES:
        rest = url.split("://", 1)[1]
        return f"postgresql+asyncpg://{rest}"
    return url


def _build_postgres_url() -> str:
    host = os.environ.get("POSTGRES_HOST", "")
    if not host:
        return ""
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "neura")
    password = os.environ.get("POSTGRES_PASSWORD", "")
    database = os.environ.get("POSTGRES_DATABASE", "neura")
    u, p, d = quote(user, safe=""), quote(password, safe=""), quote(database, safe="")
    return f"postgresql+asyncpg://{u}:{p}@{host}:{port}/{d}"


def _build_mysql_url() -> str:
    host = os.environ.get("MYSQL_HOST", "")
    if not host:
        return ""
    port = os.environ.get("MYSQL_PORT", "3306")
    user = os.environ.get("MYSQL_USER", "neura")
    password = os.environ.get("MYSQL_PASSWORD", "")
    database = os.environ.get("MYSQL_DATABASE", "neura")
    u, p, d = quote(user, safe=""), quote(password, safe=""), quote(database, safe="")
    return f"mysql+pymysql://{u}:{p}@{host}:{port}/{d}"


def _get_database_url(fallback_url: str = "") -> str:
    """Local copy of the logic from neura.db.migrations.env._get_database_url.

    Replicated rather than imported because the env module runs Alembic's
    top-level migration dispatch on import. Behaviour must stay in sync with
    the production function — including the strict ``RuntimeError`` raised
    when ``DATABASE_DIALECT`` is set but the matching host env vars are not.
    """
    logger = logging.getLogger("neura.db.migrations.env")
    url = os.environ.get("DATABASE_URL") or os.environ.get("MYSQL_URL") or ""
    if not url:
        explicit_dialect = os.environ.get("DATABASE_DIALECT", "").strip().lower()
        if explicit_dialect == "postgres":
            url = _build_postgres_url()
            if not url:
                raise RuntimeError(
                    "DATABASE_DIALECT=postgres but POSTGRES_HOST is unset. Set POSTGRES_HOST "
                    "(plus POSTGRES_USER/POSTGRES_PASSWORD/POSTGRES_DATABASE) or unset "
                    "DATABASE_DIALECT to fall back to host-based inference."
                )
        elif explicit_dialect == "mysql":
            url = _build_mysql_url()
            if not url:
                raise RuntimeError(
                    "DATABASE_DIALECT=mysql but MYSQL_HOST is unset. Set MYSQL_HOST "
                    "(plus MYSQL_USER/MYSQL_PASSWORD/MYSQL_DATABASE) or unset "
                    "DATABASE_DIALECT to fall back to host-based inference."
                )
        else:
            mysql_url = _build_mysql_url()
            postgres_url = _build_postgres_url()
            if mysql_url and postgres_url:
                logger.warning(
                    "Both MYSQL_HOST and POSTGRES_HOST are set; defaulting Alembic "
                    "to MySQL. Set DATABASE_DIALECT=postgres or unset MYSQL_HOST to "
                    "target Postgres."
                )
            url = mysql_url or postgres_url
    if not url:
        url = fallback_url
    return _normalize_url(url)


@pytest.fixture(autouse=True)
def _isolate_db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure no DB-related env vars leak between tests."""
    for var in (
        "DATABASE_URL",
        "MYSQL_URL",
        "DATABASE_DIALECT",
        "MYSQL_HOST",
        "MYSQL_PORT",
        "MYSQL_USER",
        "MYSQL_PASSWORD",
        "MYSQL_DATABASE",
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_DATABASE",
    ):
        monkeypatch.delenv(var, raising=False)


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


class TestDialectRouting:
    """Tests for the DATABASE_DIALECT-aware routing added for PR #66 review."""

    def test_explicit_postgres_dialect_routes_to_postgres(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """DATABASE_DIALECT=postgres picks POSTGRES_* even when MYSQL_HOST is set."""
        monkeypatch.setenv("DATABASE_DIALECT", "postgres")
        monkeypatch.setenv("MYSQL_HOST", "mysql.local")
        monkeypatch.setenv("POSTGRES_HOST", "pg.local")
        url = _get_database_url()
        assert url.startswith("postgresql+asyncpg://")
        assert "pg.local" in url

    def test_explicit_mysql_dialect_routes_to_mysql(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DATABASE_DIALECT=mysql picks MYSQL_* even when POSTGRES_HOST is set."""
        monkeypatch.setenv("DATABASE_DIALECT", "mysql")
        monkeypatch.setenv("MYSQL_HOST", "mysql.local")
        monkeypatch.setenv("POSTGRES_HOST", "pg.local")
        url = _get_database_url()
        assert url.startswith("mysql+pymysql://")
        assert "mysql.local" in url

    def test_mysql_wins_when_both_hosts_set_no_explicit_dialect(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Both hosts set + no DATABASE_DIALECT → MySQL wins (legacy safety) + warning."""
        monkeypatch.setenv("MYSQL_HOST", "mysql.local")
        monkeypatch.setenv("POSTGRES_HOST", "pg.local")
        with caplog.at_level(logging.WARNING, logger="neura.db.migrations.env"):
            url = _get_database_url()
        assert url.startswith("mysql+pymysql://")
        assert "mysql.local" in url
        assert any(
            "Both MYSQL_HOST and POSTGRES_HOST are set" in record.message
            for record in caplog.records
        )

    def test_postgres_host_only_routes_to_postgres(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """POSTGRES_HOST set, MYSQL_HOST unset → Postgres."""
        monkeypatch.setenv("POSTGRES_HOST", "pg.local")
        url = _get_database_url()
        assert url.startswith("postgresql+asyncpg://")
        assert "pg.local" in url

    def test_mysql_host_only_routes_to_mysql(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """MYSQL_HOST set, POSTGRES_HOST unset → MySQL."""
        monkeypatch.setenv("MYSQL_HOST", "mysql.local")
        url = _get_database_url()
        assert url.startswith("mysql+pymysql://")
        assert "mysql.local" in url

    def test_explicit_dialect_case_insensitive(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DATABASE_DIALECT comparison is case-insensitive and stripped."""
        monkeypatch.setenv("DATABASE_DIALECT", "  POSTGRES  ")
        monkeypatch.setenv("MYSQL_HOST", "mysql.local")
        monkeypatch.setenv("POSTGRES_HOST", "pg.local")
        url = _get_database_url()
        assert url.startswith("postgresql+asyncpg://")

    def test_postgres_url_scheme_routes_to_async(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A composite postgresql+asyncpg URL is preserved as async."""
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h:5432/d")
        url = _get_database_url()
        assert url == "postgresql+asyncpg://u:p@h:5432/d"

    def test_plain_postgres_scheme_normalized_to_asyncpg(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A plain postgresql:// URL is normalized to postgresql+asyncpg://."""
        monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h:5432/d")
        url = _get_database_url()
        assert url.startswith("postgresql+asyncpg://")
        assert "u:p@h:5432/d" in url

    def test_explicit_postgres_without_host_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DATABASE_DIALECT=postgres + no POSTGRES_HOST must NOT silently fall back to MySQL."""
        monkeypatch.setenv("DATABASE_DIALECT", "postgres")
        # MYSQL_HOST is present — a buggy "_build_postgres_url() or _build_mysql_url()"
        # would silently return the MySQL URL here. The strict path raises instead.
        monkeypatch.setenv("MYSQL_HOST", "mysql.local")
        with pytest.raises(RuntimeError, match="DATABASE_DIALECT=postgres but POSTGRES_HOST"):
            _get_database_url()

    def test_explicit_mysql_without_host_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DATABASE_DIALECT=mysql + no MYSQL_HOST must NOT silently fall back to Postgres."""
        monkeypatch.setenv("DATABASE_DIALECT", "mysql")
        monkeypatch.setenv("POSTGRES_HOST", "pg.local")
        with pytest.raises(RuntimeError, match="DATABASE_DIALECT=mysql but MYSQL_HOST"):
            _get_database_url()
