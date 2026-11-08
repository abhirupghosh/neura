"""Execute the CI build-input decision against real commits, without an image build."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("event", "path", "operation", "build"),
    [
        ("pull_request", "docs/notes.md", "modify", False),
        ("pull_request", "uv.lock", "modify", True),
        ("pull_request", "src/neura/example.py", "modify", True),
        ("push", "docs/notes.md", "modify", True),
        ("pull_request", "alembic_telemetry.ini", "modify", True),
        ("pull_request", "alembic_telemetry.ini", "delete", True),
    ],
)
def test_image_preflight_runs_for_production_inputs_without_building_docs_only_prs(
    tmp_path: Path, event: str, path: str, operation: str, build: bool
):
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    step = next(
        s for s in workflow["jobs"]["docker-build"]["steps"] if s.get("id") == "build_inputs"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, env=env, text=True).strip()

    git("init", "-q")
    (repo / "README.md").write_text("baseline\n")
    changed = repo / path
    changed.parent.mkdir(parents=True, exist_ok=True)
    changed.write_text("baseline\n")
    git("add", "README.md", path)
    git("commit", "-qm", "baseline")
    base = git("rev-parse", "HEAD")
    if operation == "delete":
        changed.unlink()
    else:
        changed.write_text("changed\n")
    git("add", path)
    git("commit", "-qm", "change")
    output = tmp_path / "output"
    env.update(BASE_SHA=base, GITHUB_EVENT_NAME=event, GITHUB_OUTPUT=str(output))
    subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", step["run"]],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert output.read_text().strip() == f"build={str(build).lower()}"
