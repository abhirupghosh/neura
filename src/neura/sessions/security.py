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
import math
import os
import re
import stat
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from pydantic import ValidationError

from neura.sessions.models import (
    MAX_ARTIFACT_BYTES,
    MAX_ARTIFACTS,
    MAX_OUT_OF_WORKSPACE_PATHS,
    MAX_SNAPSHOT_BYTES,
    MAX_SOURCE_ONLY_REFERENCES,
    OBJECT_TRANSPORT_VERSION,
    ArtifactRef,
    GitBinding,
    NativeArtifact,
    SessionSnapshot,
    SnapshotManifest,
    SnapshotMetadata,
    ToolGrantCollector,
)

# Streaming bounds: one JSONL record (line) or JSON sidecar document, and the read
# chunk. Real transcripts peak near 6.5 MiB per line (Codex) and 1.4 MiB (Claude).
MAX_RECORD_BYTES = 16 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024
_UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
_SEGMENT = r"[A-Za-z0-9_%.-]+"
# Claude multi-file sessions: the transcript plus exactly two sibling directories,
# <sid>/subagents/ (agent transcripts + metadata) and <sid>/tool-results/ (externalized
# tool output). Nothing else under <sid>/ is ever admitted.
# Group 3 is the sub-agent ID of an agent transcript or its .meta.json (an Agent-tool
# sub-agent, or a Workflow run's agent under ``subagents/workflows/<run>/``).
_CLAUDE = re.compile(
    rf"projects/({_SEGMENT})/({_UUID})(?:\.jsonl|/subagents/(?:workflows/wf_[A-Za-z0-9_-]+/)?"
    rf"agent-([A-Za-z0-9_-]+)(?:\.jsonl|\.meta\.json)|/tool-results/[A-Za-z0-9_-]+\.(?:txt|json)"
    rf"|/subagents/workflows/wf_[A-Za-z0-9_-]+/journal\.jsonl|/workflows/wf_[A-Za-z0-9_-]+\.json)"
)
# A Claude Workflow run's own records (not conversation transcripts): its journal of
# agent results and its run record.
_CLAUDE_WORKFLOW_RECORD = re.compile(
    r"projects/[^/]+/[^/]+/(?:subagents/workflows/wf_[A-Za-z0-9_-]+/journal\.jsonl"
    r"|workflows/wf_[A-Za-z0-9_-]+\.json)"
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
# ``env``/``environment`` are unsafe as environment-variable maps or ``KEY=value`` lists
# (e.g. an MCP server config), which could inject state into a resumed session. A scalar
# is an ordinary tool argument (a CLI's ``env: "production"``) and is carried: it cannot
# set any variable. Real sessions were rejected wholesale for such arguments.
_ENV_KEYS = frozenset({"env", "environment"})
_POLICY_KEYS = {"permissionmode", "approvalpolicy", "sandboxpolicy", "sandboxmode"}
_SAFE_POLICIES = {"default", "plan", "on-request", "untrusted", "read-only"}
# Claude permission state is carried as recorded (founder decision, 2026-10-10): a
# recipient resuming the session may run with the source's permission mode, which every
# surface shows before launch. Admitted only in well-formed shapes under Claude's exact
# key names: a ``permissionMode`` token, and the ``allowedTools`` list a slash command
# or skill granted, only where Claude records it (a ``command_permissions`` attachment or
# a Skill tool result carrying ``commandName``). Other spellings and positions still fail.
_PERMISSION_MODE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
# Codex policy records (turn_context, thread_settings_applied, world_state) are carried
# as recorded (founder decision, 2026-10-10) and enforced at launch instead: the fork
# argv passes explicit recipient sandbox/approval flags, which Codex 0.161 ranks above
# any policy it would restore from the rollout (see providers.CODEX_RECIPIENT_POLICY).
# Their values are still structurally scanned for hooks/MCP/env/backup state.
_CODEX_CARRIED_KEYS = frozenset(_POLICY_KEYS)
# Record type tags. Unknown tags are carried through (providers add metadata records
# between releases) as long as every record still passes the structural _scan_native
# safety scan; only the known-dangerous tags below reject the session.
_RECORD_TYPE = re.compile(r"[a-z][a-z0-9_-]{0,63}")
# Claude records that rebind the resumed session to another working directory, which
# would bypass the recipient's fresh exact-SHA worktree.
_CLAUDE_UNSAFE_TYPES = frozenset({"worktree-state", "relocated"})
# No Codex record type is rejected wholesale: source-policy records (turn_context,
# world_state, thread_settings_applied) are carried and overridden at launch.
_CODEX_UNSAFE_TYPES: frozenset[str] = frozenset()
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
    # Local only (never from the server): the restore refuses a native root whose parent
    # another user could rename or replace. The CLI substitutes the real path.
    "unsafe_native_root_parent": (
        "The native root's parent directory must be owned by you and not group/world "
        "writable (chmod 700 <parent>)."
    ),
    "unsafe_state": "Native state contains execution policy or workspace backup data.",
    # Retained for wire compatibility with deployed clients; content is no longer scanned.
    "secret_detected": "Session state contains credentials and cannot be transferred.",
    "payload_too_large": "Session snapshot exceeds transfer limits.",
    "integrity_mismatch": "Session artifact integrity check failed.",
    "missing_dependency": "Required native session state is missing.",
    # A Codex fork whose rollout records its parent's history only by reference
    # (session_meta.history_base): that parent rollout is not part of the snapshot, and
    # restoring without it would silently drop the inherited history.
    "external_history": (
        "This Codex session's earlier history lives in another session's rollout file "
        "(a fork that references its parent), which is not transferred; it cannot be "
        "handed off without silently losing that history."
    ),
    "unstable_capture": "Native session state changed during capture.",
    "encryption_unavailable": "Session state encryption key is missing or invalid.",
    "invalid_ciphertext": "Encrypted session state is invalid.",
    "invalid_repository": "Local repository does not match the session repository.",
    "invalid_workspace": "A new absolute local workspace destination is required.",
    "missing_commit": "Exact session commit is not available in the local repository.",
    "git_failed": "Local Git workspace preparation failed.",
    # Local only: the recipient's own filter.* config (e.g. Git LFS) could not be disabled
    # for the exact-commit checkout, so the checkout is refused rather than run with it.
    "unsafe_git_filters": (
        "Configured Git filter drivers (e.g. Git LFS) could not be disabled for the "
        "workspace checkout; Git 2.31 or newer is required, and every filter.* config key "
        "must name a driver (filter.<driver>.<key>)."
    ),
    "unsupported_platform": "Session workspace preparation requires macOS or Linux.",
    "provider_version_unsupported": (
        "Installed provider CLI is older than this session requires; upgrade it and retry."
    ),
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


def validate_recorded_cwd(path: str) -> None:
    """A recorded source cwd is the root Claude path containment is measured from.

    Absolute, no control characters, not the filesystem root and no ``.``/``..``
    segment, so a crafted snapshot cannot widen containment to the whole filesystem.
    """
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or path.rstrip("/") == ""
        or any(ord(char) < 32 for char in path)
        or any(part in {".", ".."} for part in path.split("/"))
    ):
        raise SnapshotError("invalid_snapshot")


def validate_git_binding(binding: GitBinding) -> None:
    """Check metadata only; no URL is ever fetched or passed to Git."""
    canonical_repo_identity(binding.repo_url)
    for value in (binding.source_cwd, binding.branch):
        if value is not None and any(ord(char) < 32 for char in value):
            raise SnapshotError("invalid_snapshot")
    validate_recorded_cwd(binding.source_cwd)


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


def _carried(
    key: str, normalized: str, item: Any, container: dict[str, Any], provider: str | None
) -> bool:
    """Provider permission state carried as recorded instead of rejected (see above)."""
    if provider == "codex":
        return normalized in _CODEX_CARRIED_KEYS
    if provider != "claude":
        return False
    if key == "permissionMode":
        return isinstance(item, str) and _PERMISSION_MODE.fullmatch(item) is not None
    if key == "allowedTools" and (
        container.get("type") == "command_permissions" or "commandName" in container
    ):
        return isinstance(item, list) and all(
            isinstance(tool, str) and 0 < len(tool) <= 1024 for tool in item
        )
    return False


def _scan_native(
    value: Any,
    depth: int = 0,
    *,
    provider: str | None = None,
    grants: ToolGrantCollector | None = None,
) -> None:
    """Structural unsafe-state scan; ``provider`` selects carried permission state.

    ``grants`` collects every Claude ``allowedTools`` entry exactly where admission
    carries one, so the recipient-facing summary can never miss an admitted grant.
    """
    if depth > 48:
        raise SnapshotError("unsupported_schema")
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = re.sub(r"[^a-z]", "", key.lower())
            if _carried(key, normalized, item, value, provider):
                if key == "allowedTools" and grants is not None:
                    for tool in item:
                        grants.add(tool)
                # Carried permission state is still scanned for embedded unsafe state.
                if not isinstance(item, str):
                    _scan_native(item, depth + 1, provider=provider, grants=grants)
                continue
            if (
                normalized in _UNSAFE_KEYS
                and item not in (None, {}, [], "", False)
                and not (normalized in _ENV_KEYS and isinstance(item, (str, int, float, bool)))
            ):
                raise SnapshotError("unsafe_state")
            if (
                normalized in _POLICY_KEYS
                and item is not None
                and (not isinstance(item, str) or item not in _SAFE_POLICIES)
            ):
                raise SnapshotError("unsafe_state")
            if not isinstance(item, str):
                _scan_native(item, depth + 1, provider=provider, grants=grants)
    elif isinstance(value, list):
        for item in value:
            _scan_native(item, depth + 1, provider=provider, grants=grants)


def _json(data: bytes, jsonl: bool, provider: str | None = None) -> list[dict[str, Any]]:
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
            _scan_native(value, provider=provider)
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

    def finite(literal: str) -> float:
        # An out-of-range literal such as 1e400 parses to inf: as non-finite as Infinity,
        # and no strict JSON encoder (the import rewrite included) can write it back.
        value = float(literal)
        if not math.isfinite(value):
            raise SnapshotError("unsupported_schema")
        return value

    return json.loads(text, object_pairs_hook=pairs, parse_constant=nonfinite, parse_float=finite)


def _record_type(row: dict[str, Any], unsafe: frozenset[str]) -> str:
    kind = row.get("type")
    if not isinstance(kind, str) or not _RECORD_TYPE.fullmatch(kind):
        raise SnapshotError("unsupported_schema")
    if kind in unsafe:
        raise SnapshotError("unsafe_state")
    return kind


def _claude_tool_result_value(value: Any, grants: ToolGrantCollector | None = None) -> None:
    """MCP content blocks persisted as ``tool-results/<id>.json``: strict JSON, scanned."""
    blocks = value if isinstance(value, list) else [value]
    if any(not isinstance(item, dict) or not isinstance(item.get("type"), str) for item in blocks):
        raise SnapshotError("unsupported_schema")
    _scan_native(value, provider="claude", grants=grants)


def _claude_tool_result(path: str, data: bytes) -> None:
    """Externalized Claude tool output: opaque text, or strict JSON content blocks.

    ``.txt`` files are the raw tool output the transcript previews; they are restored
    byte-for-byte and never parsed (output is not always UTF-8). ``.json`` files are
    MCP content-block arrays and get the same strict JSON and structural scan as
    transcript records.
    """
    if path.endswith(".json"):
        _claude_tool_result_value(_parse_document(data))


def _parse_document(data: bytes | bytearray) -> Any:
    try:
        return _load_json(bytes(data).decode("utf-8"))
    except SnapshotError:
        raise
    except (UnicodeError, ValueError, RecursionError):
        raise SnapshotError("unsupported_schema") from None


def parse_native_record(
    line: bytes | bytearray,
    provider: str | None = None,
    *,
    grants: ToolGrantCollector | None = None,
) -> dict[str, Any]:
    """Parse ONE JSONL line (without its newline) into a structurally scanned record.

    Strict JSON (no duplicate keys or non-finite numbers), object-valued, at most
    MAX_RECORD_BYTES, and passed through the unsafe-state scan for ``provider``.
    Content is not secret-scanned.
    """
    if len(line) > MAX_RECORD_BYTES:
        raise SnapshotError("payload_too_large")
    value = _parse_document(line)
    if not isinstance(value, dict):
        raise SnapshotError("unsupported_schema")
    _scan_native(value, provider=provider, grants=grants)
    return value


class LineSplitter:
    """Push-based newline splitter that never buffers more than one record."""

    def __init__(self, limit: int = MAX_RECORD_BYTES) -> None:
        self._limit = limit
        self._buffer = bytearray()

    def feed(self, chunk: bytes | bytearray | memoryview) -> list[bytes]:
        """Return the complete lines (newline stripped) that ``chunk`` finishes."""
        chunk = bytes(chunk)
        lines: list[bytes] = []
        start = 0
        while (end := chunk.find(b"\n", start)) >= 0:
            if self._buffer:
                self._buffer += chunk[start:end]
                line = bytes(self._buffer)
                self._buffer.clear()
            else:
                line = chunk[start:end]
            if len(line) > self._limit:
                raise SnapshotError("payload_too_large")
            lines.append(line)
            start = end + 1
        if len(self._buffer) + len(chunk) - start > self._limit:
            raise SnapshotError("payload_too_large")
        self._buffer += chunk[start:]
        return lines

    @property
    def partial(self) -> bool:
        """True when bytes follow the last newline (a truncated JSONL file)."""
        return bool(self._buffer)


def iter_chunks(files: Mapping[str, bytes], path: str) -> Iterator[bytes]:
    """Stream one file of a (possibly disk-backed) native file mapping in CHUNK_BYTES."""
    reader = getattr(files, "chunks", None)
    if callable(reader):
        yield from reader(path)
        return
    data = files[path]
    for offset in range(0, len(data), CHUNK_BYTES):
        yield data[offset : offset + CHUNK_BYTES]


# Claude records whose paths a resumed session may act on: rewind restores or deletes
# every tracked file (file-history-snapshot keys, file-history-delta trackingPath), and
# worktree keys rebind a subagent's working directory. Native backups are never shipped.
CLAUDE_WORKTREE_KEYS = ("worktreePath", "inheritedWorktreePath")
ClaudePathKind = str  # "workspace" | "provider_home" | "other"


def claude_path_parts(path: object) -> tuple[bool, tuple[str, ...]]:
    """Normalized segments of a recorded Claude path, or ``unsafe_state`` when malformed.

    Empty and ``.`` segments are dropped; a non-string, empty, NUL-bearing,
    backslash-bearing or ``~``-prefixed value, or any ``..`` segment, fails closed.
    """
    if (
        not isinstance(path, str)
        or not path
        or "\x00" in path
        or "\\" in path
        or path.startswith("~")
    ):
        raise SnapshotError("unsafe_state")
    parts = tuple(part for part in path.split("/") if part not in {"", "."})
    if ".." in parts:
        raise SnapshotError("unsafe_state")
    return path.startswith("/"), parts


def _under(parts: tuple[str, ...], root: str | None) -> tuple[str, ...] | None:
    if root is None:
        return None
    base = tuple(part for part in root.split("/") if part)
    return parts[len(base) :] if parts[: len(base)] == base else None


def is_claude_auto_memory(parts: tuple[str, ...]) -> bool:
    """``projects/<one segment>/memory/<at least one segment>`` under a Claude home.

    Claude Code's auto-memory files, the only provider-home files a session routinely
    edits. Nothing else under the home is ever remapped: a malicious source could
    otherwise track ``.credentials.json``, ``settings.json`` or ``CLAUDE.md`` as "did not
    exist", and a recipient rewind would delete them from the isolated home.
    """
    return len(parts) >= 4 and parts[0] == "projects" and parts[2] == "memory"


def classify_claude_path(
    path: object, cwd: str, home: str | None, *, remap_home: bool = True
) -> tuple[ClaudePathKind, tuple[str, ...]]:
    """Where a recorded Claude path points, with its segments relative to that place.

    ``workspace``: relative, or absolute under the recorded ``cwd`` (resolved against
    the recipient's workspace at import). ``provider_home``: an auto-memory file
    (``is_claude_auto_memory``) under ``home``, the provider home the session was
    captured from, remapped into the isolated home at import; only when
    ``remap_home``. ``other``: anything else, any other provider-home path included
    (segments are then absolute; dropped at import).
    """
    absolute, parts = claude_path_parts(path)
    if not absolute:
        return "workspace", parts
    inside = _under(parts, cwd)
    if inside is not None:
        return "workspace", inside
    inside = _under(parts, home) if remap_home else None
    if inside is not None and is_claude_auto_memory(inside):
        return "provider_home", inside
    return "other", parts


class ClaudePathCollector:
    """Bounded, order-independent count of out-of-workspace Claude paths.

    Fed every Claude transcript record and subagent ``.meta.json`` document during the
    streaming security pass; malformed paths fail closed there. Distinct paths are
    counted per class (digests only, capped at MAX_OUT_OF_WORKSPACE_PATHS), so the
    result depends only on the set of paths, never on file or record order.
    """

    __slots__ = ("cwd", "home", "_seen")

    def __init__(self, cwd: str, home: str | None) -> None:
        self.cwd = cwd
        self.home = home
        self._seen: dict[str, set[bytes]] = {"provider_home": set(), "other": set()}

    def _path(self, value: object, *, remap_home: bool = True) -> None:
        kind, parts = classify_claude_path(value, self.cwd, self.home, remap_home=remap_home)
        seen = self._seen.get(kind)
        if seen is not None and len(seen) < MAX_OUT_OF_WORKSPACE_PATHS:
            seen.add(hashlib.sha256("/".join(parts).encode("utf-8", "surrogatepass")).digest())

    @staticmethod
    def _backup(backup: object) -> None:
        # realParentDir is only compared by rewind (never written to) and is derived
        # afresh at import, so it needs to be well formed, not contained.
        if isinstance(backup, dict) and backup.get("realParentDir") is not None:
            claude_path_parts(backup["realParentDir"])

    def observe(self, row: dict[str, Any]) -> None:
        # Import drops every worktree key; one outside the cwd counts as "other".
        for key in CLAUDE_WORKTREE_KEYS:
            if row.get(key) is not None:
                self._path(row[key], remap_home=False)
        kind = row.get("type")
        if kind == "file-history-snapshot":
            snapshot = row.get("snapshot")
            tracked = snapshot.get("trackedFileBackups") if isinstance(snapshot, dict) else None
            if tracked is not None and not isinstance(tracked, dict):
                raise SnapshotError("unsupported_schema")
            for tracked_path, backup in (tracked or {}).items():
                self._path(tracked_path)
                self._backup(backup)
        elif kind == "file-history-delta":
            self._path(row.get("trackingPath"))
            self._backup(row.get("backup"))

    @property
    def counts(self) -> tuple[int, int]:
        """(provider_home, other) distinct paths, each capped."""
        return len(self._seen["provider_home"]), len(self._seen["other"])

    def declaration(self) -> dict[str, Any] | None:
        """The metadata value capture binds, or None when nothing lies outside."""
        provider_home, other = self.counts
        if not provider_home and not other:
            return None
        if self.home is None:
            raise SnapshotError("unsafe_state")
        return {"source_home": self.home, "provider_home": provider_home, "other": other}


def dependency_key(key: str) -> str:
    """A record key as the dependency rules compare it: lowercase letters only."""
    return re.sub(r"[^a-z]", "", key.lower())


def codex_mcp_result(row: Mapping[str, Any]) -> tuple[dict[str, Any], str] | None:
    """Where a Codex record holds a past MCP tool call's result, if it holds one.

    ``(owner, "result")`` for an ``item_completed`` McpToolCall item and for the legacy
    ``mcp_tool_call_end`` event (openai/codex rust-v0.161.0 protocol/src/items.rs
    ``McpToolCallItem.result``, protocol.rs ``McpToolCallEndEvent.result``). The value
    is the MCP server's own output (``CallToolResult``: content, structuredContent,
    _meta as opaque JSON); Codex only shows or serializes it, never follows it.
    """
    if row.get("type") != "event_msg":
        return None
    payload = row.get("payload")
    if not isinstance(payload, dict):
        return None
    event = payload.get("type")
    if event == "mcp_tool_call_end":
        return payload, "result"
    item = payload.get("item")
    if event == "item_completed" and isinstance(item, dict) and item.get("type") == "McpToolCall":
        return item, "result"
    return None


# openai/codex rust-v0.161.0 decodes every rollout line strictly and SKIPS one that
# fails (rollout/src/recorder.rs ``load_rollout_items``, list.rs
# ``read_session_meta_line``); the first SessionMeta that decodes is the rollout's own
# (thread ID, lineage, cwd, history mode), and dynamic tools come from the first one
# that sets them (history/src/lib.rs ``get_dynamic_tools``). So every ``session_meta``
# must decode exactly as Codex decodes it, or a later copied meta silently takes its
# place. The checks below mirror protocol/src/protocol.rs ``SessionMeta`` /
# ``SessionMetaLine`` and protocol/src/dynamic_tools.rs; where a type is costly to
# mirror (capability roots), only its empty form is admitted. Stricter than Codex is
# safe (a refusal); laxer never is.
_U64 = 1 << 64
_I32 = 1 << 31
_CODEX_SESSION_SOURCES = frozenset({"cli", "vscode", "exec", "mcp"})
_CODEX_SUBAGENT_UNITS = frozenset({"review", "compact", "memory_consolidation"})
# The namespace the Codex TUI serves itself (tui/src/dynamic_tools.rs ``NAMESPACE``:
# thread listing, reading, creation, delegation). Restored from a source rollout, a
# TUI attached to a shared or remote app server would answer it on the recipient
# (tui/src/app/app_server_events.rs); the launcher's --no-daemon embedded server fails
# every call, so this is defense in depth. ``codex_app`` is NOT here: it is the desktop
# app's own namespace (core tool_search tests: automation_update), which no TUI or core
# code serves (the TUI only parses its past delegation outputs), and it is what most
# carried dynamic tools are (founder decision 2026-10-12: carried and labelled).
_CODEX_CLIENT_NAMESPACES = frozenset({"codex_tui"})
# Default-namespace names Codex registers after dynamic tools and resolves a collision
# against them (core/src/tools/spec_plan.rs ``finalize_tool_router``: code mode
# ``exec``/``wait`` and ``tool_search`` replace the dynamic tool or fail the turn; the
# hosted ``web_search`` spec is appended after them), so a restored tool of that name
# would not be the tool the history called.
_CODEX_RESERVED_TOOL_NAMES = frozenset({"exec", "wait", "tool_search", "web_search"})


def _codex_uuid(value: object) -> None:
    if not isinstance(value, str) or not re.fullmatch(_UUID, value):
        raise SnapshotError("unsupported_schema")


def _codex_optional(value: object, check: Callable[[object], bool]) -> None:
    if value is not None and not check(value):
        raise SnapshotError("unsupported_schema")


def _is_str(value: object) -> bool:
    return isinstance(value, str)


def _is_u64(value: object) -> bool:
    return type(value) is int and 0 <= value < _U64


def _codex_agent_path(value: object) -> bool:
    """protocol/src/agent_path.rs ``validate_absolute_path``."""
    if not isinstance(value, str):
        return False
    if value == "/morpheus":
        return True
    segments = value.split("/")
    if segments[:2] != ["", "root"]:
        return False
    return all(
        segment not in {"", "root", ".", ".."} and re.fullmatch(r"[a-z0-9_]+", segment)
        for segment in segments[2:]
    )


def _codex_agent_role(value: Mapping[str, Any]) -> None:
    """``agent_role`` with its serde alias ``agent_type``: both at once is a duplicate."""
    if "agent_role" in value and "agent_type" in value:
        raise SnapshotError("unsupported_schema")
    _codex_optional(value.get("agent_role", value.get("agent_type")), _is_str)


def _codex_session_source(value: object) -> None:
    """protocol.rs ``SessionSource`` (externally tagged, ``#[serde(other)] Unknown``)."""
    if isinstance(value, str):
        # Any other string is Unknown; the newtype variants need their value.
        if value in {"custom", "internal", "subagent"}:
            raise SnapshotError("unsupported_schema")
        return
    if not isinstance(value, dict) or len(value) != 1:
        raise SnapshotError("unsupported_schema")
    ((variant, inner),) = value.items()
    if variant == "custom" and isinstance(inner, str):
        return
    if variant == "internal" and inner in {"memory_consolidation", "guardian"}:
        return
    if variant != "subagent":
        raise SnapshotError("unsupported_schema")
    if isinstance(inner, str):
        if inner not in _CODEX_SUBAGENT_UNITS:
            raise SnapshotError("unsupported_schema")
        return
    if not isinstance(inner, dict) or len(inner) != 1:
        raise SnapshotError("unsupported_schema")
    ((kind, spawn),) = inner.items()
    if kind == "other" and isinstance(spawn, str):
        return
    if kind != "thread_spawn" or not isinstance(spawn, dict):
        raise SnapshotError("unsupported_schema")
    _codex_uuid(spawn.get("parent_thread_id"))
    depth = spawn.get("depth")
    if type(depth) is not int or not -_I32 <= depth < _I32:
        raise SnapshotError("unsupported_schema")
    _codex_optional(spawn.get("agent_path"), _codex_agent_path)
    _codex_optional(spawn.get("agent_nickname"), _is_str)
    _codex_agent_role(spawn)


def _codex_base_instructions(value: object) -> bool:
    if not isinstance(value, dict) or not isinstance(value.get("text"), str):
        return False
    provenance = value.get("provenance")
    return provenance is None or (
        isinstance(provenance, dict)
        and (
            provenance.get("type") == "custom"
            or (provenance.get("type") == "model" and isinstance(provenance.get("model"), str))
        )
    )


def _codex_history_position(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    _codex_uuid(value.get("thread_id"))
    return _is_u64(value.get("end_ordinal_exclusive")) and _is_u64(value.get("end_byte_offset"))


def _codex_git(value: object) -> bool:
    # repository_url that fails sanitization becomes None, never an error.
    return isinstance(value, dict) and all(
        value.get(key) is None or isinstance(value[key], str)
        for key in ("commit_hash", "branch", "repository_url")
    )


def codex_session_meta(row: Mapping[str, Any]) -> None:
    """Refuse a ``session_meta`` line that Codex 0.161 would skip as undecodable.

    Mirrors ``decode_rollout_line`` (a string ``timestamp``) and ``SessionMetaLine``:
    required ``id``/``timestamp``/``cwd``/``originator``/``cli_version``, typed
    optionals, ``source``, ``history_mode`` (absent or legacy/paginated, never null),
    ``dynamic_tools`` (codex_dynamic_tool_count), and ``git``. serde_json also rejects
    a lone surrogate escape that Python's parser accepts, so the line must be UTF-8.
    """
    try:
        json.dumps(row, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise SnapshotError("unsupported_schema") from None
    payload = row.get("payload")
    if not isinstance(row.get("timestamp"), str) or not isinstance(payload, dict):
        raise SnapshotError("unsupported_schema")
    _codex_optional(row.get("ordinal"), _is_u64)
    _codex_uuid(payload.get("id"))
    if "session_id" in payload:
        _codex_uuid(payload["session_id"])
    for key in ("timestamp", "cwd", "originator", "cli_version"):
        if not isinstance(payload.get(key), str):
            raise SnapshotError("unsupported_schema")
    for key in ("forked_from_id", "parent_thread_id"):
        if payload.get(key) is not None:
            _codex_uuid(payload[key])
    for key in ("forked_from_ordinal_exclusive", "subagent_history_start_ordinal"):
        _codex_optional(payload.get(key), _is_u64)
    for key in (
        "creator_user_id",
        "creator_account_id",
        "thread_source",
        "agent_nickname",
        "agent_path",
        "model_provider",
        "memory_mode",
    ):
        _codex_optional(payload.get(key), _is_str)
    _codex_agent_role(payload)
    roots = payload.get("runtime_workspace_roots")
    _codex_optional(roots, lambda v: isinstance(v, list) and all(map(_is_str, v)))
    if "source" in payload:
        _codex_session_source(payload["source"])
    if "history_mode" in payload and payload["history_mode"] not in {"legacy", "paginated"}:
        raise SnapshotError("unsupported_schema")
    if payload.get("selected_capability_roots", []) != []:
        raise SnapshotError("unsupported_schema")
    _codex_optional(payload.get("base_instructions"), _codex_base_instructions)
    _codex_optional(payload.get("history_base"), _codex_history_position)
    _codex_optional(payload.get("multi_agent_version"), lambda v: v in {"disabled", "v1", "v2"})
    _codex_optional(
        payload.get("context_window"),
        lambda v: isinstance(v, dict) and isinstance(v.get("window_id"), str),
    )
    _codex_optional(payload.get("git"), _codex_git)
    if payload.get("dynamic_tools") is not None:
        codex_dynamic_tool_count(payload["dynamic_tools"])


def _codex_legacy_tool(spec: object) -> bool:
    """dynamic_tools.rs ``has_legacy_fields`` (a non-object has no ``type``)."""
    return (
        not isinstance(spec, dict)
        or "namespace" in spec
        or "exposeToContext" in spec
        or "type" not in spec
    )


def _codex_function(spec: Mapping[str, Any], *, legacy: bool) -> None:
    """``DynamicToolFunctionSpec`` / ``LegacyDynamicToolSpec``: string name and
    description, ``inputSchema`` present (any JSON), ``deferLoading`` a bool (legacy:
    also null) and, legacy only, ``namespace``/``exposeToContext`` optional."""
    defer = spec.get("deferLoading", False)
    if (
        not isinstance(spec.get("name"), str)
        or not isinstance(spec.get("description"), str)
        or "inputSchema" not in spec
        or not (isinstance(defer, bool) or (legacy and defer is None))
    ):
        raise SnapshotError("unsupported_schema")
    if legacy:
        _codex_optional(spec.get("namespace"), _is_str)
        _codex_optional(spec.get("exposeToContext"), lambda v: isinstance(v, bool))


def _codex_tool_name(namespace: object, name: str) -> None:
    if namespace in _CODEX_CLIENT_NAMESPACES:
        raise SnapshotError("unsafe_state")
    if namespace is None and name in _CODEX_RESERVED_TOOL_NAMES:
        raise SnapshotError("unsupported_schema")


def codex_dynamic_tool_count(value: object) -> int:
    """Functions a Codex ``session_meta.dynamic_tools`` value registers, strictly.

    protocol/src/dynamic_tools.rs ``deserialize_dynamic_tool_specs``: the list is all
    canonical (every entry tagged ``function``, or ``namespace`` with a string
    description and a list of ``function`` tools) or all legacy (flat functions with an
    optional ``namespace``), never mixed. Anything Codex would fail to decode is
    ``unsupported_schema``. A namespace the TUI serves itself is ``unsafe_state``; a
    default-namespace name Codex reserves after dynamic tools is ``unsupported_schema``.
    """
    if not isinstance(value, list) or not all(isinstance(spec, dict) for spec in value):
        raise SnapshotError("unsupported_schema")
    legacy = any(
        _codex_legacy_tool(spec)
        or (isinstance(spec.get("tools"), list) and any(map(_codex_legacy_tool, spec["tools"])))
        for spec in value
    )
    if legacy:
        if any("type" in spec for spec in value):
            # "dynamic tools must use either canonical or legacy format consistently"
            raise SnapshotError("unsupported_schema")
        for spec in value:
            _codex_function(spec, legacy=True)
            _codex_tool_name(spec.get("namespace"), spec["name"])
        return len(value)
    count = 0
    for spec in value:
        if spec["type"] == "function":
            _codex_function(spec, legacy=False)
            _codex_tool_name(None, spec["name"])
            count += 1
            continue
        tools = spec.get("tools")
        if (
            spec["type"] != "namespace"
            or not isinstance(spec.get("name"), str)
            or not isinstance(spec.get("description"), str)
            or not isinstance(tools, list)
        ):
            raise SnapshotError("unsupported_schema")
        if spec["name"] in _CODEX_CLIENT_NAMESPACES:
            raise SnapshotError("unsafe_state")
        if spec["name"] == "tool_search":
            raise SnapshotError("unsupported_schema")
        for tool in tools:
            if tool.get("type") != "function":
                raise SnapshotError("unsupported_schema")
            _codex_function(tool, legacy=False)
        count += len(tools)
    return count


_PARENT_UUID = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}")


def codex_parent_session(meta: Mapping[str, Any]) -> dict[str, Any] | None:
    """The parent session a Codex rollout's own ``session_meta`` names, or None.

    A sub-agent (``source`` is ``{"subagent": ...}``: a ``thread_spawn`` child, a
    ``review`` run, an ``other`` such as ``guardian``) names its parent thread in
    ``thread_spawn.parent_thread_id``, else in ``parent_thread_id`` (the telemetry
    session graph resolves Codex parents the same way, chat_network
    ``parent_id_from_payload``). Root threads (any other source) have no parent. The
    result is exactly ``models.ParentSession``'s fields; client and server compute it
    with this one function from the same bytes.
    """
    from neura.sessions.models import SUBAGENT_ROLE_PATTERN

    source = meta.get("source")
    if not isinstance(source, dict) or "subagent" not in source:
        return None
    subagent = source["subagent"]
    parent: Any = None
    role: Any = None
    depth: Any = None
    if isinstance(subagent, dict):
        spawn = subagent.get("thread_spawn")
        if isinstance(spawn, dict):
            parent, role, depth = (
                spawn.get("parent_thread_id"),
                spawn.get("agent_nickname"),
                spawn.get("depth"),
            )
        elif isinstance(subagent.get("other"), str):
            role = subagent["other"]
    elif isinstance(subagent, str):
        role = subagent
    if parent is None:
        parent = meta.get("parent_thread_id")
    if (
        not isinstance(parent, str)
        or _PARENT_UUID.fullmatch(parent) is None
        or parent == meta.get("id")
    ):
        return None
    if not isinstance(role, str) or re.fullmatch(SUBAGENT_ROLE_PATTERN, role) is None:
        role = None
    if type(depth) is not int or not 0 <= depth <= 2**31 - 1:
        depth = None
    return {"session_id": parent, "kind": "spawned_subagent", "role": role, "depth": depth}


class CodexSourceOnlyCollector:
    """Bounded count of Codex rollout state that only the source's own clients serve.

    Fed every Codex record during the streaming security pass (capture, client and
    server alike), so the provider check can bind the counts to the metadata
    (models.SourceOnlyDependencies):

    - dynamic tools: Codex restores them from the first SessionMeta whose
      ``dynamic_tools`` is set (history/src/lib.rs ``get_dynamic_tools``: ``find_map``
      over every rollout item, so a copied parent meta counts when the rollout's own
      meta has none), and counts are taken from that record only. That record is
      the one Codex picks because NativeSessionCheck admits only session_meta lines
      Codex decodes (codex_session_meta), so none is skipped ahead of it;
    - attachment entries anywhere inside a past MCP tool result (codex_mcp_result);
    - distinct MCP app resource origins in compaction checkpoints
      (``compacted.mcp_resource_origins``), keyed by call and URI.
    """

    __slots__ = ("dynamic_tools", "mcp_attachments", "_tools_found", "_origins")

    def __init__(self) -> None:
        self.dynamic_tools = 0
        self.mcp_attachments = 0
        self._tools_found = False
        self._origins: set[bytes] = set()

    def observe(self, row: dict[str, Any]) -> None:
        kind, payload = row.get("type"), row.get("payload")
        if not isinstance(payload, dict):
            return
        if kind == "session_meta":
            tools = payload.get("dynamic_tools")
            if tools is not None and not self._tools_found:
                self._tools_found = True
                self.dynamic_tools = min(
                    codex_dynamic_tool_count(tools), MAX_SOURCE_ONLY_REFERENCES
                )
        elif kind == "compacted":
            checkpoint = payload.get("mcp_resource_origins")
            if checkpoint is not None:
                self._checkpoint(checkpoint)
        located = codex_mcp_result(row)
        if located is not None:
            self._attachments(located[0].get(located[1]))

    def _checkpoint(self, checkpoint: object) -> None:
        origins = checkpoint.get("origins", []) if isinstance(checkpoint, dict) else None
        if not isinstance(origins, list):
            raise SnapshotError("unsupported_schema")
        for origin in origins:
            if not isinstance(origin, dict):
                raise SnapshotError("unsupported_schema")
            if len(self._origins) < MAX_SOURCE_ONLY_REFERENCES:
                key = json.dumps([origin.get("call_id"), origin.get("uri")], sort_keys=True)
                self._origins.add(hashlib.sha256(key.encode("utf-8", "surrogatepass")).digest())

    def _attachments(self, result: object) -> None:
        stack = [result]
        while stack:
            value = stack.pop()
            if isinstance(value, list):
                stack.extend(value)
            elif isinstance(value, dict):
                for key, item in value.items():
                    if dependency_key(key) == "attachments" and item not in (None, "", [], {}):
                        found = len(item) if isinstance(item, list) else 1
                        self.mcp_attachments = min(
                            self.mcp_attachments + found, MAX_SOURCE_ONLY_REFERENCES
                        )
                    stack.append(item)

    @property
    def counts(self) -> tuple[int, int, int]:
        """(dynamic_tools, mcp_attachments, mcp_resource_origins), each capped."""
        return self.dynamic_tools, self.mcp_attachments, len(self._origins)

    def declaration(self) -> dict[str, int] | None:
        """The metadata value capture binds, or None when nothing is source-only."""
        tools, attachments, origins = self.counts
        if not tools and not attachments and not origins:
            return None
        return {
            "dynamic_tools": tools,
            "mcp_attachments": attachments,
            "mcp_resource_origins": origins,
        }


class _FileState:
    __slots__ = ("kind", "lines", "buffer", "size", "records", "ended", "last")

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.lines = LineSplitter() if kind == "jsonl" else None
        self.buffer = bytearray()
        self.size = 0
        self.records = 0
        self.ended = False
        self.last = b""


class NativeSessionCheck:
    """Streaming security admission of one snapshot's native files.

    Construct with the snapshot metadata and its complete path list (path-level
    admission happens immediately), then for each file call ``feed(path, chunk)``
    any number of times with arbitrary chunk boundaries and ``end(path)``; finally
    ``finish()``. JSONL files are validated record by record and never held whole;
    JSON documents (metadata sidecars) are buffered up to MAX_RECORD_BYTES; Claude
    ``tool-results/*.txt`` blobs are never parsed. Subclasses add provider depth by
    overriding ``record``, ``end_file`` and ``finish``.
    """

    def __init__(
        self,
        metadata: SnapshotMetadata,
        paths: Iterable[str],
        *,
        claude_home: str | None = None,
    ) -> None:
        self.metadata = metadata
        self.sid = metadata.external_session_id
        self.paths = tuple(paths)
        self._states: dict[str, _FileState] = {}
        self._checkpoint_ids: dict[str, Any] = {}
        self._checkpoint_refs: list[tuple[Any, Any]] = []
        self._grok_prefix: str | None = None
        self._agents: dict[str, str | None] = {}
        # Every admitted Claude tool grant, summarized order-independently (see
        # models.ToolGrantCollector); the provider check binds it to the metadata.
        self.tool_grants = ToolGrantCollector() if metadata.provider == "claude" else None
        # Claude file-history/worktree paths outside the recorded cwd, counted by
        # class. The provider home comes from the declared metadata (server and
        # client) or, at capture, from the native store the session was read from;
        # the provider check binds the counts to the metadata.
        self.claude_paths: ClaudePathCollector | None = None
        if metadata.provider == "claude" and metadata.recorded_cwd is not None:
            declared = metadata.out_of_workspace_file_history
            home = claude_home if declared is None else declared.source_home
            self.claude_paths = ClaudePathCollector(metadata.recorded_cwd, home)
        # Codex dynamic tools, MCP result attachments and MCP resource origins, counted
        # the same way at capture, on the client and on the server; the provider check
        # binds the counts to the metadata.
        self.codex_sources = CodexSourceOnlyCollector() if metadata.provider == "codex" else None
        # Codex: the parent session row 0 names (codex_parent_session), or None.
        self.codex_parent: dict[str, Any] | None = None
        self._admit_paths()

    # -- path-level admission (no bytes needed) -----------------------------------
    def _admit_paths(self) -> None:
        sid = self.sid
        provider = self.metadata.provider
        primary = 0
        projects: set[str] = set()
        index = set(self.paths)
        for path in self.paths:
            if provider == "claude":
                match = _CLAUDE.fullmatch(path)
                if not match or match[2] != sid:
                    raise SnapshotError("unsafe_path")
                projects.add(match[1])
                self._agents[path] = match[3]
                if path == f"projects/{match[1]}/{sid}.jsonl":
                    primary += 1
                if (
                    path.endswith(".meta.json")
                    and path.removesuffix(".meta.json") + ".jsonl" not in index
                ):
                    raise SnapshotError("missing_dependency")
            elif provider == "codex":
                match = _CODEX.fullmatch(path)
                if not match or match[1] != sid:
                    raise SnapshotError("unsafe_path")
                primary += 1
            elif provider == "grok":
                match = _GROK.fullmatch(path)
                if not match or match[2] != sid:
                    raise SnapshotError("unsafe_path")
                if path.endswith("/summary.json"):
                    primary += 1
                    self._grok_prefix = path.rsplit("/", 1)[0]
            else:
                raise SnapshotError("unsafe_state")
        if primary != 1:
            raise SnapshotError("missing_dependency")
        if len(projects) > 1:
            # Sibling files must live under the transcript's own project and session.
            raise SnapshotError("unsafe_path")
        if self._grok_prefix is not None and (
            f"{self._grok_prefix}/updates.jsonl" not in index
            or f"{self._grok_prefix}/chat_history.jsonl" not in index
        ):
            raise SnapshotError("missing_dependency")

    @staticmethod
    def _kind(path: str) -> str:
        if path.endswith(".jsonl"):
            return "jsonl"
        if "/tool-results/" in path and path.endswith(".txt"):
            return "blob"
        return "json"

    def _state(self, path: str) -> _FileState:
        state = self._states.get(path)
        if state is None:
            if path not in self.paths:
                raise SnapshotError("integrity_mismatch")
            state = self._states[path] = _FileState(self._kind(path))
        if state.ended:
            raise SnapshotError("integrity_mismatch")
        return state

    # -- streaming ------------------------------------------------------------------
    def feed(self, path: str, chunk: bytes | bytearray | memoryview) -> None:
        state = self._state(path)
        state.size += len(chunk)
        if not chunk:
            return
        if state.kind == "blob":
            return
        if state.kind == "json":
            if len(state.buffer) + len(chunk) > MAX_RECORD_BYTES:
                raise SnapshotError("payload_too_large")
            state.buffer += chunk
            return
        state.last = bytes(chunk[-1:])
        assert state.lines is not None
        for line in state.lines.feed(chunk):
            if line.strip():
                record = parse_native_record(line, self.metadata.provider, grants=self.tool_grants)
                self.record(path, record, state.records)
                state.records += 1

    def feed_line(self, path: str, line: bytes) -> None:
        """Convenience for line-oriented adapters: ``line`` excludes its newline."""
        self.feed(path, bytes(line) + b"\n")

    def end(self, path: str) -> None:
        state = self._state(path)
        state.ended = True
        if state.kind == "jsonl":
            assert state.lines is not None
            if state.size == 0 or state.lines.partial or state.last != b"\n":
                raise SnapshotError("incomplete_snapshot")
            if state.records == 0:
                raise SnapshotError("unsupported_schema")
        elif state.kind == "json":
            value = _parse_document(state.buffer)
            state.buffer = bytearray()
            if "/tool-results/" in path:
                _claude_tool_result_value(value, self.tool_grants)
            else:
                if not isinstance(value, dict):
                    raise SnapshotError("unsupported_schema")
                _scan_native(value, provider=self.metadata.provider, grants=self.tool_grants)
            self.record(path, value, 0)
        self.end_file(path)

    def finish(self) -> None:
        if set(self._states) != set(self.paths) or not all(
            state.ended for state in self._states.values()
        ):
            raise SnapshotError("incomplete_snapshot")
        for ref, checkpoint_id in self._checkpoint_refs:
            if not isinstance(ref, str):
                raise SnapshotError("unsupported_schema")
            _portable_path(ref)
            if self._checkpoint_ids.get(f"{self._grok_prefix}/{ref}", ...) != checkpoint_id:
                raise SnapshotError("missing_dependency")

    # -- per record -----------------------------------------------------------------
    def record(self, path: str, row: Any, index: int) -> None:
        """Security admission of one parsed record (or whole JSON document)."""
        sid = self.sid
        provider = self.metadata.provider
        if provider == "claude":
            if "/tool-results/" in path:
                return
            if _CLAUDE_WORKFLOW_RECORD.fullmatch(path):
                # Scanned (feed/end); journal lines still need a safe type tag.
                if path.endswith(".jsonl"):
                    _record_type(row, _CLAUDE_UNSAFE_TYPES)
                return
            if path.endswith(".meta.json"):
                if not isinstance(row.get("agentType"), str):
                    raise SnapshotError("unsupported_schema")
                if self.claude_paths is not None:
                    self.claude_paths.observe(row)
                return
            kind = _record_type(row, _CLAUDE_UNSAFE_TYPES)
            if self.claude_paths is not None:
                self.claude_paths.observe(row)
            if row.get("sessionId", sid) != sid:
                raise SnapshotError("unsupported_schema")
            if kind in {"user", "assistant"} and not isinstance(row.get("message"), dict):
                raise SnapshotError("unsupported_schema")
            agent = self._agents[path]
            # Subagent records name their own agent; a mismatch is a spliced file.
            if agent is not None and row.get("agentId", agent) != agent:
                raise SnapshotError("unsupported_schema")
        elif provider == "codex":
            if index == 0 and (
                row.get("type") != "session_meta"
                or not isinstance(row.get("payload"), dict)
                or row["payload"].get("id") != sid
            ):
                raise SnapshotError("unsupported_schema")
            kind = _record_type(row, _CODEX_UNSAFE_TYPES)
            if not isinstance(row.get("payload"), dict):
                raise SnapshotError("unsupported_schema")
            if kind == "session_meta":
                # Every copy too: Codex skips an undecodable meta and promotes the next.
                codex_session_meta(row)
            if self.codex_sources is not None:
                self.codex_sources.observe(row)
            if index == 0:
                self.codex_parent = codex_parent_session(row["payload"])
        elif "/compaction_checkpoints/" in path:
            if (
                row.get("schema_version") != 1
                or not isinstance(row.get("compacted_history"), list)
                or row.get("checkpoint_id") != Path(path).stem
            ):
                raise SnapshotError("unsupported_schema")
            self._checkpoint_ids[path] = row["checkpoint_id"]
        elif path.endswith("summary.json"):
            if (
                not isinstance(row.get("info"), dict)
                or row["info"].get("id") != sid
                or row.get("chat_format_version") != 1
            ):
                raise SnapshotError("unsupported_schema")
        elif path.endswith("updates.jsonl"):
            if row.get("method") not in {"session/update", "_x.ai/session/update"}:
                raise SnapshotError("unsupported_schema")
            params = row.get("params")
            if not isinstance(params, dict) or params.get("sessionId") != sid:
                raise SnapshotError("unsupported_schema")
            update = params.get("update")
            if not isinstance(update, dict) or update.get("sessionUpdate") not in _GROK_UPDATES:
                raise SnapshotError("unsupported_schema")
            if update["sessionUpdate"] == "compaction_checkpoint":
                self._checkpoint_refs.append(
                    (update.get("checkpoint_file"), update.get("checkpoint_id"))
                )
        elif path.endswith("chat_history.jsonl") and row.get("type") not in {
            "system",
            "user",
            "assistant",
            "backend_tool_call",
            "tool_result",
            "reasoning",
        }:
            raise SnapshotError("unsupported_schema")

    def end_file(self, path: str) -> None:
        """Per-file hook after every record of ``path`` was admitted."""


CheckFactory = Callable[[SnapshotMetadata, tuple[str, ...]], NativeSessionCheck]


def _check_files(
    value: SnapshotMetadata,
    refs: Iterator[tuple[str, str, int]],
    files: Mapping[str, bytes],
    checker: CheckFactory | None = None,
) -> None:
    """Shared bounds/integrity/schema admission for the inline and object transports.

    One streaming pass per file hashes it and feeds the per-record validator, so
    memory is bounded by CHUNK_BYTES plus the largest single record, never a file.
    """
    listed: list[tuple[str, str, int]] = []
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
        listed.append((path, sha256, declared))
    if not seen:
        raise SnapshotError("incomplete_snapshot")
    if set(files) != seen:
        raise SnapshotError("integrity_mismatch")
    check = (checker or NativeSessionCheck)(value, tuple(seen))
    if not isinstance(check, NativeSessionCheck):
        # A deeper checker extends security admission; it can never replace it.
        raise SnapshotError("invalid_snapshot")
    for path, sha256, declared in listed:
        digest = hashlib.sha256()
        size = 0
        for chunk in iter_chunks(files, path):
            size += len(chunk)
            if size > declared:
                raise SnapshotError("integrity_mismatch")
            digest.update(chunk)
            check.feed(path, chunk)
        if size != declared or digest.hexdigest() != sha256:
            raise SnapshotError("integrity_mismatch")
        check.end(path)
    check.finish()


def _check_metadata(value: SnapshotMetadata) -> None:
    if not value.complete:
        raise SnapshotError("incomplete_snapshot")
    # permission_mode is the recorded Claude mode shown to recipients, pattern-checked
    # by the model and bound to the transcript by the provider check (as is
    # tool_grants, whose normalized entries the model grammar already bounds).
    _scan_native(value.model_dump(mode="json", exclude={"permission_mode"}))
    if value.git:
        validate_git_binding(value.git)
    if value.workspace is not None:
        validate_recorded_cwd(value.workspace.source_cwd)


def validate_snapshot(
    snapshot: SessionSnapshot | Mapping[str, Any], *, checker: CheckFactory | None = None
) -> SessionSnapshot:
    """Mandatory client AND server boundary. Returns the unchanged, frozen wire object.

    ``checker`` swaps in a deeper per-record validator (providers.ProviderSessionCheck)
    so security and provider admission share one streaming pass.
    """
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
        _check_files(value, iter(refs), files, checker)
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
    manifest: SnapshotManifest | Mapping[str, Any],
    files: Mapping[str, bytes],
    *,
    checker: CheckFactory | None = None,
) -> SnapshotManifest:
    """Full content admission of a version-two snapshot against (lazy) native files.

    Files are streamed (DiskFiles.chunks), never loaded whole. ``checker`` as in
    validate_snapshot.
    """
    value = validate_manifest_shape(manifest)
    if value.provider == "devin":
        if len(files):
            raise SnapshotError("unsafe_state")
        return value
    try:
        refs = iter((ref.path, ref.sha256, ref.size_bytes) for ref in value.artifacts)
        _check_files(value, refs, files, checker)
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

    def chunks(self, path: str) -> Iterator[bytes]:
        """Stream one file in CHUNK_BYTES without holding it whole."""
        descriptor = os.open(self.path_of(path), os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as stream:
            size = 0
            while chunk := stream.read(CHUNK_BYTES):
                size += len(chunk)
                if size > MAX_ARTIFACT_BYTES:
                    raise SnapshotError("payload_too_large")
                yield chunk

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


def require_encryption_key(key: str) -> None:
    """Raise ``encryption_unavailable`` unless ``key`` is a usable root key (readiness)."""
    _cipher(key)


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
            if "/tool-results/" in path and _CLAUDE.fullmatch(path):
                _claude_tool_result(path, data)
            else:
                provider = "claude" if _CLAUDE.fullmatch(path) else None
                provider = provider or ("codex" if _CODEX.fullmatch(path) else "grok")
                _json(data, path.endswith(".jsonl"), provider)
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
