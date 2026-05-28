"""Tool definition schemas."""

from __future__ import annotations

import enum
from typing import Any

from pydantic import BaseModel, Field


class ToolTier(enum.StrEnum):
    """Tool loading tier — controls when tools are loaded into context."""

    ALWAYS = "always"  # Always loaded into agent context
    DEFERRED = "deferred"  # Loaded on demand via tool_search
    PROGRAMMATIC = "programmatic"  # Only loaded programmatically


class ToolCategory(enum.StrEnum):
    """Functional category for organizing tools."""

    ISSUE_TRACKING = "issue-tracking"
    CODE_ANALYSIS = "code-analysis"
    GIT = "git"
    COMMUNICATION = "communication"
    MONITORING = "monitoring"
    DESIGN = "design"
    SEARCH = "search"
    FILE = "file"
    TESTING = "testing"
    MEMORY = "memory"
    META = "meta"
    CUSTOM = "custom"


class ToolDefinition(BaseModel):
    """Definition of a tool available to agents."""

    name: str
    description: str = ""
    command_template: str | None = None
    function_ref: str | None = None
    tier: ToolTier = ToolTier.DEFERRED
    category: ToolCategory = ToolCategory.CUSTOM
    parameters_schema: dict[str, Any] = Field(default_factory=dict)
    token_estimate: int = 200
    mcp_server: str | None = None

    # MCP integration fields (NEURA-277)
    source: str = "builtin"  # "mcp", "builtin", "skill"
    input_schema: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    input_examples: list[dict[str, Any]] = Field(
        default_factory=list,
    )
    server_name: str | None = None
