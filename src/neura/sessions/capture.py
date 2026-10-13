"""Automatic capture/backfill of existing native stores, never telemetry reconstruction.

Default roots honor CLAUDE_CONFIG_DIR, CODEX_HOME and GROK_HOME under the user's
home. Overrides select disposable native stores, not arbitrary upload files.
Consumers must surface CaptureGap outcomes and persist uploads only after the
service's employee authorization/encryption boundary. This module writes nothing.
Devin hosted sessions cannot be discovered from these local stores; registration
and SAME-HOSTED-SESSION authorization belong to the hosted integration.
Codex rollouts that Codex compressed to ``.jsonl.zst`` are captured as their
decompressed JSONL under the canonical ``.jsonl`` path (bounded streaming decode).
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
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from neura.sessions.models import (
    INTERRUPTED_TOOL_CALLS_LABEL,
    LEGACY_PERMISSION_MODES,
    MAX_ARTIFACT_BYTES,
    MAX_ARTIFACTS,
    MAX_SNAPSHOT_BYTES,
    ArtifactRef,
    GitBinding,
    NativeArtifact,
    NoWorkspace,
    SessionSnapshot,
    SnapshotManifest,
    interrupted_tool_calls_gap,
)
from neura.sessions.security import (
    _CLAUDE,
    _CODEX,
    _GROK,
    CHUNK_BYTES,
    MAX_RECORD_BYTES,
    DiskFiles,
    LineSplitter,
    NativeSessionCheck,
    SnapshotError,
    _portable_path,
    canonical_repo_identity,
    iter_chunks,
    manifest_of,
    validate_git_binding,
    validate_manifest,
    validate_snapshot,
)

NativeProvider = Literal["claude", "codex", "grok"]
_UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
_ROLLOUT = re.compile(rf"rollout-\d{{4}}-\d{{2}}-\d{{2}}T\d{{2}}-\d{{2}}-\d{{2}}-({_UUID})\.jsonl")
# Codex compresses rollouts that have been cold for 7 days to a sibling `<name>.jsonl.zst`
# and deletes the plain file (openai/codex rust-v0.161.0 rollout/src/compression.rs:
# MIN_ROLLOUT_AGE, compress_rollout_if_cold_blocking). It reads either representation
# transparently and prefers the plain file when both exist (should_skip_compressed_sibling,
# existing_rollout_with_metadata_sync); appends materialize the plain file back. The two
# are one logical rollout whose canonical bytes are the decompressed JSONL.
_ZSTD_SUFFIX = ".zst"
# Compressed input is fed to the decoder this many bytes at a time. A zstd block needs at
# least 4 input bytes (3-byte header + 1 RLE byte) and regenerates at most 128 KiB, so one
# call yields at most ~(64 / 4 + 1) * 128 KiB, about 2 MiB: a zip bomb can never make a
# single call allocate more than that, however large its declared output.
_ZSTD_SLICE = 64
# Window cap for the decoder's allocation. Codex compresses at level 3 (window <= 2 MiB);
# every non-ultra level stays within 8 MiB. Larger windows fail closed as unsupported.
_ZSTD_MAX_WINDOW = 1 << 24
# Decompressed:compressed ratio above which the input is treated as a zip bomb. Level-3
# JSONL rollouts measure roughly 5-15:1; only degenerate input approaches 1000:1. The
# first MiB of output is exempt so tiny, highly repetitive rollouts are not refused.
_ZSTD_MAX_RATIO = 1000
_ZSTD_RATIO_FLOOR = 1024 * 1024
_ROOTS = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "grok": "GROK_HOME"}
# Claude session sidecars that `claude --resume` does not need and that are never
# read or shipped: the custom title (the transcript keeps its own title records),
# workflow run records and scripts, workflow agent transcripts and UI outline state.
_CLAUDE_OMITTED = re.compile(r"custom-title\.json|subagents/agent-[A-Za-z0-9_-]+\.prefix\.json")
_CLAUDE_OMITTED_GAP = (
    "Claude sidecars not needed for resume were not read: custom title, workflow scripts "
    "and cached agent prompt prefixes."
)
# Claude Workflow runs live in their parent session's directory, where Claude Code
# itself keeps them (2.1.29x: run records at ``<session>/workflows/<run>.json``, the
# run's journal and agent transcripts at ``<session>/subagents/workflows/<run>/``,
# agent transcripts addressed like any sub-agent's, ``subagents/<subdir>/agent-<id>``).
# They are carried inside the parent's snapshot, so they are shown only inside it
# (founder decision, 2026-10-12), like Agent-tool sub-agent transcripts. Scripts
# (``workflows/scripts/``; the run record keeps the script it ran), cached prompt
# prefixes and anything unknown in these two directories are not read.
_CLAUDE_RUN_ID = r"wf_[A-Za-z0-9_-]+"
_CLAUDE_WORKFLOW_DIRS = re.compile(
    rf"workflows|subagents/workflows|subagents/workflows/{_CLAUDE_RUN_ID}"
)
_CLAUDE_WORKFLOW_FILES = re.compile(
    rf"workflows/{_CLAUDE_RUN_ID}\.json|subagents/workflows/{_CLAUDE_RUN_ID}/"
    r"(?:journal\.jsonl|agent-[A-Za-z0-9_-]+(?:\.jsonl|\.meta\.json))"
)
# Marker in ``omitted``: the workflow sidecars were left out as a whole because with
# them the snapshot would exceed its transfer limits (the parent is still carried).
_WORKFLOWS_OVER_LIMIT = "\x00workflows-over-limit"
_CLAUDE_WORKFLOWS_OVER_LIMIT_GAP = (
    "Claude Workflow runs and their agent transcripts were not carried: with them the "
    "snapshot would exceed its transfer limits."
)
# Marker: the workflow sidecars were left out because the session with them did not
# pass validation (the session itself did, as it always had).
_WORKFLOWS_REFUSED = "\x00workflows-refused"
_CLAUDE_WORKFLOWS_REFUSED_GAP = (
    "Claude Workflow runs and their agent transcripts were not carried: they did not "
    "pass validation."
)
_CLAUDE_WORKFLOW_ARTIFACT = re.compile(
    r"projects/[^/]+/[^/]+/(?:workflows/wf_[A-Za-z0-9_-]+\.json"
    r"|subagents/workflows/wf_[A-Za-z0-9_-]+/[^/]+)"
)


class _WorkflowsCarriedError(SnapshotError):
    """A refusal of a Claude capture that carried workflow sidecars (retry without)."""


def _claude_workflow_area(suffix: str) -> bool:
    return suffix == "workflows" or suffix.startswith(("workflows/", "subagents/workflows"))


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
    # Canonical artifact path: always the plain `.jsonl` name for Codex rollouts.
    path: str = field(repr=False)
    # Codex only: the file on disk is `<path>.zst`; capture streams its decompressed
    # JSONL, so the artifact (path, bytes, SHA-256) equals the uncompressed rollout.
    compressed: bool = field(default=False, repr=False)


@dataclass(frozen=True, repr=False)
class _CaptureEntry:
    inventory: dict[str, tuple[int, ...]]
    cwd: Path
    # None for a session captured without a usable Git repository.
    commit_sha: str | None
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


class _CaptureCache:
    """Bounded acknowledged signatures; no artifacts or credentials."""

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


def _files_only(inventory: Mapping[str, tuple[int, ...]]) -> dict[str, tuple[int, ...]]:
    """Native file signatures without the admission directories' own signatures."""
    return {path: signature for path, signature in inventory.items() if not path.endswith("/")}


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
            listing = children(store)
            names = {name for name, _ in listing}
            for name, _ in listing:
                plain = name.removesuffix(_ZSTD_SUFFIX)
                match = _ROLLOUT.fullmatch(plain)
                if match and plain != name and plain in names:
                    # Mid-transition (Codex compressing or materializing): the plain
                    # file wins, exactly as Codex resolves it. One logical rollout.
                    continue
                if match:
                    yield NativeSession(
                        provider,
                        match[1],
                        home,
                        root,
                        f"{store}/{plain}",
                        compressed=plain != name,
                    )
                elif plain.endswith(".jsonl"):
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


def _inventory(
    session: NativeSession,
    omitted: list[str] | None = None,
    *,
    carry_workflows: bool = True,
) -> dict[str, tuple[int, ...]]:
    """Signatures of every file to capture; ``omitted`` collects skipped Claude sidecars.

    ``carry_workflows=False`` leaves the Claude workflow sidecars out (recorded in
    ``omitted``): the fallback when the session with them does not pass validation.
    """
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

    # Claude workflow sidecars, decided as a whole once the tree is visited.
    workflow: dict[str, os.stat_result] = {}
    workflow_overflow = False

    def visit(relative: str):
        nonlocal workflow_overflow
        claude = session.provider == "claude"
        in_workflows = claude and _claude_workflow_area(relative[len(tree) + 1 :])
        with _directory(root, relative) as descriptor:
            inventory[relative + "/"] = _signature(os.fstat(descriptor))
            names = []
            with os.scandir(descriptor) as entries:
                for entry in entries:
                    names.append(entry.name)
                    if len(names) > MAX_ARTIFACTS + 3:
                        if in_workflows:
                            workflow_overflow = True
                            return
                        raise SnapshotError("payload_too_large")
            for name in sorted(names):
                child = relative + "/" + name
                suffix = child[len(tree) + 1 :]
                if claude and (
                    _CLAUDE_OMITTED.fullmatch(suffix)
                    or (
                        _claude_workflow_area(suffix)
                        and not _CLAUDE_WORKFLOW_DIRS.fullmatch(suffix)
                        and not _CLAUDE_WORKFLOW_FILES.fullmatch(suffix)
                    )
                ):
                    # Never opened or followed, whatever its file type.
                    if omitted is not None:
                        omitted.append(child)
                    continue
                info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                if claude and _claude_workflow_area(suffix):
                    if stat.S_ISDIR(info.st_mode) and _CLAUDE_WORKFLOW_DIRS.fullmatch(suffix):
                        visit(child)
                    elif _CLAUDE_WORKFLOW_FILES.fullmatch(suffix) and (
                        stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                    ):
                        workflow[child] = info
                    elif _CLAUDE_WORKFLOW_FILES.fullmatch(suffix):
                        # A link or special file where a workflow file belongs: the
                        # workflow sidecars are left out, never the session.
                        workflow_overflow = True
                    elif omitted is not None:
                        omitted.append(child)
                    continue
                if stat.S_ISDIR(info.st_mode):
                    permitted = (
                        child in {tree + "/subagents", tree + "/tool-results"}
                        if claude
                        else child == tree + "/compaction_checkpoints"
                    )
                    if not permitted:
                        raise SnapshotError("missing_dependency")
                    visit(child)
                else:
                    suffix = child[len(tree) + 1 :]
                    allowed = (
                        re.fullmatch(
                            r"(?:subagents/agent-[A-Za-z0-9_-]+(?:\.jsonl|\.meta\.json)|"
                            r"tool-results/[A-Za-z0-9_-]+\.(?:txt|json))",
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

    if session.compressed and session.provider != "codex":
        raise SnapshotError("unsupported_schema")
    try:
        if session.provider != "grok":
            name = path.rsplit("/", 1)[1]
            with _directory(root, path.rsplit("/", 1)[0]) as descriptor:
                if session.compressed:
                    # Recorded under the canonical plain path; the signature is the
                    # compressed file's. A plain sibling appearing means Codex is
                    # materializing it: the plain file is now the rollout.
                    try:
                        os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                    except FileNotFoundError:
                        pass
                    else:
                        raise SnapshotError("unstable_capture")
                    name += _ZSTD_SUFFIX
                record(path, os.stat(name, dir_fd=descriptor, follow_symlinks=False))
        if tree:
            with _directory(root, tree.rsplit("/", 1)[0]) as descriptor:
                try:
                    os.stat(tree.rsplit("/", 1)[1], dir_fd=descriptor, follow_symlinks=False)
                except FileNotFoundError:
                    if session.provider != "claude":
                        raise SnapshotError("missing_dependency") from None
                else:
                    visit(tree)
        if (workflow or workflow_overflow) and not carry_workflows:
            if omitted is not None:
                omitted.append(_WORKFLOWS_REFUSED)
        elif workflow or workflow_overflow:
            sizes = sum(info.st_size for info in workflow.values())
            if (
                workflow_overflow
                or count + len(workflow) > MAX_ARTIFACTS
                or total + sizes > MAX_SNAPSHOT_BYTES
                or any(info.st_size > MAX_ARTIFACT_BYTES for info in workflow.values())
            ):
                if omitted is not None:
                    omitted.append(_WORKFLOWS_OVER_LIMIT)
            else:
                for name in sorted(workflow):
                    record(name, workflow[name])
        if path not in inventory:
            raise SnapshotError("missing_dependency")
        return inventory
    except SnapshotError:
        raise
    except FileNotFoundError:
        raise SnapshotError("missing_dependency") from None
    except OSError:
        raise SnapshotError("unsafe_path") from None


def _iter_rows(path: str, chunks: Iterable[bytes]) -> Iterator[Any]:
    """Stream parsed rows of one native file: JSONL line by line, JSON documents whole.

    Lenient JSON (security re-parses strictly later); bounded by MAX_RECORD_BYTES.
    """
    try:
        if path.endswith(".jsonl"):
            lines = LineSplitter()
            for chunk in chunks:
                for line in lines.feed(chunk):
                    if line.strip():
                        yield json.loads(line)
            return
        document = bytearray()
        for chunk in chunks:
            document += chunk
            if len(document) > MAX_RECORD_BYTES:
                raise SnapshotError("payload_too_large")
        yield json.loads(document)
    except (ValueError, UnicodeError, RecursionError) as error:
        if isinstance(error, SnapshotError):
            raise
        raise SnapshotError("unsupported_schema") from None


def _native_chunks(session: NativeSession, path: str) -> Iterator[bytes]:
    """Read one allowlisted native file via no-follow descriptors, CHUNK_BYTES at a time.

    Single-link regular files only; the full stat signature must be unchanged after
    the last chunk (a partially consumed reader proves nothing about stability).
    A compressed Codex rollout yields its decompressed JSONL (see _zstd_chunks).
    """
    _portable_path(path)
    if not (_CLAUDE.fullmatch(path) or _CODEX.fullmatch(path) or _GROK.fullmatch(path)):
        raise SnapshotError("unsafe_path")
    if session.compressed:
        if session.provider != "codex" or path != session.path:
            raise SnapshotError("unsafe_path")
        yield from _zstd_chunks(_file_chunks(session, path + _ZSTD_SUFFIX))
    else:
        yield from _file_chunks(session, path)


def _zstd_chunks(compressed: Iterable[bytes]) -> Iterator[bytes]:
    """Stream-decompress zstd frames with hard output bounds (never a whole file).

    Output is capped at MAX_ARTIFACT_BYTES and at _ZSTD_MAX_RATIO times the compressed
    bytes consumed so far, checked after every bounded decoder call, so a zip bomb is
    refused after at most ~2 MiB of excess output. Concatenated frames are accepted;
    a truncated final frame, trailing bytes that are not a frame, an empty file or an
    oversized window fail closed. Chunks never exceed CHUNK_BYTES.
    """
    # Imported here, not at module top: a CLI install missing the compiled wheel then
    # loses only compressed Codex rollouts (one gap each), never all capture.
    try:
        import zstandard
    except ImportError:
        raise SnapshotError("missing_dependency") from None
    context = zstandard.ZstdDecompressor(max_window_size=_ZSTD_MAX_WINDOW)
    decoder = None
    frames = consumed = produced = 0
    try:
        for chunk in compressed:
            view = memoryview(chunk)
            for offset in range(0, len(view), _ZSTD_SLICE):
                data: bytes | memoryview = view[offset : offset + _ZSTD_SLICE]
                consumed += len(data)
                while data:
                    if decoder is None:
                        decoder = context.decompressobj()
                    output = decoder.decompress(data)
                    data = b""
                    if decoder.eof:
                        # Bytes past this frame's end start the next frame.
                        data = decoder.unused_data
                        decoder = None
                        frames += 1
                    if not output:
                        continue
                    produced += len(output)
                    if produced > MAX_ARTIFACT_BYTES or produced > max(
                        _ZSTD_RATIO_FLOOR, consumed * _ZSTD_MAX_RATIO
                    ):
                        raise SnapshotError("payload_too_large")
                    for start in range(0, len(output), CHUNK_BYTES):
                        yield output[start : start + CHUNK_BYTES]
    except zstandard.ZstdError:
        raise SnapshotError("unsupported_schema") from None
    if decoder is not None or frames == 0:
        # Truncated final frame, or no frame at all.
        raise SnapshotError("unsupported_schema")


def _file_chunks(session: NativeSession, path: str) -> Iterator[bytes]:
    """Raw bytes of one native file (no-follow, single-link, stable signature)."""
    try:
        with _directory(session.root, path.rsplit("/", 1)[0]) as directory:
            fd = os.open(
                path.rsplit("/", 1)[1],
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=directory,
            )
    except OSError:
        raise SnapshotError("unsafe_path") from None
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise SnapshotError("unsafe_path")
        if before.st_size > MAX_ARTIFACT_BYTES:
            raise SnapshotError("payload_too_large")
        size = 0
        while chunk := os.read(fd, CHUNK_BYTES):
            size += len(chunk)
            if size > MAX_ARTIFACT_BYTES:
                raise SnapshotError("payload_too_large")
            yield chunk
        if _signature(before) != _signature(os.fstat(fd)):
            raise SnapshotError("unstable_capture")
    except OSError:
        raise SnapshotError("unsafe_path") from None
    finally:
        os.close(fd)


def _capture_artifact(session: NativeSession, path: str, spool: Path) -> tuple[str, int]:
    """Stream one native file into the private spool unchanged, hashing as it goes.

    Returns (sha256, size). Never holds a whole file. Every provider's bytes are copied
    unchanged chunk by chunk: Codex policy records (turn_context, world_state,
    thread_settings_applied) travel too and are neutralized at launch, where the
    recipient's explicit policy flags override them (founder decision, 2026-10-10).
    """
    if session.provider == "codex" and path != session.path:
        raise SnapshotError("unsafe_path")
    target = spool / path
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    digest = hashlib.sha256()
    size = 0
    last = b""
    try:
        with os.fdopen(descriptor, "wb") as stream:
            for chunk in _native_chunks(session, path):
                stream.write(chunk)
                digest.update(chunk)
                size += len(chunk)
                last = chunk[-1:]
        # A JSONL file mid-append ends without its newline; the caller re-inventories
        # to tell a concurrent write (retry) from a truncated native file.
        if path.endswith(".jsonl") and last != b"\n":
            raise SnapshotError("incomplete_snapshot")
        return digest.hexdigest(), size
    except SnapshotError:
        raise
    except OSError:
        raise SnapshotError("unsafe_path") from None
    except (ValueError, UnicodeError, AttributeError, TypeError, RecursionError):
        raise SnapshotError("unsupported_schema") from None


def _version_key(version: str) -> tuple[int, ...]:
    """Numeric x.y.z ordering key; unparseable versions sort first (oldest)."""
    matched = re.match(r"([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})", version)
    return tuple(int(part) for part in matched.groups()) if matched else ()


def _metadata(session: NativeSession, chunks: Iterable[bytes]):
    gaps = list(_OMISSIONS)
    permission_mode: str | None = None
    unusual_mode = False
    rows = _iter_rows(session.path, chunks)
    try:
        if session.provider == "claude":
            # The launch directory is the first recorded cwd (Claude names the project
            # directory after it); later rows may follow `cd` into other directories.
            cwd = version = branch = commit = None
            for row in rows:
                if not isinstance(row, dict):
                    raise SnapshotError("unsupported_schema")
                if cwd is None and isinstance(row.get("cwd"), str):
                    cwd = row["cwd"]
                if isinstance(row.get("permissionMode"), str):
                    # The newest recorded permission mode, shown to every recipient.
                    permission_mode = row["permissionMode"]
                    unusual_mode = unusual_mode or permission_mode not in LEGACY_PERMISSION_MODES
                if isinstance(row.get("version"), str) and (
                    version is None or _version_key(row["version"]) >= _version_key(version)
                ):
                    # The newest recorded CLI version, not merely the last one: a
                    # session resumed with an older CLI keeps the newer floor.
                    version = row["version"]
                if isinstance(row.get("gitBranch"), str):
                    branch = row["gitBranch"]
                if isinstance(row.get("gitCommit"), str):
                    commit = row["gitCommit"]
            if cwd is None or version is None:
                raise SnapshotError("unsupported_schema")
            native_git = {}
            if branch is not None:
                native_git["branch"] = branch
            if commit is not None:
                native_git["commit_hash"] = commit
        else:
            first = next(rows, None)
            if not isinstance(first, dict):
                raise SnapshotError("unsupported_schema")
            if session.provider == "codex":
                if first.get("type") != "session_meta":
                    raise SnapshotError("unsupported_schema")
                payload = first.get("payload", {})
                cwd, version = payload.get("cwd"), payload.get("cli_version")
                native_git = payload.get("git") or {}
            else:
                summary = first
                cwd = summary.get("info", {}).get("cwd")
                version = "grok-chat-format-1"
                gaps.append(
                    "Grok executable version is not recorded; verify compatibility locally."
                )
                if summary.get("pending_cwd_switch_reminder"):
                    raise SnapshotError("incomplete_snapshot")
                native_git = {
                    "commit_hash": summary.get("head_commit"),
                    "branch": summary.get("head_branch"),
                }
                remotes = summary.get("git_remotes", [])
                if remotes:
                    if not isinstance(remotes, list) or any(
                        not isinstance(r, str) for r in remotes
                    ):
                        raise SnapshotError("unsupported_schema")
                    native_git["repository_url"] = remotes[0]
    finally:
        # Close the row stream (and any native descriptor) when stopping early.
        rows.close()
        close = getattr(chunks, "close", None)
        if callable(close):
            close()
    if not isinstance(cwd, str) or not isinstance(version, str) or not version:
        raise SnapshotError("unsupported_schema")
    if not isinstance(native_git, dict):
        raise SnapshotError("unsupported_schema")
    # Bound only when the history recorded a mode beyond default/plan, so sessions that
    # were already uploaded keep their identity (founder decision, 2026-10-10).
    return Path(cwd), version, native_git, gaps, permission_mode if unusual_mode else None


def _git(cwd: Path, *args: str, allowed_codes: tuple[int, ...] = (0,)) -> str:
    result = _git_run(cwd, *args)
    if result.returncode not in allowed_codes:
        raise SnapshotError("git_failed")
    return result.stdout.strip()


def _git_run(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            # Untranslated diagnostics: _no_repository classifies Git's own message.
            "LC_ALL": "C",
            "LANGUAGE": "C",
        }
    )
    try:
        return subprocess.run(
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
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise SnapshotError("git_failed") from None


def _no_repository(cwd: Path) -> str | None:
    """Why ``cwd`` has no usable Git binding, or None when Git must bind it.

    Founder decision (2026-10-10): a recorded cwd that no longer exists, is not inside
    a Git work tree, or is a repository without any commit uploads with
    ``workspace: none`` instead of failing. Every other Git failure (Git missing or
    timing out, a repository Git refuses such as dubious ownership, no origin,
    credential-bearing or local remote, missing native commit) still rejects: only
    Git's own "not a git repository" answer classifies as not_a_repository.
    """
    try:
        info = os.stat(cwd)
    except (FileNotFoundError, NotADirectoryError):
        return "cwd_missing"
    except OSError:
        raise SnapshotError("git_failed") from None
    if not stat.S_ISDIR(info.st_mode):
        return "cwd_missing"
    toplevel = _git_run(cwd, "rev-parse", "--show-toplevel")
    if toplevel.returncode != 0:
        if toplevel.returncode == 128 and "not a git repository" in toplevel.stderr.lower():
            return "not_a_repository"
        raise SnapshotError("git_failed")
    if not _git(cwd, "rev-parse", "--verify", "--quiet", "HEAD", allowed_codes=(0, 1)):
        return "no_commits"
    return None


_NO_REPOSITORY_GAP = (
    "No usable Git repository at capture ({reason}); no repository state is transferred "
    "and continuation starts in an empty scratch directory."
)


def _real_cwd(cwd: Path) -> Path:
    """Resolve the recorded cwd for capture's read-only Git probes.

    The recorded cwd must be absolute, without ``..`` or control characters. Symlinks
    along it (a symlinked checkout or parent directory) are resolved, so Git runs on
    the real directory with no symlink component; the binding keeps the transcript's
    own recorded path. Symlinks inside native stores are still refused elsewhere.
    """
    if not cwd.is_absolute() or ".." in cwd.parts or any(ord(c) < 32 for c in str(cwd)):
        raise SnapshotError("unsafe_path")
    return _safe_directory(Path(os.path.realpath(cwd)))


def _locate(cwd: Path, native: dict[str, Any]) -> tuple[GitBinding | NoWorkspace, str]:
    """Git binding for the recorded ``cwd``, or the explicit no-repository workspace.

    Returns the location (recording the transcript's cwd) and a race-check witness.
    """
    real = _real_cwd(cwd)
    reason = _no_repository(real)
    if reason is not None:
        workspace = NoWorkspace(kind="none", reason=reason, source_cwd=str(cwd))
        witness = hashlib.sha256(json.dumps(["none", reason, str(real)]).encode()).hexdigest()
        return workspace, witness
    return _binding(real, native, recorded=cwd)


def _binding(
    cwd: Path, native: dict[str, Any], *, recorded: Path | None = None
) -> tuple[GitBinding, str]:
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
        source_cwd=str(recorded if recorded is not None else cwd),
        dirty=bool(status),
    )
    validate_git_binding(binding)
    # Filenames in status are neither returned nor logged; only a race-check hash survives.
    witness = hashlib.sha256(json.dumps([head, remote, branch, status]).encode()).hexdigest()
    return binding, witness


def _dependencies(session: NativeSession, files: Mapping[str, bytes]) -> None:
    paths = set(files)
    if session.provider == "codex":
        # Codex records carry environment descriptions (world_state subagents, inline
        # image blocks, collaboration settings) that the generic walk below would
        # misread; the provider validator owns Codex dependency semantics.
        return
    if session.provider == "claude":
        # Claude records use keys (attachment, agentName, worktreePath) that the
        # generic walk below treats as Codex/Grok dependencies. The provider validator
        # owns Claude dependency semantics; capture only checks the file set.
        for path in paths:
            if (
                path.endswith(".meta.json")
                and path.removesuffix(".meta.json") + ".jsonl" not in paths
            ):
                raise SnapshotError("missing_dependency")
        return
    for path in files:
        if path.endswith(".txt"):
            continue
        for row in _iter_rows(path, iter_chunks(files, path)):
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
                        stack.append(item)
    if session.provider == "grok":
        summary = next(_iter_rows(session.path, iter_chunks(files, session.path)))
        chat = next((path for path in files if path.endswith("/chat_history.jsonl")), None)
        if chat is None:
            raise SnapshotError("missing_dependency")
        expected = summary.get("num_chat_messages")
        if expected is not None and (
            type(expected) is not int
            or expected != sum(1 for _ in _iter_rows(chat, iter_chunks(files, chat)))
        ):
            raise SnapshotError("incomplete_snapshot")


def _declared(manifest: SnapshotManifest, check: NativeSessionCheck) -> SnapshotManifest:
    """``manifest`` with the conditions ``check`` counted during its streaming pass.

    Carried skill/command tool grants and out-of-workspace file-history paths (Claude),
    source-only dependencies and interrupted tool calls (Codex, the last only counted by
    the provider check, see preflight_capture). Each is bound only when present, so
    every other session keeps its identity; the provider check (the client's preflight,
    its check before upload and the server's at finalize) recomputes each and requires
    exactly these values.
    """
    bound: dict[str, Any] = {}
    collector = check.tool_grants
    grants = collector.result() if collector is not None else None
    if grants is not None:
        bound["tool_grants"] = grants.model_dump()
    outside = check.claude_paths
    history = outside.declaration() if outside is not None else None
    if history is not None:
        bound["out_of_workspace_file_history"] = history
    sources = check.codex_sources
    dependencies = sources.declaration() if sources is not None else None
    if dependencies is not None:
        bound["source_only_dependencies"] = dependencies
    parent = getattr(check, "codex_parent", None)
    if parent is not None:
        bound["parent_session"] = parent
    interrupted = getattr(check, "interrupted_tool_calls", 0)
    if interrupted:
        # Idempotent: a manifest that already carries the label gets the recount.
        label = f"{INTERRUPTED_TOOL_CALLS_LABEL}:"
        kept = tuple(gap for gap in manifest.gaps if not gap.startswith(label))
        bound["gaps"] = (*kept, interrupted_tool_calls_gap(interrupted))
    if not bound:
        return manifest
    return SnapshotManifest.model_validate({**manifest.model_dump(), **bound})


class _SpoolReadError(Exception):
    """Reading the private spool failed: a local error, never a content verdict."""


class _ReadGuard(Mapping[str, bytes]):
    """A spool view whose read failures escape validate_manifest's error mapping (it
    turns an OSError into ``invalid_snapshot``, which would read as the server's
    content verdict)."""

    def __init__(self, files: Mapping[str, bytes]) -> None:
        self._files = files

    def __getitem__(self, path: str) -> bytes:
        try:
            return self._files[path]
        except OSError:
            raise _SpoolReadError from None

    def chunks(self, path: str) -> Iterator[bytes]:
        try:
            yield from iter_chunks(self._files, path)
        except OSError:
            raise _SpoolReadError from None

    def __iter__(self) -> Iterator[str]:
        return iter(self._files)

    def __len__(self) -> int:
        return len(self._files)


def admit_capture(
    session: NativeSession,
    snapshot: SpooledSnapshot,
    stable: list[_CaptureEntry] | None = None,
    *,
    on_stable: Callable[[_CaptureEntry], None] | None = None,
) -> tuple[SpooledSnapshot, str]:
    """preflight_capture, except that a Claude capture refused only with its carried
    workflow sidecars is captured again without them and checked again (it was carried
    without them before they were carried at all). Returns the snapshot to publish
    (``snapshot`` is closed if it was replaced) and its fingerprint."""
    try:
        return snapshot, preflight_capture(session, snapshot, stable)
    except SnapshotError:
        if session.provider != "claude" or not any(
            _CLAUDE_WORKFLOW_ARTIFACT.fullmatch(ref.path) for ref in snapshot.manifest.artifacts
        ):
            raise
    snapshot.close()
    if stable is not None:
        stable.clear()
    retry = capture_spooled(session, _on_stable=on_stable, _carry_workflows=False)
    try:
        return retry, preflight_capture(session, retry, stable)
    except BaseException:
        retry.close()
        raise


def preflight_capture(
    session: NativeSession,
    snapshot: SpooledSnapshot,
    stable: list[_CaptureEntry] | None = None,
) -> str:
    """The server's provider check over a fresh capture, before anything is uploaded.

    Runs providers.CaptureSessionCheck (ProviderSessionCheck plus capture's own
    declarations) over the spool in one streaming pass. A refusal raises the exact
    SnapshotError the server's finalize would record, so the publisher reports a
    capture gap instead of uploading. Otherwise ``snapshot.manifest`` gains the only
    declaration capture's security pass cannot count (interrupted Codex tool calls;
    unchanged for every other session) and the capture's fingerprint is returned
    (``stable``'s signature entry is rebound to it). The publisher calls this only for
    a capture the server is not known to hold, so an unchanged session costs nothing.
    """
    from neura.sessions.providers import CaptureSessionCheck

    claude_home = os.path.normpath(str(session.root)) if session.provider == "claude" else None
    checks: list[NativeSessionCheck] = []

    def checker(metadata: Any, paths: tuple[str, ...]) -> NativeSessionCheck:
        checks.append(
            CaptureSessionCheck(metadata, paths, claude_home=claude_home, declare=_declared)
        )
        return checks[-1]

    try:
        checked = validate_manifest(snapshot.manifest, _ReadGuard(snapshot.files), checker=checker)
        declared = _declared(checked, checks[-1])
    except _SpoolReadError:
        # Not a verdict: offered undeclared, so the upload's own validation reads the
        # spool again and counts a persistent failure as a failed upload (never a
        # skipped session, never a remembered refusal).
        return capture_fingerprint(snapshot)
    except SnapshotError:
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
        RecursionError,
    ):
        # Never an uncaught error out of the scan: one session's gap, not the poll's.
        raise SnapshotError("unsupported_schema") from None
    snapshot.manifest = declared
    fingerprint = capture_fingerprint(snapshot)
    if stable:
        stable[0] = replace(stable[0], fingerprint=fingerprint)
    return fingerprint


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
    _carry_workflows: bool = True,
) -> SpooledSnapshot:
    """See _capture_spooled. A Claude session that fails only with its carried
    workflow sidecars is captured again without them (and says so in ``gaps``): the
    workflow sidecars never cost a session that is carried without them."""
    try:
        return _capture_spooled(
            session,
            retries=retries,
            spool_parent=spool_parent,
            _on_stable=_on_stable,
            carry_workflows=_carry_workflows,
        )
    except _WorkflowsCarriedError as error:
        if not _carry_workflows:
            raise SnapshotError(error.code) from None
    try:
        return _capture_spooled(
            session,
            retries=retries,
            spool_parent=spool_parent,
            _on_stable=_on_stable,
            carry_workflows=False,
        )
    except _WorkflowsCarriedError as error:
        raise SnapshotError(error.code) from None


def _capture_spooled(
    session: NativeSession,
    *,
    retries: int,
    spool_parent: Path | None,
    _on_stable: Callable[[_CaptureEntry], None] | None,
    carry_workflows: bool,
) -> SpooledSnapshot:
    """Capture an immutable stable file set, retrying bounded concurrent writes.

    Native Git SHA wins when present and verified. Otherwise the exact current
    checkout SHA is explicitly a capture-time binding, not a historical claim.
    captured_at is the stable latest file mtime (UTC), so unchanged polls do not
    manufacture new snapshots. Recent mtimes only approximate source activity.

    The publisher's preflight (the server's provider check) is preflight_capture, run
    only for captures the server is not known to hold.
    """
    if sys.platform not in {"linux", "darwin"}:
        raise SnapshotError("unsupported_platform")
    if type(retries) is not int or not 1 <= retries <= 5:
        raise SnapshotError("invalid_snapshot")
    workflows_seen = False
    for _ in range(retries):
        spool = new_spool(spool_parent)
        workflows_carried = False
        try:
            # Locate Git using a metadata bootstrap, then reread ALL captured bytes
            # inside the Git witness bracket. Bootstrap bytes never enter the snapshot.
            admission = _cache_inventory(session) if _on_stable else None
            _inventory(session)
            seed = _metadata(session, _native_chunks(session, session.path))
            refs: list[ArtifactRef] = []
            cwd, version, native, gaps, permission_mode = seed
            gaps = list(gaps)
            real = _real_cwd(cwd)
            location, witness = _locate(cwd, native)
            binding = location if isinstance(location, GitBinding) else None
            omitted: list[str] = []
            before = _inventory(session, omitted, carry_workflows=carry_workflows)
            workflows_carried = any(_CLAUDE_WORKFLOW_ARTIFACT.fullmatch(path) for path in before)
            workflows_seen = workflows_seen or workflows_carried
            try:
                for path in sorted(before):
                    if path.endswith("/"):
                        continue
                    sha256, size = _capture_artifact(session, path, spool)
                    refs.append(ArtifactRef(path=path, sha256=sha256, size_bytes=size))
                files = DiskFiles(spool, tuple(ref.path for ref in refs))
            except SnapshotError as error:
                if error.code in {"incomplete_snapshot", "unsafe_path"}:
                    try:
                        after = _inventory(session, carry_workflows=carry_workflows)
                    except SnapshotError as changed:
                        if changed.code == "missing_dependency":
                            raise SnapshotError("unstable_capture") from None
                        raise
                    if after != before:
                        raise SnapshotError("unstable_capture") from None
                raise
            if seed != _metadata(session, files.chunks(session.path)):
                raise SnapshotError("unstable_capture")
            markers = {_WORKFLOWS_OVER_LIMIT, _WORKFLOWS_REFUSED}
            if any(item not in markers for item in omitted):
                gaps.append(_CLAUDE_OMITTED_GAP)
            if _WORKFLOWS_OVER_LIMIT in omitted:
                gaps.append(_CLAUDE_WORKFLOWS_OVER_LIMIT_GAP)
            if _WORKFLOWS_REFUSED in omitted:
                gaps.append(_CLAUDE_WORKFLOWS_REFUSED_GAP)
            if binding is None:
                gaps.append(_NO_REPOSITORY_GAP.format(reason=location.reason))
            elif not native.get("commit_hash"):
                gaps.append(
                    "Native historical SHA unavailable; Git SHA is the exact capture-time checkout."
                )
            elif _git(real, "rev-parse", "--verify", "HEAD") != binding.commit_sha:
                gaps.append(
                    "Native SHA differs from checkout; dirty metadata is capture-time, "
                    "not historical."
                )
            _dependencies(session, files)
            if (
                before != _inventory(session, carry_workflows=carry_workflows)
                or witness != _locate(cwd, native)[1]
            ):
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
                workspace=None if binding is not None else location,
                permission_mode=permission_mode if session.provider == "claude" else None,
                artifacts=tuple(refs),
                captured_at=captured_at,
                complete=True,
                gaps=tuple(gaps),
                source_hostname=socket.gethostname(),
                source_active=0 <= (datetime.now(UTC) - captured_at).total_seconds() < 300,
            )
            checks: list[NativeSessionCheck] = []
            # The provider home this session was read from: Claude records its own
            # files there (auto-memory), which import remaps into the isolated home.
            claude_home = (
                os.path.normpath(str(session.root)) if session.provider == "claude" else None
            )

            def recording(
                metadata: Any,
                paths: tuple[str, ...],
                checks: list[NativeSessionCheck] = checks,
                claude_home: str | None = claude_home,
            ) -> NativeSessionCheck:
                checks.append(NativeSessionCheck(metadata, paths, claude_home=claude_home))
                return checks[-1]

            # Declarations counted during that same streaming pass (see _declared).
            manifest = _declared(validate_manifest(manifest, files, checker=recording), checks[-1])
            snapshot = SpooledSnapshot(manifest, spool)
            spool = None
            if _on_stable and admission is not None and admission == _cache_inventory(session):
                _on_stable(
                    _CaptureEntry(
                        admission,
                        real,
                        binding.commit_sha if binding is not None else None,
                        witness,
                        capture_fingerprint(snapshot),
                        manifest.source_hostname,
                    )
                )
            return snapshot
        except SnapshotError as error:
            if error.code != "unstable_capture":
                if workflows_carried:
                    raise _WorkflowsCarriedError(error.code) from None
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
    if workflows_seen:
        # Still changing after every retry while it carried workflow sidecars (a
        # Workflow run writing its journal): captured again without them.
        raise _WorkflowsCarriedError("unstable_capture")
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


@dataclass(frozen=True, repr=False)
class _CaptureOffer:
    # Version-two capture keeps native bytes in a private local spool. The spool is
    # deleted when the scan advances past (or closes on) this offer, so the publisher
    # uploads before resolving it.
    snapshot: SpooledSnapshot
    fingerprint: str
    session: NativeSession
    stable: _CaptureEntry | None


class _CaptureScan:
    def __init__(
        self,
        offers: Iterator[_CaptureOffer],
        acknowledged: set[str],
    ) -> None:
        self._offers = offers
        self._acknowledged = acknowledged
        self._current: _CaptureOffer | None = None
        self._closed = False
        self._exhausted = False

    def _next_offer(self) -> _CaptureOffer | None:
        if self._closed:
            raise RuntimeError("capture scan is closed")
        if self._current is not None:
            raise RuntimeError("capture offer must be resolved before advancing")
        if self._exhausted:
            return None
        try:
            offer = next(self._offers)
        except StopIteration:
            self._exhausted = True
            return None
        self._current = offer
        return offer

    def _acknowledge(self, offer: _CaptureOffer) -> None:
        self._resolve(offer)
        self._acknowledged.add(offer.fingerprint)

    def _abandon(self, offer: _CaptureOffer) -> None:
        self._resolve(offer)

    def _resolve(self, offer: _CaptureOffer) -> None:
        if self._closed or self._current is not offer:
            raise RuntimeError("capture offer does not belong to the active scan")
        self._current = None

    def close(self) -> None:
        if not self._closed:
            self._current = None
            self._closed = True
            self._offers.close()


class _NativeCapture:
    def __init__(
        self,
        *,
        reuse_signatures: bool = False,
        home: Path | None = None,
        provider_roots: Mapping[str, Path] | None = None,
        preflight: bool = False,
    ) -> None:
        """``preflight``: the publisher's admission. Every capture the server is not
        known to hold passes preflight_capture before it is offered: what the server
        would refuse is a capture gap, never an offer."""
        self._home = home
        self._provider_roots = provider_roots
        self._preflight = preflight
        self._acknowledged: set[str] = set()
        # Fingerprints the server refused for good (publisher-owned, exact match only):
        # fingerprint -> (constant code, wall-clock expiry, admission identity of the
        # refusing server). Never offered while the entry lives and the server still
        # answers with that identity (_admission); reported as a capture gap with that
        # code instead.
        self._rejected: dict[str, tuple[str, float, str]] = {}
        # The server's current admission identity (neura.sessions.wire), set by the
        # publisher; None (unknown) honors no refusal at all.
        self._admission: str | None = None
        self._cache = _CaptureCache() if reuse_signatures else None

    def _known_rejection(self, fingerprint: str) -> str | None:
        """The code of a live permanent rejection of exactly this fingerprint, issued
        by the server identity that answers now."""
        known = self._rejected.get(fingerprint)
        if known is None:
            return None
        if known[1] <= time.time():
            del self._rejected[fingerprint]
            return None
        if self._admission is None or known[2] != self._admission:
            return None
        return known[0]

    def _scan(self, *, on_gap: Callable[[CaptureGap], None] | None = None) -> _CaptureScan:
        return _CaptureScan(self._iter_offers(on_gap=on_gap), self._acknowledged)

    def _acknowledge_outside_scan(
        self, fingerprint: str, session: NativeSession, stable: _CaptureEntry | None
    ) -> None:
        """Acknowledge a capture confirmed after its offer was already resolved (the
        publisher's batch existence check); keep its stable signatures like the scan
        does for an acknowledged offer, so a watcher's next poll skips it unread."""
        self._acknowledged.add(fingerprint)
        if self._cache is not None and stable is not None and stable.fingerprint == fingerprint:
            self._cache._remember(session, stable)

    def _iter_offers(
        self, *, on_gap: Callable[[CaptureGap], None] | None
    ) -> Iterator[_CaptureOffer]:
        """Automatically capture all qualifying existing stores; fail one, not the poll.

        Backfill is this same scan, not a reconstruction from summaries/digests.
        Fingerprints join the acknowledged set only AFTER the publisher acknowledges an
        offer. Per-poll duplicates are suppressed. Missing/unsupported/unsafe/unstable
        sessions report safe gaps, never partials. Each offer's spool is deleted when
        the scan advances past it or closes.
        """
        emitted: set[str] = set()
        visited: set[NativeSession] = set()
        complete = True
        witnesses: dict[tuple[Path, str | None], tuple[str, tuple[Path, ...], str]] = {}
        oversized: set[tuple[Path, ...]] = set()
        cache = self._cache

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
                _logger.warning(
                    "Native session omitted: provider=%s code=%s", gap.provider, gap.code
                )

        for session in discover_native_sessions(
            home=self._home, provider_roots=self._provider_roots, on_gap=discovery_gap
        ):
            visited.add(session)
            try:
                entry = cache._entries.get(session) if cache else None
                if (
                    entry
                    and entry.fingerprint in self._acknowledged
                    and entry.hostname == socket.gethostname()
                ):
                    try:
                        before = _cache_inventory(session)
                        if before == entry.inventory and entry.commit_sha is None:
                            # No repository state: the witness is the classification itself.
                            if _locate(entry.cwd, {})[1] == entry.witness and before == (
                                _cache_inventory(session)
                            ):
                                cache._entries.move_to_end(session)
                                continue
                        elif _files_only(before) == _files_only(entry.inventory) and not (
                            os.path.lexists(entry.cwd)
                        ):
                            # Unchanged native files already acknowledged with their exact
                            # Git binding; the checkout was deleted since (which also
                            # touches its parent directories). Re-uploading the same bytes
                            # as a no-repository copy would only lose the binding.
                            cache._entries.move_to_end(session)
                            continue
                        elif before == entry.inventory:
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
                    refused = (
                        None
                        if fingerprint in self._acknowledged
                        else self._known_rejection(fingerprint)
                    )
                    if (
                        self._preflight
                        and refused is None
                        and fingerprint not in self._acknowledged
                        and fingerprint not in emitted
                    ):
                        # Only a capture the server is not known to hold pays for the
                        # provider check; a refusal raises (a capture gap below).
                        captured, fingerprint = admit_capture(
                            session,
                            captured,
                            stable,
                            on_stable=stable.append if cache else None,
                        )
                        refused = (
                            None
                            if fingerprint in self._acknowledged
                            else self._known_rejection(fingerprint)
                        )
                    if refused is not None:
                        # The server refused exactly these bytes and metadata for good:
                        # a capture gap like a preflight refusal, not an offer (so it
                        # never takes one of the poll's capture slots).
                        _report(session.provider, SnapshotError(refused), on_gap)
                    elif fingerprint not in emitted and fingerprint not in self._acknowledged:
                        emitted.add(fingerprint)
                        yield _CaptureOffer(
                            captured, fingerprint, session, stable[0] if stable else None
                        )
                        # Uploads can change local state; never reuse witnesses across an
                        # offer.
                        witnesses.clear()
                finally:
                    captured.close()
                if cache and stable and fingerprint in self._acknowledged:
                    cache._remember(session, stable[0])
            except SnapshotError as error:
                if cache:
                    cache._entries.pop(session, None)
                _report(session.provider, error, on_gap)
        # Deliberately after natural exhaustion: caps and closed scans are partial.
        if cache and complete:
            for session in list(cache._entries):
                if session not in visited:
                    del cache._entries[session]
