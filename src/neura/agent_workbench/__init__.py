"""Agent Workbench — Postgres-backed PR evidence + agent memory store.

This package owns two FastMCP-bound surfaces (``/mcp/pr-evidence`` and
``/mcp/agent-memory``), but the database tier (this file's siblings:
``pool.py``, ``models.py``, ``repositories.py``, ``migrations/``) is
deliberately decoupled from the MCP layer so it can be exercised in
isolation and reused by other callers (HTTP routers, batch jobs, tests).

Schema lives in the ``agent_workbench`` Postgres schema. The pool routes
via an independent DSN env var (``AGENT_WORKBENCH_DATABASE_URL``, defaulting
to the main app ``DATABASE_URL``) so it can be split onto a separate
cluster later without code changes.
"""

from __future__ import annotations
