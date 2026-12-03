"""Exercise the actual CI build step and its Railway-compatible source."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_ci_builds_without_credentials_and_secret_mounts_render_cleanly(tmp_path):
    shutil.copytree(ROOT / "scripts", tmp_path / "scripts")
    shutil.copyfile(ROOT / "Dockerfile", tmp_path / "Dockerfile")
    docker = tmp_path / "docker"
    docker.write_text(
        f"#!{sys.executable}\n"
        "import json,sys\n"
        "from pathlib import Path\n"
        "Path('docker-args.json').write_text(json.dumps(sys.argv[1:]))\n"
    )
    docker.chmod(0o755)
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    step = next(
        s
        for s in workflow["jobs"]["docker-build"]["steps"]
        if s.get("name") == "Build production image"
    )
    subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", step["run"]],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "RUNNER_TEMP": str(tmp_path),
        },
        capture_output=True,
        text=True,
        check=True,
    )
    # Public CI builds the image without private credentials.
    args = json.loads((tmp_path / "docker-args.json").read_text())
    assert args == ["build", "-t", "neura-api:ci", "."]
    # Builds that do hold credentials render secret mounts with scripts/dockerfile-ci.py.
    subprocess.run(
        [sys.executable, "scripts/dockerfile-ci.py"],
        cwd=tmp_path,
        stdout=(tmp_path / "Dockerfile.ci").open("w"),
        check=True,
    )
    original = (ROOT / "Dockerfile").read_text()
    rendered = (tmp_path / "Dockerfile.ci").read_text()
    assert "--mount=type=secret" not in original
    # Both dependency installs and the review packer input fetch read private repositories.
    assert rendered.count("--mount=type=secret,id=GH_TOKEN") == 3
    assert rendered.count("--mount=type=secret,id=NEURA_REVIEW_REPO_TOKEN") == 3
    mounts = "--mount=type=secret,id=GH_TOKEN --mount=type=secret,id=NEURA_REVIEW_REPO_TOKEN "
    assert f"RUN {mounts}neura-fetch-review-inputs /app/review-inputs" in rendered
    assert rendered.replace(mounts, "") == original
    assert rendered.split("# ---- runtime:")[1] == original.split("# ---- runtime:")[1]


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "extra",
        "flags",
        "lowercase",
        "spaces",
        "indent",
        "stage",
        "heredoc",
        "json",
        "fetch_missing",
        "fetch_extra",
    ],
)
def test_ci_refuses_unrecognized_dependency_installs(tmp_path, change):
    source = (ROOT / "Dockerfile").read_text()
    command = "RUN uv sync --no-dev --no-editable --no-install-project"
    if change == "missing":
        source = source.replace(command, "RUN true")
    elif change == "extra":
        source += "\nRUN uv sync\n"
    elif change == "flags":
        source = source.replace(command, command + " --offline")
    elif change in {"lowercase", "spaces", "indent"}:
        source += {
            "lowercase": "\nrun uv sync\n",
            "spaces": "\nRUN  uv sync\n",
            "indent": "\n  RUN uv sync\n",
        }[change]
    elif change == "stage":
        source = source.replace(command, "RUN true") + "\n" + command + "\n"
    elif change == "fetch_missing":
        source = source.replace("RUN neura-fetch-review-inputs /app/review-inputs", "RUN true")
    elif change == "fetch_extra":
        source += "\nRUN neura-fetch-review-inputs /tmp/again\n"
    elif change == "heredoc":
        source += "\nRUN <<EOF\nuv sync\nEOF\n"
    else:
        source += '\nRUN ["uv", "sync"]\n'
    (tmp_path / "Dockerfile").write_text(source)
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/dockerfile-ci.py")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert result.stdout == ""
