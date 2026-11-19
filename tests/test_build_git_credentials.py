"""Exercise the Docker builder's Git auth with Git itself and synthetic tokens."""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HARNESS_TOKEN = "harness-test"
REVIEW_TOKEN = "review-test"


@pytest.fixture
def build_env(tmp_path: Path) -> dict[str, str]:
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GH_TOKEN": HARNESS_TOKEN,
        "NEURA_REVIEW_REPO_TOKEN": REVIEW_TOKEN,
        "NEURA_BUILD_SECRET_DIR": str(tmp_path / "build-secrets"),
    }
    # Replay only builder auth configuration, never installs, network or app startup.
    dockerfile = (ROOT / "Dockerfile").read_text().split("# ---- runtime:")[0]
    logical = dockerfile.replace("\\\n", " ").splitlines()
    for line in logical:
        if line.startswith("ENV "):
            for item in shlex.split(line[4:]):
                key, value = item.split("=", 1)
                if value == "/usr/local/bin/neura-build-credentials":
                    value = str(ROOT / "scripts/git-credential-build.sh")
                env[key] = value
        elif line.startswith("RUN ") and "git config" in line:
            subprocess.run(["sh", "-c", line[4:]], env=env, check=True, capture_output=True)
    return env


def credential(env: dict[str, str], repo: str, host: str = "github.com"):
    url = f"https://{host}/{repo}"
    effective = subprocess.check_output(
        ["git", "ls-remote", "--get-url", url], env=env, text=True
    ).strip()
    result = subprocess.run(
        ["git", "credential", "fill"],
        input=f"url={effective}\n\n",
        env=env,
        text=True,
        capture_output=True,
        timeout=5,
    )
    fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    return effective, result, fields


@pytest.mark.parametrize("suffix", [".git", "", ".git/"])
@pytest.mark.parametrize("repo", ["neura-review", "codebase-knowledge", "review-corpus"])
def test_reviewer_uses_its_own_read_credential(build_env, repo, suffix):
    # The review packer inputs (scripts/fetch-review-inputs.sh) share the reviewer's credential.
    _, result, fields = credential(build_env, f"abhirupghosh/{repo}{suffix}")
    assert result.returncode == 0
    assert fields["password"] == REVIEW_TOKEN


def test_harness_keeps_its_existing_credential(build_env):
    _, result, fields = credential(build_env, "abhirupghosh/neura-harness.git")
    assert result.returncode == 0
    assert fields["password"] == HARNESS_TOKEN


def test_git_remote_urls_do_not_embed_build_tokens(build_env):
    url, _, _ = credential(build_env, "abhirupghosh/neura-review.git")
    assert url == "https://github.com/abhirupghosh/neura-review.git"


@pytest.mark.parametrize(
    ("host", "repo"),
    [
        ("github.com", "other/project.git"),
        ("github.com", "abhirupghosh/review-corpus-private.git"),
        ("example.com", "abhirupghosh/neura-review.git"),
        ("example.com", "abhirupghosh/codebase-knowledge.git"),
    ],
)
def test_other_hosts_and_repositories_receive_no_credential(build_env, host, repo):
    _, result, fields = credential(build_env, repo, host)
    assert result.returncode != 0
    assert "password" not in fields


def test_missing_reviewer_token_retains_legacy_broad_token_support(build_env):
    build_env.pop("NEURA_REVIEW_REPO_TOKEN")
    _, result, fields = credential(build_env, "abhirupghosh/neura-review.git")
    assert result.returncode == 0
    assert fields["password"] == HARNESS_TOKEN


@pytest.mark.parametrize(
    ("name", "repo"),
    [
        ("GH_TOKEN", "abhirupghosh/neura-harness.git"),
        ("NEURA_REVIEW_REPO_TOKEN", "abhirupghosh/neura-review.git"),
    ],
)
def test_secret_mount_takes_precedence_over_build_argument(build_env, name, repo):
    secrets = Path(build_env["NEURA_BUILD_SECRET_DIR"])
    secrets.mkdir()
    (secrets / name).write_text("synthetic-mounted-credential\n")
    _, result, fields = credential(build_env, repo)
    assert result.returncode == 0
    assert fields["password"] == "synthetic-mounted-credential"


def test_missing_credentials_fail_without_prompting(build_env):
    build_env.pop("GH_TOKEN")
    build_env.pop("NEURA_REVIEW_REPO_TOKEN")
    _, result, fields = credential(build_env, "abhirupghosh/neura-review.git")
    assert result.returncode != 0
    assert "password" not in fields
