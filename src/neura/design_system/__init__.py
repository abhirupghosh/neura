"""Design-system module.

Reads the canonical design-system Postgres database (the ``design_system``
schema documented in ``design_system_schema_v2.md``) and exposes it as a
read-only FastAPI surface that powers the ``/design-system`` designer's IDE
in Neura.

The module is intentionally isolated from Neura's own database
(``src/neura/db/`` — MySQL/aiomysql); this one talks to a separate Postgres
instance over ``asyncpg`` via the ``design_system_reader`` role.

Public surface:

- :class:`DesignSystemSettings` — config (DSN + storybook URL), both optional.
- :func:`get_pool`, :func:`close_pool` — module-scoped asyncpg pool lifecycle.
- :mod:`models` — Pydantic models mirroring every entity the lenses consume.
- :mod:`repositories` — read-only repos that accept an ``asyncpg.Connection``
  or pool and execute parameterised queries.
- :data:`router` — FastAPI APIRouter mounted at ``/api/design-system``.
"""

from __future__ import annotations

from neura.design_system.config import DesignSystemSettings, get_design_system_settings
from neura.design_system.pool import close_pool, get_pool
from neura.design_system.router import router

__all__ = [
    "DesignSystemSettings",
    "close_pool",
    "get_design_system_settings",
    "get_pool",
    "router",
]
