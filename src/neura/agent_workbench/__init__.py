"""Agent Workbench — Postgres-backed PR evidence + agent memory store.

This package owns two FastMCP-bound surfaces (``/mcp/pr-evidence`` and
``/mcp/agent-memory``), but the database tier (this file's siblings:
``pool.py``, ``models.py``, ``repositories.py``, ``migrations/``) is
deliberately decoupled from the MCP layer so it can be exercised in
isolation and reused by other callers (HTTP routers, batch jobs, tests).

Schema lives in the ``agent_workbench`` Postgres schema. The pool reuses
the same Postgres instance as ``design_system`` but routes via an
independent DSN env var (``AGENT_WORKBENCH_DATABASE_URL``) so the two
modules can be split onto separate clusters later without code changes.
"""

from __future__ import annotations
