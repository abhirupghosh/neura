from __future__ import annotations

from pathlib import Path

import yaml

CONFIGS_DIR = Path(__file__).resolve().parents[2] / "mcp_servers"


class TestNotionMcpConfig:
    def test_yaml_loads_cleanly(self):
        config_path = CONFIGS_DIR / "notion.yaml"
        assert config_path.exists(), f"Config not found: {config_path}"
        data = yaml.safe_load(config_path.read_text())
        assert isinstance(data, dict)

    def test_required_fields_present(self):
        data = yaml.safe_load((CONFIGS_DIR / "notion.yaml").read_text())
        assert data["name"] == "notion"
        assert "transport" in data
        assert "env" in data

    def test_env_vars_documented(self):
        data = yaml.safe_load((CONFIGS_DIR / "notion.yaml").read_text())
        env = data.get("env", {})
        assert "NOTION_TOKEN" in env
        assert "NOTION_API_KEY" not in env

    def test_always_loaded_tools_defined(self):
        data = yaml.safe_load((CONFIGS_DIR / "notion.yaml").read_text())
        tools = data.get("always_loaded_tools", [])
        assert len(tools) > 0
        assert "search" in tools
        assert "get_page" in tools

    def test_config_format_matches_existing(self):
        """Verify notion config has same structure as linear config."""
        notion = yaml.safe_load((CONFIGS_DIR / "notion.yaml").read_text())
        linear_path = CONFIGS_DIR / "linear.yaml"
        if linear_path.exists():
            linear = yaml.safe_load(linear_path.read_text())
            # Both should have name, description, transport, env, categories
            shared_keys = ("name", "description", "transport", "env", "categories")
            for key in shared_keys:
                assert key in linear, f"linear config missing '{key}'"
                assert key in notion, f"notion config missing '{key}' (present in linear)"
