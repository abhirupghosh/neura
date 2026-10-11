"""Materialize only committed Git state, never imported configuration or dirty edits."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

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


def _private_parent(parent: Path) -> None:
    """The scratch directory's parent must be a real directory the recipient owns."""
    info = os.lstat(parent)
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) & 0o022
    ):
        raise SnapshotError("invalid_workspace")


def prepare_scratch_directory(destination: Path | None = None) -> Path:
    """Create a NEW empty private (0700) directory for a session without repository state.

    Sessions captured without a usable Git binding carry no repository state, so they
    never get a worktree. With no ``destination`` a fresh directory is created under
    ``~/.neura/native-scratch``; an explicit destination must not exist yet and its
    parent must be owned by the recipient and not group/world-writable. Creation is
    exclusive: an existing or raced-in path is refused, never reused or removed.
    """
    if sys.platform not in {"linux", "darwin"}:
        raise SnapshotError("unsupported_platform")
    try:
        if destination is None:
            parent = _absolute_path(Path.home() / ".neura" / "native-scratch", must_exist=False)
            for directory in reversed((parent, *parent.parents)):
                if not directory.exists():
                    with suppress(FileExistsError):
                        directory.mkdir(mode=0o700)
            _absolute_path(parent, must_exist=True)
            target = parent / uuid4().hex
        else:
            target = _absolute_path(destination, must_exist=False)
            _absolute_path(target.parent, must_exist=True)
        _private_parent(target.parent)
        target.mkdir(mode=0o700)
        return target
    except OSError:
        raise SnapshotError("invalid_workspace") from None


def verify_scratch_directory(path: Path) -> Path:
    """An existing scratch directory: real, recipient-owned, private (0700) and empty."""
    target = _absolute_path(path, must_exist=True)
    try:
        info = os.lstat(target)
        with os.scandir(target) as entries:
            empty = next(entries, None) is None
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077
            or not empty
        ):
            raise SnapshotError("invalid_workspace")
    except OSError:
        raise SnapshotError("invalid_workspace") from None
    return target
