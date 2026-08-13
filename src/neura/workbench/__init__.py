"""Consolidated ``/mcp/agent-workbench`` MCP server.

Replaces the trio of ``/mcp/agent-orchestrator`` (11 tools),
``/mcp/pr-evidence`` (7 tools), and ``/mcp/agent-memory`` (6 tools) with
a single 17-tool surface backed by two unified Postgres tables
(``agent_workbench.learning`` and ``agent_workbench.link``).

The three legacy servers stay mounted with ``[DEPRECATED -> ...]``
prefixes on every tool description so existing clients keep working
during the 4-week sunset window. A follow-up PR will drop the legacy
mounts + their original tables once telemetry shows no live traffic.

See ``docs/decisions/0021-agent-workbench-mcp-consolidation.md`` for
the design rationale (tool-surface pruning + schema unification).
"""

from __future__ import annotations

__all__: list[str] = []
