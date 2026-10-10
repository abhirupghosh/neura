"""Prepare native history; never launch or impersonate the source account.

The allowlist is intentionally narrow: root, self-contained histories in the pinned
provider formats below. Agent trees, compaction archives and externalized state fail
closed. This is conversation portability, not VM/execution-state restoration.

References: Claude Code CLI --resume/--fork-session and Agent SDK sessions.py;
OpenAI codex rust-v0.161.0 rollout/protocol and tui/session_resume; xai grok-build
1.0.45 session/storage/jsonl and pager/app/session_startup; docs.devin.ai CLI.
"""

from __future__ import annotations

import base64
import json
import os
import re
import stat
import sys
from collections.abc import Iterator, Mapping
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid4

from neura.sessions.models import LaunchPlan, SessionSnapshot, SnapshotManifest, SnapshotMetadata
from neura.sessions.security import (
    SnapshotError,
    canonical_repo_identity,
    manifest_of,
    validate_manifest,
    validate_snapshot,
)
from neura.sessions.workspace import _absolute_path, _git

SUPPORTED_PROVIDER_VERSIONS = MappingProxyType(
    {
        "claude": frozenset({"2.1.293"}),
        "codex": frozenset({"0.161.0"}),
        "grok": frozenset({"1.0.45", "grok-chat-format-1"}),
    }
)
_ENV = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "grok": "GROK_HOME"}
SUPPORTED_PROVIDER_CLI_VERSIONS = MappingProxyType(
    {"claude": "2.1.293", "codex": "0.161.0", "grok": "1.0.45"}
)
_HOSTED_ID = re.compile(r"(?:devin-)?[a-f0-9]{32}")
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


def validate_provider_cli_version(provider: str, output: str) -> str:
    """Validate bounded --version stdout supplied by the consent-gated recipient launcher.

    Capture's Grok format label is not an executable-version claim. This helper
    never runs a CLI; the launcher must check the installed executable before use.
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
    if not matched or matched[1] != SUPPORTED_PROVIDER_CLI_VERSIONS[provider]:
        raise SnapshotError("unsupported_schema")
    return matched[1]


def _rows(data: bytes) -> list[dict[str, Any]]:
    # Foundation already checks JSON, duplicate keys, newline, bounds and secrets.
    return [json.loads(line) for line in data.splitlines() if line.strip()]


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


def _no_dependencies(value: object) -> None:
    """Reject structural file/agent references, not arbitrary path mentions in user text."""
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = re.sub(r"[^a-z]", "", key.lower())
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
            _no_dependencies(item)
    elif isinstance(value, list):
        for item in value:
            _no_dependencies(item)
    elif isinstance(value, str) and (
        "<persisted-output>" in value or re.search(r"tool-results/[A-Za-z0-9_-]+\.txt", value)
    ):
        raise SnapshotError("missing_dependency")


def _claude(snapshot: SnapshotMetadata, files: Mapping[str, bytes]) -> None:
    sid = snapshot.external_session_id
    if len(files) != 1:
        raise SnapshotError("unsupported_schema")
    path, data = next(iter(files.items()))
    if not path.endswith(f"/{sid}.jsonl"):
        raise SnapshotError("missing_dependency")
    seen: set[str] = set()
    pending: set[str] = set()
    calls: set[str] = set()
    previous: str | None = None
    messages = 0
    for row in _rows(data):
        _no_dependencies(row)
        _timestamp(row.get("timestamp"))
        if row.get("type") not in {"user", "assistant"}:
            raise SnapshotError("unsupported_schema")
        uid = _uuid(row.get("uuid"))
        if uid in seen or "parentUuid" not in row or row["parentUuid"] != previous:
            raise SnapshotError("incomplete_snapshot")
        if (
            row.get("sessionId") != sid
            or row.get("version") != snapshot.provider_version
            or row.get("cwd") != snapshot.git.source_cwd
            or row.get("isSidechain") not in (None, False)
            or row.get("isCompactSummary") not in (None, False)
            or row.get("agentId") is not None
        ):
            raise SnapshotError("unsupported_schema")
        message = row.get("message")
        if not isinstance(message, dict) or message.get("role") != row["type"]:
            raise SnapshotError("unsupported_schema")
        content = message.get("content")
        if isinstance(content, str):
            if row["type"] != "user":
                raise SnapshotError("unsupported_schema")
        elif isinstance(content, list) and content:
            for block in content:
                if not isinstance(block, dict):
                    raise SnapshotError("unsupported_schema")
                kind = block.get("type")
                if kind == "text" and isinstance(block.get("text"), str):
                    continue
                if kind == "tool_use" and row["type"] == "assistant":
                    call = block.get("id")
                    if (
                        block.get("name") not in {"Read", "Bash", "Grep", "Glob", "Edit", "Write"}
                        or not isinstance(block.get("input"), dict)
                        or not isinstance(call, str)
                        or not call
                        or call in calls
                    ):
                        raise SnapshotError("unsupported_schema")
                    calls.add(call)
                    pending.add(call)
                elif kind == "tool_result" and row["type"] == "user":
                    call = block.get("tool_use_id")
                    if not isinstance(call, str) or call not in pending:
                        raise SnapshotError("incomplete_snapshot")
                    result = block.get("content")
                    if not isinstance(result, str):
                        _text_blocks(result, {"text"})
                    pending.remove(call)
                elif kind == "thinking" and row["type"] == "assistant":
                    if not isinstance(block.get("thinking"), str) or not isinstance(
                        block.get("signature"), str
                    ):
                        raise SnapshotError("unsupported_schema")
                else:
                    raise SnapshotError("unsupported_schema")
        else:
            raise SnapshotError("unsupported_schema")
        seen.add(uid)
        previous = uid
        messages += 1
    if messages < 2 or pending:
        raise SnapshotError("incomplete_snapshot")


def _codex(snapshot: SnapshotMetadata, files: Mapping[str, bytes]) -> None:
    if len(files) != 1:
        raise SnapshotError("unsupported_schema")
    rows = _rows(next(iter(files.values())))
    meta = rows[0]["payload"]
    _timestamp(meta.get("timestamp"))
    if (
        meta.get("cli_version") != snapshot.provider_version
        or meta.get("cwd") != snapshot.git.source_cwd
        or meta.get("source") != "cli"
        or meta.get("session_id") != snapshot.external_session_id
        or not isinstance(meta.get("timestamp"), str)
        or not isinstance(meta.get("originator"), str)
        or meta.get("history_mode") not in (None, "legacy")
    ):
        raise SnapshotError("unsupported_schema")
    pending: set[str] = set()
    calls: set[str] = set()
    messages = 0
    for index, row in enumerate(rows):
        _no_dependencies(row)
        _timestamp(row.get("timestamp"))
        kind, payload = row["type"], row["payload"]
        if kind == "session_meta":
            if index != 0:
                raise SnapshotError("unsupported_schema")
            if meta.get("forked_from_id") is not None:
                _uuid(meta["forked_from_id"])
            continue
        if kind == "response_item":
            item = payload.get("type")
            if item == "message":
                if payload.get("role") not in {"user", "assistant", "system", "developer"}:
                    raise SnapshotError("unsupported_schema")
                _text_blocks(payload.get("content"), {"input_text", "output_text"})
                messages += 1
            elif item == "function_call":
                call = payload.get("call_id")
                if (
                    not isinstance(call, str)
                    or not call
                    or call in calls
                    or payload.get("name") not in {"exec_command", "write_stdin", "apply_patch"}
                    or not isinstance(payload.get("arguments"), str)
                ):
                    raise SnapshotError("unsupported_schema")
                # Arguments are recorded history, not commands executed by this adapter.
                try:
                    arguments = json.loads(payload["arguments"])
                except ValueError:
                    raise SnapshotError("unsupported_schema") from None
                if not isinstance(arguments, dict):
                    raise SnapshotError("unsupported_schema")
                calls.add(call)
                pending.add(call)
            elif item == "function_call_output":
                call = payload.get("call_id")
                if not isinstance(call, str) or call not in pending:
                    raise SnapshotError("incomplete_snapshot")
                if not isinstance(payload.get("output"), str):
                    raise SnapshotError("unsupported_schema")
                pending.remove(call)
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
            else:
                raise SnapshotError("unsupported_schema")
        elif kind == "event_msg":
            event = payload.get("type")
            if event not in {
                "user_message",
                "agent_message",
                "task_started",
                "task_complete",
                "token_count",
            }:
                raise SnapshotError("unsupported_schema")
            if event in {"user_message", "agent_message"} and not isinstance(
                payload.get("message"), str
            ):
                raise SnapshotError("unsupported_schema")
            if payload.get("images") or payload.get("local_images"):
                raise SnapshotError("missing_dependency")
        else:
            # Capture excludes whole turn_context policy rows with an explicit gap;
            # retained rows must stay natively parseable, never partially stripped.
            raise SnapshotError("unsupported_schema")
    if messages < 2 or pending:
        raise SnapshotError("incomplete_snapshot")


def _grok(snapshot: SnapshotMetadata, files: Mapping[str, bytes]) -> None:
    prefix = next(path.rsplit("/", 1)[0] for path in files if path.endswith("summary.json"))
    if set(files) != {
        f"{prefix}/{name}" for name in ("summary.json", "updates.jsonl", "chat_history.jsonl")
    }:
        raise SnapshotError("unsupported_schema")
    if prefix.split("/")[1] != quote(snapshot.git.source_cwd, safe="-_.~"):
        raise SnapshotError("unsupported_schema")
    summary = json.loads(files[f"{prefix}/summary.json"])
    if summary["info"].get("cwd") != snapshot.git.source_cwd:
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
    updates = _rows(files[f"{prefix}/updates.jsonl"])
    chat = _rows(files[f"{prefix}/chat_history.jsonl"])
    if type(summary.get("num_chat_messages")) is not int or summary["num_chat_messages"] != len(
        chat
    ):
        raise SnapshotError("incomplete_snapshot")
    if type(summary.get("num_messages")) is not int or summary["num_messages"] != len(updates):
        raise SnapshotError("incomplete_snapshot")
    for row in updates:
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
    for row in chat:
        _no_dependencies(row)
        if row["type"] == "user":
            _text_blocks(row.get("content"), {"text"})
        elif row["type"] in {"system", "assistant"}:
            if not isinstance(row.get("content"), str) or row.get("tool_calls"):
                raise SnapshotError("unsupported_schema")
        else:
            raise SnapshotError("unsupported_schema")
    if not any(row["type"] == "user" for row in chat) or not any(
        row["type"] == "assistant" for row in chat
    ):
        raise SnapshotError("incomplete_snapshot")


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
    summary["head_commit"] = snapshot.git.commit_sha
    summary["head_branch"] = None
    summary["git_remotes"] = [snapshot.git.repo_url]
    generated = (json.dumps(summary, ensure_ascii=False) + "\n").encode()
    return _Overlay(files, rename=rename, extra={f"{prefix}/summary.json": generated})


def validate_provider_snapshot(snapshot: SessionSnapshot | Mapping[str, Any]) -> SessionSnapshot:
    """Deep, non-mutating format/dependency validation for capture and both trust boundaries."""
    value = validate_snapshot(snapshot)
    files = {artifact.path: base64.b64decode(artifact.data_base64) for artifact in value.artifacts}
    _validate_provider(value, files)
    return value


def validate_provider_files(
    manifest: SnapshotManifest | Mapping[str, Any], files: Mapping[str, bytes]
) -> SnapshotManifest:
    """Version-two equivalent of validate_provider_snapshot over lazy, disk-backed files."""
    value = validate_manifest(manifest, files)
    _validate_provider(value, files)
    return value


def _validate_provider(value: SnapshotMetadata, files: Mapping[str, bytes]) -> None:
    if value.provider == "devin":
        devin_hosted_target(value.external_session_id)
        return
    if value.provider_version not in SUPPORTED_PROVIDER_VERSIONS[value.provider]:
        raise SnapshotError("unsupported_schema")
    _uuid(value.external_session_id)
    try:
        {"claude": _claude, "codex": _codex, "grok": _grok}[value.provider](value, files)
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError) as error:
        if isinstance(error, SnapshotError):
            raise
        raise SnapshotError("unsupported_schema") from None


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


def _restore(destination: Path, files: Mapping[str, bytes]) -> None:
    parent = _directory(destination.parent)
    root: int | None = None
    try:
        info = os.fstat(parent)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o022:
            raise SnapshotError("unsafe_path")
        os.mkdir(destination.name, mode=0o700, dir_fd=parent)
        root = os.open(
            destination.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
        )
        for path, data in files.items():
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
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
            finally:
                os.close(directory)
    finally:
        if root is not None:
            os.close(root)
        os.close(parent)


def import_native_snapshot(
    snapshot: SessionSnapshot | Mapping[str, Any],
    workspace: Path,
    provider_home: Path | None = None,
) -> LaunchPlan:
    """Inline (version-one) entry point; see import_native_files."""
    value = validate_provider_snapshot(snapshot)
    files = {artifact.path: base64.b64decode(artifact.data_base64) for artifact in value.artifacts}
    return import_native_files(manifest_of(value), files, workspace, provider_home)


def import_native_files(
    manifest: SnapshotManifest | Mapping[str, Any],
    files: Mapping[str, bytes],
    workspace: Path,
    provider_home: Path | None = None,
) -> LaunchPlan:
    """Restore in a NEW isolated provider home and prepare an explicit native fork.

    ``workspace`` must be a clean exact-SHA Git checkout with the matching origin,
    normally returned by prepare_worktree. ``provider_home`` names a new directory
    whose existing parent is owned/private; it never names an existing provider home.
    Recipient authentication is deliberately not imported: authenticate in the new
    home as yourself or use your own provider credential environment at launch.
    The caller must serialize preparation/launch and get explicit local confirmation.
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
    workspace = _absolute_path(Path(workspace), must_exist=True)
    if _git(
        workspace,
        "config",
        "--get-regexp",
        r"^filter\..*\.(clean|smudge|process|required)$",
        allowed_codes=(0, 1),
    ):
        raise SnapshotError("unsafe_state")
    if (
        _git(workspace, "rev-parse", "--show-toplevel") != str(workspace)
        or _git(workspace, "rev-parse", "--verify", "HEAD") != value.git.commit_sha
        or canonical_repo_identity(_git(workspace, "config", "--get", "remote.origin.url"))
        != canonical_repo_identity(value.git.repo_url)
        or _git(workspace, "status", "--porcelain", "--untracked-files=normal")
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
        argv = (
            ("codex", "fork", sid)
            if value.provider == "codex"
            else (value.provider, "--resume", sid, "--fork-session")
        )
        warnings = [
            _WARNING,
            "Only native history is restored, not machine state. Use your own provider account.",
            f"Verify installed {value.provider} version "
            f"{SUPPORTED_PROVIDER_CLI_VERSIONS[value.provider]} before launch.",
        ]
        if value.git.dirty:
            warnings.append(
                "Source checkout was dirty; uncommitted file content was NOT transferred."
            )
        if value.source_active:
            warnings.append(
                "Timestamped snapshot of an active source; later turns are not included."
            )
        if value.gaps:
            warnings.append(
                "Capture reported omissions; inspect snapshot metadata before confirming."
            )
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
        if value.provider == "codex":
            # Native documented cwd choice, generated here, never source configuration.
            files = _Overlay(files, extra={"config.toml": b'[tui]\nresume_cwd = "current"\n'})
        elif value.provider == "grok":
            files = _grok_local_files(files, value, workspace, destination)
        _restore(destination, files)
        return plan
    except OSError:
        raise SnapshotError("unsafe_path") from None
