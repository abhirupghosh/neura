"""asyncpg ``DatabasePool`` lifecycle for the telemetry Timescale DB (NEURA-646).

The telemetry tables (``telemetry_devices`` / ``telemetry_sessions`` /
``telemetry_events``) live in a dedicated TimescaleDB instance — separate
from the main Neura Postgres so analytics workloads (Phase 2+ fact
tables, continuous aggregates, retention policies) can't contend with
the app's request budget. See ADR 0023 for the substrate rationale.

This module mirrors :mod:`neura.db.connection`'s ``DatabasePool``
contract (same class, configured against the telemetry DSN) so the
repository layer (:mod:`neura.db.repositories.telemetry_repo`) keeps
working unchanged. The cutover is a constructor swap, not a repo
rewrite:

    telemetry_session_repo = TelemetrySessionRepository(db_pool)         # before
    telemetry_session_repo = TelemetrySessionRepository(telemetry_pool)  # after

Module-scoped (not threaded through ``AppContext``) so the same lazy
init pattern as :mod:`neura.design_system.pool` and
:mod:`neura.agent_workbench.pool` applies: any code path can call
:func:`get_telemetry_pool` and get the live pool back; the FastAPI
startup hook in :mod:`neura.main` warms it up so the first request
isn't paying the connect cost.

DSN resolution:

* ``TELEMETRY_DATABASE_URL`` env var — what production uses (set in
  Infisical under the ``prod`` environment).
* No DSN → :class:`TelemetryNotConfiguredError` from
  :func:`get_telemetry_pool`. Callers (the FastAPI startup hook,
  ``api_telemetry`` routes via the repo getters in ``AppContext``)
  treat the unconfigured case as "telemetry disabled" so the rest of
  Neura keeps booting.
"""

from __future__ import annotations

import asyncio
from urllib.parse import parse_qs, urlparse

import structlog

from neura.db.connection import DatabasePool

logger = structlog.get_logger(__name__)


_pool: DatabasePool | None = None
_pool_lock = asyncio.Lock()


class TelemetryNotConfiguredError(RuntimeError):
    """Raised when callers ask for the telemetry pool but no DSN is configured."""


def _resolve_ssl_mode(host: str | None, parsed_query: dict[str, list[str]]) -> str | None:
    """Resolve the asyncpg ``ssl`` connect-arg for the telemetry DSN.

    Order matches :mod:`neura.db.migrations_telemetry.env`:
    ``TELEMETRY_POSTGRES_SSL`` env var → ``?ssl=`` / ``?sslmode=`` query
    string → auto-``"require"`` for non-localhost hosts → ``None``.
    """
    import os

    explicit = os.environ.get("TELEMETRY_POSTGRES_SSL", "").strip()
    if explicit:
        return explicit
    if "ssl" in parsed_query and parsed_query["ssl"]:
        return parsed_query["ssl"][0]
    if "sslmode" in parsed_query and parsed_query["sslmode"]:
        return parsed_query["sslmode"][0]
    if host and host not in ("localhost", "127.0.0.1", "::1"):
        return "require"
    return None


def _build_pool_from_dsn(dsn: str) -> DatabasePool:
    """Build an unconnected ``DatabasePool`` from a DSN string.

    Parses the DSN into the discrete host/port/user/password/database
    tuple the existing ``DatabasePool`` constructor expects. asyncpg
    happily takes a DSN directly, but keeping the parsed form means
    repositories see the same ``DatabasePool`` API they already speak
    against the main DB — no second code path to maintain.
    """
    parsed = urlparse(dsn)
    if parsed.scheme not in {
        "postgres",
        "postgresql",
        "postgresql+asyncpg",
    }:
        raise TelemetryNotConfiguredError(
            f"TELEMETRY_DATABASE_URL must use a Postgres scheme, got {parsed.scheme!r}"
        )
    query = parse_qs(parsed.query)
    ssl_mode = _resolve_ssl_mode(parsed.hostname, query)
    return DatabasePool(
        host=parsed.hostname or "localhost",
        port=parsed.port or 5432,
        user=parsed.username or "neura_telemetry",
        password=parsed.password or "",
        db=(parsed.path or "/neura_telemetry").lstrip("/") or "neura_telemetry",
        # Telemetry traffic is steady but not huge (one daemon batch / user / ~minute);
        # 1-10 conns matches the main app pool sizing and leaves headroom for the
        # Phase 2+ continuous-aggregate background refreshes that Timescale runs
        # internally without going through this pool.
        minsize=1,
        maxsize=10,
        dialect="postgres",
        ssl=ssl_mode,
    )


def _resolve_dsn() -> str | None:
    """Return the configured telemetry DSN, or ``None`` if unset.

    Reads :envvar:`TELEMETRY_DATABASE_URL` directly from ``os.environ``
    rather than from :class:`neura.config.Settings` so the module
    imports cleanly even before the app's settings singleton has
    materialised — matches the pattern used by
    :mod:`neura.design_system.pool`.
    """
    import os

    dsn = os.environ.get("TELEMETRY_DATABASE_URL", "").strip()
    return dsn or None


def build_telemetry_pool() -> DatabasePool | None:
    """Synchronously construct (but do not connect) the telemetry pool.

    Used by :func:`neura.bootstrap.create_app_context` so the telemetry
    repositories can be wired against a stable ``DatabasePool`` instance
    at bootstrap time — the same instance the FastAPI startup hook then
    calls ``.connect()`` on. The constructed pool is also stashed in
    this module's :data:`_pool` slot so :func:`get_telemetry_pool` and
    the test-only :func:`_reset_for_testing` see the same reference.

    Returns ``None`` when ``TELEMETRY_DATABASE_URL`` is unset — bootstrap
    treats that as "telemetry disabled" and leaves the repo handles
    ``None`` so the routes 503 cleanly.
    """
    global _pool
    dsn = _resolve_dsn()
    if not dsn:
        return None
    if _pool is not None:
        # Idempotent: a re-run of bootstrap (e.g. in tests that rebuild
        # the AppContext) should return the same un-connected handle so
        # the existing module-scoped ``connect()`` state stays consistent.
        return _pool
    _pool = _build_pool_from_dsn(dsn)
    return _pool


async def get_telemetry_pool() -> DatabasePool:
    """Return (and lazily connect) the module-scoped telemetry pool.

    If :func:`build_telemetry_pool` was already called (the bootstrap
    path), this returns that same instance — ensuring main.py's startup
    hook and any later in-process caller share one pool. Otherwise it
    builds + connects on first call.

    Raises :class:`TelemetryNotConfiguredError` when
    ``TELEMETRY_DATABASE_URL`` is unset.
    """
    global _pool
    if _pool is not None and _pool.pool is not None:
        return _pool

    async with _pool_lock:
        if _pool is not None and _pool.pool is not None:
            return _pool
        if _pool is None:
            dsn = _resolve_dsn()
            if not dsn:
                raise TelemetryNotConfiguredError(
                    "TELEMETRY_DATABASE_URL is not configured. Set it to "
                    "the asyncpg DSN of the telemetry Timescale instance."
                )
            logger.info("telemetry.pool.building")
            _pool = _build_pool_from_dsn(dsn)
        # Either the freshly-built pool or one stashed by bootstrap that
        # the startup hook hasn't connected yet.
        logger.info("telemetry.pool.connecting")
        await _pool.connect()
        logger.info("telemetry.pool.connected", host=_pool._host, db=_pool._db)
        return _pool


async def close_telemetry_pool() -> None:
    """Tear the telemetry pool down. Safe to call when no pool exists."""
    global _pool
    if _pool is None:
        return
    logger.info("telemetry.pool.closing")
    try:
        await _pool.disconnect()
    finally:
        _pool = None


def is_configured() -> bool:
    """Return whether ``TELEMETRY_DATABASE_URL`` is set.

    Cheap, no I/O. Used by bootstrap to decide whether to wire telemetry
    repos at all — when unset the routes return 503 (handled by the
    existing ``_*_repo`` getters in :mod:`neura.server.api_telemetry`).
    """
    return _resolve_dsn() is not None


def _reset_for_testing() -> None:
    """Forget the module-scoped pool reference. Test-only.

    Does not close the pool — callers that need that should ``await
    close_telemetry_pool()`` first. Exists so :mod:`tests.test_telemetry_pool`
    can exercise lazy-init from a clean slate without polluting other
    tests in the same process.
    """
    global _pool
    _pool = None
