"""Tests for agent isolation config fields and CLI script."""

from __future__ import annotations

from pathlib import Path

from neura.config import Settings


class TestAgentSlotConfig:
    def test_agent_slot_default_empty(self):
        s = Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test")
        assert s.AGENT_SLOT == ""

    def test_agent_slot_configurable(self):
        s = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            AGENT_SLOT="agent-1",
        )
        assert s.AGENT_SLOT == "agent-1"

    def test_backend_port_default(self):
        s = Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test")
        assert s.BACKEND_PORT == 7892

    def test_backend_port_configurable(self):
        s = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BACKEND_PORT=7902,
        )
        assert s.BACKEND_PORT == 7902

    def test_redis_key_prefix_default_empty(self):
        s = Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test")
        assert s.REDIS_KEY_PREFIX == ""

    def test_redis_key_prefix_configurable(self):
        s = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            REDIS_KEY_PREFIX="agent-1",
        )
        assert s.REDIS_KEY_PREFIX == "agent-1"

    def test_agent_slot_from_env(self, monkeypatch):
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test")
        monkeypatch.setenv("AGENT_SLOT", "my-agent")
        monkeypatch.setenv("BACKEND_PORT", "7912")
        monkeypatch.setenv("REDIS_KEY_PREFIX", "my-agent")
        s = Settings(_env_file=None)
        assert s.AGENT_SLOT == "my-agent"
        assert s.BACKEND_PORT == 7912
        assert s.REDIS_KEY_PREFIX == "my-agent"


class TestAgentEnvScript:
    def test_agent_env_script_exists(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "agent-env.sh"
        assert script.exists()

    def test_agent_env_script_executable(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "agent-env.sh"
        assert script.stat().st_mode & 0o111
