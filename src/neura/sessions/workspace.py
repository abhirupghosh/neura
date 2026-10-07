"""Materialize only committed Git state, never imported configuration or dirty edits."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from neura.sessions.models import GitBinding
from neura.sessions.security import SnapshotError, canonical_repo_identity, validate_git_binding


def _absolute_path(path: Path, *, must_exist: bool) -> Path:
    path = Path(path)
    if not path.is_absolute() or any(part in {".", ".."} for part in path.parts):
        raise SnapshotError("invalid_workspace")
    if any(ord(char) < 32 for char in str(path)):
        raise SnapshotError("invalid_workspace")
    for component in (path, *path.parents):
        if component.is_symlink():
            raise SnapshotError("invalid_workspace")
    if must_exist and not path.is_dir():
        raise SnapshotError("invalid_workspace")
    return path


def _git(repo: Path, *args: str, allowed_codes: tuple[int, ...] = (0,)) -> str:
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        }
    )
    try:
        result = subprocess.run(
            [
                "git",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "submodule.recurse=false",
                "-c",
                "protocol.allow=never",
                "-C",
                str(repo),
                *args,
            ],
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise SnapshotError("git_failed") from None
    if result.returncode not in allowed_codes:
        raise SnapshotError("git_failed")
    return result.stdout.strip()


def prepare_worktree(local_repo: Path, destination: Path, binding: GitBinding) -> Path:
    """Create a NEW detached worktree at an already-present exact SHA; never clone/fetch.

    Recipient dirty state is preserved (not modified). Source dirty state must be warned
    about by the launch adapter: this checkout cannot reproduce uncommitted edits.
    The caller must own the parent directory and serialize local workspace preparations.
    """
    if sys.platform not in {"linux", "darwin"}:
        raise SnapshotError("unsupported_platform")
    try:
        binding = GitBinding.model_validate(binding.model_dump())
    except (ValueError, AttributeError):
        raise SnapshotError("invalid_repository") from None
    validate_git_binding(binding)
    repo = _absolute_path(local_repo, must_exist=True)
    target = _absolute_path(destination, must_exist=False)
    _absolute_path(target.parent, must_exist=True)
    if target.exists() or os.path.lexists(target):
        raise SnapshotError("invalid_workspace")
    if _git(repo, "rev-parse", "--show-toplevel") != str(repo):
        raise SnapshotError("invalid_repository")
    remote = _git(repo, "config", "--get", "remote.origin.url")
    if canonical_repo_identity(remote) != canonical_repo_identity(binding.repo_url):
        raise SnapshotError("invalid_repository")
    # Local filters can execute programs during checkout, even with hooks disabled.
    filters = _git(
        repo,
        "config",
        "--get-regexp",
        r"^filter\..*\.(smudge|process|required)$",
        allowed_codes=(0, 1),
    )
    if filters:
        raise SnapshotError("unsafe_state")
    try:
        actual = _git(
            repo, "rev-parse", "--verify", "--end-of-options", f"{binding.commit_sha}^{{commit}}"
        )
    except SnapshotError:
        raise SnapshotError("missing_commit") from None
    if actual != binding.commit_sha:
        raise SnapshotError("missing_commit")
    # mkdir is exclusive: a raced-in file/directory is never accepted or removed.
    try:
        target.mkdir(mode=0o700)
    except OSError:
        raise SnapshotError("invalid_workspace") from None
    _git(repo, "worktree", "add", "--detach", "--", str(target), binding.commit_sha)
    if _git(target, "rev-parse", "--verify", "HEAD") != binding.commit_sha:
        raise SnapshotError("git_failed")
    return target
