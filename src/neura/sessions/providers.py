"""Prepare native history; never launch or impersonate the source account.

Admission is structural, not version-pinned: any recorded provider version whose
records pass schema validation is accepted and kept as provenance. Claude sessions
carry their subagent transcripts and externalized tool results; Codex and Grok remain
root, self-contained histories. The recipient's installed CLI must meet a per-provider
floor and be at least the source's major.minor. This is conversation portability,
not VM/execution-state restoration.

References: Claude Code CLI --resume/--fork-session and Agent SDK sessions.py;
OpenAI codex rust-v0.161.0 rollout/protocol and tui/session_resume; xai grok-build
1.0.45 session/storage/jsonl and pager/app/session_startup; docs.devin.ai CLI.
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import stat
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid4

from neura.sessions.models import (
    CODEX_LAUNCHER,
    CODEX_RECIPIENT_POLICY,
    INTERRUPTED_TOOL_CALLS_LABEL,
    LEGACY_PERMISSION_MODES,
    SUBAGENT_LABEL,
    LaunchPlan,
    SessionSnapshot,
    SnapshotManifest,
    SnapshotMetadata,
    codex_launcher_path,
    interrupted_tool_calls_gap,
)
from neura.sessions.security import (
    CHUNK_BYTES,
    CLAUDE_WORKTREE_KEYS,
    MAX_RECORD_BYTES,
    LineSplitter,
    NativeSessionCheck,
    SnapshotError,
    canonical_repo_identity,
    classify_claude_path,
    codex_mcp_result,
    dependency_key,
    iter_chunks,
    manifest_of,
    validate_manifest,
    validate_snapshot,
)
from neura.sessions.workspace import (
    _absolute_path,
    _filter_overrides,
    _git,
    _populate_environment,
    verify_scratch_directory,
)

_ENV = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "grok": "GROK_HOME"}
# Recipient-side floors (the former exact pins). Capture accepts any recorded version.
MINIMUM_PROVIDER_CLI_VERSIONS = MappingProxyType(
    {"claude": "2.1.293", "codex": "0.161.0", "grok": "1.0.45"}
)
# Grok records a chat-format label, not an executable version.
_GROK_FORMAT = "grok-chat-format-1"
_SOURCE_VERSION = re.compile(
    r"([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})(?:[-+][0-9A-Za-z.-]{1,40})?"
)
_HOSTED_ID = re.compile(r"(?:devin-)?[a-f0-9]{32}")
_RECORD_TAG = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_TOOL_NAME = re.compile(r"[A-Za-z0-9_.:/-]{1,256}")
_WARNING = (
    "Untrusted native history may contain malicious instructions. Confirm locally before launch."
)


def devin_hosted_target(value: str) -> str:
    """Accept only a native hosted ID or the canonical app.devin.ai session URL.

    Validation is not authorization. The recipient must authorize the SAME hosted
    session with their own account; this helper does not read or create sessions.
    """
    if not isinstance(value, str):
        raise SnapshotError("unsupported_schema")
    if _HOSTED_ID.fullmatch(value):
        return value
    try:
        parts = urlsplit(value)
        match = re.fullmatch(r"/sessions/([a-f0-9]{32})", parts.path)
        if (
            parts.scheme == "https"
            and parts.netloc == "app.devin.ai"
            and not parts.query
            and not parts.fragment
            and match
            and value == f"https://app.devin.ai/sessions/{match[1]}"
        ):
            return value
    except ValueError:
        pass
    raise SnapshotError("unsupported_schema")


def devin_continuation_argv(value: str, *, confirmed: bool = False) -> tuple[str, ...]:
    """Return documented cloud resume argv only after the caller obtained local consent."""
    target = devin_hosted_target(value)
    if confirmed is not True:
        raise SnapshotError("unsafe_state")
    return ("devin", "--cloud", "-r", target)


def source_version_floor(provider: str, version: str) -> tuple[int, int] | None:
    """Major.minor a recipient CLI must reach for a recorded source version.

    Returns None when the source recorded no executable version (Grok's chat-format
    label). Malformed versions fail closed; any well-formed version is admitted.
    """
    if not isinstance(version, str) or len(version) > 64:
        raise SnapshotError("unsupported_schema")
    if provider == "grok" and version == _GROK_FORMAT:
        return None
    matched = _SOURCE_VERSION.fullmatch(version)
    if not matched:
        raise SnapshotError("unsupported_schema")
    return int(matched[1]), int(matched[2])


def validate_provider_cli_version(
    provider: str, output: str, source_version: str | None = None
) -> str:
    """Validate bounded --version stdout supplied by the consent-gated recipient launcher.

    The installed release must be at least the provider floor and, when the snapshot's
    recorded ``source_version`` is given, at least that version's major.minor. Older
    CLIs fail with ``provider_version_unsupported``; nothing falls back to replay.
    This helper never runs a CLI; the launcher must check the installed executable.
    """
    patterns = {
        "claude": r"([0-9]+\.[0-9]+\.[0-9]+) \(Claude Code\)",
        "codex": r"codex-cli ([0-9]+\.[0-9]+\.[0-9]+)",
        "grok": r"grok ([0-9]+\.[0-9]+\.[0-9]+)(?: \([0-9a-f]{7,40}\))?(?: \[stable\])?",
    }
    if (
        not isinstance(provider, str)
        or provider not in patterns
        or not isinstance(output, str)
        or len(output) > 128
    ):
        raise SnapshotError("unsupported_schema")
    matched = re.fullmatch(patterns[provider], output.strip())
    if not matched:
        raise SnapshotError("unsupported_schema")
    installed = tuple(int(part) for part in matched[1].split("."))
    floor = tuple(int(part) for part in MINIMUM_PROVIDER_CLI_VERSIONS[provider].split("."))
    if installed < floor:
        raise SnapshotError("provider_version_unsupported")
    if source_version is not None:
        required = source_version_floor(provider, source_version)
        if required is not None and installed[:2] < required:
            raise SnapshotError("provider_version_unsupported")
    return matched[1]


def _uuid(value: object) -> str:
    if not isinstance(value, str):
        raise SnapshotError("unsupported_schema")
    try:
        if str(UUID(value)) != value:
            raise ValueError
    except ValueError:
        raise SnapshotError("unsupported_schema") from None
    return value


def _timestamp(value: object) -> None:
    if not isinstance(value, str):
        raise SnapshotError("unsupported_schema")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise SnapshotError("unsupported_schema") from None
    if parsed.tzinfo is None:
        raise SnapshotError("unsupported_schema")


def _text_blocks(value: object, kinds: set[str]) -> None:
    if not isinstance(value, list) or not value:
        raise SnapshotError("unsupported_schema")
    for block in value:
        if (
            not isinstance(block, dict)
            or block.get("type") not in kinds
            or not isinstance(block.get("text"), str)
        ):
            raise SnapshotError("unsupported_schema")


# Codex keys that are settings or identity, not references to files outside the rollout
# (openai/codex rust-v0.161.0): subagent children copy their inherited parent records
# into their own rollout (rollout/src/ordinal.rs), world_state ``subagents`` describes
# the environment, and policy/collaboration settings are overridden at launch.
_CODEX_NOT_DEPENDENCIES = frozenset(
    {
        "subagents",
        "agentpath",
        "parentthreadid",
        "runtimeworkspaceroots",
        "collaborationmode",
        "permissionprofile",
        "activepermissionprofile",
        "filesystemsandboxpolicy",
    }
)
_INLINE_IMAGE = re.compile(r"data:image/[a-z0-9.+-]{1,32};base64,")


def _no_dependencies(value: object, provider: str | None = None) -> None:
    """Reject structural file/agent references, not arbitrary path mentions in user text."""
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = dependency_key(key)
            if provider == "codex" and (
                normalized in _CODEX_NOT_DEPENDENCIES
                or (
                    normalized == "imageurl"
                    and isinstance(item, str)
                    and _INLINE_IMAGE.match(item) is not None
                )
            ):
                # Settings/identity or an inline image: nothing outside the rollout.
                _no_dependencies(item, provider)
                continue
            if normalized in {
                "historybase",
                "rolloutpath",
                "checkpointfile",
                "compactionsegments",
                "attachedfiles",
                "attachments",
                "imageurl",
                "audiourl",
                "fileid",
                "subagents",
                "agentpath",
                "parentthreadid",
                "dynamictools",
                "runtimeworkspaceroots",
                "capabilityroots",
                "workspacepath",
                "worktreepath",
                "promptdisplaycwd",
                "pendingcwdswitchreminder",
                "previouscwd",
                "lastcompactioncheckpoint",
                "mcpresourceorigins",
                "agentname",
                "agentprofile",
                "permissionprofile",
                "activepermissionprofile",
                "filesystemsandboxpolicy",
                "executionpolicy",
                "collaborationmode",
            } and item not in (None, "", [], {}):
                raise SnapshotError("missing_dependency")
            _no_dependencies(item, provider)
    elif isinstance(value, list):
        for item in value:
            _no_dependencies(item, provider)
    elif (
        isinstance(value, str)
        and provider != "codex"
        and ("<persisted-output>" in value or re.search(r"tool-results/[A-Za-z0-9_-]+\.txt", value))
    ):
        # Externalized-output markers only mean something to providers that persist
        # tool output beside the transcript; in Codex they are ordinary quoted text.
        raise SnapshotError("missing_dependency")


# Codex record keys that name state only the source's own clients served (founder
# decision, 2026-10-12): carried as history and counted into
# metadata.source_only_dependencies instead of rejecting the session (see
# security.CodexSourceOnlyCollector). ``dynamic_tools`` is opaque tool definitions
# (names, descriptions, JSON input schemas whose property names are arbitrary), so it
# is not walked; resource origins are provenance records and still are.
_CODEX_SOURCE_ONLY = {"session_meta": "dynamic_tools", "compacted": "mcp_resource_origins"}


def _agent_message_content(content: object) -> bool:
    """A non-empty list of well-formed ``AgentMessageInputContent`` blocks."""
    if not isinstance(content, list) or not content:
        return False
    for block in content:
        if not isinstance(block, dict):
            return False
        kind = block.get("type")
        if kind == "input_text":
            if not isinstance(block.get("text"), str) or not block["text"]:
                return False
        elif kind == "encrypted_content":
            if not isinstance(block.get("encrypted_content"), str):
                return False
        else:
            return False
    return True


def _codex_no_dependencies(row: dict[str, Any]) -> None:
    """_no_dependencies for one Codex record, minus the source-only state it may carry.

    A past MCP tool result (security.codex_mcp_result) is not walked either: it is the
    MCP server's own output (``CallToolResult``: content, structuredContent, _meta as
    opaque JSON), which Codex only displays or serializes into the model's history and
    never follows (openai/codex rust-v0.161.0 protocol/src/models.rs
    ``as_function_call_output_payload``). Its keys name the server's objects (an email's
    ``attachments``, a drive ``file_id``), not files beside the rollout. The security
    scan still covers it, and its ``attachments`` entries are counted for the label.
    """
    payload = dict(row["payload"])
    view = {**row, "payload": payload}
    exempt = _CODEX_SOURCE_ONLY.get(row["type"])
    carried = payload.pop(exempt, None) if exempt is not None else None
    located = codex_mcp_result(row)
    if located is not None:
        owner, key = located
        if owner is row["payload"]:
            payload.pop(key, None)
        else:
            payload["item"] = {name: item for name, item in owner.items() if name != key}
    _no_dependencies(view, "codex")
    if exempt == "mcp_resource_origins":
        _no_dependencies(carried, "codex")


# Claude mode and permission-mode records are carried as recorded (founder decision,
# 2026-10-10): any well-formed token. When the main transcript records any mode beyond
# default/plan, its newest mode is bound into the snapshot metadata so every surface
# can show it before launch.
_CLAUDE_MODE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")


_CLAUDE_SIBLING = re.compile(
    r"(?:subagents/(?:workflows/wf_[A-Za-z0-9_-]+/)?agent-([A-Za-z0-9_-]+)\.(jsonl|meta\.json)"
    r"|tool-results/[A-Za-z0-9_-]+\.(?:txt|json)"
    r"|subagents/workflows/wf_[A-Za-z0-9_-]+/journal\.jsonl|workflows/wf_[A-Za-z0-9_-]+\.json)"
)


def _claude_block(block: object, role: str) -> None:
    """Structural content-block check; recorded tool calls are history, never executed."""
    if not isinstance(block, dict) or not isinstance(block.get("type"), str):
        raise SnapshotError("unsupported_schema")
    kind = block["type"]
    if kind == "text":
        if not isinstance(block.get("text"), str):
            raise SnapshotError("unsupported_schema")
    elif kind == "tool_use":
        call = block.get("id")
        if (
            role != "assistant"
            or not isinstance(call, str)
            or not call
            or not isinstance(block.get("name"), str)
            or not isinstance(block.get("input"), dict)
        ):
            raise SnapshotError("unsupported_schema")
    elif kind == "tool_result":
        if role != "user" or not isinstance(block.get("tool_use_id"), str):
            raise SnapshotError("unsupported_schema")
        result = block.get("content")
        if isinstance(result, list):
            for item in result:
                _claude_block(item, "tool_result")
        elif result is not None and not isinstance(result, str):
            raise SnapshotError("unsupported_schema")
    elif kind == "thinking" and (role != "assistant" or not isinstance(block.get("thinking"), str)):
        raise SnapshotError("unsupported_schema")
    source = block.get("source")
    if isinstance(source, dict) and source.get("type") not in (None, "base64", "text"):
        # Only inline media travels; URL/file references point outside the snapshot.
        raise SnapshotError("missing_dependency")


class _ClaudeTranscript:
    """Running state of one Claude transcript (main or subagent) during streaming."""

    __slots__ = (
        "agent",
        "cwds",
        "versions",
        "users",
        "assistants",
        "uuids",
        "parents",
        "permission_mode",
        "unusual_mode",
    )

    def __init__(self, agent: str | None) -> None:
        self.agent = agent
        self.permission_mode: str | None = None
        self.unusual_mode = False
        self.cwds: list[str] = []
        self.versions: set[str] = set()
        self.users = 0
        self.assistants = 0
        # Lineage is only resolved inside the main transcript (see _claude_row).
        self.uuids: set[str] = set()
        self.parents: set[str] = set()


class ProviderSessionCheck(NativeSessionCheck):
    """Streaming deep provider validation layered on security admission.

    Same protocol as NativeSessionCheck: construct with metadata and the full path
    list, ``feed(path, chunk)``/``end(path)`` per file (any chunking; JSONL files are
    validated record by record and never held whole), then ``finish()``. ``record``
    is the per-record entry point a line-oriented adapter can drive directly.

    Claude: the main transcript plus <sid>/subagents/ and <sid>/tool-results/; every
    subagent transcript gets the main transcript's per-record checks. Codex and Grok
    stay single, self-contained histories. Unknown record types are carried once
    security scanned them; known-dangerous ones fail closed.
    """

    def __init__(
        self,
        metadata: SnapshotMetadata,
        paths: Iterable[str],
        *,
        claude_home: str | None = None,
    ) -> None:
        super().__init__(metadata, paths, claude_home=claude_home)
        self._claude: dict[str, _ClaudeTranscript] = {}
        self._main: str | None = None
        self._pending: set[str] = set()
        self._calls: set[str] = set()
        self._messages = 0
        self._codex_paginated = False
        self._codex_prefix: int | None = None
        self._codex_ordinal: int | None = None
        self._grok_summary: dict[str, Any] | None = None
        self._grok_counts = {"updates": 0, "chat": 0, "user": 0, "assistant": 0}
        self._guard(self._admit_provider)

    @staticmethod
    def _guard(function: Callable[..., None], *args: Any) -> None:
        try:
            function(*args)
        except SnapshotError:
            raise
        except (KeyError, TypeError, ValueError, AttributeError, IndexError, RecursionError):
            raise SnapshotError("unsupported_schema") from None

    def record(self, path: str, row: Any, index: int) -> None:
        super().record(path, row, index)
        self._guard(self._provider_record, path, row, index)

    def end_file(self, path: str) -> None:
        super().end_file(path)
        self._guard(self._provider_end_file, path)

    def finish(self) -> None:
        super().finish()
        self._guard(self._provider_finish)

    @property
    def interrupted_tool_calls(self) -> int:
        """Codex tool calls whose result the rollout never recorded (0 otherwise)."""
        return len(self._pending) if self.metadata.provider == "codex" else 0

    # -- admission of the path set -------------------------------------------------
    def _admit_provider(self) -> None:
        value = self.metadata
        # Any well-formed recorded version is admitted as provenance; compatibility
        # is enforced against the recipient's installed CLI at launch.
        source_version_floor(value.provider, value.provider_version)
        _uuid(self.sid)
        # A Git binding, or an explicit no-repository workspace; both record the cwd.
        if value.recorded_cwd is None:
            raise SnapshotError("invalid_snapshot")
        if value.provider == "claude":
            mains = [
                path
                for path in self.paths
                if path.count("/") == 2 and path.endswith(f"/{self.sid}.jsonl")
            ]
            if len(mains) != 1:
                raise SnapshotError("missing_dependency")
            self._main = mains[0]
            tree = self._main.removesuffix(".jsonl") + "/"
            self._claude[self._main] = _ClaudeTranscript(None)
            for path in self.paths:
                if path == self._main:
                    continue
                sibling = (
                    _CLAUDE_SIBLING.fullmatch(path[len(tree) :]) if path.startswith(tree) else None
                )
                if not sibling:
                    raise SnapshotError("unsafe_path")
                if sibling[2] == "jsonl":
                    self._claude[path] = _ClaudeTranscript(sibling[1])
        elif value.provider == "codex":
            if len(self.paths) != 1:
                raise SnapshotError("unsupported_schema")
        else:
            prefix = self._grok_prefix
            if set(self.paths) != {
                f"{prefix}/{name}"
                for name in ("summary.json", "updates.jsonl", "chat_history.jsonl")
            }:
                raise SnapshotError("unsupported_schema")
            if str(prefix).split("/")[1] != quote(value.recorded_cwd, safe="-_.~"):
                raise SnapshotError("unsupported_schema")

    # -- per record --------------------------------------------------------------------
    def _provider_record(self, path: str, row: dict[str, Any], index: int) -> None:
        provider = self.metadata.provider
        if provider == "claude":
            transcript = self._claude.get(path)
            if transcript is not None:
                self._claude_row(transcript, row)
        elif provider == "codex":
            self._codex_row(row, index)
        elif path.endswith("/summary.json"):
            self._grok_summary_doc(row)
        elif path.endswith("/updates.jsonl"):
            self._grok_update(row)
        else:
            self._grok_chat(row)

    def _claude_row(self, transcript: _ClaudeTranscript, row: dict[str, Any]) -> None:
        """Per-record validation shared by the main and every subagent transcript.

        Unknown metadata record types are carried (security scanned them);
        conversation records keep strict structural checks. Claude transcripts are
        not one linear chain (sidechains, retries, compaction), so lineage is checked
        for presence, not order: resume walks parentUuid from the leaf, so every main
        transcript parent must exist in the file. Subagent transcripts may start from
        a parent context outside their file, and compaction's logicalParentUuid may
        point at records the compaction already dropped.
        """
        sid, agent = self.sid, transcript.agent
        kind = row["type"]
        if row.get("sessionId", sid) != sid:
            raise SnapshotError("unsupported_schema")
        if kind == "mode" and not (
            isinstance(row.get("mode"), str) and _CLAUDE_MODE.fullmatch(row["mode"])
        ):
            raise SnapshotError("unsupported_schema")
        mode = row.get("permissionMode")
        if mode is not None:
            if not isinstance(mode, str) or not _CLAUDE_MODE.fullmatch(mode):
                raise SnapshotError("unsupported_schema")
            transcript.permission_mode = mode
            transcript.unusual_mode = transcript.unusual_mode or mode not in LEGACY_PERMISSION_MODES
        for key in ("uuid", "parentUuid", "logicalParentUuid"):
            if row.get(key) is not None:
                _uuid(row[key])
        if agent is None:
            if row.get("uuid") is not None:
                transcript.uuids.add(row["uuid"])
            if row.get("parentUuid") is not None:
                transcript.parents.add(row["parentUuid"])
        if "timestamp" in row:
            _timestamp(row["timestamp"])
        version = row.get("version")
        if version is not None:
            source_version_floor("claude", version)
            transcript.versions.add(version)
        cwd = row.get("cwd")
        if cwd is not None:
            if not isinstance(cwd, str) or not cwd.startswith("/"):
                raise SnapshotError("unsupported_schema")
            if cwd not in transcript.cwds:
                transcript.cwds.append(cwd)
        if agent is None:
            if row.get("agentId") is not None:
                raise SnapshotError("unsupported_schema")
        elif row.get("agentId", agent) != agent:
            raise SnapshotError("unsupported_schema")
        if kind not in {"user", "assistant"}:
            return
        _timestamp(row.get("timestamp"))
        # Sidechain conversation records live in subagent transcripts, and only there.
        if (row.get("isSidechain") is True) != (agent is not None):
            raise SnapshotError("unsupported_schema")
        message = row.get("message")
        if not isinstance(message, dict) or message.get("role") != kind:
            raise SnapshotError("unsupported_schema")
        content = message.get("content")
        if isinstance(content, str):
            if kind != "user":
                raise SnapshotError("unsupported_schema")
        elif isinstance(content, list):
            for block in content:
                _claude_block(block, kind)
        else:
            raise SnapshotError("unsupported_schema")
        if kind == "user":
            transcript.users += 1
        else:
            transcript.assistants += 1

    def _codex_row(self, row: dict[str, Any], index: int) -> None:
        """One Codex rollout record (openai/codex rust-v0.161.0 RolloutItem shapes).

        Conversation and tool records keep structural checks and call pairing.
        Source-policy records (turn_context, thread_settings_applied, world_state) and
        newer record kinds are carried unchanged: security scanned them, and the fork
        argv overrides any policy Codex would restore from them. Paginated history is
        the same single JSONL with per-record ordinals; a ``history_base`` (an ancestor
        rollout in another file) is a real dependency and stays rejected.
        """
        snapshot = self.metadata
        kind, payload = row["type"], row["payload"]
        ordinal = row.get("ordinal")
        if ordinal is not None and (type(ordinal) is not int or not 0 <= ordinal < 1 << 64):
            raise SnapshotError("unsupported_schema")
        if self._codex_paginated and ordinal is None:
            raise SnapshotError("unsupported_schema")
        self._codex_ordinal = ordinal
        if kind == "session_meta" and payload.get("history_base") not in (None, "", [], {}):
            # The rollout's earlier history is another rollout file's prefix
            # (thread-store paginated forks): restoring without it would silently
            # truncate the conversation, so it stays a hard refusal. Refused in every
            # session_meta, not only row 0: Codex skips a meta it cannot decode and
            # treats the next decodable one as the rollout's own (rollout/src/
            # recorder.rs load_rollout_items, list.rs read_session_meta_line). The
            # security pass admits only decodable metas (security.codex_session_meta),
            # so row 0 is canonical and a copy's history_base is unreachable; refusing
            # it anyway keeps that a single-check guarantee.
            raise SnapshotError("external_history")
        if kind == "session_meta" and index != 0:
            # Copied from fork or inherited subagent history; row 0 stays the
            # rollout's own meta (see above). A copy's dynamic_tools can still be
            # restored (find_map over every meta) and is counted by the security pass.
            _uuid(payload.get("id"))
            return
        _codex_no_dependencies(row)
        _timestamp(row.get("timestamp"))
        if index == 0:
            meta = payload
            _timestamp(meta.get("timestamp"))
            source = meta.get("source")
            start = meta.get("subagent_history_start_ordinal")
            if (
                meta.get("cli_version") != snapshot.provider_version
                or meta.get("cwd") != snapshot.recorded_cwd
                or not isinstance(source, str | dict)
                or not isinstance(meta.get("timestamp"), str)
                or not isinstance(meta.get("originator"), str)
                or meta.get("history_mode") not in (None, "legacy", "paginated")
                or (start is not None and (type(start) is not int or start < 0))
            ):
                raise SnapshotError("unsupported_schema")
            if meta.get("session_id") is not None:
                # The root thread's ID; it differs from ``id`` for subagent threads.
                _uuid(meta["session_id"])
            self._codex_paginated = meta.get("history_mode") == "paginated"
            self._codex_prefix = start
        if self._codex_paginated and ordinal is None:
            raise SnapshotError("unsupported_schema")
        if kind == "session_meta":
            if payload.get("forked_from_id") is not None:
                _uuid(payload["forked_from_id"])
            return
        if kind == "response_item":
            self._codex_item(payload)
        elif kind == "event_msg":
            event = payload.get("type")
            if not isinstance(event, str) or not _RECORD_TAG.fullmatch(event):
                raise SnapshotError("unsupported_schema")
            if event in {"user_message", "agent_message"} and not isinstance(
                payload.get("message"), str
            ):
                raise SnapshotError("unsupported_schema")
            if payload.get("images") or payload.get("local_images"):
                # Attached images are recorded as paths on the source machine.
                raise SnapshotError("missing_dependency")
            if event == "thread_settings_applied" and not isinstance(
                payload.get("thread_settings"), dict
            ):
                raise SnapshotError("unsupported_schema")
        elif kind == "turn_context" and (
            not isinstance(payload.get("cwd"), str) or not payload["cwd"].startswith("/")
        ):
            raise SnapshotError("unsupported_schema")
        # Any other record type (world_state, compacted, token_usage_record, ...) is
        # carried unchanged: security admitted its tag and scanned it, and
        # _no_dependencies checked it above.

    def _codex_item(self, payload: dict[str, Any]) -> None:
        item = payload.get("type")
        if not isinstance(item, str) or not _RECORD_TAG.fullmatch(item):
            raise SnapshotError("unsupported_schema")
        if item == "message":
            if payload.get("role") not in {"user", "assistant", "system", "developer"}:
                raise SnapshotError("unsupported_schema")
            content = payload.get("content")
            if not isinstance(content, list) or not content:
                raise SnapshotError("unsupported_schema")
            for block in content:
                if not isinstance(block, dict) or not isinstance(block.get("type"), str):
                    raise SnapshotError("unsupported_schema")
                if block["type"] in {"input_text", "output_text"} and not isinstance(
                    block.get("text"), str
                ):
                    raise SnapshotError("unsupported_schema")
            self._messages += 1
        elif item == "agent_message":
            # Inter-agent communication: a sub-agent's task from its parent, a child's
            # result to its parent (openai/codex rust-v0.161.0 protocol/src/models.rs
            # ResponseItem::AgentMessage {author, recipient, content}). It is an API
            # message the model sees on resume (core/src/context_manager/history.rs
            # is_api_message), so for a sub-agent thread it is conversation: its task
            # arrives this way, not as a user message. Counted only for a rollout that
            # names a parent, and only when well formed (AgentMessageInputContent:
            # input_text with its text, or encrypted_content); otherwise carried as
            # before (scanned), never refused, so stored snapshots keep their verdict.
            if self.codex_parent is not None and _agent_message_content(payload.get("content")):
                self._messages += 1
        elif item == "local_shell_call":
            # Its output arrives as a function_call_output with the same call_id.
            call = payload.get("call_id")
            if call is not None:
                if not isinstance(call, str) or not call or call in self._calls:
                    raise SnapshotError("unsupported_schema")
                self._calls.add(call)
                self._pending.add(call)
        elif item in {"function_call", "custom_tool_call"}:
            call = payload.get("call_id")
            body = payload.get("arguments" if item == "function_call" else "input")
            if (
                not isinstance(call, str)
                or not call
                or call in self._calls
                or not isinstance(payload.get("name"), str)
                or not _TOOL_NAME.fullmatch(payload["name"])
                or not isinstance(body, str)
            ):
                raise SnapshotError("unsupported_schema")
            # Arguments are recorded history, not commands executed by this adapter.
            self._calls.add(call)
            self._pending.add(call)
        elif item in {"function_call_output", "custom_tool_call_output"}:
            call = payload.get("call_id")
            if not isinstance(call, str) or call not in self._pending:
                raise SnapshotError("incomplete_snapshot")
            output = payload.get("output")
            if isinstance(output, list):
                if any(
                    not isinstance(part, dict) or not isinstance(part.get("type"), str)
                    for part in output
                ):
                    raise SnapshotError("unsupported_schema")
            elif not isinstance(output, str):
                raise SnapshotError("unsupported_schema")
            self._pending.remove(call)
        elif item == "reasoning":
            if not isinstance(payload.get("summary"), list):
                raise SnapshotError("unsupported_schema")
            if payload["summary"]:
                _text_blocks(payload["summary"], {"summary_text"})
            if payload.get("content"):
                _text_blocks(payload["content"], {"reasoning_text"})
            if payload.get("encrypted_content") is not None and not isinstance(
                payload["encrypted_content"], str
            ):
                raise SnapshotError("unsupported_schema")
        # Newer item kinds (agent_message, compaction, tool_search_call/output,
        # web_search_call, ...) are carried after the structural scan.

    def _grok_summary_doc(self, summary: dict[str, Any]) -> None:
        cwd = self.metadata.recorded_cwd
        if summary["info"].get("cwd") != cwd:
            raise SnapshotError("unsupported_schema")
        if summary.get("parent_session_id") or summary.get("session_kind") not in (None, "new"):
            raise SnapshotError("unsupported_schema")
        if (
            not isinstance(summary.get("session_summary"), str)
            or not isinstance(summary.get("current_model_id"), str)
            or not isinstance(summary.get("created_at"), str)
            or not isinstance(summary.get("updated_at"), str)
            or summary.get("cwd_generation", 0) != 0
            or summary.get("cwd_switch_bookkeeping_generation", 0) != 0
        ):
            raise SnapshotError("unsupported_schema")
        _no_dependencies(summary)
        _timestamp(summary.get("created_at"))
        _timestamp(summary.get("updated_at"))
        self._grok_summary = {
            "num_chat_messages": summary.get("num_chat_messages"),
            "num_messages": summary.get("num_messages"),
        }

    def _grok_update(self, row: dict[str, Any]) -> None:
        _no_dependencies(row)
        update = row["params"]["update"]
        if update.get("sessionUpdate") not in {"user_message_chunk", "agent_message_chunk"}:
            raise SnapshotError("unsupported_schema")
        content = update.get("content")
        if (
            not isinstance(content, dict)
            or content.get("type") != "text"
            or not isinstance(content.get("text"), str)
        ):
            raise SnapshotError("unsupported_schema")
        self._grok_counts["updates"] += 1

    def _grok_chat(self, row: dict[str, Any]) -> None:
        _no_dependencies(row)
        if row["type"] == "user":
            _text_blocks(row.get("content"), {"text"})
        elif row["type"] in {"system", "assistant"}:
            if not isinstance(row.get("content"), str) or row.get("tool_calls"):
                raise SnapshotError("unsupported_schema")
        else:
            raise SnapshotError("unsupported_schema")
        self._grok_counts["chat"] += 1
        if row["type"] in {"user", "assistant"}:
            self._grok_counts[row["type"]] += 1

    # -- per file / whole session --------------------------------------------------
    def _provider_end_file(self, path: str) -> None:
        transcript = self._claude.get(path)
        if transcript is not None and transcript.agent is None:
            if transcript.parents - transcript.uuids:
                raise SnapshotError("incomplete_snapshot")
            if not transcript.users or not transcript.assistants:
                raise SnapshotError("incomplete_snapshot")

    def _provider_finish(self) -> None:
        provider = self.metadata.provider
        if provider == "claude":
            main = self._claude[str(self._main)]
            # Capture binds the session's launch directory (first recorded cwd) and
            # the newest recorded CLI version; both must be what the transcript says.
            if not main.cwds or main.cwds[0] != self.metadata.recorded_cwd:
                raise SnapshotError("unsupported_schema")
            # Any mode beyond default/plan anywhere in the main transcript must be
            # declared, and the declared mode must be the newest one recorded.
            bound = self.metadata.permission_mode
            if bound is None:
                if main.unusual_mode:
                    raise SnapshotError("unsafe_state")
            elif bound != main.permission_mode:
                raise SnapshotError("unsupported_schema")
            # Every admitted skill/command tool grant, in any carried file, must be
            # declared, and the declared summary must be exactly the recomputed one.
            assert self.tool_grants is not None
            grants = self.tool_grants.result()
            if self.metadata.tool_grants is None:
                if grants is not None:
                    raise SnapshotError("unsafe_state")
            elif self.metadata.tool_grants != grants:
                raise SnapshotError("unsupported_schema")
            # File-history/worktree paths outside the recorded cwd (counted during the
            # security pass) must be declared, with exactly the recomputed counts.
            assert self.claude_paths is not None
            counts = self.claude_paths.counts
            declared = self.metadata.out_of_workspace_file_history
            if declared is None:
                if any(counts):
                    raise SnapshotError("unsafe_state")
            elif (declared.provider_home, declared.other) != counts:
                raise SnapshotError("unsupported_schema")
            if self.metadata.provider_version not in main.versions:
                raise SnapshotError("unsupported_schema")
            # Binding an older recorded version would lower the recipient's floor.
            bound = source_version_floor("claude", self.metadata.provider_version)
            if any(source_version_floor("claude", seen) > bound for seen in main.versions):
                raise SnapshotError("unsupported_schema")
        elif provider == "codex":
            if self._messages < 2:
                raise SnapshotError("incomplete_snapshot")
            # Tool calls without a recorded result (the source stopped mid-call) are
            # carried with the exact INTERRUPTED TOOL CALLS gap: Codex resumes and forks
            # them, answering each with "aborted" wherever it sits in the history
            # (models.interrupted_tool_calls_gap). Undeclared, they keep the verdict
            # every earlier release gave them; a declaration must match the recount.
            declared = [
                gap
                for gap in self.metadata.gaps
                if gap.startswith(f"{INTERRUPTED_TOOL_CALLS_LABEL}:")
            ]
            if self._pending:
                if not declared:
                    raise SnapshotError("incomplete_snapshot")
                if declared != [interrupted_tool_calls_gap(len(self._pending))]:
                    raise SnapshotError("unsupported_schema")
            elif declared:
                raise SnapshotError("unsupported_schema")
            # Dynamic tools, MCP result attachments and MCP resource origins (counted
            # during the security pass) must be declared with exactly these counts. An
            # undeclared one keeps the verdict every earlier release gave it.
            assert self.codex_sources is not None
            counts = self.codex_sources.counts
            declared = self.metadata.source_only_dependencies
            if declared is None:
                if any(counts):
                    raise SnapshotError("missing_dependency")
            elif (
                declared.dynamic_tools,
                declared.mcp_attachments,
                declared.mcp_resource_origins,
            ) != counts:
                raise SnapshotError("unsupported_schema")
            # A declared parent session must be exactly the one row 0 names. An
            # undeclared one is admitted (CLIs before the declaration); the server
            # derives the linkage from these bytes itself either way.
            parent = self.metadata.parent_session
            if parent is not None and parent.model_dump() != self.codex_parent:
                raise SnapshotError("unsupported_schema")
            # Codex refuses a subagent rollout whose inherited parent prefix is
            # incomplete (rollout/src/ordinal.rs); so do we.
            if (
                self._codex_paginated
                and self._codex_prefix is not None
                and (self._codex_ordinal is None or self._codex_ordinal < self._codex_prefix - 1)
            ):
                raise SnapshotError("incomplete_snapshot")
        else:
            summary = self._grok_summary or {}
            counts = self._grok_counts
            if (
                type(summary.get("num_chat_messages")) is not int
                or summary["num_chat_messages"] != counts["chat"]
            ):
                raise SnapshotError("incomplete_snapshot")
            if (
                type(summary.get("num_messages")) is not int
                or summary["num_messages"] != counts["updates"]
            ):
                raise SnapshotError("incomplete_snapshot")
            if not counts["user"] or not counts["assistant"]:
                raise SnapshotError("incomplete_snapshot")


class CaptureSessionCheck(ProviderSessionCheck):
    """The client's upload preflight (capture.preflight_capture), one streaming pass
    over a fresh capture's spool.

    Capture declares the conditions it counts (tool grants and out-of-workspace file
    history for Claude, source-only dependencies and interrupted tool calls for Codex)
    in the metadata it uploads. ``declare`` returns the metadata completed with exactly
    those declarations; it runs after every file was streamed and before the
    whole-session verdict, so ``finish`` judges the snapshot exactly as the server's
    ProviderSessionCheck will judge the uploaded manifest. A refusal is a capture gap:
    nothing is uploaded.
    """

    def __init__(
        self,
        metadata: SnapshotMetadata,
        paths: Iterable[str],
        *,
        claude_home: str | None = None,
        declare: Callable[[SnapshotMetadata, NativeSessionCheck], SnapshotMetadata],
    ) -> None:
        super().__init__(metadata, paths, claude_home=claude_home)
        self._declare = declare

    def finish(self) -> None:
        # Security completeness first (every file streamed and ended), then the
        # declarations, then the provider verdict against them.
        NativeSessionCheck.finish(self)
        if self.metadata.source_active and self.interrupted_tool_calls:
            # Client only, and transient: a session written within the last minutes
            # is most likely still running the tool, and its output will follow. It
            # is not labelled as stopped; it is captured again once it settles (a
            # preflight refusal is never remembered), so a killed session uploads
            # with the label once it has been quiet for five minutes.
            raise SnapshotError("incomplete_snapshot")
        self.metadata = self._declare(self.metadata, self)
        self._guard(self._provider_finish)


# Sub-agent threads restored beside one Codex parent (import_native_files).
_CODEX_ROLLOUT = re.compile(
    r"(?:sessions/\d{4}/\d{2}/\d{2}|archived_sessions)/rollout-[0-9T-]+-"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.jsonl"
)
MAX_RESTORED_SUBAGENTS = 64
# Per-thread label lines shown for restored sub-agents (then a count of the rest).
MAX_SUBAGENT_NOTES = 32


class _Union(Mapping[str, bytes]):
    """Lazy view: a parent's native files plus its restored sub-agent rollouts."""

    def __init__(self, files: Mapping[str, bytes], added: Mapping[str, Mapping[str, bytes]]):
        self._files = files
        # Restored path -> the sub-agent's own file mapping (same path inside it).
        self._added = dict(added)

    def __getitem__(self, path: str) -> bytes:
        if path in self._added:
            return self._added[path][path]
        return self._files[path]

    def chunks(self, path: str) -> Iterator[bytes]:
        if path in self._added:
            yield from iter_chunks(self._added[path], path)
        else:
            yield from iter_chunks(self._files, path)

    def __iter__(self) -> Iterator[str]:
        yield from self._files
        yield from (path for path in self._added if path not in self._files)

    def __len__(self) -> int:
        return len(set(self._files) | set(self._added))


def _codex_subagents(
    parent: SnapshotManifest, files: Mapping[str, bytes], subagents: Sequence[Any]
) -> tuple[dict[str, Mapping[str, bytes]], int, int, list[str]]:
    """The rollouts of a Codex parent's sub-agent threads to restore beside it.

    Each sub-agent (a SessionSnapshot, or a pulled object snapshot with ``manifest`` and
    ``files``) passes the recipient's full provider check on its own, must be a Codex
    thread whose own row 0 names this parent, or a sub-agent already accepted here, as
    its parent (``parent_session``, recomputed from its bytes by that check), and must
    add only rollout files no other restored thread has. Anything else is left out and
    counted, never fatal to the parent. Returns (restored path -> its file mapping,
    threads restored, threads left out, label lines): every restored thread's own
    handoff labels (TOOL GRANTS, source-only dependencies, INTERRUPTED TOOL CALLS, ...)
    and a repository state other than the parent's are shown, since resuming the
    parent resumes them too.
    """
    parents = {parent.external_session_id}
    taken = set(files)
    restored: dict[str, Mapping[str, bytes]] = {}
    kept = skipped = 0
    notes: list[str] = []
    hidden = 0
    parent_git = (parent.git.repo_url, parent.git.commit_sha) if parent.git else None
    for item in subagents[: MAX_RESTORED_SUBAGENTS * 2]:
        if kept >= MAX_RESTORED_SUBAGENTS:
            skipped += 1
            continue
        try:
            if isinstance(item, SessionSnapshot):
                checked = validate_provider_snapshot(item)
                value = manifest_of(checked)
                own: Mapping[str, bytes] = {
                    artifact.path: base64.b64decode(artifact.data_base64)
                    for artifact in checked.artifacts
                }
            else:
                own = item.files
                value = validate_provider_files(item.manifest, own)
        except (SnapshotError, ValueError, TypeError, AttributeError):
            skipped += 1
            continue
        link = value.parent_session
        paths = [artifact.path for artifact in value.artifacts]
        if (
            value.provider != "codex"
            or link is None
            or link.session_id not in parents
            or value.external_session_id in parents
            or not paths
            or any(_CODEX_ROLLOUT.fullmatch(path) is None or path in taken for path in paths)
        ):
            skipped += 1
            continue
        parents.add(value.external_session_id)
        taken.update(paths)
        restored.update(dict.fromkeys(paths, own))
        kept += 1
        own_labels = [
            label for label in value.handoff_labels() if not label.startswith(SUBAGENT_LABEL)
        ]
        git = (value.git.repo_url, value.git.commit_sha) if value.git else None
        if git != parent_git:
            own_labels.append("its recorded repository state differs from this session's.")
        name = f' (nickname "{link.role}")' if link.role else ""
        for label in own_labels:
            if len(notes) < MAX_SUBAGENT_NOTES:
                notes.append(f"Sub-agent thread {value.external_session_id}{name}: {label}")
            else:
                hidden += 1
    skipped += max(0, len(subagents) - MAX_RESTORED_SUBAGENTS * 2)
    if hidden:
        notes.append(f"Sub-agent threads: {hidden} more label(s) not shown.")
    return restored, kept, skipped, notes


class _Overlay(Mapping[str, bytes]):
    """Lazy view: renamed native files plus generated local files, read one at a time."""

    def __init__(
        self,
        files: Mapping[str, bytes],
        *,
        rename: Mapping[str, str] | None = None,
        extra: Mapping[str, bytes] | None = None,
    ) -> None:
        self._files = files
        self._sources = {(rename or {}).get(path, path): path for path in files}
        self._extra = dict(extra or {})

    def __getitem__(self, path: str) -> bytes:
        if path in self._extra:
            return self._extra[path]
        return self._files[self._sources[path]]

    def chunks(self, path: str) -> Iterator[bytes]:
        if path in self._extra:
            yield self._extra[path]
        else:
            yield from iter_chunks(self._files, self._sources[path])

    def __iter__(self) -> Iterator[str]:
        yield from (path for path in self._sources if path not in self._extra)
        yield from self._extra

    def __len__(self) -> int:
        return len(set(self._sources) | set(self._extra))


def _grok_local_files(
    files: Mapping[str, bytes], snapshot: SnapshotMetadata, workspace: Path, destination: Path
) -> Mapping[str, bytes]:
    """Derive only documented local storage/runtime metadata, never transcript text or IDs.

    Grok's resolve_local_session() selects the encoded cwd bucket; load_session()
    reads Summary.info.cwd there. A subsequent native CLI fork creates its own new
    identity. Historical cwd mentions stay historical, not substituted prompts.
    """
    encoded = quote(str(workspace), safe="-_.~")
    if len(encoded.encode()) > 255:
        # Hashed cwd buckets need provider .cwd sidecars, outside this supported shape.
        raise SnapshotError("unsupported_schema")
    prefix = f"sessions/{encoded}/{snapshot.external_session_id}"
    rename = {path: f"{prefix}/{path.rsplit('/', 1)[1]}" for path in files}
    source = next(path for path, local in rename.items() if local == f"{prefix}/summary.json")
    summary = json.loads(files[source])
    summary["info"]["cwd"] = str(workspace)
    summary["git_root_dir"] = str(workspace)
    summary["grok_home"] = str(destination)
    summary["head_commit"] = snapshot.git.commit_sha if snapshot.git else None
    summary["head_branch"] = None
    summary["git_remotes"] = [snapshot.git.repo_url] if snapshot.git else []
    generated = (json.dumps(summary, ensure_ascii=False) + "\n").encode()
    return _Overlay(files, rename=rename, extra={f"{prefix}/summary.json": generated})


def _reject_constant(_: str) -> Any:
    raise SnapshotError("unsupported_schema")


def _finite_float(literal: str) -> float:
    # Admission already refuses 1e400 (parses to inf); refuse it here too.
    value = float(literal)
    if not math.isfinite(value):
        raise SnapshotError("unsupported_schema")
    return value


def _strict_loads(data: bytes) -> Any:
    return json.loads(data, parse_constant=_reject_constant, parse_float=_finite_float)


class _ClaudeRewind:
    """Rewrite restored Claude transcripts so rewind stays in the recipient's dirs.

    Claude Code 2.1.29x stores a tracked file under the session's original cwd as a
    relative path and anything else as an absolute path; on resume it re-relativizes
    absolute paths under the NEW cwd and resolves relative ones against it, and rewind
    restores (or, for a file that did not exist, deletes) each tracked path, refusing
    when the parent's real path differs from the recorded ``realParentDir``. So, per
    tracked path (classify_claude_path, the same classification admission counted):

    - workspace: kept as a relative path (an absolute source path would otherwise
      address the source's checkout location on the recipient's machine);
    - provider home: only an auto-memory file (``projects/<project>/memory/...`` under
      the source's Claude home) is remapped to the same relative path under the
      isolated home;
    - other (any other provider-home file included, such as ``.credentials.json``,
      ``settings.json`` or ``CLAUDE.md``): removed from ``trackedFileBackups``; a delta
      record for it is dropped.

    Every kept backup's ``realParentDir`` is derived from the recipient target's
    lexical parent (workspace and isolated home contain no symlinks), never trusted
    from the source, so rewind refuses a path that resolves through a symlink
    elsewhere. Worktree keys (records and subagent ``.meta.json``) are always removed:
    worktrees are never transferred, so a remapped one would name a directory that
    does not exist on the recipient (or, equal to the source cwd or home, the root of
    the workspace or isolated home), and without the key Claude uses the session cwd,
    the recipient workspace. Only records that change are re-serialized (compact
    JSON); every other line is copied byte for byte. A rewritten record must stay
    within MAX_RECORD_BYTES (``payload_too_large`` otherwise) so the fork can be
    captured and handed off again. The source bytes were hash-verified before this
    view is read; the rewritten files are local to the isolated home.
    """

    def __init__(self, cwd: str, home: str | None, workspace: Path, destination: Path) -> None:
        self.cwd = cwd
        self.home = home
        self.workspace = str(workspace)
        self.destination = str(destination)

    def _tracked(self, path: object, backup: object) -> tuple[str, object] | None:
        """(stored path, backup with a recipient realParentDir), or None to drop."""
        kind, parts = classify_claude_path(path, self.cwd, self.home)
        if kind == "other" or not parts:
            # Outside both roots, or the workspace root itself (never a tracked file).
            return None
        relative = "/".join(parts)
        if kind == "workspace":
            stored, absolute = relative, f"{self.workspace}/{relative}"
        else:  # an auto-memory file, at least four segments below the isolated home
            stored = absolute = f"{self.destination}/{relative}"
        if isinstance(backup, dict):
            backup = {**backup, "realParentDir": absolute.rsplit("/", 1)[0] or "/"}
        return stored, backup

    @staticmethod
    def _worktree(row: dict[str, Any]) -> bool:
        changed = False
        for key in CLAUDE_WORKTREE_KEYS:
            if key in row:
                del row[key]
                changed = True
        return changed

    def record(self, row: dict[str, Any]) -> tuple[bool, bool]:
        """Rewrite one record in place: (changed, keep)."""
        changed = self._worktree(row)
        kind = row.get("type")
        if kind == "file-history-snapshot":
            snapshot = row.get("snapshot")
            tracked = snapshot.get("trackedFileBackups") if isinstance(snapshot, dict) else None
            if isinstance(tracked, dict) and tracked:
                rewritten: dict[str, object] = {}
                for path, backup in tracked.items():
                    kept = self._tracked(path, backup)
                    if kept is not None:
                        rewritten[kept[0]] = kept[1]
                snapshot["trackedFileBackups"] = rewritten
                changed = True
        elif kind == "file-history-delta":
            kept = self._tracked(row.get("trackingPath"), row.get("backup"))
            if kept is None:
                return True, False
            row["trackingPath"] = kept[0]
            if "backup" in row:
                row["backup"] = kept[1]
            changed = True
        return changed, True

    @staticmethod
    def _dump(row: dict[str, Any]) -> bytes:
        try:
            text = json.dumps(row, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            data = text.encode()
        except UnicodeEncodeError:
            # A lone surrogate escape: keep it escaped rather than emit invalid UTF-8.
            data = json.dumps(row, separators=(",", ":"), allow_nan=False).encode()
        if len(data) > MAX_RECORD_BYTES:
            # Remapped paths can be longer than the source's; a record past the cap
            # could never be captured from this home again.
            raise SnapshotError("payload_too_large")
        return data

    def line(self, line: bytes) -> bytes | None:
        """One JSONL record without its newline; None drops it."""
        # Only records that can name a tracked or worktree path are parsed. A key or a
        # type tag can be spelled with \u escapes, so every line with one is parsed too.
        if not any(marker in line for marker in (b"file-history-", b"orktreePath", b"\\u")):
            return line
        row = _strict_loads(line)
        if not isinstance(row, dict):
            return line
        changed, keep = self.record(row)
        if not keep:
            return None
        return self._dump(row) if changed else line

    def workflow_record(self, data: bytes) -> bytes:
        """A Workflow run record (``workflows/wf_*.json``) with its ``scriptPath``
        pointed at the recipient.

        Claude Code (2.1.296 bundle) turns a run record into a task carrying its
        ``scriptPath`` and, for a paused run, asks the model to resume it with
        ``Workflow({scriptPath, resumeFromRunId})``, which loads and runs the file at
        that path. The script files are not transferred, so a source path would name
        whatever file the recipient's machine has there. A path in the workspace is
        kept, as the same file of the recipient's exact-SHA checkout (absent when the
        source had it uncommitted, which Claude reports as not found); any other path
        is removed, and without it Claude offers no resume of that run. The embedded
        ``script`` text stays as data: Claude shows and hashes it (``scriptSha256``)
        but runs a workflow only from a script file it loads or a named bundled one.
        """
        row = _strict_loads(data)
        if not isinstance(row, dict) or "scriptPath" not in row:
            return data
        try:
            kind, parts = classify_claude_path(
                row["scriptPath"], self.cwd, self.home, remap_home=False
            )
        except SnapshotError:
            # Malformed (classify_claude_path fails closed): removed like any other.
            kind, parts = "other", ()
        if kind == "workspace" and parts:
            row["scriptPath"] = f"{self.workspace}/{'/'.join(parts)}"
        else:
            del row["scriptPath"]
        return self._dump(row)

    def document(self, data: bytes) -> bytes:
        """A subagent ``.meta.json`` document (worktree keys only)."""
        row = _strict_loads(data)
        if not isinstance(row, dict) or not self._worktree(row):
            return data
        return self._dump(row)


# A carried Claude Workflow run record (security._CLAUDE_WORKFLOW_RECORD, .json form).
_CLAUDE_WORKFLOW_RUN = re.compile(r"projects/[^/]+/[^/]+/workflows/wf_[A-Za-z0-9_-]+\.json")


class _ClaudeRestoreFiles(Mapping[str, bytes]):
    """Lazy view of validated Claude files with transcripts rewritten by _ClaudeRewind.

    JSONL files stream one record at a time; ``.meta.json`` documents and Workflow run
    records are bounded by the per-record cap; tool results are copied unchanged.
    """

    def __init__(self, files: Mapping[str, bytes], rewind: _ClaudeRewind) -> None:
        self._files = files
        self._rewind = rewind

    def chunks(self, path: str) -> Iterator[bytes]:
        try:
            yield from self._chunks(path)
        except SnapshotError:
            raise
        except (ValueError, UnicodeError, RecursionError):
            # The source passed admission; a record the rewrite still cannot parse or
            # re-encode is an unsupported schema, never a workspace problem.
            raise SnapshotError("unsupported_schema") from None

    def _chunks(self, path: str) -> Iterator[bytes]:
        if path.endswith(".jsonl"):
            splitter = LineSplitter()
            pending: list[bytes] = []
            size = 0
            for chunk in iter_chunks(self._files, path):
                for line in splitter.feed(chunk):
                    rewritten = self._rewind.line(line) if line.strip() else line
                    if rewritten is None:
                        continue
                    pending.append(rewritten + b"\n")
                    size += len(pending[-1])
                    if size >= CHUNK_BYTES:
                        yield b"".join(pending)
                        pending, size = [], 0
            if splitter.partial:
                # Admission requires every JSONL file to end with a newline.
                raise SnapshotError("incomplete_snapshot")
            if pending:
                yield b"".join(pending)
        elif path.endswith(".meta.json"):
            yield self._rewind.document(b"".join(iter_chunks(self._files, path)))
        elif _CLAUDE_WORKFLOW_RUN.fullmatch(path):
            yield self._rewind.workflow_record(b"".join(iter_chunks(self._files, path)))
        else:
            yield from iter_chunks(self._files, path)

    def __getitem__(self, path: str) -> bytes:
        if path not in self._files:
            raise KeyError(path)
        return b"".join(self.chunks(path))

    def __iter__(self) -> Iterator[str]:
        return iter(self._files)

    def __len__(self) -> int:
        return len(self._files)


def _sh_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def codex_launcher_script(codex_home: Path) -> bytes:
    """POSIX sh launcher pinning one isolated CODEX_HOME to the recipient policy.

    Why a launcher (verified against openai/codex rust-v0.161.0):

    - Resume and fork restore the newest ``turn_context``/``thread_settings_applied``
      approval policy, approvals reviewer and permission-profile ID as typesafe
      overrides unless the request carries its own (app-server thread_processor.rs
      ``load_and_apply_persisted_resume_metadata``, ``thread_fork_inner``
      ``restore_approval_policy``/``has_permission_override``;
      persisted_resume_settings.rs). Typesafe overrides outrank every config layer,
      and a persisted profile ID is selected ahead of ``default_permissions``
      (core config/mod.rs ``resolve_effective_permission_selection``), so a policy in
      this home's ``config.toml`` is NOT honored over restored values. Enforcing
      ``requirements.toml`` is read only from system/MDM/cloud layers, never CODEX_HOME
      (config/src/loader/mod.rs), so it cannot be scoped to this home either.
    - ``codex fork`` takes only a session UUID (cli/src/main.rs ``ForkCommand``) and
      resolves it inside CODEX_HOME's sessions/archived_sessions; a paginated fork
      references its source rollout by ``history_base``. The source must stay there.
    - A fork persists ``thread_settings_applied`` with the child's effective settings
      immediately on creation, before any turn ("so a cold resume cannot observe
      inherited settings as the latest value", core/src/session/mod.rs
      ``InitialHistory::Forked``); a resume checkpoints them the same way. A fork made
      through this launcher therefore resumes with recipient policy even later, from
      any client.

    Through the launcher every ``resume``/``fork`` gets explicit recipient flags
    (which win over restored values) and ``--no-daemon`` (the TUI's embedded app
    server, never a shared background server that could serve restored dynamic tools);
    the exact recipient values and ``--no-daemon`` are accepted (and dropped, since
    they are always injected) so the printed plan can be run as is; any other option
    (other policy values, bypass flags, ``-c``, profiles, ``--remote``, ``--cd``,
    feature toggles) is refused, as is
    every subcommand other than login/logout/help/version. It resolves the real
    ``codex`` from PATH at run time, skipping its own directory, and refuses to
    re-enter itself.
    """
    home = str(codex_home)
    launcher = codex_launcher_path(home)
    directory = launcher.rsplit("/", 1)[0]
    policy = " ".join(_sh_quote(flag) for flag in CODEX_RECIPIENT_POLICY)
    sandbox, approval, reviewer = (CODEX_RECIPIENT_POLICY[i] for i in (1, 3, 5))
    script = f"""#!/bin/sh
# Generated by `neura sessions` for one imported Codex session; do not edit.
# Every resume/fork in this isolated CODEX_HOME runs with the recipient policy
# {" ".join(CODEX_RECIPIENT_POLICY)}; options that would override it are refused.
set -eu
CODEX_HOME={_sh_quote(home)}
export CODEX_HOME
launcher_dir={_sh_quote(directory)}
refuse() {{
  printf 'neura codex launcher: %s\n' "$1" >&2
  exit 2
}}
[ "${{NEURA_CODEX_LAUNCHER:-}}" != 1 ] || refuse 'refusing to launch itself recursively'
NEURA_CODEX_LAUNCHER=1
export NEURA_CODEX_LAUNCHER
real=
set -f
saved_ifs=$IFS
IFS=:
for dir in ${{PATH:-}}; do
  dir=${{dir%/}}
  case "$dir" in
    /*) ;;
    *) continue ;;
  esac
  [ "$dir" != "$launcher_dir" ] || continue
  if [ -f "$dir/codex" ] && [ -x "$dir/codex" ]; then
    real=$dir/codex
    break
  fi
done
IFS=$saved_ifs
set +f
[ -n "$real" ] || refuse 'no codex executable found on PATH'
[ $# -gt 0 ] || refuse 'usage: codex resume|fork [SESSION_ID] [--last] [-m MODEL] [-- PROMPT]'
command=$1
shift
case "$command" in
  --version|-V|--help|-h|help|login|logout) exec "$real" "$command" "$@" ;;
  resume|fork) ;;
  *) refuse 'only resume, fork, login, logout, help and --version run in this imported home' ;;
esac
count=$#
pending=
literal=0
while [ "$count" -gt 0 ]; do
  arg=$1
  shift
  count=$((count - 1))
  if [ -n "$pending" ]; then
    case "$pending:$arg" in
      sandbox:{_sh_quote(sandbox)}|approval:{_sh_quote(approval)}|config:{_sh_quote(reviewer)}) ;;
      model:|model:-*) refuse 'the model option needs a model name' ;;
      model:*) set -- "$@" --model "$arg" ;;
      *) refuse 'policy options accept only the recipient policy' ;;
    esac
    pending=
    continue
  fi
  if [ "$literal" = 1 ]; then
    set -- "$@" "$arg"
    continue
  fi
  case "$arg" in
    --) literal=1; set -- "$@" "$arg" ;;
    --sandbox|-s) pending=sandbox ;;
    --ask-for-approval|-a) pending=approval ;;
    --config|-c) pending=config ;;
    --sandbox={_sh_quote(sandbox)}|--ask-for-approval={_sh_quote(approval)}) ;;
    --config={_sh_quote(reviewer)}) ;;
    --model|-m) pending=model ;;
    --model=|--model=-*) refuse 'the model option needs a model name' ;;
    --model=*) set -- "$@" "$arg" ;;
    --no-daemon) ;;
    --last|--all|--include-non-interactive|--no-alt-screen|--search) set -- "$@" "$arg" ;;
    -*) refuse 'option not permitted: only the recipient policy applies in this home' ;;
    *) set -- "$@" "$arg" ;;
  esac
done
[ -z "$pending" ] || refuse 'an option is missing its value'
exec "$real" "$command" {policy} "$@"
"""
    return script.encode()


def _version_warning(provider: str, source_version: str) -> str:
    floor = MINIMUM_PROVIDER_CLI_VERSIONS[provider]
    required = source_version_floor(provider, source_version)
    if required is None:
        return f"Launch requires installed {provider} {floor} or newer."
    return (
        f"Launch requires installed {provider} {floor} or newer and at least "
        f"{required[0]}.{required[1]} (source recorded {source_version})."
    )


def validate_provider_snapshot(snapshot: SessionSnapshot | Mapping[str, Any]) -> SessionSnapshot:
    """Deep, non-mutating format/dependency validation for capture and both trust boundaries."""
    value = validate_snapshot(snapshot, checker=ProviderSessionCheck)
    if value.provider == "devin":
        devin_hosted_target(value.external_session_id)
    return value


def validate_provider_files(
    manifest: SnapshotManifest | Mapping[str, Any], files: Mapping[str, bytes]
) -> SnapshotManifest:
    """Version-two equivalent of validate_provider_snapshot over lazy, disk-backed files.

    One streaming pass per file (security + provider), never a whole file in memory.
    """
    value = validate_manifest(manifest, files, checker=ProviderSessionCheck)
    if value.provider == "devin":
        devin_hosted_target(value.external_session_id)
    return value


def _directory(path: Path, *, create: bool = False) -> int:
    descriptor = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            if create:
                with suppress(FileExistsError):
                    os.mkdir(part, mode=0o700, dir_fd=descriptor)
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _restore(
    destination: Path, files: Mapping[str, bytes], executables: Mapping[str, bytes] | None = None
) -> None:
    """Create ``destination`` exclusively; write files 0600 and generated executables 0500.

    On any failure after the exclusive create (a rewrite refusing a record, a full
    disk), the half-written destination is removed again: only it, since this call
    created it, and relative to the already-open parent without following symlinks.
    """
    parent = _directory(destination.parent)
    root: int | None = None
    created = False
    executables = dict(executables or {})
    try:
        info = os.fstat(parent)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o022:
            raise SnapshotError("unsafe_native_root_parent")
        os.mkdir(destination.name, mode=0o700, dir_fd=parent)
        created = True
        root = os.open(
            destination.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
        )
        for path in [*files, *executables]:
            directory = os.dup(root)
            try:
                parts = path.split("/")
                for part in parts[:-1]:
                    with suppress(FileExistsError):
                        os.mkdir(part, mode=0o700, dir_fd=directory)
                    child = os.open(
                        part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
                    )
                    os.close(directory)
                    directory = child
                file = os.open(
                    parts[-1],
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=directory,
                )
                with os.fdopen(file, "wb") as stream:
                    if path in executables:
                        stream.write(executables[path])
                        # Owner read+execute only: not rewritable without an explicit chmod.
                        os.fchmod(stream.fileno(), 0o500)
                    else:
                        for chunk in iter_chunks(files, path):
                            stream.write(chunk)
                    stream.flush()
                    os.fsync(stream.fileno())
            finally:
                os.close(directory)
    except BaseException:
        if root is not None:
            os.close(root)
            root = None
        if created:
            with suppress(OSError):
                shutil.rmtree(destination.name, dir_fd=parent)
        raise
    finally:
        if root is not None:
            os.close(root)
        os.close(parent)


def import_native_snapshot(
    snapshot: SessionSnapshot | Mapping[str, Any],
    workspace: Path,
    provider_home: Path | None = None,
    subagents: Sequence[Any] = (),
) -> LaunchPlan:
    """Inline (version-one) entry point; see import_native_files."""
    value = validate_provider_snapshot(snapshot)
    files = {artifact.path: base64.b64decode(artifact.data_base64) for artifact in value.artifacts}
    return import_native_files(manifest_of(value), files, workspace, provider_home, subagents)


def import_native_files(
    manifest: SnapshotManifest | Mapping[str, Any],
    files: Mapping[str, bytes],
    workspace: Path,
    provider_home: Path | None = None,
    subagents: Sequence[Any] = (),
) -> LaunchPlan:
    """Restore in a NEW isolated provider home and prepare an explicit native fork.

    ``workspace`` must be a clean exact-SHA Git checkout with the matching origin,
    normally returned by prepare_worktree. A session captured without a usable Git
    repository (``workspace: none``) has no repository state: ``workspace`` must then
    be a fresh, empty, private scratch directory (prepare_scratch_directory), never a
    checkout, and the plan is labeled NO REPOSITORY STATE. ``provider_home`` names a new directory
    whose existing parent is owned/private; it never names an existing provider home.
    Recipient authentication is deliberately not imported: authenticate in the new
    home as yourself or use your own provider credential environment at launch.
    The caller must serialize preparation/launch and get explicit local confirmation.

    ``subagents``: for a Codex parent, the newest snapshots of its sub-agent threads
    (and theirs), restored beside it in the same home (_codex_subagents). Codex
    (openai/codex rust-v0.161.0) indexes every rollout in CODEX_HOME into its state DB
    with its thread-spawn edge (rollout/src/metadata.rs, state/src/runtime/threads.rs
    ``insert_thread_spawn_edge_from_source_if_absent``); resuming the parent there
    reattaches them (core/src/agent/control/spawn.rs ``resume_agent_from_rollout``,
    thread_manager.rs ``restore_v2_agent_metadata``), and in the fork this plan
    launches, which starts with none running, ``resume_agent`` reopens one by its
    thread ID from its rollout. A reopened sub-agent takes the approval policy, sandbox
    and permission profile of the thread that reopens it (core/src/agent/child_config.rs),
    so the recipient policy, never its recorded one.
    """
    if sys.platform not in {"linux", "darwin"}:
        raise SnapshotError("unsupported_platform")
    value = validate_provider_files(manifest, files)
    if value.provider == "devin":
        return LaunchPlan(
            argv=(),
            cwd="",
            env={},
            mode="same_hosted",
            source_session_id=value.external_session_id,
            warnings=(
                "SAME-HOSTED-SESSION: not a fork; continuation changes the original session.",
                "Authorize as the recipient with your own Devin account and explicitly confirm.",
            ),
        )
    if value.git is None:
        # No repository state: never a worktree, only an empty private scratch dir.
        workspace = verify_scratch_directory(Path(workspace))
    else:
        workspace = _absolute_path(Path(workspace), must_exist=True)
        # Filter drivers in the recipient's config are not refused here: the
        # exact-SHA worktree was populated by prepare_worktree with every driver
        # neutralized. `status` re-reads racily-clean files and would run a clean
        # filter the commit's .gitattributes selects, so it runs in the same
        # environment as the populate step (every driver disabled, commit
        # attributes ignored where Git supports it), which also keeps its view of
        # cleanliness consistent with how the files were written.
        quiet = _populate_environment(workspace, _filter_overrides(workspace))
        if (
            _git(workspace, "rev-parse", "--show-toplevel") != str(workspace)
            or _git(workspace, "rev-parse", "--verify", "HEAD") != value.git.commit_sha
            or canonical_repo_identity(_git(workspace, "config", "--get", "remote.origin.url"))
            != canonical_repo_identity(value.git.repo_url)
            or _git(workspace, "status", "--porcelain", "--untracked-files=normal", extra_env=quiet)
        ):
            raise SnapshotError("invalid_workspace")
    try:
        if provider_home is None:
            parent = _absolute_path(Path.home() / ".neura" / "native-imports", must_exist=False)
            descriptor = _directory(parent, create=True)
            os.close(descriptor)
            destination = parent / f"{value.provider}-{uuid4().hex}"
        else:
            destination = _absolute_path(Path(provider_home), must_exist=False)
        sid = value.external_session_id
        restored: dict[str, Mapping[str, bytes]] = {}
        kept = skipped = 0
        notes: list[str] = []
        if value.provider == "codex" and subagents:
            restored, kept, skipped, notes = _codex_subagents(value, files, subagents)
        argv = (
            (codex_launcher_path(str(destination)), "fork", *CODEX_RECIPIENT_POLICY, sid)
            if value.provider == "codex"
            else (value.provider, "--resume", sid, "--fork-session")
        )
        warnings = [
            *value.handoff_labels(),
            _WARNING,
            "Only native history is restored, not machine state. Use your own provider account.",
            _version_warning(value.provider, value.provider_version),
        ]
        if value.git is not None and value.git.dirty:
            warnings.append(
                "Source checkout was dirty; uncommitted file content was NOT transferred."
            )
        interrupted = any(gap.startswith(f"{INTERRUPTED_TOOL_CALLS_LABEL}:") for gap in value.gaps)
        if value.source_active or (value.provider == "codex" and interrupted):
            # A tool call without a recorded output may still have been running at
            # capture (a long build quiet for minutes): the source may have moved on.
            warnings.append(
                "Timestamped snapshot of an active source; later turns are not included."
            )
        if value.gaps:
            warnings.append(
                "Capture reported omissions; inspect snapshot metadata before confirming."
            )
        if value.provider == "codex":
            warnings.append(
                "Codex runs only through this home's launcher (bin/codex, the plan's "
                "executable), which always applies the recipient policy (workspace-write "
                "sandbox, on-request approval, user reviewer) to resume and fork and "
                "refuses options that override it. The fork records that policy when it "
                "starts, so resuming the fork later keeps it. Running another `codex` with "
                "this CODEX_HOME on the SOURCE session restores the source's recorded "
                "sandbox and approval settings."
            )
        if kept or skipped:
            warnings.append(
                f"Sub-agent threads: {kept} restored beside this session in its isolated "
                "home, from their newest snapshots"
                + (f" ({skipped} left out by the recipient checks or limits)" if skipped else "")
                + ". They are resumed too: resuming this session in this home reattaches "
                "them, and the fork this plan launches (which starts with none running) "
                "reopens one when it is resumed by its thread ID, always with this home's "
                "recipient policy." + (" Their own labels follow." if notes else "")
            )
            warnings.extend(notes)
        if value.provider == "grok":
            warnings.append(
                "Local Grok cwd/home metadata is derived for this workspace; "
                "conversation bytes and original path mentions are unchanged."
            )
            if value.provider_version == "grok-chat-format-1":
                warnings.append(
                    "Recorded Grok chat format 1 does not establish the source executable version."
                )
        plan = LaunchPlan(
            argv=argv,
            cwd=str(workspace),
            env={_ENV[value.provider]: str(destination)},
            mode="fork",
            warnings=tuple(warnings),
            source_session_id=sid,
        )
        executables: dict[str, bytes] = {}
        if value.provider == "codex":
            # Native documented cwd choice, generated here, never source configuration.
            # No policy keys: Codex restores approval policy, reviewer and permission
            # profile from the rollout over config.toml (see codex_launcher_script).
            if restored:
                files = _Union(files, restored)
            files = _Overlay(files, extra={"config.toml": b'[tui]\nresume_cwd = "current"\n'})
            executables[CODEX_LAUNCHER] = codex_launcher_script(destination)
        elif value.provider == "grok":
            files = _grok_local_files(files, value, workspace, destination)
        else:
            # Rewind must stay inside the recipient's workspace and this isolated home.
            history = value.out_of_workspace_file_history
            rewind = _ClaudeRewind(
                str(value.recorded_cwd),
                history.source_home if history is not None else None,
                workspace,
                destination,
            )
            files = _ClaudeRestoreFiles(files, rewind)
        _restore(destination, files, executables)
        return plan
    except SnapshotError:
        raise
    except ValueError:
        # A destination the launch plan cannot express (for example a CODEX_HOME so
        # long that its launcher path exceeds the plan's argument bound).
        raise SnapshotError("invalid_workspace") from None
    except OSError:
        raise SnapshotError("unsafe_path") from None
