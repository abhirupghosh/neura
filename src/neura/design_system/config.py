"""Settings for the design-system module.

Kept module-local rather than folded into ``neura.config.Settings`` so the
module can be imported and exercised in isolation. Both env vars are
optional; consumers must handle the unset case gracefully.

- ``DESIGN_SYSTEM_DATABASE_URL`` — asyncpg-compatible Postgres DSN. Post
  ADR-0027 (NEURA-703) this points at the MAIN app database, where the
  design-system tables live in the ``design_system`` schema and resolve via
  the pool's ``search_path``. (Pre-cutover deployments pointed it at a
  separate ``design_system`` database on the same instance.) The DSN's role
  must be able to write — the MCP surface includes create/update/delete and
  ``refresh_views``; ``design_system_reader`` is only for external read-only
  consumers (dss build, token sync). Empty / unset → ``database_url`` is
  ``None`` and any attempt to fetch a pool raises a clear runtime error.
- ``DESIGN_SYSTEM_STORYBOOK_URL`` — Chromatic / Storybook publish URL the
  Inspector lens will iframe. Empty / unset → the ``/api/design-system/config``
  endpoint returns ``storybook_url: None`` and the UI hides the iframe.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class DesignSystemSettings(BaseSettings):
    """Module-scoped settings for the design-system contract.

    Both fields are optional. The module must import cleanly even when
    neither is set so that the rest of Neura keeps booting in environments
    without access to the design-system Postgres.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DESIGN_SYSTEM_DATABASE_URL: str = ""
    DESIGN_SYSTEM_STORYBOOK_URL: str = ""
    DESIGN_SYSTEM_MCP_ALLOWED_HOSTS: str = (
        "api.neura.abhirupghosh.com,"
        "neura-api.up.railway.app,"
        "127.0.0.1:*,localhost:*,[::1]:*"
    )
    DESIGN_SYSTEM_SCHEMA_REPO_PATH: str = ""
    """Absolute path to a local checkout of the ``design-system-schema``
    repository (the canonical source of component code + Storybook
    stories). Used by ``GET /components/{slug}/stories`` to read
    ``*.stories.tsx`` files off disk. Empty → the stories endpoint
    returns ``exists: false`` for every slug so the frontend can render
    an empty-state without erroring."""

    @property
    def database_url(self) -> str | None:
        """Return the configured DSN or ``None`` if unset."""
        return self.DESIGN_SYSTEM_DATABASE_URL or None

    @property
    def storybook_url(self) -> str | None:
        """Return the configured Storybook URL or ``None`` if unset."""
        return self.DESIGN_SYSTEM_STORYBOOK_URL or None

    @property
    def schema_repo_path(self) -> str | None:
        """Return the configured design-system-schema checkout path or ``None``."""
        return self.DESIGN_SYSTEM_SCHEMA_REPO_PATH or None

    @property
    def mcp_allowed_hosts(self) -> list[str]:
        """Hosts the FastMCP DNS-rebinding guard accepts (in addition to
        loopback addresses, which the SDK allows by default)."""
        return [h.strip() for h in self.DESIGN_SYSTEM_MCP_ALLOWED_HOSTS.split(",") if h.strip()]


@lru_cache
def get_design_system_settings() -> DesignSystemSettings:
    """Cached settings singleton, mirroring :func:`neura.config.get_settings`."""
    return DesignSystemSettings()
