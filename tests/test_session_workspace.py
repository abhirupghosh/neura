from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from neura.sessions import workspace
from neura.sessions.models import GitBinding
from neura.sessions.security import SnapshotError
from neura.sessions.workspace import prepare_worktree


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def test_git_process_ignores_external_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/untrusted/config")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "0")
    monkeypatch.setenv("GIT_WORK_TREE", "/untrusted/worktree")
    captured: dict = {}

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, "synthetic", "")

    monkeypatch.setattr(workspace.subprocess, "run", run)
    assert workspace._git(tmp_path, "rev-parse", "HEAD") == "synthetic"
    assert captured["env"]["GIT_CONFIG_GLOBAL"] == "/dev/null"
    assert captured["env"]["GIT_CONFIG_NOSYSTEM"] == "1"
    assert "GIT_WORK_TREE" not in captured["env"]


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, GitBinding]:
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init")
    (repo / "sample.txt").write_text("committed synthetic file\n")
    git(repo, "add", "sample.txt")
    git(
        repo,
        "-c",
        "user.name=Synthetic",
        "-c",
        "user.email=synthetic@example.test",
        "-c",
        "core.hooksPath=/dev/null",
        "commit",
        "-m",
        "synthetic fixture",
    )
    git(repo, "remote", "add", "origin", "git@github.com:example/sample.git")
    binding = GitBinding(
        repo_url="https://github.com/example/sample.git",
        commit_sha=git(repo, "rev-parse", "HEAD"),
        branch="synthetic",
        source_cwd="/source/repo",
        dirty=True,
    )
    return repo, binding


def test_exact_detached_sha_does_not_copy_dirty_files(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
) -> None:
    repo, binding = repository
    (repo / "sample.txt").write_text("uncommitted synthetic edit\n")
    original_branch = git(repo, "symbolic-ref", "HEAD")
    target = prepare_worktree(repo, tmp_path / "new-worktree", binding)
    assert git(target, "rev-parse", "HEAD") == binding.commit_sha
    assert (target / "sample.txt").read_text() == "committed synthetic file\n"
    assert git(repo, "symbolic-ref", "HEAD") == original_branch
    assert (repo / "sample.txt").read_text() == "uncommitted synthetic edit\n"
    assert (
        subprocess.run(
            ["git", "-C", str(target), "symbolic-ref", "-q", "HEAD"],
            capture_output=True,
        ).returncode
        != 0
    )


def test_destination_never_overwritten(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
) -> None:
    repo, binding = repository
    destination = tmp_path / "occupied"
    destination.mkdir()
    (destination / "keep.txt").write_text("recipient file")
    with pytest.raises(SnapshotError):
        prepare_worktree(repo, destination, binding)
    assert (destination / "keep.txt").read_text() == "recipient file"


def test_repository_mismatch_missing_sha_and_options(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
) -> None:
    repo, binding = repository
    for updates in (
        {"repo_url": "https://github.com/other/repo.git"},
        {"commit_sha": "f" * 40},
        {"commit_sha": "--help"},
        {"repo_url": "https://synthetic@github.com/example/sample.git"},
    ):
        with pytest.raises(SnapshotError):
            prepare_worktree(repo, tmp_path / "new-worktree", binding.model_copy(update=updates))
        assert not (tmp_path / "new-worktree").exists()


def test_hooks_and_filters_cannot_execute(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
) -> None:
    repo, binding = repository
    sentinel = tmp_path / "hook-ran"
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.write_text(f'#!/bin/sh\ntouch "{sentinel}"\n')
    hook.chmod(0o755)
    prepare_worktree(repo, tmp_path / "safe-worktree", binding)
    assert not sentinel.exists()
    git(repo, "config", "filter.synthetic.smudge", f'touch "{sentinel}"')
    with pytest.raises(SnapshotError):
        prepare_worktree(repo, tmp_path / "filtered-worktree", binding)
    assert not sentinel.exists()


def test_symlink_destination_and_parent_rejected(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
) -> None:
    repo, binding = repository
    link = tmp_path / "link"
    link.symlink_to(repo, target_is_directory=True)
    with pytest.raises(SnapshotError):
        prepare_worktree(repo, link, binding)
    with pytest.raises(SnapshotError):
        prepare_worktree(repo, link / "new-worktree", binding)
