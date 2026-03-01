from __future__ import annotations

from pathlib import Path

import yaml

AGENT_YAML = Path(__file__).resolve().parents[1] / ".neura" / "agent.yaml"


class TestAgentYaml:
    def test_yaml_loads_cleanly(self):
        assert AGENT_YAML.exists(), f"agent.yaml not found at {AGENT_YAML}"
        data = yaml.safe_load(AGENT_YAML.read_text())
        assert isinstance(data, dict)

    def test_required_fields_present(self):
        data = yaml.safe_load(AGENT_YAML.read_text())
        required = [
            "repo",
            "language",
            "framework",
            "test_command",
            "lint_command",
            "format_command",
            "build_command",
        ]
        for field in required:
            assert field in data, f"Missing required field: {field}"

    def test_commands_use_uv(self):
        """Verify commands use uv (not make), matching CLAUDE.md."""
        data = yaml.safe_load(AGENT_YAML.read_text())
        assert "uv run pytest" in data["test_command"]
        assert "uv run ruff" in data["lint_command"]
        assert "uv" in data["build_command"]

    def test_port_and_log_support_env_overrides(self):
        data = yaml.safe_load(AGENT_YAML.read_text())
        # These should contain env var references for per-worktree override
        log_dir = data.get("log_dir", "")
        api_port = str(data.get("api_port", ""))
        assert "LOG_DIR" in log_dir or "${" in log_dir
        assert "API_PORT" in api_port or "${" in api_port
