from __future__ import annotations

import stat
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"


class TestFrontendScript:
    def test_script_exists(self):
        script = SCRIPTS_DIR / "test-frontend.sh"
        assert script.exists(), f"test-frontend.sh not found at {script}"

    def test_script_executable(self):
        script = SCRIPTS_DIR / "test-frontend.sh"
        mode = script.stat().st_mode
        assert mode & stat.S_IXUSR, "Script should be executable by owner"

    def test_script_has_shebang(self):
        script = SCRIPTS_DIR / "test-frontend.sh"
        first_line = script.read_text().split("\n")[0]
        assert first_line.startswith("#!"), "Script should have a shebang line"

    def test_script_has_strict_mode(self):
        script = SCRIPTS_DIR / "test-frontend.sh"
        content = script.read_text()
        assert "set -euo pipefail" in content, "Script should use strict mode (set -euo pipefail)"

    def test_script_checks_frontend_dir(self):
        script = SCRIPTS_DIR / "test-frontend.sh"
        content = script.read_text()
        assert "FRONTEND_DIR" in content, "Script should reference FRONTEND_DIR"
        assert '! -d "$FRONTEND_DIR"' in content, "Script should check frontend dir exists"

    def test_script_runs_lint(self):
        script = SCRIPTS_DIR / "test-frontend.sh"
        content = script.read_text()
        assert "npm run lint" in content, "Script should run lint via npm"

    def test_script_runs_typecheck(self):
        script = SCRIPTS_DIR / "test-frontend.sh"
        content = script.read_text()
        assert "tsc --noEmit" in content, "Script should run TypeScript type checking"

    def test_script_installs_dependencies(self):
        script = SCRIPTS_DIR / "test-frontend.sh"
        content = script.read_text()
        assert "npm ci" in content or "npm install" in content, (
            "Script should install dependencies"
        )
