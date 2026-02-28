"""Agent Orchestrator — session lifecycle for CLI agent backends."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from neura.agents.cli.process_manager import SessionStatus


@dataclass
class SessionMetadata:
    """Metadata tracked for each CLI agent session."""

    session_id: str
    tool: str
    name: str
    status: SessionStatus
    worktree_path: str
    branch: str
    base_commit: str
    base_branch: str
    agent_session_id: str | None = None
    mcp_config_path: str | None = None
    created_at: float = field(default_factory=time.time)
    exit_code: int | None = None
    total_cost_usd: float | None = None
    duration_ms: int | None = None
