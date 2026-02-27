"""Agent and tool definition schemas."""

from __future__ import annotations

import enum
from pathlib import Path
from typing import Any

import yaml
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


class AgentDefinition(BaseModel):
    """Definition of an agent loaded from YAML configuration."""

    name: str
    description: str = ""
    backend: str
    model: str | None = None
    system_prompt: str = ""
    tools: list[str] = Field(default_factory=list)
    allowed_commands: list[str] = Field(default_factory=list)
    timeout_seconds: int = 300
    max_retries: int = 3


def load_agent_definition(path: str | Path) -> AgentDefinition:
    """Load an AgentDefinition from a YAML file.

    Args:
        path: Path to the YAML file.

    Returns:
        Parsed AgentDefinition.

    Raises:
        FileNotFoundError: If the file does not exist.
        yaml.YAMLError: If the file is not valid YAML.
        pydantic.ValidationError: If the YAML content does
            not match the schema.
    """
    path = Path(path)
    with path.open() as f:
        data = yaml.safe_load(f)
    return AgentDefinition.model_validate(data)
