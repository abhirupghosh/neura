"""Tests for PM2 deployment configuration and scripts."""

import os
import stat
import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestEcosystemConfig:
    """Tests for ecosystem.config.js."""

    def test_ecosystem_config_exists(self):
        path = PROJECT_ROOT / "ecosystem.config.js"
        assert path.exists(), "ecosystem.config.js must exist at project root"

    def test_ecosystem_config_valid_js_syntax(self):
        """Verify ecosystem.config.js is parseable as JS via node."""
        path = PROJECT_ROOT / "ecosystem.config.js"
        result = subprocess.run(
            ["node", "-e", f"require('{path}')"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"JS syntax error: {result.stderr}"

    def test_ecosystem_config_has_three_apps(self):
        """Verify the config exports three app definitions."""
        path = PROJECT_ROOT / "ecosystem.config.js"
        result = subprocess.run(
            [
                "node",
                "-e",
                f"const c = require('{path}'); "
                "if (!c.apps || c.apps.length !== 3) process.exit(1); "
                "console.log(JSON.stringify(c.apps.map(a => a.name)));",
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"Expected 3 apps, got error: {result.stderr}"
        assert "neura-frontend" in result.stdout
        assert "neura-api" in result.stdout
        assert "neura-worker" in result.stdout

    def test_ecosystem_config_app_settings(self):
        """Verify each app has required settings."""
        path = PROJECT_ROOT / "ecosystem.config.js"
        result = subprocess.run(
            [
                "node",
                "-e",
                f"const c = require('{path}'); "
                "c.apps.forEach(a => {"
                "  if (!a.name) throw new Error('missing name');"
                "  if (!a.script) throw new Error('missing script');"
                "  if (a.watch !== false) throw new Error('watch should be false');"
                "  if (a.merge_logs !== true) throw new Error('merge_logs should be true');"
                "  if (a.autorestart !== true) throw new Error('autorestart should be true');"
                "  if (!a.out_file) throw new Error('missing out_file');"
                "  if (!a.error_file) throw new Error('missing error_file');"
                "});",
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"App settings check failed: {result.stderr}"

    def test_api_app_runs_uvicorn(self):
        path = PROJECT_ROOT / "ecosystem.config.js"
        result = subprocess.run(
            [
                "node",
                "-e",
                f"const c = require('{path}'); "
                "const api = c.apps.find(a => a.name === 'neura-api'); "
                "const cmd = api.script + ' ' + api.args; "
                "if (!cmd.includes('uvicorn') || !cmd.includes('neura.main:app')) process.exit(1);",
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, "neura-api must run uvicorn with neura.main:app"

    def test_worker_app_runs_arq(self):
        path = PROJECT_ROOT / "ecosystem.config.js"
        result = subprocess.run(
            [
                "node",
                "-e",
                f"const c = require('{path}'); "
                "const w = c.apps.find(a => a.name === 'neura-worker'); "
                "const cmd = w.script + ' ' + w.args; "
                "if (!cmd.includes('neura.queue.run_worker')) process.exit(1);",
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, "neura-worker must run neura.queue.run_worker"


class TestSetupScript:
    """Tests for scripts/setup.sh."""

    def test_setup_script_exists(self):
        path = PROJECT_ROOT / "scripts" / "setup.sh"
        assert path.exists(), "scripts/setup.sh must exist"

    def test_setup_script_is_executable(self):
        path = PROJECT_ROOT / "scripts" / "setup.sh"
        mode = os.stat(path).st_mode
        assert mode & stat.S_IXUSR, "setup.sh must be executable"

    def test_setup_script_has_bash_shebang(self):
        path = PROJECT_ROOT / "scripts" / "setup.sh"
        first_line = path.read_text().splitlines()[0]
        assert first_line.startswith("#!/"), "setup.sh must have a shebang"
        assert "bash" in first_line, "setup.sh shebang must reference bash"

    def test_setup_script_checks_prerequisites(self):
        content = (PROJECT_ROOT / "scripts" / "setup.sh").read_text()
        assert "python3" in content or "python" in content
        assert "uv" in content
        assert "pm2" in content
        assert "redis" in content.lower()

    def test_setup_script_creates_directories(self):
        content = (PROJECT_ROOT / "scripts" / "setup.sh").read_text()
        assert "logs" in content
        assert "tmp" in content
        assert "mkdir" in content

    def test_setup_script_copies_env(self):
        content = (PROJECT_ROOT / "scripts" / "setup.sh").read_text()
        assert ".env.example" in content
        assert ".env" in content


class TestHealthCheckScript:
    """Tests for scripts/health_check.sh."""

    def test_health_check_script_exists(self):
        path = PROJECT_ROOT / "scripts" / "health_check.sh"
        assert path.exists(), "scripts/health_check.sh must exist"

    def test_health_check_script_is_executable(self):
        path = PROJECT_ROOT / "scripts" / "health_check.sh"
        mode = os.stat(path).st_mode
        assert mode & stat.S_IXUSR, "health_check.sh must be executable"

    def test_health_check_script_has_bash_shebang(self):
        path = PROJECT_ROOT / "scripts" / "health_check.sh"
        first_line = path.read_text().splitlines()[0]
        assert first_line.startswith("#!/"), "health_check.sh must have a shebang"
        assert "bash" in first_line, "health_check.sh shebang must reference bash"

    def test_health_check_checks_pm2(self):
        content = (PROJECT_ROOT / "scripts" / "health_check.sh").read_text()
        assert "pm2" in content
        assert "neura-api" in content or "neura-web" in content
        assert "neura-worker" in content

    def test_health_check_checks_health_endpoint(self):
        content = (PROJECT_ROOT / "scripts" / "health_check.sh").read_text()
        assert "/health" in content and "localhost" in content

    def test_health_check_checks_redis(self):
        content = (PROJECT_ROOT / "scripts" / "health_check.sh").read_text()
        assert "redis-cli" in content
        assert "ping" in content.lower() or "PING" in content

    def test_health_check_exits_with_correct_codes(self):
        content = (PROJECT_ROOT / "scripts" / "health_check.sh").read_text()
        assert "exit 0" in content
        assert "exit 1" in content
