"""Settings for the agent-workbench module.

Module-local :class:`BaseSettings` that reads its env vars at import time
and exposes a cached singleton via :func:`get_agent_workbench_settings`.

Env vars
--------

``AGENT_WORKBENCH_DATABASE_URL``
    asyncpg-compatible DSN for the ``agent_workbench`` schema. Empty /
    unset falls back to ``DATABASE_URL`` — the main app database, where
    the schema lives per ADR-0027. There is deliberately **no** fallback
    to ``DESIGN_SYSTEM_DATABASE_URL``: that fallback is what let the
    workbench pool and Alembic target two different databases (the
    NEURA-703 split-brain).

``AGENT_WORKBENCH_MAX_UPLOAD_BYTES``
    Decoded-bytes ceiling for base64 evidence uploads. The DB tier does
    not enforce this — only the MCP server (T2) does — but the setting
    lives here so all module-local config is in one place.

``AGENT_WORKBENCH_MAX_PRESIGN_BYTES``
    Decoded-bytes ceiling for the presigned PUT path (default 100 MB).

``AGENT_WORKBENCH_MCP_ALLOWED_HOSTS``
    Comma-separated DNS-rebinding allowlist for the FastMCP transport.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


def _coerce_to_asyncpg(dsn: str) -> str:
    """Strip SQLAlchemy ``+asyncpg`` / ``+psycopg`` from the scheme.

    ``DATABASE_URL`` is stored in SQLAlchemy form (``postgresql+asyncpg://``)
    for Alembic; :func:`asyncpg.create_pool` accepts only plain
    ``postgresql://`` / ``postgres://``. Mirrors
    :func:`neura.agent_orchestrator.pool._coerce_to_asyncpg`.
    """
    if dsn.startswith("postgresql+asyncpg://"):
        return "postgresql://" + dsn[len("postgresql+asyncpg://") :]
    if dsn.startswith("postgresql+psycopg2://"):
        return "postgresql://" + dsn[len("postgresql+psycopg2://") :]
    if dsn.startswith("postgresql+psycopg://"):
        return "postgresql://" + dsn[len("postgresql+psycopg://") :]
    if dsn.startswith("postgres+asyncpg://"):
        return "postgres://" + dsn[len("postgres+asyncpg://") :]
    return dsn


class AgentWorkbenchSettings(BaseSettings):
    """Module-scoped settings for the agent-workbench contract.

    Every field is optional. Importing this module must not fail when the
    DSN is unset; callers that actually need a connection raise a clear
    error at pool-acquire time instead.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    AGENT_WORKBENCH_DATABASE_URL: str = ""
    DATABASE_URL: str = ""
    AGENT_WORKBENCH_MAX_UPLOAD_BYTES: int = 25 * 1024 * 1024
    AGENT_WORKBENCH_MAX_PRESIGN_BYTES: int = 100 * 1024 * 1024
    AGENT_WORKBENCH_MCP_ALLOWED_HOSTS: str = (
        "api.neura.abhirupghosh.com,"
        "neura-api.up.railway.app,"
        "127.0.0.1:*,localhost:*,[::1]:*"
    )

    @property
    def database_url(self) -> str | None:
        """Return the agent-workbench DSN: explicit override, else the main app DB."""
        raw = self.AGENT_WORKBENCH_DATABASE_URL or self.DATABASE_URL
        return _coerce_to_asyncpg(raw) if raw else None

    @property
    def max_upload_bytes(self) -> int:
        """Decoded-bytes ceiling for evidence uploads."""
        return self.AGENT_WORKBENCH_MAX_UPLOAD_BYTES

    @property
    def max_presign_bytes(self) -> int:
        """Decoded-bytes ceiling for the presigned PUT path."""
        return self.AGENT_WORKBENCH_MAX_PRESIGN_BYTES

    @property
    def mcp_allowed_hosts(self) -> list[str]:
        """Hosts the FastMCP DNS-rebinding guard accepts."""
        return [h.strip() for h in self.AGENT_WORKBENCH_MCP_ALLOWED_HOSTS.split(",") if h.strip()]


@lru_cache
def get_agent_workbench_settings() -> AgentWorkbenchSettings:
    """Cached settings singleton, mirroring :func:`neura.config.get_settings`."""
    return AgentWorkbenchSettings()
