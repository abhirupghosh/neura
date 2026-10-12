"""Materialize only committed Git state, never imported configuration or dirty edits."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
from collections.abc import Mapping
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


def _run_git(
    repo: Path,
    *args: str,
    allowed_codes: tuple[int, ...] = (0,),
    extra_env: Mapping[str, str] | None = None,
    stdin: bytes | None = None,
) -> bytes:
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        }
    )
    environment.update(extra_env or {})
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
            input=stdin,
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise SnapshotError("git_failed") from None
    if result.returncode not in allowed_codes:
        raise SnapshotError("git_failed")
    return result.stdout


def _git(
    repo: Path,
    *args: str,
    allowed_codes: tuple[int, ...] = (0,),
    extra_env: Mapping[str, str] | None = None,
) -> str:
    output = _run_git(repo, *args, allowed_codes=allowed_codes, extra_env=extra_env)
    try:
        return output.decode("utf-8").strip()
    except UnicodeError:
        raise SnapshotError("git_failed") from None


# ``filter.<driver>.<key>``: the driver is everything between the first and last dot, and
# may be empty (``[filter ""]`` is ``filter..smudge``, selected by ``filter=`` in attributes).
_FILTER_KEY = re.compile(r"filter\.(.*)\.([^.]+)", re.DOTALL)
# What a neutralized driver must read back as: no command, and a missing one is no error.
_FILTER_NEUTRAL = (("smudge", ""), ("process", ""), ("clean", ""), ("required", "false"))
# GIT_ATTR_SOURCE (``git --attr-source``) arrived in Git 2.41; older Git ignores it.
_ATTR_SOURCE_GIT = (2, 41)
# check-attr values that name no driver/encoding (``filter=`` names the empty driver).
_NO_VALUE = {b"set", b"unset", b"unspecified"}


def _filter_driver(key: str) -> str:
    """The driver a ``filter.*`` config key configures; an unparseable key is refused."""
    match = _FILTER_KEY.fullmatch(key)
    if match is None:
        raise SnapshotError("unsafe_git_filters")
    return match.group(1)


def _filter_overrides(worktree: Path) -> dict[str, str]:
    """Command-scope Git config that disables every filter driver the worktree can see.

    The checked-out commit's ``.gitattributes`` choose which configured driver runs on
    checkout, and a driver's smudge/process command is a program (Git LFS configures one on
    most machines). Rather than refuse such repositories, the checkout runs with every
    driver Git can see overridden: an empty smudge/process runs nothing and
    ``required=false`` makes the missing filter a no-op instead of a failure, so files are
    written as their committed (clean) blobs.

    ``worktree`` must be the new, still unpopulated linked worktree, and the populate step
    must run there with the returned environment: config is read relative to the
    worktree's own gitdir (``.git/worktrees/<name>``), so ``includeIf "gitdir:"`` sections
    and ``config.worktree`` can differ from what the main checkout sees.

    The overrides use ``GIT_CONFIG_COUNT``/``GIT_CONFIG_KEY_n``/``GIT_CONFIG_VALUE_n``, not
    ``-c``: ``-c`` splits at the first ``=``, so a driver named ``a=b`` would be silently
    missed. They are read back through Git before use; a Git that ignores them (older than
    2.31), any driver left enabled or any ``filter.*`` key that names no driver refuses
    with ``unsafe_git_filters``.
    """
    listed = _run_git(
        worktree, "config", "-z", "--name-only", "--get-regexp", r"^filter\.", allowed_codes=(0, 1)
    )
    names = {
        _filter_driver(raw.decode("utf-8", "surrogateescape")) for raw in listed.split(b"\0") if raw
    }
    pairs = [
        (f"filter.{name}.{key}", value) for name in sorted(names) for key, value in _FILTER_NEUTRAL
    ]
    overrides = {"GIT_CONFIG_COUNT": str(len(pairs)), "GIT_LFS_SKIP_SMUDGE": "1"}
    for index, (key, value) in enumerate(pairs):
        overrides[f"GIT_CONFIG_KEY_{index}"] = key
        overrides[f"GIT_CONFIG_VALUE_{index}"] = value
    effective: dict[str, str] = {}
    readback = _run_git(
        worktree,
        "config",
        "-z",
        "--get-regexp",
        r"^filter\.",
        allowed_codes=(0, 1),
        extra_env=overrides,
    )
    for raw in readback.split(b"\0"):
        if raw:
            key, _, value = raw.decode("utf-8", "surrogateescape").partition("\n")
            effective[key] = value  # the last (command-scope) value is the one Git uses
            if _filter_driver(key) not in names:
                raise SnapshotError("unsafe_git_filters")
    if any(effective.get(key) != value for key, value in pairs):
        raise SnapshotError("unsafe_git_filters")
    return overrides


def _git_version(repo: Path) -> tuple[int, int]:
    """``(major, minor)`` of the Git on PATH; ``(0, 0)`` when it cannot be read."""
    match = re.match(r"git version (\d+)\.(\d+)", _git(repo, "version"))
    return (int(match[1]), int(match[2])) if match else (0, 0)


def _commit_attributes_ignored(worktree: Path) -> bool:
    """Whether ``prepare_worktree`` checked out without any ``.gitattributes``."""
    return _git_version(worktree) >= _ATTR_SOURCE_GIT


def _populate_environment(worktree: Path, overrides: Mapping[str, str]) -> dict[str, str]:
    """The filter overrides, plus (Git 2.41+) attributes read from the empty tree.

    With ``GIT_ATTR_SOURCE`` naming the empty tree, the commit's ``.gitattributes`` are not
    read at all, so no attribute it carries can select a driver even if one were missed.
    The consequence is a raw checkout: no ``eol``/``text`` line-ending conversion, no
    ``working-tree-encoding`` and no ``ident`` expansion (``raw_checkout_path_count``).
    """
    environment = dict(overrides)
    if _commit_attributes_ignored(worktree):
        empty_tree = _run_git(
            worktree, "hash-object", "-t", "tree", "--no-filters", "--stdin", stdin=b""
        )
        environment["GIT_ATTR_SOURCE"] = empty_tree.decode("ascii", "replace").strip()
    return environment


def _remove_worktree(repo: Path, target: Path) -> None:
    """Undo a worktree this preparation registered: only its new directory and its
    registration. ``--force`` skips the clean check, which could run clean filters; no
    ``prune``, which would also drop the recipient's other stale registrations."""
    with suppress(SnapshotError):
        _run_git(repo, "worktree", "remove", "--force", "--", str(target))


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
    # Register without checking out (no files written, no post-checkout hook), so the
    # filter drivers are enumerated, disabled and read back from the new worktree itself:
    # the same gitdir, config and environment the populating checkout then uses.
    _git(
        repo,
        "worktree",
        "add",
        "--no-checkout",
        "--detach",
        "--",
        str(target),
        binding.commit_sha,
    )
    try:
        environment = _populate_environment(target, _filter_overrides(target))
        _run_git(
            target,
            "reset",
            "--hard",
            "--no-recurse-submodules",
            "--quiet",
            binding.commit_sha,
            extra_env=environment,
        )
        if _git(target, "rev-parse", "--verify", "HEAD") != binding.commit_sha:
            raise SnapshotError("git_failed")
    except BaseException:
        _remove_worktree(repo, target)
        raise
    return target


def _check_attr(workspace: Path, *attributes: str) -> list[tuple[bytes, bytes, bytes]]:
    """``(path, attribute, value)`` for every tracked path; reads attributes, runs nothing.

    Attributes come from the checked-out ``.gitattributes`` and the index, which are the
    commit's own (written raw), not from ``GIT_ATTR_SOURCE``.
    """
    paths = _run_git(workspace, "ls-files", "-z")
    if not paths:
        return []
    output = _run_git(workspace, "check-attr", "-z", "--stdin", *attributes, stdin=paths)
    fields = output.split(b"\0")
    # Each answer is <path> NUL <attribute> NUL <value> NUL.
    return list(zip(fields[0::3], fields[1::3], fields[2::3], strict=False))


def filtered_path_count(workspace: Path) -> int:
    """Tracked paths in a prepared worktree whose ``filter`` attribute names a driver.

    ``prepare_worktree`` checks these out unfiltered (e.g. Git LFS pointer files), so the
    caller warns about them. ``filter=`` names the empty driver and counts; bare
    ``filter``, ``-filter`` and an unspecified one name none.
    """
    return sum(1 for _, _, value in _check_attr(workspace, "filter") if value not in _NO_VALUE)


def raw_checkout_path_count(workspace: Path) -> int:
    """Tracked paths whose checkout conversion ``prepare_worktree`` skipped.

    On Git 2.41+ the checkout ignores ``.gitattributes`` entirely (``GIT_ATTR_SOURCE``), so
    a path with ``eol=crlf`` is written with LF line endings, a ``working-tree-encoding``
    path in the blob's UTF-8 and an ``ident`` path without its ``$Id$`` expansion. On older
    Git attributes apply as usual and nothing is counted.
    """
    if not _commit_attributes_ignored(workspace):
        return 0
    converted = {
        path
        for path, attribute, value in _check_attr(
            workspace, "eol", "working-tree-encoding", "ident"
        )
        if (attribute == b"eol" and value == b"crlf")
        or (attribute == b"working-tree-encoding" and value not in _NO_VALUE | {b""})
        or (attribute == b"ident" and value == b"set")
    }
    return len(converted)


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
