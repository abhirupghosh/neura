from __future__ import annotations

from pathlib import Path

from neura.config import Settings


class TestConfigIsolation:
    def test_log_dir_default(self):
        s = Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test")
        assert isinstance(s.LOG_DIR, Path)

    def test_log_dir_default_value(self):
        s = Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test")
        assert Path("/tmp/neura/logs") == s.LOG_DIR

    def test_worker_port_default(self):
        s = Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test")
        assert s.WORKER_PORT == 8001

    def test_port_configurable(self):
        s = Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test", PORT=9000)
        assert s.PORT == 9000

    def test_worker_port_configurable(self):
        s = Settings(
            _env_file=None, GITHUB_WEBHOOK_SECRET="test", WORKER_PORT=9001
        )
        assert s.WORKER_PORT == 9001

    def test_worktree_id_default_empty(self):
        s = Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test")
        assert s.WORKTREE_ID == ""

    def test_worktree_id_configurable(self):
        s = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            WORKTREE_ID="my-worktree",
        )
        assert s.WORKTREE_ID == "my-worktree"

    def test_log_dir_configurable(self):
        s = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            LOG_DIR="/var/log/neura",
        )
        assert Path("/var/log/neura") == s.LOG_DIR


class TestDeployScript:
    def test_deploy_script_exists(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "deploy.sh"
        assert script.exists()

    def test_deploy_script_executable(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "deploy.sh"
        assert script.stat().st_mode & 0o111  # Has execute bit
