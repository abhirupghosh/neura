"""Agent Orchestrator — ticket claim, progress, ask-user, learning store.

Phase 1 of project 013 (MCP Ticket Orchestration). This package owns the
Postgres-side primitives for the ``agent_orchestrator`` schema and the
async repositories over it. The hosted MCP server (``/mcp/agent-orchestrator``)
lands in PR 2; this module ships the schema + repos in isolation so
they can be exercised by unit tests, future HTTP routers, and the MCP
tool implementations without circular dependencies.

Layout
------
``models``
    Pydantic v2 records (one per table). UUIDs are surfaced as ``str``
    so JSON round-trips are zero-config and MCP tool schemas stay clean.
``errors``
    Custom exceptions raised by repository methods (claim conflicts,
    heartbeat-on-released claims, double-answer attempts).
``repositories``
    Async asyncpg-backed repos. One class per table; static SQL with
    positional parameters; no string interpolation of user values.

Schema lives under the ``agent_orchestrator`` Postgres schema. Migration
``037_agent_orchestrator`` creates it; the unique partial index
``uq_ticket_claim_active`` is the atomic guard for single-active-claim
per Linear issue (ADR-0017).
"""

from __future__ import annotations
