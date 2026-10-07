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
import socket
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping, MutableSet
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from neura.sessions.models import (
    MAX_ARTIFACT_BYTES,
    MAX_ARTIFACTS,
    MAX_SNAPSHOT_BYTES,
    GitBinding,
    NativeArtifact,
    SessionSnapshot,
)
from neura.sessions.security import (
    SnapshotError,
    canonical_repo_identity,
    read_native_artifact,
    validate_git_binding,
    validate_snapshot,
)

NativeProvider = Literal["claude", "codex", "grok"]
_UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
_ROLLOUT = re.compile(rf"rollout-\d{{4}}-\d{{2}}-\d{{2}}T\d{{2}}-\d{{2}}-\d{{2}}-({_UUID})\.jsonl")
_ROOTS = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "grok": "GROK_HOME"}
_SCAN_LIMIT = 10000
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


def _rows(artifact: NativeArtifact) -> list[dict[str, Any]]:
    data = base64.b64decode(artifact.data_base64, validate=True)
    try:
        return (
            [json.loads(line) for line in data.splitlines() if line.strip()]
            if (artifact.path.endswith(".jsonl"))
            else [json.loads(data)]
        )
    except (ValueError, UnicodeError, RecursionError):
        raise SnapshotError("unsupported_schema") from None


def _metadata(session: NativeSession, primary: NativeArtifact):
    rows = _rows(primary)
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


def _dependencies(session: NativeSession, files: tuple[NativeArtifact, ...]) -> None:
    paths = {artifact.path for artifact in files}
    for artifact in files:
        if artifact.path.endswith(".txt"):
            continue
        for row in _rows(artifact):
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
        summary = _rows(next(a for a in files if a.path == session.path))[0]
        expected = summary.get("num_chat_messages")
        if expected is not None:
            chat = next((a for a in files if a.path.endswith("/chat_history.jsonl")), None)
            if type(expected) is not int or chat is None or expected != len(_rows(chat)):
                raise SnapshotError("incomplete_snapshot")


def capture_one(session: NativeSession, *, retries: int = 3) -> SessionSnapshot:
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
        try:
            # Locate Git using a metadata bootstrap, then reread ALL captured bytes
            # inside the Git witness bracket. Bootstrap bytes never enter the snapshot.
            _inventory(session)
            seed = _metadata(session, read_native_artifact(session.root, session.path))
            cwd, version, native, gaps = seed
            binding, witness = _binding(cwd, native)
            before = _inventory(session)
            try:
                files = tuple(
                    read_native_artifact(session.root, path)
                    for path in sorted(before)
                    if not path.endswith("/")
                )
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
            primary = next(artifact for artifact in files if artifact.path == session.path)
            if seed != _metadata(session, primary):
                raise SnapshotError("unstable_capture")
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
            snapshot = SessionSnapshot(
                provider=session.provider,
                external_session_id=session.external_session_id,
                provider_version=version,
                git=binding,
                artifacts=files,
                captured_at=captured_at,
                complete=True,
                gaps=tuple(gaps),
                source_hostname=socket.gethostname(),
                source_active=0 <= (datetime.now(UTC) - captured_at).total_seconds() < 300,
            )
            return validate_snapshot(snapshot)
        except SnapshotError as error:
            if error.code != "unstable_capture":
                raise
        except (ValidationError, ValueError, TypeError, KeyError, StopIteration, OverflowError):
            raise SnapshotError("unsupported_schema") from None
    raise SnapshotError("unstable_capture")


def capture_fingerprint(snapshot: SessionSnapshot) -> str:
    """Content dedup excludes timestamp/activity, never stores native bytes."""
    value = validate_snapshot(snapshot)
    metadata = value.metadata().model_dump(mode="json", exclude={"captured_at", "source_active"})
    metadata["artifacts"] = sorted((a.path, a.sha256) for a in value.artifacts)
    return hashlib.sha256(json.dumps(metadata, sort_keys=True).encode()).hexdigest()


def capture_all(
    *,
    home: Path | None = None,
    provider_roots: Mapping[str, Path] | None = None,
    on_gap: Callable[[CaptureGap], None] | None = None,
    seen: MutableSet[str] | None = None,
) -> Iterator[SessionSnapshot]:
    """Automatically capture all qualifying existing stores; fail one, not the poll.

    Backfill is this same scan, not a reconstruction from summaries/digests.
    `seen` contains capture_fingerprint values for acknowledged uploads, populated
    by the caller only AFTER upload succeeds. Per-poll duplicates are suppressed.
    Missing/unsupported/unsafe/unstable sessions report safe gaps, never partials.
    """
    emitted: set[str] = set()
    for session in discover_native_sessions(
        home=home, provider_roots=provider_roots, on_gap=on_gap
    ):
        try:
            snapshot = capture_one(session)
            fingerprint = capture_fingerprint(snapshot)
            if fingerprint not in emitted and (seen is None or fingerprint not in seen):
                emitted.add(fingerprint)
                yield snapshot
        except SnapshotError as error:
            _report(session.provider, error, on_gap)
