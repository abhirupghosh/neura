"""Neura To-Do Layer (project 016) — hosted MCP write surface.

This package hosts the owner-scoped to-do MCP server
(:mod:`neura.todo.todo_mcp`). The data layer (``todos`` projection +
``todo_events`` append-only log + ``todo_sources`` +
``todo_priority_factors``) lives in :mod:`neura.db.models.todo` /
:mod:`neura.db.repositories.todo_repo`; this package is the
trust-boundary surface agents (and the brief reply-to-act loop) call.
"""

from __future__ import annotations

__all__: list[str] = []
