"""Tests for the telemetry pool factory (NEURA-646).

Covers the unit-level behaviors that don't require a live Postgres:
DSN parsing, the ``is_configured`` env check, the
:class:`TelemetryNotConfiguredError` path. The integration path
(pool actually connects + repos run against it) is covered by
:mod:`tests.test_telemetry_repo` against a live ``TELEMETRY_TEST_DATABASE_URL``.

Each test that mutates module state (resets the module-scoped
``_pool``) restores the original value in a try/finally — the module
is intentionally a singleton so test isolation falls on us, not on
``pytest`` fixture scope.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

from neura.db import telemetry_pool as tp


@pytest.fixture(autouse=True)
def _reset_pool_state() -> Iterator[None]:
    """Ensure a clean slate per test — no leakage of the module-scoped pool."""
    tp._reset_for_testing()
    yield
    tp._reset_for_testing()


class TestIsConfigured:
    def test_returns_true_when_dsn_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            "TELEMETRY_DATABASE_URL",
            "postgresql://u:p@h:5432/db",
        )
        assert tp.is_configured() is True

    def test_returns_false_when_dsn_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("TELEMETRY_DATABASE_URL", raising=False)
        assert tp.is_configured() is False

    def test_returns_false_when_dsn_whitespace_only(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # A daemon-set env var that ended up as ``"   "`` should be
        # treated as unset, not as a malformed DSN.
        monkeypatch.setenv("TELEMETRY_DATABASE_URL", "   ")
        assert tp.is_configured() is False


class TestBuildTelemetryPool:
    def test_returns_none_when_dsn_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("TELEMETRY_DATABASE_URL", raising=False)
        assert tp.build_telemetry_pool() is None

    def test_builds_unconnected_pool_from_dsn(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv(
            "TELEMETRY_DATABASE_URL",
            "postgresql://alice:s3cret@telemetry.internal:5433/neura_telemetry",
        )
        # No SSL env override → auto-require for non-localhost.
        monkeypatch.delenv("TELEMETRY_POSTGRES_SSL", raising=False)
        pool = tp.build_telemetry_pool()
        assert pool is not None
        # Construction parses the DSN into the discrete connection tuple.
        assert pool._host == "telemetry.internal"
        assert pool._port == 5433
        assert pool._user == "alice"
        assert pool._password == "s3cret"
        assert pool._db == "neura_telemetry"
        assert pool._ssl == "require"
        # Build does NOT call ``connect()`` — the pool slot stays unset
        # until the startup hook (or ``get_telemetry_pool``) connects.
        assert pool.pool is None

    def test_idempotent_returns_same_instance(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv(
            "TELEMETRY_DATABASE_URL",
            "postgresql://u:p@telemetry.internal:5432/db",
        )
        first = tp.build_telemetry_pool()
        second = tp.build_telemetry_pool()
        assert first is second

    def test_localhost_dsn_skips_ssl(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            "TELEMETRY_DATABASE_URL",
            "postgresql://u:p@localhost:5432/db",
        )
        monkeypatch.delenv("TELEMETRY_POSTGRES_SSL", raising=False)
        pool = tp.build_telemetry_pool()
        assert pool is not None
        assert pool._ssl is None

    def test_explicit_ssl_env_wins(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            "TELEMETRY_DATABASE_URL",
            "postgresql://u:p@telemetry.internal:5432/db",
        )
        monkeypatch.setenv("TELEMETRY_POSTGRES_SSL", "verify-full")
        pool = tp.build_telemetry_pool()
        assert pool is not None
        assert pool._ssl == "verify-full"

    def test_query_string_sslmode_resolves(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv(
            "TELEMETRY_DATABASE_URL",
            "postgresql://u:p@telemetry.internal:5432/db?sslmode=verify-ca",
        )
        monkeypatch.delenv("TELEMETRY_POSTGRES_SSL", raising=False)
        pool = tp.build_telemetry_pool()
        assert pool is not None
        assert pool._ssl == "verify-ca"

    def test_asyncpg_url_scheme_accepted(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # SQLAlchemy-flavoured DSNs ("postgresql+asyncpg://...") are
        # common in ops scripting; accept them transparently.
        monkeypatch.setenv(
            "TELEMETRY_DATABASE_URL",
            "postgresql+asyncpg://u:p@telemetry.internal:5432/db",
        )
        pool = tp.build_telemetry_pool()
        assert pool is not None
        assert pool._host == "telemetry.internal"

    def test_rejects_non_postgres_scheme(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv(
            "TELEMETRY_DATABASE_URL",
            "mysql://u:p@telemetry.internal:3306/db",
        )
        with pytest.raises(tp.TelemetryNotConfiguredError):
            tp.build_telemetry_pool()


class TestGetTelemetryPoolErrors:
    async def test_raises_when_dsn_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("TELEMETRY_DATABASE_URL", raising=False)
        with pytest.raises(tp.TelemetryNotConfiguredError):
            await tp.get_telemetry_pool()


class TestCloseTelemetryPool:
    async def test_no_op_when_unset(self) -> None:
        # Resetting via the autouse fixture leaves ``_pool`` None.
        # ``close_telemetry_pool`` must be a no-op so shutdown hooks
        # don't crash in an unconfigured environment.
        await tp.close_telemetry_pool()  # should not raise

    async def test_close_after_build_clears_slot(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv(
            "TELEMETRY_DATABASE_URL",
            "postgresql://u:p@h:5432/db",
        )
        pool = tp.build_telemetry_pool()
        assert pool is not None
        # ``close_telemetry_pool`` calls ``disconnect`` which short-
        # circuits on an un-connected pool (``_pool is None`` inside
        # ``DatabasePool.disconnect``), so the close path is safe even
        # though we never called ``connect``.
        await tp.close_telemetry_pool()
        # Slot is forgotten so the next ``build_telemetry_pool`` would
        # produce a fresh instance.
        assert tp._pool is None


class TestResolveDSN:
    def test_picks_up_env_change(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TELEMETRY_DATABASE_URL", "postgresql://a:b@c:5432/d")
        assert tp._resolve_dsn() == "postgresql://a:b@c:5432/d"
        monkeypatch.delenv("TELEMETRY_DATABASE_URL")
        assert tp._resolve_dsn() is None

    def test_strips_whitespace(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            "TELEMETRY_DATABASE_URL",
            "  postgresql://a:b@c:5432/d  ",
        )
        assert tp._resolve_dsn() == "postgresql://a:b@c:5432/d"


class TestModuleImports:
    def test_imports_without_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # The module must import cleanly even when no telemetry env is
        # set — the rest of Neura needs to keep booting in environments
        # without a provisioned telemetry DB.
        monkeypatch.delenv("TELEMETRY_DATABASE_URL", raising=False)
        # The module is already imported at module load — re-importing
        # via ``importlib.reload`` would invalidate the autouse fixture,
        # so just sanity-check the public surface exists.
        assert callable(tp.get_telemetry_pool)
        assert callable(tp.close_telemetry_pool)
        assert callable(tp.build_telemetry_pool)
        assert callable(tp.is_configured)
        assert os.environ.get("TELEMETRY_DATABASE_URL") in (None, "")
