"""Parses agent outputs into common format."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentOutput:
    """Parsed output from any coding agent provider."""

    commits: list[str] = field(default_factory=list)
    files_changed: list[str] = field(default_factory=list)
    test_results: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    raw_output: str = ""


def parse_codex_output(lines: list[str]) -> AgentOutput:
    """Parse JSONL output from the Codex bridge."""
    output = AgentOutput()
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            output.raw_output += line + "\n"
            continue

        event_type = event.get("type", "")
        if event_type == "commit":
            output.commits.append(event.get("sha", ""))
        elif event_type == "completion":
            output.raw_output = event.get("output", "")
            output.files_changed = event.get("files_changed", [])
            output.commits = event.get("commits", [])
        elif event_type == "error":
            output.errors.append(event.get("message", ""))
        elif event_type == "tool_call":
            pass  # Tracked separately
        elif event_type == "tool_result":
            pass

    return output


def parse_claude_sdk_output(result: Any) -> AgentOutput:
    """Parse output from Claude Agent SDK result."""
    output = AgentOutput()
    if hasattr(result, "output"):
        output.raw_output = result.output or ""
    if hasattr(result, "error") and result.error:
        output.errors.append(result.error)
    return output
