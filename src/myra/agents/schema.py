"""Agent and tool definition schemas."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field


class ToolDefinition(BaseModel):
    """Definition of a tool available to agents."""

    name: str
    description: str = ""
    command_template: str | None = None
    function_ref: str | None = None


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
        pydantic.ValidationError: If the YAML content does not match the schema.
    """
    path = Path(path)
    with path.open() as f:
        data = yaml.safe_load(f)
    return AgentDefinition.model_validate(data)
