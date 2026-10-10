"""Automatic capture/backfill of existing native stores, never telemetry reconstruction.

Default roots honor CLAUDE_CONFIG_DIR, CODEX_HOME and GROK_HOME under the user's
home. Overrides select disposable native stores, not arbitrary upload files.
Consumers must surface CaptureGap outcomes and persist uploads only after the
service's employee authorization/encryption boundary. This module writes nothing.
Devin hosted sessions cannot be discovered from these local stores; registration
and SAME-HOSTED-SESSION authorization belong to the hosted integration.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping, MutableSet
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from neura.sessions.capture_policy import _codex_context
from neura.sessions.models import (
    MAX_ARTIFACT_BYTES,
    MAX_ARTIFACTS,
    MAX_SNAPSHOT_BYTES,
    ArtifactRef,
    GitBinding,
    NativeArtifact,
    SessionSnapshot,
    SnapshotManifest,
)
from neura.sessions.security import (
    DiskFiles,
    SnapshotError,
    _load_json,
    _scan_native,
    canonical_repo_identity,
    manifest_of,
    read_native_artifact,
    validate_git_binding,
    validate_manifest,
    validate_snapshot,
)

NativeProvider = Literal["claude", "codex", "grok"]
_UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
_ROLLOUT = re.compile(rf"rollout-\d{{4}}-\d{{2}}-\d{{2}}T\d{{2}}-\d{{2}}-\d{{2}}-({_UUID})\.jsonl")
_ROOTS = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "grok": "GROK_HOME"}
_SCAN_LIMIT = 10000
_CACHE_LIMIT = 1024
_logger = logging.getLogger(__name__)
_OMISSIONS = (
    "Source auth, configuration, hooks, MCP and workspace files are excluded.",
    "Dirty workspace content is never transferred; only committed Git state is reproducible.",
    "Source activity is inferred from native-file timestamps, not a live-process guarantee.",
)


@dataclass(frozen=True)
class CaptureGap:
    """Safe omission report: no paths, native bytes or input-derived error text."""

    provider: str
    code: str
    message: str


@dataclass(frozen=True)
class NativeSession:
    """Discovery descriptor; capture rechecks its home, root and native path."""

    provider: NativeProvider
    external_session_id: str
    home: Path = field(repr=False)
    root: Path = field(repr=False)
    path: str = field(repr=False)


@dataclass(frozen=True, repr=False)
class _CaptureEntry:
    inventory: dict[str, tuple[int, ...]]
    cwd: Path
    commit_sha: str
    witness: str
    fingerprint: str
    hostname: str


class SpooledSnapshot:
    """A captured snapshot whose native bytes live in a private local spool directory.

    Only the manifest (paths, hashes, sizes) is in memory; ``files`` reads one file
    on demand. Call ``close()`` (or use ``with``) to delete the spool.
    """

    def __init__(self, manifest: SnapshotManifest, root: Path, owned: bool = True) -> None:
        self.manifest = manifest
        self.root = root
        self.files = DiskFiles(root, tuple(ref.path for ref in manifest.artifacts))
        self._owned = owned

    @property
    def provider(self) -> str:
        return self.manifest.provider

    def to_inline(self) -> SessionSnapshot:
        """Materialize a version-one inline snapshot (small sessions and tests only)."""
        payload = self.manifest.model_dump(exclude={"artifacts"})
        payload["artifacts"] = tuple(
            NativeArtifact(
                path=ref.path,
                data_base64=base64.b64encode(self.files[ref.path]).decode("ascii"),
                sha256=ref.sha256,
            )
            for ref in self.manifest.artifacts
        )
        return validate_snapshot(payload)

    def close(self) -> None:
        if self._owned:
            shutil.rmtree(self.root, ignore_errors=True)
            self._owned = False

    def __enter__(self) -> SpooledSnapshot:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def new_spool(parent: Path | None = None) -> Path:
    """Private (0700) spool directory for native bytes in transit."""
    return Path(tempfile.mkdtemp(prefix="neura-native-", dir=parent))


def _spool_write(root: Path, path: str, data: bytes) -> None:
    target = root / path
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(data)


class CaptureCache:
    """Bounded, caller-owned acknowledged signatures; no artifacts or credentials."""

    def __init__(self) -> None:
        self._entries: OrderedDict[NativeSession, _CaptureEntry] = OrderedDict()

    def _remember(self, session: NativeSession, entry: _CaptureEntry) -> None:
        self._entries[session] = entry
        self._entries.move_to_end(session)
        while len(self._entries) > _CACHE_LIMIT:
            self._entries.popitem(last=False)


def _cache_inventory(session: NativeSession) -> dict[str, tuple[int, ...]]:
    inventory = _inventory(session)
    try:
        # Include admission directories: moving a tree with intact files is a change too.
        for directory in (session.home, session.root, *(session.root / session.path).parents):
            if not directory.is_relative_to(session.home):
                continue
            _safe_directory(directory)
            with _directory(directory) as descriptor:
                inventory[str(directory) + "/"] = _signature(os.fstat(descriptor))
        return inventory
    except OSError:
        raise SnapshotError("unsafe_path") from None


def _repository_signature(paths: tuple[Path, ...]) -> str:
    """Bounded stat-only guard for reuse of a Git witness within this poll."""
    digest = hashlib.sha256()
    budget = [0]

    def visit(root: Path, relative: str = "") -> None:
        with _directory(root, relative) as descriptor:
            digest.update(repr((str(root), relative, _signature(os.fstat(descriptor)))).encode())
        for name, info in _children(root, relative, budget):
            child = f"{relative}/{name}" if relative else name
            digest.update(repr((child, _signature(info))).encode())
            if stat.S_ISDIR(info.st_mode):
                visit(root, child)

    try:
        for root in paths:
            _safe_directory(root)
            if not any(root != other and root.is_relative_to(other) for other in paths):
                visit(root)
        return digest.hexdigest()
    except (OSError, RecursionError):
        raise SnapshotError("unstable_capture") from None


def _report(provider: str, error: SnapshotError, callback: Callable[[CaptureGap], None] | None):
    gap = CaptureGap(provider, error.code, error.message)
    if callback:
        callback(gap)
    else:
        _logger.warning("Native session omitted: provider=%s code=%s", provider, gap.code)


def _safe_directory(path: Path) -> Path:
    if not path.is_absolute() or ".." in path.parts or any(ord(c) < 32 for c in str(path)):
        raise SnapshotError("unsafe_path")
    for component in (path, *path.parents):
        if component.is_symlink():
            raise SnapshotError("unsafe_path")
    return path


def _root(home: Path, root: Path) -> Path:
    _safe_directory(home)
    _safe_directory(root)
    if root == home or not root.is_relative_to(home):
        raise SnapshotError("unsafe_path")
    return root


@contextmanager
def _directory(root: Path, relative: str = "") -> Iterator[int]:
    descriptors: list[int] = []
    try:
        descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        descriptors.append(descriptor)
        for part in relative.split("/") if relative else ():
            if not part or part in {".", ".."}:
                raise SnapshotError("unsafe_path")
            descriptor = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor
            )
            descriptors.append(descriptor)
        yield descriptor
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def _children(root: Path, relative: str, budget: list[int]) -> list[tuple[str, os.stat_result]]:
    try:
        with _directory(root, relative) as descriptor:
            result = []
            with os.scandir(descriptor) as entries:
                for entry in entries:
                    budget[0] += 1
                    if budget[0] > _SCAN_LIMIT:
                        raise SnapshotError("payload_too_large")
                    try:
                        info = os.stat(entry.name, dir_fd=descriptor, follow_symlinks=False)
                    except FileNotFoundError:
                        raise SnapshotError("unstable_capture") from None
                    result.append((entry.name, info))
            return sorted(result)
    except FileNotFoundError:
        return []
    except OSError:
        raise SnapshotError("unsafe_path") from None


def _discover(
    provider: NativeProvider,
    home: Path,
    root: Path,
    on_gap: Callable[[CaptureGap], None] | None,
) -> Iterator[NativeSession]:
    budget = [0]

    def children(relative: str):
        try:
            return _children(root, relative, budget)
        except SnapshotError as error:
            if error.code == "payload_too_large":
                raise
            _report(provider, error, on_gap)
            return []

    def directories(relative: str):
        for name, info in children(relative):
            if stat.S_ISLNK(info.st_mode):
                _report(provider, SnapshotError("unsafe_path"), on_gap)
            elif stat.S_ISDIR(info.st_mode):
                yield f"{relative}/{name}"

    if provider == "claude":
        for project in directories("projects"):
            for name, _ in children(project):
                match = re.fullmatch(rf"({_UUID})\.jsonl", name)
                if match:
                    yield NativeSession(provider, match[1], home, root, f"{project}/{name}")
                elif name.endswith(".jsonl"):
                    _report(provider, SnapshotError("unsupported_schema"), on_gap)
    elif provider == "codex":
        stores = ["archived_sessions"]
        for year in directories("sessions"):
            if not re.fullmatch(r"sessions/\d{4}", year):
                _report(provider, SnapshotError("unsupported_schema"), on_gap)
                continue
            for month in directories(year):
                if not re.fullmatch(r"sessions/\d{4}/\d{2}", month):
                    _report(provider, SnapshotError("unsupported_schema"), on_gap)
                    continue
                stores.extend(directories(month))
        for store in stores:
            for name, _ in children(store):
                match = _ROLLOUT.fullmatch(name)
                if match:
                    yield NativeSession(provider, match[1], home, root, f"{store}/{name}")
                elif name.endswith(".jsonl"):
                    _report(provider, SnapshotError("unsupported_schema"), on_gap)
    else:
        for workspace in directories("sessions"):
            for directory in directories(workspace):
                sid = directory.rsplit("/", 1)[1]
                if re.fullmatch(_UUID, sid):
                    yield NativeSession(provider, sid, home, root, f"{directory}/summary.json")
                else:
                    _report(provider, SnapshotError("unsupported_schema"), on_gap)


def discover_native_sessions(
    *,
    home: Path | None = None,
    provider_roots: Mapping[str, Path] | None = None,
    on_gap: Callable[[CaptureGap], None] | None = None,
) -> Iterator[NativeSession]:
    """Discover every native session, including archived Codex rollouts.

    Relocations outside home or through symlinks fail closed. Missing stores are
    normal; invalid stores are reported. No auth/config/telemetry bytes are read.
    """
    if sys.platform not in {"linux", "darwin"}:
        raise SnapshotError("unsupported_platform")
    home = Path(home) if home is not None else Path.home()
    overrides = provider_roots or {}
    if set(overrides) - set(_ROOTS):
        raise SnapshotError("unsupported_schema")
    for provider, variable in _ROOTS.items():
        try:
            default = Path(os.environ.get(variable) or home / f".{provider}").expanduser()
            root = _root(home, Path(overrides.get(provider, default)))
            yield from _discover(provider, home, root, on_gap)
        except SnapshotError as error:
            _report(provider, error, on_gap)
        except (OSError, ValueError):
            _report(provider, SnapshotError("unsafe_path"), on_gap)
    hosted = CaptureGap(
        "devin",
        "hosted_unavailable",
        "Devin hosted sessions require recipient-authorized registration; no local native store.",
    )
    if on_gap:
        on_gap(hosted)
    else:
        _logger.info("Native capture unavailable: provider=devin code=hosted_unavailable")


def _signature(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _inventory(session: NativeSession) -> dict[str, tuple[int, ...]]:
    root = _root(session.home, session.root)
    path = session.path
    if session.provider not in _ROOTS or not re.fullmatch(_UUID, session.external_session_id):
        raise SnapshotError("unsupported_schema")
    if not re.fullmatch(r"[A-Za-z0-9_./%-]+", path) or any(
        part in {"", ".", ".."} for part in path.split("/")
    ):
        raise SnapshotError("unsafe_path")
    sid = session.external_session_id
    if session.provider == "claude":
        if not re.fullmatch(rf"projects/[A-Za-z0-9_%.-]+/{sid}\.jsonl", path):
            raise SnapshotError("unsafe_path")
        tree = path.removesuffix(".jsonl")
    elif session.provider == "codex":
        if not re.fullmatch(
            rf"(?:sessions/\d{{4}}/\d{{2}}/\d{{2}}|archived_sessions)/"
            rf"rollout-\d{{4}}-\d{{2}}-\d{{2}}T\d{{2}}-\d{{2}}-\d{{2}}-{sid}\.jsonl",
            path,
        ):
            raise SnapshotError("unsafe_path")
        tree = ""
    else:
        if not re.fullmatch(rf"sessions/[A-Za-z0-9_%.-]+/{sid}/summary\.json", path):
            raise SnapshotError("unsafe_path")
        tree = path.rsplit("/", 1)[0]
    inventory: dict[str, tuple[int, ...]] = {}
    total = 0
    count = 0

    def record(name: str, info: os.stat_result):
        nonlocal total, count
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise SnapshotError("unsafe_path")
        count += 1
        total += info.st_size
        if count > MAX_ARTIFACTS or info.st_size > MAX_ARTIFACT_BYTES or total > MAX_SNAPSHOT_BYTES:
            raise SnapshotError("payload_too_large")
        inventory[name] = _signature(info)

    def visit(relative: str):
        with _directory(root, relative) as descriptor:
            inventory[relative + "/"] = _signature(os.fstat(descriptor))
            names = []
            with os.scandir(descriptor) as entries:
                for entry in entries:
                    names.append(entry.name)
                    if len(names) > MAX_ARTIFACTS + 3:
                        raise SnapshotError("payload_too_large")
            for name in names:
                child = relative + "/" + name
                info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    permitted = (
                        {tree + "/subagents", tree + "/tool-results"}
                        if (session.provider == "claude")
                        else {tree + "/compaction_checkpoints"}
                    )
                    if child not in permitted:
                        raise SnapshotError("missing_dependency")
                    visit(child)
                else:
                    suffix = child[len(tree) + 1 :]
                    allowed = (
                        re.fullmatch(
                            r"(?:subagents/agent-[A-Za-z0-9_-]+(?:\.jsonl|\.meta\.json)|"
                            r"tool-results/[A-Za-z0-9_-]+\.txt)",
                            suffix,
                        )
                        if session.provider == "claude"
                        else re.fullmatch(
                            rf"(?:summary\.json|updates\.jsonl|chat_history\.jsonl|"
                            rf"compaction_checkpoints/{_UUID}\.json)",
                            suffix,
                        )
                    )
                    if not allowed:
                        raise SnapshotError("missing_dependency")
                    record(child, info)

    try:
        if session.provider != "grok":
            with _directory(root, path.rsplit("/", 1)[0]) as descriptor:
                record(
                    path, os.stat(path.rsplit("/", 1)[1], dir_fd=descriptor, follow_symlinks=False)
                )
        if tree:
            with _directory(root, tree.rsplit("/", 1)[0]) as descriptor:
                try:
                    os.stat(tree.rsplit("/", 1)[1], dir_fd=descriptor, follow_symlinks=False)
                except FileNotFoundError:
                    if session.provider != "claude":
                        raise SnapshotError("missing_dependency") from None
                else:
                    visit(tree)
        if path not in inventory:
            raise SnapshotError("missing_dependency")
        return inventory
    except SnapshotError:
        raise
    except FileNotFoundError:
        raise SnapshotError("missing_dependency") from None
    except OSError:
        raise SnapshotError("unsafe_path") from None


def _rows(path: str, data: bytes) -> list[dict[str, Any]]:
    try:
        return (
            [json.loads(line) for line in data.splitlines() if line.strip()]
            if (path.endswith(".jsonl"))
            else [json.loads(data)]
        )
    except (ValueError, UnicodeError, RecursionError):
        raise SnapshotError("unsupported_schema") from None


def _capture_artifact(session: NativeSession, path: str) -> tuple[bytes, bool]:
    if session.provider != "codex":
        artifact = read_native_artifact(session.root, path)
        return base64.b64decode(artifact.data_base64), False
    if path != session.path:
        raise SnapshotError("unsafe_path")
    try:
        with _directory(session.root, path.rsplit("/", 1)[0]) as descriptor:
            fd = os.open(
                path.rsplit("/", 1)[1],
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=descriptor,
            )
            try:
                before = os.fstat(fd)
                if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                    raise SnapshotError("unsafe_path")
                if before.st_size > MAX_ARTIFACT_BYTES:
                    raise SnapshotError("payload_too_large")
                chunks = []
                size = 0
                while chunk := os.read(fd, min(65536, MAX_ARTIFACT_BYTES + 1 - size)):
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > MAX_ARTIFACT_BYTES:
                        raise SnapshotError("payload_too_large")
                if _signature(before) != _signature(os.fstat(fd)):
                    raise SnapshotError("unstable_capture")
                data = b"".join(chunks)
            finally:
                os.close(fd)
        data.decode("utf-8")
        if not data.endswith(b"\n"):
            raise SnapshotError("incomplete_snapshot")
        retained = []
        excluded = False
        version = None
        for line in data.splitlines(keepends=True):
            if not line.strip():
                retained.append(line)
                continue
            row = _load_json(line)
            if not isinstance(row, dict):
                raise SnapshotError("unsupported_schema")
            if row.get("type") == "session_meta":
                version = row.get("payload", {}).get("cli_version")
            if row.get("type") == "turn_context":
                if version != "0.161.0":
                    raise SnapshotError("unsupported_schema")
                _codex_context(row)
                excluded = True
            else:
                _scan_native(row)
                retained.append(line)
        return b"".join(retained), excluded
    except SnapshotError:
        raise
    except OSError:
        raise SnapshotError("unsafe_path") from None
    except (ValueError, UnicodeError, AttributeError, TypeError, RecursionError):
        raise SnapshotError("unsupported_schema") from None


def _metadata(session: NativeSession, primary: bytes):
    rows = _rows(session.path, primary)
    gaps = list(_OMISSIONS)
    if session.provider == "claude":
        cwds = {row["cwd"] for row in rows if isinstance(row.get("cwd"), str)}
        versions = [row["version"] for row in rows if isinstance(row.get("version"), str)]
        if len(cwds) != 1 or not versions:
            raise SnapshotError("unsupported_schema")
        cwd = next(iter(cwds))
        version = versions[-1]
        native_git = {}
        branches = [row["gitBranch"] for row in rows if isinstance(row.get("gitBranch"), str)]
        commits = [row["gitCommit"] for row in rows if isinstance(row.get("gitCommit"), str)]
        if branches:
            native_git["branch"] = branches[-1]
        if commits:
            native_git["commit_hash"] = commits[-1]
    elif session.provider == "codex":
        if rows[0].get("type") != "session_meta":
            raise SnapshotError("unsupported_schema")
        payload = rows[0].get("payload", {})
        cwd, version = payload.get("cwd"), payload.get("cli_version")
        native_git = payload.get("git") or {}
    else:
        summary = rows[0]
        cwd = summary.get("info", {}).get("cwd")
        version = "grok-chat-format-1"
        gaps.append("Grok executable version is not recorded; verify compatibility locally.")
        if summary.get("pending_cwd_switch_reminder"):
            raise SnapshotError("incomplete_snapshot")
        native_git = {
            "commit_hash": summary.get("head_commit"),
            "branch": summary.get("head_branch"),
        }
        remotes = summary.get("git_remotes", [])
        if remotes:
            if not isinstance(remotes, list) or any(not isinstance(r, str) for r in remotes):
                raise SnapshotError("unsupported_schema")
            native_git["repository_url"] = remotes[0]
    if not isinstance(cwd, str) or not isinstance(version, str) or not version:
        raise SnapshotError("unsupported_schema")
    if not isinstance(native_git, dict):
        raise SnapshotError("unsupported_schema")
    return Path(cwd), version, native_git, gaps


def _git(cwd: Path, *args: str, allowed_codes: tuple[int, ...] = (0,)) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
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
                str(cwd),
                *args,
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        if result.returncode not in allowed_codes:
            raise SnapshotError("git_failed")
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise SnapshotError("git_failed") from None


def _binding(cwd: Path, native: dict[str, Any]) -> tuple[GitBinding, str]:
    _safe_directory(cwd)
    head = _git(cwd, "rev-parse", "--verify", "HEAD")
    remote = _git(cwd, "remote", "get-url", "origin")
    identity = canonical_repo_identity(remote)
    recorded_remote = native.get("repository_url")
    if recorded_remote is not None and canonical_repo_identity(recorded_remote) != identity:
        raise SnapshotError("invalid_repository")
    commit = native.get("commit_hash") or head
    if not isinstance(commit, str) or not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", commit):
        raise SnapshotError("missing_commit")
    if _git(cwd, "rev-parse", "--verify", "--end-of-options", commit + "^{commit}") != commit:
        raise SnapshotError("missing_commit")
    branch = _git(cwd, "symbolic-ref", "--quiet", "--short", "HEAD", allowed_codes=(0, 1))
    status = _git(
        cwd, "status", "--porcelain=v1", "--untracked-files=normal", "--ignore-submodules=none"
    )
    binding = GitBinding(
        repo_url=remote,
        commit_sha=commit,
        branch=native.get("branch") or branch or None,
        source_cwd=str(cwd),
        dirty=bool(status),
    )
    validate_git_binding(binding)
    # Filenames in status are neither returned nor logged; only a race-check hash survives.
    witness = hashlib.sha256(json.dumps([head, remote, branch, status]).encode()).hexdigest()
    return binding, witness


def _dependencies(session: NativeSession, files: Mapping[str, bytes]) -> None:
    paths = set(files)
    for path in files:
        if path.endswith(".txt"):
            continue
        for row in _rows(path, files[path]):
            stack = [row]
            while stack:
                value = stack.pop()
                if isinstance(value, list):
                    stack.extend(value)
                elif isinstance(value, dict):
                    for key, item in value.items():
                        normalized = re.sub(r"[^a-z]", "", key.lower())
                        if (
                            normalized
                            in {
                                "attachments",
                                "attachment",
                                "subagents",
                                "dependencies",
                                "filehistory",
                                "filehistorysnapshot",
                                "rewindpoints",
                            }
                            and item
                        ):
                            raise SnapshotError("missing_dependency")
                        if value.get("type") in {
                            "image",
                            "input_image",
                            "audio",
                            "input_audio",
                            "file",
                        }:
                            raise SnapshotError("unsupported_schema")
                        if key in {"agentId", "agent_id"} and item and session.provider == "claude":
                            prefix = session.path.removesuffix(".jsonl")
                            if not isinstance(item, str) or (
                                f"{prefix}/subagents/agent-{item}.jsonl" not in paths
                            ):
                                raise SnapshotError("missing_dependency")
                        stack.append(item)
    if session.provider == "claude":
        for path in paths:
            if (
                path.endswith(".meta.json")
                and path.removesuffix(".meta.json") + ".jsonl" not in paths
            ):
                raise SnapshotError("missing_dependency")
    elif session.provider == "grok":
        summary = _rows(session.path, files[session.path])[0]
        chat = next((path for path in files if path.endswith("/chat_history.jsonl")), None)
        if chat is None:
            raise SnapshotError("missing_dependency")
        expected = summary.get("num_chat_messages")
        if expected is not None and (
            type(expected) is not int or expected != len(_rows(chat, files[chat]))
        ):
            raise SnapshotError("incomplete_snapshot")


def capture_one(
    session: NativeSession,
    *,
    retries: int = 3,
    _on_stable: Callable[[_CaptureEntry], None] | None = None,
) -> SessionSnapshot:
    """Inline (version-one) capture; materializes bytes. Prefer capture_spooled."""
    with capture_spooled(session, retries=retries, _on_stable=_on_stable) as spooled:
        return spooled.to_inline()


def capture_spooled(
    session: NativeSession,
    *,
    retries: int = 3,
    spool_parent: Path | None = None,
    _on_stable: Callable[[_CaptureEntry], None] | None = None,
) -> SpooledSnapshot:
    """Capture an immutable stable file set, retrying bounded concurrent writes.

    Native Git SHA wins when present and verified. Otherwise the exact current
    checkout SHA is explicitly a capture-time binding, not a historical claim.
    captured_at is the stable latest file mtime (UTC), so unchanged polls do not
    manufacture new snapshots. Recent mtimes only approximate source activity.
    """
    if sys.platform not in {"linux", "darwin"}:
        raise SnapshotError("unsupported_platform")
    if type(retries) is not int or not 1 <= retries <= 5:
        raise SnapshotError("invalid_snapshot")
    for _ in range(retries):
        spool = new_spool(spool_parent)
        try:
            # Locate Git using a metadata bootstrap, then reread ALL captured bytes
            # inside the Git witness bracket. Bootstrap bytes never enter the snapshot.
            admission = _cache_inventory(session) if _on_stable else None
            _inventory(session)
            seed = _metadata(session, _capture_artifact(session, session.path)[0])
            refs: list[ArtifactRef] = []
            excluded_any = False
            cwd, version, native, gaps = seed
            binding, witness = _binding(cwd, native)
            before = _inventory(session)
            try:
                for path in sorted(before):
                    if path.endswith("/"):
                        continue
                    data, excluded = _capture_artifact(session, path)
                    excluded_any = excluded_any or excluded
                    _spool_write(spool, path, data)
                    refs.append(
                        ArtifactRef(
                            path=path,
                            sha256=hashlib.sha256(data).hexdigest(),
                            size_bytes=len(data),
                        )
                    )
                    del data
                files = DiskFiles(spool, tuple(ref.path for ref in refs))
            except SnapshotError as error:
                if error.code in {"incomplete_snapshot", "unsafe_path"}:
                    try:
                        after = _inventory(session)
                    except SnapshotError as changed:
                        if changed.code == "missing_dependency":
                            raise SnapshotError("unstable_capture") from None
                        raise
                    if after != before:
                        raise SnapshotError("unstable_capture") from None
                raise
            if seed != _metadata(session, files[session.path]):
                raise SnapshotError("unstable_capture")
            if excluded_any:
                gaps.append(
                    "source-policy-excluded: Whole Codex turn_context records omitted; "
                    "conversation/tool record bytes unchanged. Recipient policy applies."
                )
            if not native.get("commit_hash"):
                gaps.append(
                    "Native historical SHA unavailable; Git SHA is the exact capture-time checkout."
                )
            elif _git(cwd, "rev-parse", "--verify", "HEAD") != binding.commit_sha:
                gaps.append(
                    "Native SHA differs from checkout; dirty metadata is capture-time, "
                    "not historical."
                )
            _dependencies(session, files)
            if before != _inventory(session) or witness != _binding(cwd, native)[1]:
                raise SnapshotError("unstable_capture")
            latest = max(
                signature[5] for path, signature in before.items() if not path.endswith("/")
            )
            captured_at = datetime.fromtimestamp(latest / 1e9, UTC)
            manifest = SnapshotManifest(
                provider=session.provider,
                external_session_id=session.external_session_id,
                provider_version=version,
                git=binding,
                artifacts=tuple(refs),
                captured_at=captured_at,
                complete=True,
                gaps=tuple(gaps),
                source_hostname=socket.gethostname(),
                source_active=0 <= (datetime.now(UTC) - captured_at).total_seconds() < 300,
            )
            manifest = validate_manifest(manifest, files)
            snapshot = SpooledSnapshot(manifest, spool)
            spool = None
            if _on_stable and admission is not None and admission == _cache_inventory(session):
                _on_stable(
                    _CaptureEntry(
                        admission,
                        cwd,
                        binding.commit_sha,
                        witness,
                        capture_fingerprint(snapshot),
                        manifest.source_hostname,
                    )
                )
            return snapshot
        except SnapshotError as error:
            if error.code != "unstable_capture":
                raise
        except (
            ValidationError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
            StopIteration,
            OverflowError,
        ):
            raise SnapshotError("unsupported_schema") from None
        finally:
            if spool is not None:
                shutil.rmtree(spool, ignore_errors=True)
    raise SnapshotError("unstable_capture")


def capture_fingerprint(snapshot: SessionSnapshot | SpooledSnapshot | SnapshotManifest) -> str:
    """Content dedup excludes timestamp/activity, never stores native bytes."""
    if isinstance(snapshot, SpooledSnapshot):
        value = snapshot.manifest
    elif isinstance(snapshot, SnapshotManifest):
        value = snapshot
    else:
        value = manifest_of(validate_snapshot(snapshot))
    metadata = value.metadata().model_dump(mode="json", exclude={"captured_at", "source_active"})
    metadata["artifacts"] = sorted((a.path, a.sha256) for a in value.artifacts)
    return hashlib.sha256(json.dumps(metadata, sort_keys=True).encode()).hexdigest()


def capture_all(
    *,
    home: Path | None = None,
    provider_roots: Mapping[str, Path] | None = None,
    on_gap: Callable[[CaptureGap], None] | None = None,
    seen: MutableSet[str] | None = None,
    cache: CaptureCache | None = None,
    spooled: bool = False,
) -> Iterator[SessionSnapshot | SpooledSnapshot]:
    """Automatically capture all qualifying existing stores; fail one, not the poll.

    Backfill is this same scan, not a reconstruction from summaries/digests.
    `seen` contains capture_fingerprint values for acknowledged uploads, populated
    by the caller only AFTER upload succeeds. Per-poll duplicates are suppressed.
    Missing/unsupported/unsafe/unstable sessions report safe gaps, never partials.
    With ``spooled=True`` each yielded SpooledSnapshot keeps native bytes on disk and
    is deleted when the consumer advances the iterator (upload before advancing).
    """
    emitted: set[str] = set()
    visited: set[NativeSession] = set()
    complete = True
    witnesses: dict[tuple[Path, str], tuple[str, tuple[Path, ...], str]] = {}
    oversized: set[tuple[Path, ...]] = set()

    def repository_guard(paths: tuple[Path, ...]) -> str:
        if paths in oversized:
            raise SnapshotError("payload_too_large")
        try:
            return _repository_signature(paths)
        except SnapshotError as error:
            if error.code == "payload_too_large":
                oversized.add(paths)
            raise

    def discovery_gap(gap: CaptureGap) -> None:
        nonlocal complete
        if (gap.provider, gap.code) != ("devin", "hosted_unavailable"):
            complete = False
        if on_gap:
            on_gap(gap)
        elif gap.provider == "devin":
            _logger.info("Native capture unavailable: provider=devin code=hosted_unavailable")
        else:
            _logger.warning("Native session omitted: provider=%s code=%s", gap.provider, gap.code)

    for session in discover_native_sessions(
        home=home, provider_roots=provider_roots, on_gap=discovery_gap
    ):
        visited.add(session)
        try:
            entry = cache._entries.get(session) if cache else None
            if (
                entry
                and seen is not None
                and entry.fingerprint in seen
                and entry.hostname == socket.gethostname()
            ):
                try:
                    before = _cache_inventory(session)
                    if before == entry.inventory:
                        _safe_directory(entry.cwd)
                        key = (entry.cwd, entry.commit_sha)
                        probe = witnesses.get(key)
                        if probe is None or probe[2] != repository_guard(probe[1]):
                            paths = tuple(
                                dict.fromkeys(
                                    Path(path)
                                    for path in _git(
                                        entry.cwd,
                                        "rev-parse",
                                        "--path-format=absolute",
                                        "--show-toplevel",
                                        "--git-dir",
                                        "--git-common-dir",
                                    ).splitlines()
                                )
                            )
                            if not paths:
                                raise SnapshotError("git_failed")
                            signature = repository_guard(paths)
                            witness = _binding(entry.cwd, {"commit_hash": entry.commit_sha})[1]
                            if signature != repository_guard(paths):
                                raise SnapshotError("unstable_capture")
                            probe = (witness, paths, signature)
                            witnesses[key] = probe
                        if entry.witness == probe[0] and before == _cache_inventory(session):
                            cache._entries.move_to_end(session)
                            continue
                except SnapshotError:
                    witnesses.clear()
            if cache:
                cache._entries.pop(session, None)
            stable: list[_CaptureEntry] = []
            captured = capture_spooled(session, _on_stable=stable.append if cache else None)
            try:
                witnesses.clear()
                fingerprint = capture_fingerprint(captured)
                if fingerprint not in emitted and (seen is None or fingerprint not in seen):
                    emitted.add(fingerprint)
                    yield captured if spooled else captured.to_inline()
                    # Uploads can change local state; never reuse witnesses across a yield.
                    witnesses.clear()
            finally:
                captured.close()
            if cache and stable and seen is not None and fingerprint in seen:
                cache._remember(session, stable[0])
        except SnapshotError as error:
            if cache:
                cache._entries.pop(session, None)
            _report(session.provider, error, on_gap)
    # This is deliberately after exhaustion, not in finally: capped polls are partial scans.
    if cache and complete:
        for session in list(cache._entries):
            if session not in visited:
                del cache._entries[session]
