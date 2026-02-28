"""Tests for MCP config file management."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from unittest.mock import patch

from neura.agents.cli.mcp_config import (
    cleanup_mcp_config,
    create_mcp_config,
    load_project_mcp_servers,
)


class TestCreateMcpConfig:
    def test_creates_config_file(self):
        path = create_mcp_config("create-test")
        assert Path(path).exists()
        Path(path).unlink(missing_ok=True)

    def test_config_content_with_servers(self):
        path = create_mcp_config(
            "content-test",
            project_mcp_servers={"server1": {"command": "node"}},
            custom_servers={"server2": {"command": "python"}},
        )
        data = json.loads(Path(path).read_text())
        assert "mcpServers" in data
        assert "server1" in data["mcpServers"]
        assert "server2" in data["mcpServers"]
        assert data["mcpServers"]["server1"]["command"] == "node"
        assert data["mcpServers"]["server2"]["command"] == "python"
        Path(path).unlink(missing_ok=True)

    def test_empty_config(self):
        path = create_mcp_config("empty-test")
        data = json.loads(Path(path).read_text())
        assert data == {"mcpServers": {}}
        Path(path).unlink(missing_ok=True)

    def test_only_project_servers(self):
        path = create_mcp_config(
            "proj-only",
            project_mcp_servers={"greptile": {"command": "greptile-cli"}},
        )
        data = json.loads(Path(path).read_text())
        assert "greptile" in data["mcpServers"]
        assert len(data["mcpServers"]) == 1
        Path(path).unlink(missing_ok=True)

    def test_only_custom_servers(self):
        path = create_mcp_config(
            "custom-only",
            custom_servers={"my-server": {"command": "echo"}},
        )
        data = json.loads(Path(path).read_text())
        assert "my-server" in data["mcpServers"]
        Path(path).unlink(missing_ok=True)

    def test_custom_overrides_project(self):
        path = create_mcp_config(
            "override-test",
            project_mcp_servers={"srv": {"command": "old"}},
            custom_servers={"srv": {"command": "new"}},
        )
        data = json.loads(Path(path).read_text())
        # custom_servers should override project ones (dict.update)
        assert data["mcpServers"]["srv"]["command"] == "new"
        Path(path).unlink(missing_ok=True)

    def test_filename_contains_session_id(self):
        path = create_mcp_config("unique-session-42")
        assert "unique-session-42" in path
        Path(path).unlink(missing_ok=True)

    def test_config_is_valid_json(self):
        path = create_mcp_config("json-test")
        text = Path(path).read_text()
        # Should not raise
        json.loads(text)
        Path(path).unlink(missing_ok=True)


class TestLoadProjectMcpServers:
    def test_no_config_files(self, tmp_path):
        result = load_project_mcp_servers(str(tmp_path))
        assert isinstance(result, dict)

    def test_with_mcp_json(self, tmp_path):
        mcp_file = tmp_path / ".mcp.json"
        mcp_file.write_text(json.dumps({"mcpServers": {"test-server": {"command": "echo"}}}))
        result = load_project_mcp_servers(str(tmp_path))
        assert "test-server" in result
        assert result["test-server"]["command"] == "echo"

    def test_with_multiple_servers(self, tmp_path):
        mcp_file = tmp_path / ".mcp.json"
        servers = {
            "server-a": {"command": "node", "args": ["--stdio"]},
            "server-b": {"command": "python", "args": ["-m", "mcp"]},
        }
        mcp_file.write_text(json.dumps({"mcpServers": servers}))
        result = load_project_mcp_servers(str(tmp_path))
        assert len(result) >= 2
        assert "server-a" in result
        assert "server-b" in result

    def test_bad_json_in_project_file(self, tmp_path):
        mcp_file = tmp_path / ".mcp.json"
        mcp_file.write_text("not valid json {{{")
        # Source raises json.JSONDecodeError on invalid JSON
        import pytest

        with pytest.raises(json.JSONDecodeError):
            load_project_mcp_servers(str(tmp_path))

    def test_mcp_json_without_servers_key(self, tmp_path):
        mcp_file = tmp_path / ".mcp.json"
        mcp_file.write_text(json.dumps({"other": "data"}))
        result = load_project_mcp_servers(str(tmp_path))
        assert isinstance(result, dict)

    def test_nonexistent_project_dir(self):
        result = load_project_mcp_servers("/nonexistent/path")
        assert isinstance(result, dict)


class TestCleanupMcpConfig:
    def test_cleanup_existing_file(self):
        """Cleanup spawns a daemon thread with a 5s delay; patch sleep to run instantly."""
        path = create_mcp_config("cleanup-existing")
        assert Path(path).exists()
        with patch("neura.agents.cli.mcp_config.time.sleep"):
            cleanup_mcp_config("cleanup-existing")
            # Wait for the daemon thread to finish (it runs instantly with sleep patched)
            for t in threading.enumerate():
                if t.daemon and t.is_alive() and t.name != "MainThread":
                    t.join(timeout=2)
        assert not Path(path).exists()

    def test_cleanup_nonexistent_file(self):
        # Should not raise even for nonexistent files
        with patch("neura.agents.cli.mcp_config.time.sleep"):
            cleanup_mcp_config("definitely-nonexistent-session")
            for t in threading.enumerate():
                if t.daemon and t.is_alive() and t.name != "MainThread":
                    t.join(timeout=2)

    def test_cleanup_idempotent(self):
        """Two consecutive cleanups should both succeed without error."""
        path = create_mcp_config("cleanup-twice")
        with patch("neura.agents.cli.mcp_config.time.sleep"):
            cleanup_mcp_config("cleanup-twice")
            for t in threading.enumerate():
                if t.daemon and t.is_alive() and t.name != "MainThread":
                    t.join(timeout=2)
            cleanup_mcp_config("cleanup-twice")  # Second call should be fine
            for t in threading.enumerate():
                if t.daemon and t.is_alive() and t.name != "MainThread":
                    t.join(timeout=2)
        assert not Path(path).exists()
