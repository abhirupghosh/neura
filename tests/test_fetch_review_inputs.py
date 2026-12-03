"""The builder step that bakes the review packer's inputs, run against local Git repositories."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/fetch-review-inputs.sh"


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return out.stdout.strip()


def _repo(path: Path, files: dict[str, str]) -> str:
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@example.com")
    _git(path, "config", "user.name", "t")
    # What GitHub allows: partial clone filters and fetching a pinned commit by id.
    _git(path, "config", "uploadpack.allowFilter", "true")
    _git(path, "config", "uploadpack.allowAnySHA1InWant", "true")
    for rel, text in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text)
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "pinned")
    return _git(path, "rev-parse", "HEAD")


def _pins() -> dict[str, str]:
    text = SCRIPT.read_text()
    return dict(re.findall(r"^([A-Z_]+)=(\S+)$", text, re.M))


def test_pins_are_full_commit_ids_of_the_private_repositories():
    pins = _pins()
    assert pins["KB_REPO"] == "https://github.com/abhirupghosh/codebase-knowledge.git"
    assert pins["CORPUS_REPO"] == "https://github.com/abhirupghosh/review-corpus.git"
    assert re.fullmatch(r"[0-9a-f]{40}", pins["KB_COMMIT"])
    assert re.fullmatch(r"[0-9a-f]{40}", pins["CORPUS_COMMIT"])
    assert pins["TAXONOMY"] == "taxonomy/taxonomy.json"


@pytest.fixture
def sources(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    kb_files = {
        "README.md": "top-level docs the packer never reads\n",
        "MANIFEST.json": "{}\n",
        "widget/_meta.json": '{"docsVersion": "7"}\n',
        "widget/index.md": "# Widget\n",
        "widget/docs/api.md": "# API\n\n## Routes\n\nReferences: `app.py`\n",
        "widget/rules.json": "{}\n",
    }
    corpus_files = {
        "taxonomy/taxonomy.json": '{"version": 1}\n',
        "src/review_corpus/eval/data/split.json": '{"units": []}\n',
        "docs/themes-report-dev.md": "# Code review themes, dev split only\n",
        "data-note.md": "corpus text\n",
    }
    kb = _repo(tmp_path / "src-kb", kb_files)
    corpus = _repo(tmp_path / "src-corpus", corpus_files)
    script = SCRIPT.read_text()
    for key, value in {
        "KB_REPO": f"file://{tmp_path / 'src-kb'}",
        "KB_COMMIT": kb,
        "CORPUS_REPO": f"file://{tmp_path / 'src-corpus'}",
        "CORPUS_COMMIT": corpus,
    }.items():
        script, n = re.subn(rf"^{key}=\S+$", f"{key}={value}", script, flags=re.M)
        assert n == 1
    local = tmp_path / "fetch.sh"
    local.write_text(script)
    local.chmod(0o755)
    # Advance both sources past the pin: the script must still check out the pinned commit.
    for name in ("src-kb", "src-corpus"):
        (tmp_path / name / "later.md").write_text("after the pin\n")
        _git(tmp_path / name, "add", "-A")
        _git(tmp_path / name, "commit", "-q", "-m", "later")
    return local, {"kb": kb, "corpus": corpus}


def _env(tmp_path: Path) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "file",
        # A reviewer credential must be present or the script skips the fetch.
        "NEURA_REVIEW_REPO_TOKEN": "test-token",
    }


def test_fetches_only_what_the_packer_reads_at_the_pinned_commits(tmp_path, sources):
    script, pins = sources
    out = tmp_path / "out" / "review-inputs"
    subprocess.run([str(script), str(out)], env=_env(tmp_path), check=True, capture_output=True)

    kb = out / "codebase-knowledge"
    files = sorted(
        p.relative_to(out).as_posix()
        for p in out.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(out).parts
    )
    assert files == [
        "codebase-knowledge/widget/_meta.json",
        "codebase-knowledge/widget/docs/api.md",
        "codebase-knowledge/widget/index.md",
        "pins.json",
        "review-corpus/taxonomy/taxonomy.json",
    ]
    assert _git(kb, "rev-parse", "HEAD") == pins["kb"]
    assert _git(kb, "remote") == ""  # nothing can fetch at runtime
    assert (out / "review-corpus/taxonomy/taxonomy.json").read_text() == '{"version": 1}\n'
    assert json.loads((out / "pins.json").read_text()) == {
        "codebase-knowledge": pins["kb"],
        "review-corpus": pins["corpus"],
    }


def test_an_unreachable_pin_fails_the_build(tmp_path, sources):
    script, _ = sources
    text = re.sub(r"^KB_COMMIT=\S+$", "KB_COMMIT=" + "0" * 40, script.read_text(), flags=re.M)
    script.write_text(text)
    result = subprocess.run(
        [str(script), str(tmp_path / "out")], env=_env(tmp_path), capture_output=True, text=True
    )
    assert result.returncode != 0


def test_refuses_to_reuse_an_existing_directory(tmp_path, sources):
    script, _ = sources
    (tmp_path / "out").mkdir()
    result = subprocess.run(
        [str(script), str(tmp_path / "out")], env=_env(tmp_path), capture_output=True, text=True
    )
    assert result.returncode != 0
    assert "already exists" in result.stderr


def test_without_a_reviewer_credential_the_fetch_is_skipped(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts/fetch-review-inputs.sh"
    env = {k: v for k, v in _env(tmp_path).items() if k != "NEURA_REVIEW_REPO_TOKEN"}
    env["NEURA_BUILD_SECRET_DIR"] = str(tmp_path / "no-secrets")
    out = tmp_path / "out"
    result = subprocess.run([str(script), str(out)], env=env, capture_output=True, text=True)
    assert result.returncode == 0
    assert out.is_dir()
    assert list(out.iterdir()) == []
