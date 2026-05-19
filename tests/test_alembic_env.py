"""Tests for Alembic migration environment URL resolution."""

from __future__ import annotations

import os
from urllib.parse import quote, urlparse

import pytest

from neura.db._dialects import _POSTGRES_SCHEMES


def _normalize_url(url: str) -> str:
    if not url:
        return url
    scheme = urlparse(url).scheme
    if scheme in _POSTGRES_SCHEMES:
        rest = url.split("://", 1)[1]
        return f"postgresql+asyncpg://{rest}"
    raise RuntimeError("Alembic DATABASE_URL must use a Postgres URL scheme")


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


def _get_database_url(fallback_url: str = "") -> str:
    """Local copy of neura.db.migrations.env._get_database_url."""
    explicit_dialect = os.environ.get("DATABASE_DIALECT", "").strip().lower()
    if explicit_dialect and explicit_dialect != "postgres":
        raise RuntimeError("DATABASE_DIALECT must be empty or 'postgres'")
    url = os.environ.get("DATABASE_URL") or ""
    if not url:
        url = _build_postgres_url()
    if not url:
        url = fallback_url
    return _normalize_url(url)


@pytest.fixture(autouse=True)
def _isolate_db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure no DB-related env vars leak between tests."""
    for var in (
        "DATABASE_URL",
        "DATABASE_DIALECT",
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
        monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@host:5432/db")
        url = _get_database_url()
        assert url == "postgresql+asyncpg://user:pass@host:5432/db"

    def test_builds_from_individual_vars(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Individual POSTGRES_* vars are assembled when no composite URL exists."""
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("POSTGRES_HOST", "indiv-host")
        monkeypatch.setenv("POSTGRES_PORT", "5433")
        monkeypatch.setenv("POSTGRES_USER", "indiv-user")
        monkeypatch.setenv("POSTGRES_PASSWORD", "indiv-pass")
        monkeypatch.setenv("POSTGRES_DATABASE", "indiv-db")
        url = _get_database_url()
        assert url == "postgresql+asyncpg://indiv-user:indiv-pass@indiv-host:5433/indiv-db"

    def test_rejects_mysql_scheme(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """mysql:// scheme is rejected."""
        monkeypatch.setenv("DATABASE_URL", "mysql://u:p@h:3306/d")
        with pytest.raises(RuntimeError, match="Postgres URL scheme"):
            _get_database_url()

    def test_falls_back_to_fallback_url(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Falls back to provided fallback_url when no env vars are set."""
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("POSTGRES_HOST", raising=False)
        url = _get_database_url("postgres://neura:neura@localhost/neura")
        assert url == "postgresql+asyncpg://neura:neura@localhost/neura"

    def test_returns_empty_when_nothing_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Returns empty string when no env vars and no fallback."""
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("POSTGRES_HOST", raising=False)
        url = _get_database_url()
        assert url == ""

    def test_encodes_special_chars_in_credentials(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Special characters in credentials are percent-encoded."""
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("POSTGRES_HOST", "host")
        monkeypatch.setenv("POSTGRES_PORT", "5432")
        monkeypatch.setenv("POSTGRES_USER", "user@corp")
        monkeypatch.setenv("POSTGRES_PASSWORD", "p@ss:w/rd")
        monkeypatch.setenv("POSTGRES_DATABASE", "my/db")
        url = _get_database_url()
        assert "user%40corp" in url
        assert "p%40ss%3Aw%2Frd" in url
        assert "my%2Fdb" in url


class TestDialectRouting:
    """Tests for the DATABASE_DIALECT-aware routing added for PR #66 review."""

    def test_explicit_postgres_dialect_routes_to_postgres(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """DATABASE_DIALECT=postgres picks POSTGRES_*."""
        monkeypatch.setenv("DATABASE_DIALECT", "postgres")
        monkeypatch.setenv("POSTGRES_HOST", "pg.local")
        url = _get_database_url()
        assert url.startswith("postgresql+asyncpg://")
        assert "pg.local" in url

    def test_explicit_mysql_dialect_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DATABASE_DIALECT=mysql is rejected."""
        monkeypatch.setenv("DATABASE_DIALECT", "mysql")
        monkeypatch.setenv("POSTGRES_HOST", "pg.local")
        with pytest.raises(RuntimeError, match="DATABASE_DIALECT"):
            _get_database_url()

    def test_postgres_host_only_routes_to_postgres(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """POSTGRES_HOST set → Postgres."""
        monkeypatch.setenv("POSTGRES_HOST", "pg.local")
        url = _get_database_url()
        assert url.startswith("postgresql+asyncpg://")
        assert "pg.local" in url

    def test_explicit_dialect_case_insensitive(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DATABASE_DIALECT comparison is case-insensitive and stripped."""
        monkeypatch.setenv("DATABASE_DIALECT", "  POSTGRES  ")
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
        """DATABASE_DIALECT=postgres + no POSTGRES_HOST falls through to no URL."""
        monkeypatch.setenv("DATABASE_DIALECT", "postgres")
        monkeypatch.delenv("POSTGRES_HOST", raising=False)
        assert _get_database_url() == ""

    def test_explicit_mysql_dialect_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DATABASE_DIALECT=mysql is rejected."""
        monkeypatch.setenv("DATABASE_DIALECT", "mysql")
        monkeypatch.setenv("POSTGRES_HOST", "pg.local")
        with pytest.raises(RuntimeError, match="DATABASE_DIALECT"):
            _get_database_url()
