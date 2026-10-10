"""Reject unsafe native state without transforming it or disclosing rejected bytes.

Content is deliberately NOT secret-scanned (founder decision, 2026-10-10): native
transcripts routinely quote token-shaped strings, and dropping or rewriting them
broke backfill. Protection is encryption at rest plus verified-employee
authorization; provider credential/auth stores are excluded by the path allowlist.
Structural safety checks (execution policy, hooks/MCP/env, workspace backups,
paths, symlinks, hard links, schema) are unchanged.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import stat
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from pydantic import ValidationError

from neura.sessions.models import (
    MAX_ARTIFACT_BYTES,
    MAX_ARTIFACTS,
    MAX_SNAPSHOT_BYTES,
    OBJECT_TRANSPORT_VERSION,
    ArtifactRef,
    GitBinding,
    NativeArtifact,
    SessionSnapshot,
    SnapshotManifest,
    SnapshotMetadata,
)

_UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
_SEGMENT = r"[A-Za-z0-9_%.-]+"
_CLAUDE = re.compile(
    rf"projects/({_SEGMENT})/({_UUID})(?:\.jsonl|/subagents/agent-[A-Za-z0-9_-]+"
    rf"(?:\.jsonl|\.meta\.json)|/tool-results/[A-Za-z0-9_-]+\.txt)"
)
_CODEX = re.compile(
    rf"(?:sessions/\d{{4}}/\d{{2}}/\d{{2}}|archived_sessions)/"
    rf"rollout-\d{{4}}-\d{{2}}-\d{{2}}T\d{{2}}-\d{{2}}-\d{{2}}-({_UUID})\.jsonl"
)
_GROK = re.compile(
    rf"sessions/({_SEGMENT})/({_UUID})/(?:summary\.json|updates\.jsonl|chat_history\.jsonl|"
    rf"compaction_checkpoints/{_UUID}\.json)"
)
_UNSAFE_KEYS = {
    "hooks",
    "mcpservers",
    "mcpconfig",
    "executionpolicy",
    "agentprofile",
    "sandboxprofile",
    "allowedtools",
    "disallowedtools",
    "dangerouslyskippermissions",
    "bypasspermissions",
    "filehistory",
    "filehistorysnapshot",
    "rewindpoints",
    "backups",
    "env",
    "environment",
}
_POLICY_KEYS = {"permissionmode", "approvalpolicy", "sandboxpolicy", "sandboxmode"}
_SAFE_POLICIES = {"default", "plan", "on-request", "untrusted", "read-only"}
_CLAUDE_TYPES = {"user", "assistant", "system", "summary", "progress", "queue-operation"}
_CODEX_TYPES = {"session_meta", "response_item", "event_msg", "turn_context", "compacted"}
_GROK_UPDATES = {
    "user_message_chunk",
    "agent_message_chunk",
    "agent_thought_chunk",
    "tool_call",
    "tool_call_update",
    "plan",
    "usage_update",
    "current_mode_update",
    "available_commands_update",
    "compaction_checkpoint",
    "auto_compact_started",
    "auto_compact_completed",
    "auto_compact_failed",
}
_MESSAGES = {
    "invalid_snapshot": "Invalid session snapshot contract.",
    "incomplete_snapshot": "Session snapshot is incomplete.",
    "unsupported_schema": "Unsupported native provider schema.",
    "unsafe_path": "Native artifact path is not permitted.",
    "unsafe_state": "Native state contains execution policy or workspace backup data.",
    # Retained for wire compatibility with deployed clients; content is no longer scanned.
    "secret_detected": "Session state contains credentials and cannot be transferred.",
    "payload_too_large": "Session snapshot exceeds transfer limits.",
    "integrity_mismatch": "Session artifact integrity check failed.",
    "missing_dependency": "Required native session state is missing.",
    "unstable_capture": "Native session state changed during capture.",
    "encryption_unavailable": "Session state encryption key is missing or invalid.",
    "invalid_ciphertext": "Encrypted session state is invalid.",
    "invalid_repository": "Local repository does not match the session repository.",
    "invalid_workspace": "A new absolute local workspace destination is required.",
    "missing_commit": "Exact session commit is not available in the local repository.",
    "git_failed": "Local Git workspace preparation failed.",
    "unsupported_platform": "Session workspace preparation requires macOS or Linux.",
}


class SnapshotError(ValueError):
    """Only constant, public messages cross the native-data trust boundary."""

    def __init__(self, code: str) -> None:
        self.code = code if code in _MESSAGES else "invalid_snapshot"
        self.message = _MESSAGES[self.code]
        super().__init__(self.message)


def _portable_path(path: str) -> None:
    if (
        not isinstance(path, str)
        or len(path) > 512
        or not re.fullmatch(r"[A-Za-z0-9_./%-]+", path)
        or any(part in {"", ".", ".."} for part in path.split("/"))
    ):
        raise SnapshotError("unsafe_path")


def validate_git_binding(binding: GitBinding) -> None:
    """Check metadata only; no URL is ever fetched or passed to Git."""
    canonical_repo_identity(binding.repo_url)
    for value in (binding.source_cwd, binding.branch):
        if value is not None and any(ord(char) < 32 for char in value):
            raise SnapshotError("invalid_snapshot")
    if not binding.source_cwd.startswith("/"):
        raise SnapshotError("invalid_snapshot")


def canonical_repo_identity(repo_url: str) -> str:
    """Normalize credential-free HTTPS/SSH identities (including git@host:path)."""
    if not isinstance(repo_url, str) or len(repo_url) > 512:
        raise SnapshotError("invalid_repository")
    scp = re.fullmatch(r"git@([A-Za-z0-9.-]+):([A-Za-z0-9_./-]+)", repo_url)
    if scp:
        host, path = scp.groups()
    else:
        try:
            parts = urlsplit(repo_url)
            if (
                parts.scheme not in {"https", "ssh"}
                or not parts.hostname
                or parts.password is not None
                or parts.query
                or parts.fragment
                or parts.port is not None
                or (
                    parts.username is not None
                    and not (parts.scheme == "ssh" and parts.username == "git")
                )
            ):
                raise SnapshotError("invalid_repository")
            host, path = parts.hostname, parts.path.lstrip("/")
        except ValueError:
            raise SnapshotError("invalid_repository") from None
    if (
        not re.fullmatch(r"[A-Za-z0-9.-]+", host)
        or not re.fullmatch(r"[A-Za-z0-9_./-]+", path)
        or any(part in {"", ".", ".."} for part in path.split("/"))
    ):
        raise SnapshotError("invalid_repository")
    return host.lower() + "/" + path.removesuffix(".git")


def _scan_native(value: Any, depth: int = 0) -> None:
    if depth > 48:
        raise SnapshotError("unsupported_schema")
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = re.sub(r"[^a-z]", "", key.lower())
            if normalized in _UNSAFE_KEYS and item not in (None, {}, [], "", False):
                raise SnapshotError("unsafe_state")
            if (
                normalized in _POLICY_KEYS
                and item is not None
                and (not isinstance(item, str) or item not in _SAFE_POLICIES)
            ):
                raise SnapshotError("unsafe_state")
            if not isinstance(item, str):
                _scan_native(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _scan_native(item, depth + 1)


def _json(data: bytes, jsonl: bool) -> list[dict[str, Any]]:
    try:
        text = data.decode("utf-8")
        if jsonl and not text.endswith("\n"):
            raise SnapshotError("incomplete_snapshot")
        values = (
            [_load_json(line) for line in text.splitlines() if line.strip()]
            if jsonl
            else [_load_json(text)]
        )
        if not values or any(not isinstance(value, dict) for value in values):
            raise SnapshotError("unsupported_schema")
        for value in values:
            _scan_native(value)
        return values
    except SnapshotError:
        raise
    except (UnicodeError, ValueError, RecursionError):
        raise SnapshotError("unsupported_schema") from None


def _load_json(text: str | bytes) -> Any:
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in items:
            if key in result:
                raise SnapshotError("unsupported_schema")
            result[key] = value
        return result

    def nonfinite(_: str) -> None:
        raise SnapshotError("unsupported_schema")

    return json.loads(text, object_pairs_hook=pairs, parse_constant=nonfinite)


def _validate_native(snapshot: SnapshotMetadata, files: Mapping[str, bytes]) -> None:
    sid = snapshot.external_session_id
    primary = 0
    checkpoints: dict[str, dict[str, Any]] = {}
    grok_updates: list[tuple[str, dict[str, Any]]] = []
    for path, data in files.items():
        if snapshot.provider == "claude":
            match = _CLAUDE.fullmatch(path)
            if not match or match[2] != sid:
                raise SnapshotError("unsafe_path")
            if path.endswith(".txt"):
                try:
                    data.decode("utf-8")
                except UnicodeError:
                    raise SnapshotError("unsupported_schema") from None
                continue
            rows = _json(data, path.endswith(".jsonl"))
            if path.endswith(".meta.json"):
                if not isinstance(rows[0].get("agentType"), str):
                    raise SnapshotError("unsupported_schema")
                continue
            for row in rows:
                if row.get("type") not in _CLAUDE_TYPES:
                    raise SnapshotError("unsupported_schema")
                if row.get("sessionId", sid) != sid:
                    raise SnapshotError("unsupported_schema")
                if row["type"] in {"user", "assistant"} and not isinstance(
                    row.get("message"), dict
                ):
                    raise SnapshotError("unsupported_schema")
                # Native externalized tool outputs must travel with their transcript.
                for ref in re.findall(r"tool-results/[A-Za-z0-9_-]+\.txt", json.dumps(row)):
                    expected = f"projects/{match[1]}/{sid}/{ref}"
                    if expected not in files:
                        raise SnapshotError("missing_dependency")
            if path == f"projects/{match[1]}/{sid}.jsonl":
                primary += 1
        elif snapshot.provider == "codex":
            match = _CODEX.fullmatch(path)
            if not match or match[1] != sid:
                raise SnapshotError("unsafe_path")
            rows = _json(data, True)
            if rows[0].get("type") != "session_meta" or rows[0].get("payload", {}).get("id") != sid:
                raise SnapshotError("unsupported_schema")
            for row in rows:
                if row.get("type") not in _CODEX_TYPES or not isinstance(row.get("payload"), dict):
                    raise SnapshotError("unsupported_schema")
            primary += 1
        elif snapshot.provider == "grok":
            match = _GROK.fullmatch(path)
            if not match or match[2] != sid:
                raise SnapshotError("unsafe_path")
            rows = _json(data, path.endswith(".jsonl"))
            if "/compaction_checkpoints/" in path:
                checkpoint = rows[0]
                if (
                    checkpoint.get("schema_version") != 1
                    or not isinstance(checkpoint.get("compacted_history"), list)
                    or checkpoint.get("checkpoint_id") != Path(path).stem
                ):
                    raise SnapshotError("unsupported_schema")
                checkpoints[path] = checkpoint
            elif path.endswith("summary.json"):
                if (
                    not isinstance(rows[0].get("info"), dict)
                    or rows[0]["info"].get("id") != sid
                    or rows[0].get("chat_format_version") != 1
                ):
                    raise SnapshotError("unsupported_schema")
                primary += 1
            elif path.endswith("updates.jsonl"):
                for row in rows:
                    if row.get("method") not in {"session/update", "_x.ai/session/update"}:
                        raise SnapshotError("unsupported_schema")
                    params = row.get("params")
                    if not isinstance(params, dict) or params.get("sessionId") != sid:
                        raise SnapshotError("unsupported_schema")
                    update = params.get("update")
                    if (
                        not isinstance(update, dict)
                        or update.get("sessionUpdate") not in _GROK_UPDATES
                    ):
                        raise SnapshotError("unsupported_schema")
                    grok_updates.append((path, update))
            elif path.endswith("chat_history.jsonl"):
                if any(
                    row.get("type")
                    not in {
                        "system",
                        "user",
                        "assistant",
                        "backend_tool_call",
                        "tool_result",
                        "reasoning",
                    }
                    for row in rows
                ):
                    raise SnapshotError("unsupported_schema")
    if primary != 1:
        raise SnapshotError("missing_dependency")
    if snapshot.provider == "grok":
        prefix = next(path.rsplit("/", 1)[0] for path in files if path.endswith("summary.json"))
        if f"{prefix}/updates.jsonl" not in files or f"{prefix}/chat_history.jsonl" not in files:
            raise SnapshotError("missing_dependency")
        for _, update in grok_updates:
            if update["sessionUpdate"] == "compaction_checkpoint":
                ref = update.get("checkpoint_file")
                if not isinstance(ref, str):
                    raise SnapshotError("unsupported_schema")
                _portable_path(ref)
                checkpoint = checkpoints.get(f"{prefix}/{ref}")
                if not checkpoint or checkpoint["checkpoint_id"] != update.get("checkpoint_id"):
                    raise SnapshotError("missing_dependency")


def _check_files(
    value: SnapshotMetadata,
    refs: Iterator[tuple[str, str, int]],
    files: Mapping[str, bytes],
) -> None:
    """Shared bounds/integrity/schema admission for the inline and object transports.

    ``files`` may be lazy (disk-backed): each file is read once for hashing and once
    for schema checks, so only one native file needs to be resident at a time.
    """
    seen: set[str] = set()
    total = 0
    for path, sha256, declared in refs:
        if len(seen) >= MAX_ARTIFACTS:
            raise SnapshotError("payload_too_large")
        _portable_path(path)
        if path in seen:
            raise SnapshotError("unsafe_path")
        seen.add(path)
        total += declared
        if declared > MAX_ARTIFACT_BYTES or total > MAX_SNAPSHOT_BYTES:
            raise SnapshotError("payload_too_large")
        data = files[path]
        if len(data) != declared or hashlib.sha256(data).hexdigest() != sha256:
            raise SnapshotError("integrity_mismatch")
        del data
    if not seen:
        raise SnapshotError("incomplete_snapshot")
    if set(files) != seen:
        raise SnapshotError("integrity_mismatch")
    _validate_native(value, files)


def _check_metadata(value: SnapshotMetadata) -> None:
    if not value.complete:
        raise SnapshotError("incomplete_snapshot")
    _scan_native(value.model_dump(mode="json"))
    if value.git:
        validate_git_binding(value.git)


def validate_snapshot(snapshot: SessionSnapshot | Mapping[str, Any]) -> SessionSnapshot:
    """Mandatory client AND server boundary. Returns the unchanged, frozen wire object."""
    try:
        # Revalidation also rejects unchecked model_construct()/model_copy(update=...) input.
        raw = snapshot.model_dump() if isinstance(snapshot, SessionSnapshot) else snapshot
        value = SessionSnapshot.model_validate(raw)
        _check_metadata(value.metadata())
        if value.provider == "devin":
            if value.artifacts:
                raise SnapshotError("unsafe_state")
            return value
        files: dict[str, bytes] = {}
        refs: list[tuple[str, str, int]] = []
        for artifact in value.artifacts:
            _portable_path(artifact.path)
            if artifact.path in files:
                raise SnapshotError("unsafe_path")
            data = base64.b64decode(artifact.data_base64, validate=True)
            files[artifact.path] = data
            refs.append((artifact.path, artifact.sha256, len(data)))
        _check_files(value, iter(refs), files)
        return value
    except SnapshotError:
        raise
    except (ValidationError, binascii.Error, ValueError, TypeError, AttributeError, RecursionError):
        raise SnapshotError("invalid_snapshot") from None


def validate_manifest_shape(manifest: SnapshotManifest | Mapping[str, Any]) -> SnapshotManifest:
    """Bounds/path/metadata admission of a version-two manifest before any bytes move."""
    try:
        raw = manifest.model_dump() if isinstance(manifest, SnapshotManifest) else manifest
        value = SnapshotManifest.model_validate(raw)
        _check_metadata(value.metadata())
        if value.provider == "devin":
            if value.artifacts:
                raise SnapshotError("unsafe_state")
            return value
        if not value.artifacts:
            raise SnapshotError("incomplete_snapshot")
        total = 0
        seen: set[str] = set()
        for ref in value.artifacts:
            _portable_path(ref.path)
            if not any(rule.fullmatch(ref.path) for rule in (_CLAUDE, _CODEX, _GROK)):
                raise SnapshotError("unsafe_path")
            if ref.path in seen:
                raise SnapshotError("unsafe_path")
            seen.add(ref.path)
            total += ref.size_bytes
            if total > MAX_SNAPSHOT_BYTES:
                raise SnapshotError("payload_too_large")
        return value
    except SnapshotError:
        raise
    except (ValidationError, ValueError, TypeError, AttributeError, RecursionError):
        raise SnapshotError("invalid_snapshot") from None


def validate_manifest(
    manifest: SnapshotManifest | Mapping[str, Any], files: Mapping[str, bytes]
) -> SnapshotManifest:
    """Full content admission of a version-two snapshot against (lazy) native files."""
    value = validate_manifest_shape(manifest)
    if value.provider == "devin":
        if len(files):
            raise SnapshotError("unsafe_state")
        return value
    try:
        refs = iter((ref.path, ref.sha256, ref.size_bytes) for ref in value.artifacts)
        _check_files(value, refs, files)
    except SnapshotError:
        raise
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, KeyError):
        raise SnapshotError("invalid_snapshot") from None
    return value


def owned_manifest_id(owner: str, manifest: SnapshotManifest) -> str:
    """Version-two identity: owner + metadata + sorted {path, sha256, size} manifest.

    Native bytes are bound through their SHA-256, which the server verifies on every
    artifact upload and again at finalize before the record exists.
    """
    payload = manifest.model_dump(mode="json")
    payload["artifacts"] = sorted(payload["artifacts"], key=lambda artifact: artifact["path"])
    canonical = json.dumps(
        {"owner_user_id": str(owner), "transport": OBJECT_TRANSPORT_VERSION, "manifest": payload},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def manifest_of(snapshot: SessionSnapshot) -> SnapshotManifest:
    """Describe an inline snapshot as a version-two manifest (no bytes)."""
    payload = snapshot.model_dump(exclude={"artifacts"})
    payload["artifacts"] = tuple(
        ArtifactRef(
            path=artifact.path,
            sha256=artifact.sha256,
            size_bytes=len(base64.b64decode(artifact.data_base64, validate=True)),
        )
        for artifact in snapshot.artifacts
    )
    return SnapshotManifest.model_validate(payload)


class DiskFiles(Mapping[str, bytes]):
    """Read-on-demand mapping of manifest paths to files under a private spool root.

    Values are read when indexed and never cached, so callers hold at most the file
    they are inspecting. Paths are re-checked as portable and opened without
    following a final symlink.
    """

    def __init__(self, root: Path, paths: tuple[str, ...]) -> None:
        self._root = Path(root)
        self._paths = tuple(paths)
        self._index = frozenset(self._paths)

    def path_of(self, path: str) -> Path:
        if path not in self._index:
            raise KeyError(path)
        _portable_path(path)
        return self._root / path

    def __getitem__(self, path: str) -> bytes:
        descriptor = os.open(self.path_of(path), os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as stream:
            data = stream.read(MAX_ARTIFACT_BYTES + 1)
        if len(data) > MAX_ARTIFACT_BYTES:
            raise SnapshotError("payload_too_large")
        return data

    def __iter__(self) -> Iterator[str]:
        return iter(self._paths)

    def __len__(self) -> int:
        return len(self._paths)


def snapshot_id(snapshot: SessionSnapshot) -> str:
    """Content-address metadata and sorted native-file hashes, not the logical session ID."""
    value = validate_snapshot(snapshot)
    manifest = value.metadata().model_dump(mode="json")
    manifest["artifacts"] = [
        {"path": artifact.path, "sha256": artifact.sha256}
        for artifact in sorted(value.artifacts, key=lambda item: item.path)
    ]
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _cipher(key: str | None) -> Fernet:
    value = key if key is not None else os.environ.get("SESSION_STATE_ENCRYPTION_KEY", "")
    try:
        if (
            not isinstance(value, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{43}=", value)
            or len(base64.b64decode(value, altchars=b"-_", validate=True)) != 32
        ):
            raise ValueError
        return Fernet(value.encode("ascii"))
    except (ValueError, UnicodeError, TypeError):
        raise SnapshotError("encryption_unavailable") from None


def encrypt_snapshot(snapshot: SessionSnapshot, *, key: str | None = None) -> bytes:
    cipher = _cipher(key)
    return cipher.encrypt(validate_snapshot(snapshot).model_dump_json().encode("utf-8"))


def decrypt_snapshot(ciphertext: bytes, *, key: str | None = None) -> SessionSnapshot:
    cipher = _cipher(key)
    if not isinstance(ciphertext, bytes) or len(ciphertext) > 9 * 1024 * 1024:
        raise SnapshotError("payload_too_large")
    try:
        raw = cipher.decrypt(ciphertext)
        return validate_snapshot(_load_json(raw))
    except SnapshotError:
        raise
    except (InvalidToken, ValueError, UnicodeError, RecursionError):
        raise SnapshotError("invalid_ciphertext") from None


def read_native_artifact(root: Path, path: str) -> NativeArtifact:
    """Read one regular file via no-follow descriptors; capture adapters still check the set."""
    _portable_path(path)
    if not (_CLAUDE.fullmatch(path) or _CODEX.fullmatch(path) or _GROK.fullmatch(path)):
        raise SnapshotError("unsafe_path")
    descriptors: list[int] = []
    try:
        descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        descriptors.append(descriptor)
        parts = path.split("/")
        for part in parts[:-1]:
            descriptor = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor
            )
            descriptors.append(descriptor)
        file_descriptor = os.open(
            parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor
        )
        descriptors.append(file_descriptor)
        before = os.fstat(file_descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise SnapshotError("unsafe_path")
        if before.st_size > MAX_ARTIFACT_BYTES:
            raise SnapshotError("payload_too_large")
        chunks: list[bytes] = []
        size = 0
        while chunk := os.read(file_descriptor, min(65536, MAX_ARTIFACT_BYTES + 1 - size)):
            chunks.append(chunk)
            size += len(chunk)
            if size > MAX_ARTIFACT_BYTES:
                raise SnapshotError("payload_too_large")
        after = os.fstat(file_descriptor)
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        ):
            raise SnapshotError("unstable_capture")
        data = b"".join(chunks)
        try:
            if path.endswith(".txt"):
                data.decode("utf-8")
            else:
                _json(data, path.endswith(".jsonl"))
        except UnicodeError:
            raise SnapshotError("unsupported_schema") from None
        return NativeArtifact(
            path=path,
            data_base64=base64.b64encode(data).decode("ascii"),
            sha256=hashlib.sha256(data).hexdigest(),
        )
    except OSError:
        raise SnapshotError("unsafe_path") from None
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)
