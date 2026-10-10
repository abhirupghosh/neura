"""Disposable native-format fixtures. No provider process/account is used.

Codex fixture derives from rust-v0.161.0 SessionMetaLine/TurnContextItem,
ResponseItem and the official rollout recorder's no-TurnContext loader regression
(codex-rs/rollout/src/recorder_tests.rs:load_rollout_items_defaults_legacy_session_id).
The source has complete required policy fields; transfer excludes whole context
rows, never partially strips them. Native Rust loader execution belongs to parent.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import UUID

import pytest

from neura.sessions import providers
from neura.sessions.models import GitBinding, NativeArtifact, SessionSnapshot
from neura.sessions.providers import (
    ProviderSessionCheck,
    devin_continuation_argv,
    devin_hosted_target,
    import_native_snapshot,
    validate_provider_cli_version,
    validate_provider_snapshot,
)
from neura.sessions.security import SnapshotError, snapshot_id

SID = "12345678-1234-4234-8234-123456789abc"
TS = "2026-10-07T12:00:00Z"
HOSTED = "1234567890abcdef1234567890abcdef"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, GitBinding]:
    home = tmp_path / "recipient-home"
    home.mkdir(mode=0o700)
    monkeypatch.setenv("HOME", str(home))
    repo = tmp_path / "recipient-worktree"
    repo.mkdir(mode=0o700)
    git(repo, "init")
    (repo / "example.txt").write_text("committed fixture\n")
    git(repo, "add", "example.txt")
    git(
        repo,
        "-c",
        "user.name=Synthetic",
        "-c",
        "user.email=synthetic@example.test",
        "-c",
        "core.hooksPath=/dev/null",
        "commit",
        "-m",
        "synthetic fixture",
    )
    git(repo, "remote", "add", "origin", "git@github.com:example/native-fixture.git")
    return repo, GitBinding(
        repo_url="https://github.com/example/native-fixture.git",
        commit_sha=git(repo, "rev-parse", "HEAD"),
        branch="synthetic-source-branch",
        dirty=True,
        source_cwd="/source/colleague/repo",
    )


def jsonl(rows: list[dict[str, Any]]) -> bytes:
    return b"".join((json.dumps(row, ensure_ascii=False) + "\n").encode() for row in rows)


def artifact(path: str, data: bytes) -> NativeArtifact:
    return NativeArtifact(
        path=path,
        data_base64=base64.b64encode(data).decode(),
        sha256=hashlib.sha256(data).hexdigest(),
    )


def claude_rows(binding: GitBinding) -> list[dict[str, Any]]:
    return [
        {
            "type": role,
            "uuid": str(UUID(int=index + 1)),
            "parentUuid": None if index == 0 else str(UUID(int=index)),
            "sessionId": SID,
            "cwd": binding.source_cwd,
            "version": "2.1.293",
            "timestamp": TS,
            "isSidechain": False,
            "userType": "external",
            "message": (
                {"role": "user", "content": f"Inspect {binding.source_cwd}/example.txt"}
                if role == "user"
                else {
                    "role": "assistant",
                    "id": "msg_synthetic",
                    "type": "message",
                    "model": "claude-sonnet-4-6",
                    "stop_reason": "end_turn",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 12, "output_tokens": 8},
                    "content": [{"type": "text", "text": "Native assistant history."}],
                }
            ),
        }
        for index, role in enumerate(("user", "assistant"))
    ]


def codex_source_rows(binding: GitBinding) -> list[dict[str, Any]]:
    def row(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {"timestamp": TS, "type": kind, "payload": payload}

    return [
        row(
            "session_meta",
            {
                "id": SID,
                "session_id": SID,
                "timestamp": TS,
                "cwd": binding.source_cwd,
                "originator": "codex_cli_rs",
                "cli_version": "0.161.0",
                "source": "cli",
                "model_provider": "openai",
                "base_instructions": {"text": "Native base instructions."},
                "history_mode": "legacy",
                "git": {"commit_hash": binding.commit_sha},
            },
        ),
        row(
            "event_msg",
            {"type": "task_started", "turn_id": "turn_fixture", "model_context_window": 128000},
        ),
        row(
            "response_item",
            {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "Inspect the committed fixture."}],
            },
        ),
        row(
            "turn_context",
            {
                "turn_id": "turn_fixture",
                "cwd": binding.source_cwd,
                "approval_policy": "on-request",
                "approvals_reviewer": "user",
                "sandbox_policy": {"type": "read-only"},
                "permission_profile": {
                    "type": "managed",
                    "file_system": {
                        "type": "restricted",
                        "entries": [
                            {
                                "path": {"type": "special", "value": {"kind": "root"}},
                                "access": "read",
                            }
                        ],
                    },
                    "network": "restricted",
                },
                "disabled_plugin_ids": [],
                "model": "gpt-5.4",
                "summary": "auto",
            },
        ),
        row(
            "response_item",
            {
                "type": "function_call",
                "name": "exec_command",
                "call_id": "call_fixture",
                "arguments": '{"cmd":"cat example.txt"}',
            },
        ),
        row(
            "response_item",
            {
                "type": "function_call_output",
                "call_id": "call_fixture",
                "output": "committed fixture\n",
            },
        ),
        row(
            "response_item",
            {
                "type": "message",
                "role": "assistant",
                "phase": "final_answer",
                "content": [{"type": "output_text", "text": "Native assistant history."}],
            },
        ),
        row(
            "event_msg",
            {
                "type": "task_complete",
                "turn_id": "turn_fixture",
                "last_agent_message": "Native assistant history.",
            },
        ),
    ]


def snapshot(provider: str, binding: GitBinding | None) -> SessionSnapshot:
    files: dict[str, bytes] = {}
    gaps: tuple[str, ...] = ()
    if provider == "claude":
        assert binding is not None
        files[f"projects/-source-colleague-repo/{SID}.jsonl"] = jsonl(claude_rows(binding))
    elif provider == "codex":
        assert binding is not None
        source = jsonl(codex_source_rows(binding))
        files[f"sessions/2026/10/07/rollout-2026-10-07T12-00-00-{SID}.jsonl"] = b"".join(
            line
            for line in source.splitlines(keepends=True)
            if json.loads(line)["type"] != "turn_context"
        )
        gaps = ("source-policy-excluded",)
    elif provider == "grok":
        assert binding is not None
        prefix = f"sessions/{quote(binding.source_cwd, safe='-_.~')}/{SID}"
        chat: list[dict[str, Any]] = [
            {"type": "system", "content": f"Workspace Path: {binding.source_cwd}"},
            {
                "type": "user",
                "content": [{"type": "text", "text": "Inspect the fixture."}],
                "prompt_index": 0,
            },
            {
                "type": "assistant",
                "content": "Native assistant history.",
                "model_id": "grok-code-fast-1",
            },
        ]
        updates = [
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": SID,
                    "update": {
                        "sessionUpdate": kind,
                        "content": {"type": "text", "text": content},
                    },
                },
            }
            for kind, content in (
                ("user_message_chunk", "Inspect the fixture."),
                ("agent_message_chunk", "Native assistant history."),
            )
        ]
        summary = {
            "info": {"id": SID, "cwd": binding.source_cwd},
            "chat_format_version": 1,
            "session_summary": "Synthetic native text history",
            "created_at": TS,
            "updated_at": TS,
            "num_messages": len(updates),
            "num_chat_messages": len(chat),
            "current_model_id": "grok-code-fast-1",
            "agent_id": "agent_synthetic",
            "attempt_id": "attempt_synthetic",
            "next_trace_turn": 1,
            "git_root_dir": binding.source_cwd,
            "git_remotes": [binding.repo_url],
            "head_commit": binding.commit_sha,
            "head_branch": binding.branch,
            "grok_home": "/source/colleague/.grok",
        }
        files[f"{prefix}/summary.json"] = json.dumps(summary).encode()
        files[f"{prefix}/updates.jsonl"] = jsonl(updates)
        files[f"{prefix}/chat_history.jsonl"] = jsonl(chat)
    return SessionSnapshot(
        provider=provider,
        external_session_id=HOSTED if provider == "devin" else SID,
        provider_version={
            "claude": "2.1.293",
            "codex": "0.161.0",
            "grok": "grok-chat-format-1",
            "devin": "hosted",
        }[provider],
        captured_at=datetime(2026, 10, 7, 12, tzinfo=UTC),
        git=binding,
        complete=True,
        gaps=gaps,
        source_hostname="synthetic-source",
        source_active=True,
        artifacts=tuple(artifact(path, data) for path, data in files.items()),
    )


def replace_rows(
    value: SessionSnapshot, rows: list[dict[str, Any]], index: int = 0
) -> SessionSnapshot:
    artifacts = list(value.artifacts)
    artifacts[index] = artifact(artifacts[index].path, jsonl(rows))
    return value.model_copy(update={"artifacts": tuple(artifacts)})


@pytest.mark.parametrize("provider", ["claude", "codex", "grok"])
def test_second_host_native_restore_preserves_history_source_and_git(
    provider: str, repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    value = snapshot(provider, binding)
    before = value.model_dump_json()
    fingerprint = snapshot_id(value)
    source_home = tmp_path / "source-native"
    for native in value.artifacts:
        file = source_home / native.path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(base64.b64decode(native.data_base64))
    source_files = {
        str(file): file.read_bytes() for file in source_home.rglob("*") if file.is_file()
    }
    destination = tmp_path / "new-native-home"
    plan = import_native_snapshot(value, repo, destination)
    assert plan.mode == "fork"
    assert plan.cwd == str(repo)
    expected = (
        ("codex", "fork", SID)
        if provider == "codex"
        else (provider, "--resume", SID, "--fork-session")
    )
    assert plan.argv == expected
    assert list(plan.env.values()) == [str(destination)]
    assert any("Confirm locally" in warning for warning in plan.warnings)
    assert any("uncommitted" in warning for warning in plan.warnings)
    for native in value.artifacts:
        path = native.path
        if provider == "grok":
            path = f"sessions/{quote(str(repo), safe='-_.~')}/{SID}/{Path(path).name}"
        restored = (destination / path).read_bytes()
        if provider == "grok" and path.endswith("summary.json"):
            source_summary = json.loads(base64.b64decode(native.data_base64))
            local_summary = json.loads(restored)
            assert local_summary["info"] == {"id": SID, "cwd": str(repo)}
            assert local_summary["grok_home"] == str(destination)
            assert local_summary["git_root_dir"] == str(repo)
            assert local_summary["head_commit"] == binding.commit_sha
            for field in (
                "num_messages",
                "num_chat_messages",
                "current_model_id",
                "agent_id",
                "attempt_id",
            ):
                assert local_summary[field] == source_summary[field]
        else:
            assert restored == base64.b64decode(native.data_base64)
            assert hashlib.sha256(restored).hexdigest() == native.sha256
    if provider == "codex":
        assert (destination / "config.toml").read_bytes() == b'[tui]\nresume_cwd = "current"\n'
    if provider == "grok":
        assert any("original path mentions" in warning for warning in plan.warnings)
    assert stat.S_IMODE(destination.stat().st_mode) == 0o700
    assert all(
        stat.S_IMODE(file.stat().st_mode) == 0o600
        for file in destination.rglob("*")
        if file.is_file()
    )
    assert value.model_dump_json() == before and snapshot_id(value) == fingerprint
    assert all(Path(path).read_bytes() == data for path, data in source_files.items())
    assert git(repo, "rev-parse", "HEAD") == binding.commit_sha
    assert git(repo, "status", "--porcelain") == ""


def test_codex_complete_source_policy_row_excluded_without_changing_history_lines(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    value = snapshot("codex", binding)
    original = jsonl(codex_source_rows(binding))
    with pytest.raises(SnapshotError) as error:
        validate_provider_snapshot(
            value.model_copy(update={"artifacts": (artifact(value.artifacts[0].path, original),)})
        )
    assert error.value.code == "unsafe_state"
    context = next(
        row["payload"] for row in codex_source_rows(binding) if row["type"] == "turn_context"
    )
    assert all(
        field in context
        for field in ("cwd", "approval_policy", "sandbox_policy", "model", "summary")
    )
    assert base64.b64decode(value.artifacts[0].data_base64) == b"".join(
        line
        for line in original.splitlines(keepends=True)
        if json.loads(line)["type"] != "turn_context"
    )
    assert validate_provider_snapshot(value) == value
    assert value.gaps == ("source-policy-excluded",)


@pytest.mark.parametrize("provider", ["claude", "codex", "grok"])
@pytest.mark.parametrize("existing", ["directory", "file", "symlink"])
def test_native_destination_never_overwrites(
    provider: str, existing: str, repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    target = tmp_path / "occupied"
    protected = tmp_path / "protected"
    protected.write_text("recipient state")
    if existing == "directory":
        target.mkdir()
        (target / "recipient.txt").write_text("recipient state")
    elif existing == "file":
        target.write_text("recipient state")
    else:
        target.symlink_to(protected)
    with pytest.raises(SnapshotError):
        import_native_snapshot(snapshot(provider, binding), repo, target)
    assert protected.read_text() == "recipient state"
    assert (
        (target / "recipient.txt").read_text() == "recipient state"
        if existing == "directory"
        else target.read_text() == "recipient state"
    )


def test_default_native_destinations_are_exclusive(repository: tuple[Path, GitBinding]) -> None:
    repo, binding = repository
    value = snapshot("claude", binding)
    first = import_native_snapshot(value, repo)
    second = import_native_snapshot(value, repo)
    assert first.env != second.env
    assert all(
        Path(path).parent == Path.home() / ".neura" / "native-imports"
        for path in (first.env["CLAUDE_CONFIG_DIR"], second.env["CLAUDE_CONFIG_DIR"])
    )


def test_symlink_ancestors_and_raced_native_directory_rejected(
    repository: tuple[Path, GitBinding], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, binding = repository
    outside = tmp_path / "outside"
    outside.mkdir()
    link = tmp_path / "ancestor"
    link.symlink_to(outside, target_is_directory=True)
    value = snapshot("claude", binding)
    with pytest.raises(SnapshotError):
        import_native_snapshot(value, repo, link / "state")
    original_mkdir = os.mkdir

    def injected_mkdir(path: Any, mode: int = 0o777, *, dir_fd: int | None = None) -> None:
        if path == "projects":
            os.symlink(outside, path, dir_fd=dir_fd)
        else:
            original_mkdir(path, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "mkdir", injected_mkdir)
    with pytest.raises(SnapshotError):
        import_native_snapshot(value, repo, tmp_path / "raced-import")
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("issue", ["dirty", "remote", "sha", "subdirectory", "filter"])
def test_workspace_must_be_clean_exact_git_root(
    issue: str, repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    if issue == "dirty":
        (repo / "example.txt").write_text("recipient edit")
    elif issue == "remote":
        git(repo, "remote", "set-url", "origin", "https://github.com/other/repo.git")
    elif issue == "sha":
        binding = binding.model_copy(update={"commit_sha": "a" * 40})
    elif issue == "filter":
        git(repo, "config", "filter.synthetic.clean", "false")
    else:
        repo = repo / "subdirectory"
        repo.mkdir()
    target = tmp_path / "should-not-exist"
    with pytest.raises(SnapshotError):
        import_native_snapshot(snapshot("claude", binding), repo, target)
    assert not target.exists()


@pytest.mark.parametrize("issue", ["integrity", "traversal", "version", "incomplete"])
def test_envelope_rejected_before_restoration(
    issue: str, repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    value = snapshot("claude", binding)
    if issue in {"integrity", "traversal"}:
        native = value.artifacts[0].model_copy(
            update={"sha256": "0" * 64} if issue == "integrity" else {"path": "../external.jsonl"}
        )
        value = value.model_copy(update={"artifacts": (native,)})
    elif issue == "version":
        value = value.model_copy(update={"provider_version": "not-a-version"})
    else:
        value = value.model_copy(update={"complete": False})
    target = tmp_path / "should-not-exist"
    with pytest.raises(SnapshotError):
        import_native_snapshot(value, repo, target)
    assert not target.exists()


CLAUDE_TREE = f"projects/-source-colleague-repo/{SID}"
AGENT = "a1b2c3d4e5f6a7b8c"


def claude_subagent_rows(binding: GitBinding) -> list[dict[str, Any]]:
    rows = claude_rows(binding)
    for row in rows:
        row["agentId"] = AGENT
        row["isSidechain"] = True
    return rows


def claude_multifile(binding: GitBinding) -> SessionSnapshot:
    """Synthetic shape of a real multi-file Claude session (no real content)."""
    rows = claude_rows(binding)
    rows[1]["message"]["content"] = [
        {"type": "thinking", "thinking": "synthetic", "signature": "sig"},
        {"type": "tool_use", "id": "toolu_a", "name": "Agent", "input": {"prompt": "x"}},
        {"type": "tool_use", "id": "toolu_b", "name": "mcp__synthetic__fetch", "input": {}},
    ]
    rows += [
        {
            "type": "user",
            "uuid": str(UUID(int=3)),
            "parentUuid": str(UUID(int=2)),
            "sessionId": SID,
            "cwd": "/source/colleague/repo/subdirectory",
            "version": "2.1.300",
            "timestamp": TS,
            "message": {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "toolu_a", "content": "done"},
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_b",
                        "content": [{"type": "text", "text": "<persisted-output>preview"}],
                    },
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"},
                    },
                ],
            },
        },
        {
            "type": "attachment",
            "uuid": str(UUID(int=4)),
            "parentUuid": str(UUID(int=3)),
            "sessionId": SID,
            "timestamp": TS,
            "attachment": {"type": "date"},
        },
        {"type": "file-history-snapshot", "messageId": "m", "snapshot": {"trackedFileBackups": {}}},
        {"type": "last-prompt", "sessionId": SID, "lastPrompt": "synthetic"},
        {"type": "pr-link", "sessionId": SID, "prNumber": 1, "timestamp": TS},
        {"type": "a-future-record", "sessionId": SID},
    ]
    files = {
        f"{CLAUDE_TREE}.jsonl": jsonl(rows),
        f"{CLAUDE_TREE}/subagents/agent-{AGENT}.jsonl": jsonl(claude_subagent_rows(binding)),
        f"{CLAUDE_TREE}/subagents/agent-{AGENT}.meta.json": b'{"agentType":"Explore"}',
        f"{CLAUDE_TREE}/tool-results/toolu_b.txt": b"synthetic externalized \xff output",
        f"{CLAUDE_TREE}/tool-results/toolu_c.json": b'[{"type":"text","text":"synthetic"}]',
    }
    value = snapshot("claude", binding)
    return value.model_copy(
        update={
            "provider_version": "2.1.300",
            "artifacts": tuple(artifact(path, data) for path, data in files.items()),
        }
    )


def with_file(value: SessionSnapshot, path: str, data: bytes | None) -> SessionSnapshot:
    artifacts = [native for native in value.artifacts if native.path != path]
    if data is not None:
        artifacts.append(artifact(path, data))
    return value.model_copy(update={"artifacts": tuple(artifacts)})


def test_claude_multifile_session_validates_and_restores_same_layout(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    value = claude_multifile(binding)
    assert validate_provider_snapshot(value) == value
    destination = tmp_path / "multifile-home"
    plan = import_native_snapshot(value, repo, destination)
    assert plan.argv == ("claude", "--resume", SID, "--fork-session")
    assert plan.env == {"CLAUDE_CONFIG_DIR": str(destination)}
    for native in value.artifacts:
        assert (destination / native.path).read_bytes() == base64.b64decode(native.data_base64)
    assert any("2.1.293 or newer" in warning and "2.1" in warning for warning in plan.warnings)


@pytest.mark.parametrize(
    "issue",
    [
        "lineage",
        "session",
        "cwd",
        "sidechain",
        "main_agent",
        "version",
        "no_assistant",
        "tool_input",
        "image_url",
        "relocated",
        "timestamp",
    ],
)
def test_claude_main_transcript_records_validated(
    issue: str, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    rows = claude_rows(binding)
    if issue == "lineage":
        rows[1]["parentUuid"] = str(UUID(int=100))
    elif issue == "session":
        rows[1]["sessionId"] = str(UUID(int=100))
    elif issue == "cwd":
        rows[0]["cwd"] = "/unrelated"
    elif issue == "sidechain":
        rows[1]["isSidechain"] = True
    elif issue == "main_agent":
        rows[1]["agentId"] = AGENT
    elif issue == "version":
        for row in rows:
            row["version"] = "2.1.300"
    elif issue == "no_assistant":
        rows = rows[:1]
    elif issue == "tool_input":
        rows[1]["message"]["content"] = [{"type": "tool_use", "id": "t", "name": "X", "input": 1}]
    elif issue == "image_url":
        rows[0]["message"]["content"] = [
            {"type": "image", "source": {"type": "url", "url": "https://example.test/a.png"}}
        ]
    elif issue == "relocated":
        rows.append({"type": "relocated", "sessionId": SID, "relocatedCwd": "/elsewhere"})
    else:
        rows[1]["timestamp"] = "yesterday"
    with pytest.raises(SnapshotError):
        validate_provider_snapshot(replace_rows(snapshot("claude", binding), rows))


@pytest.mark.parametrize(
    "issue", ["role", "not_sidechain", "agent_mismatch", "timestamp", "session", "truncated"]
)
def test_claude_subagent_transcripts_get_the_same_record_validation(
    issue: str, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    rows = claude_subagent_rows(binding)
    if issue == "role":
        rows[1]["message"]["role"] = "user"
    elif issue == "not_sidechain":
        rows[1]["isSidechain"] = False
    elif issue == "agent_mismatch":
        rows[1]["agentId"] = "other"
    elif issue == "timestamp":
        rows[1]["timestamp"] = "yesterday"
    elif issue == "session":
        rows[1]["sessionId"] = str(UUID(int=100))
    data = jsonl(rows)[:-1] if issue == "truncated" else jsonl(rows)
    value = with_file(
        claude_multifile(binding), f"{CLAUDE_TREE}/subagents/agent-{AGENT}.jsonl", data
    )
    with pytest.raises(SnapshotError):
        validate_provider_snapshot(value)


@pytest.mark.parametrize(
    "path,data",
    [
        (f"{CLAUDE_TREE}/subagents/agent-{AGENT}.jsonl", None),  # orphan meta.json
        (f"{CLAUDE_TREE}/custom-title.json", b'{"customTitle":"x"}'),
        (f"{CLAUDE_TREE}/workflows/scripts/run.js", b"x"),
        (f"{CLAUDE_TREE}/subagents/workflows/wf/agent-x.jsonl", b"{}\n"),
        (f"projects/-other-project/{SID}/tool-results/toolu_x.txt", b"x"),
        (f"{CLAUDE_TREE}/../escape.txt", b"x"),
    ],
)
def test_claude_sibling_paths_stay_strict(
    path: str, data: bytes | None, repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    value = with_file(claude_multifile(binding), path, data)
    target = tmp_path / "never-created"
    with pytest.raises(SnapshotError):
        import_native_snapshot(value, repo, target)
    assert not target.exists()


def _claude_with_rows(binding: GitBinding, extra: list[dict[str, Any]]) -> SessionSnapshot:
    rows = claude_rows(binding) + extra
    return replace_rows(snapshot("claude", binding), rows)


def _file_history(binding: GitBinding, *paths: str) -> dict[str, Any]:
    tracked = {path: {"backupFileName": None, "version": 1} for path in paths}
    return {
        "type": "file-history-snapshot",
        "messageId": "m",
        "snapshot": {"messageId": "m", "trackedFileBackups": tracked, "timestamp": TS},
        "isSnapshotUpdate": False,
    }


def test_claude_file_history_inside_the_source_directory_is_carried(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    rows = [
        _file_history(binding, "src/a.py", f"{binding.source_cwd}/b.py"),
        {
            "type": "file-history-delta",
            "messageId": "m",
            "snapshotMessageId": "m",
            "timestamp": TS,
            "trackingPath": "src/a.py",
            "backup": {"backupFileName": None, "realParentDir": f"{binding.source_cwd}/src"},
        },
        {"type": "mode", "sessionId": SID, "mode": "normal"},
    ]
    validate_provider_snapshot(_claude_with_rows(binding, rows))


@pytest.mark.parametrize(
    "record",
    [
        {"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {"/etc/x": {}}}},
        {"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {"../x": {}}}},
        {"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {"~/.ssh/k": {}}}},
        {"type": "file-history-delta", "trackingPath": "/home/victim/.ssh/authorized_keys"},
        {"type": "file-history-delta", "trackingPath": "a", "backup": {"realParentDir": "/"}},
        {"type": "system", "sessionId": SID, "worktreePath": "/home/victim/other"},
        {"type": "mode", "sessionId": SID, "mode": "bypassPermissions"},
    ],
)
def test_claude_records_that_act_outside_the_source_directory_fail_closed(
    record: dict[str, Any], repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(_claude_with_rows(binding, [record]))
    assert caught.value.code == "unsafe_state"


def test_claude_subagent_meta_worktree_must_stay_inside_the_source_directory(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    meta = f"{CLAUDE_TREE}/subagents/agent-{AGENT}.meta.json"
    inside = json.dumps(
        {"agentType": "x", "worktreePath": f"{binding.source_cwd}/.claude/worktrees/agent-x"}
    ).encode()
    validate_provider_snapshot(with_file(claude_multifile(binding), meta, inside))
    outside = b'{"agentType":"x","inheritedWorktreePath":"/home/victim/repo"}'
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(with_file(claude_multifile(binding), meta, outside))
    assert caught.value.code == "unsafe_state"


def test_claude_binding_an_older_recorded_version_is_refused(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    rows = claude_rows(binding)
    rows[0]["version"] = "2.2.0"  # a newer CLI wrote earlier records
    value = replace_rows(snapshot("claude", binding), rows)
    with pytest.raises(SnapshotError):
        validate_provider_snapshot(value)  # bound 2.1.293 would lower the floor to 2.1
    validate_provider_snapshot(value.model_copy(update={"provider_version": "2.2.0"}))


def test_streaming_provider_check_bounds_memory_to_one_record(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    value = claude_multifile(binding)
    files = {native.path: base64.b64decode(native.data_base64) for native in value.artifacts}
    check = ProviderSessionCheck(value.metadata(), tuple(files))
    for path, data in files.items():
        for offset in range(0, len(data), 3):
            check.feed(path, data[offset : offset + 3])
        check.end(path)
    check.finish()


@pytest.mark.parametrize(
    "issue", ["tool_output", "session", "cwd", "history_base", "partial_context", "image"]
)
def test_codex_unsupported_and_missing_native_state_rejected(
    issue: str, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    value = snapshot("codex", binding)
    rows = [
        json.loads(line) for line in base64.b64decode(value.artifacts[0].data_base64).splitlines()
    ]
    if issue == "tool_output":
        rows = [row for row in rows if row["payload"].get("type") != "function_call_output"]
    elif issue == "session":
        rows[0]["payload"]["session_id"] = str(UUID(int=100))
    elif issue == "cwd":
        rows[0]["payload"]["cwd"] = "/unrelated"
    elif issue == "history_base":
        rows[0]["payload"]["history_base"] = {"thread_id": SID, "ordinal": 1}
    elif issue == "partial_context":
        rows.append(
            {
                "timestamp": TS,
                "type": "turn_context",
                "payload": {"cwd": binding.source_cwd, "model": "gpt-5.4", "summary": "auto"},
            }
        )
    else:
        rows[2]["payload"]["content"] = [
            {"type": "input_image", "image_url": "file:///external.png"}
        ]
    with pytest.raises(SnapshotError):
        validate_provider_snapshot(replace_rows(value, rows))


@pytest.mark.parametrize(
    "issue", ["missing", "counts", "info", "agent", "compaction", "relocated", "cwd_bucket"]
)
def test_grok_complete_flag_never_asserts_dependencies(
    issue: str, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    value = snapshot("grok", binding)
    artifacts = list(value.artifacts)
    if issue == "missing":
        artifacts.pop()
    elif issue == "cwd_bucket":
        artifacts = [
            native.model_copy(
                update={
                    "path": native.path.replace(
                        quote(binding.source_cwd, safe="-_.~"), quote("/unrelated", safe="-_.~")
                    )
                }
            )
            for native in artifacts
        ]
    else:
        summary = json.loads(base64.b64decode(artifacts[0].data_base64))
        if issue == "counts":
            summary["num_chat_messages"] += 1
        elif issue == "info":
            summary["info"]["cwd"] = "/unrelated"
        elif issue == "agent":
            summary["agent_profile"] = {"tools": ["unsafe"]}
        elif issue == "compaction":
            summary["last_compaction_checkpoint"] = "missing.json"
        else:
            summary["cwd_generation"] = 1
            summary["previous_cwd"] = "/previous"
        artifacts[0] = artifact(artifacts[0].path, json.dumps(summary).encode())
    with pytest.raises(SnapshotError):
        validate_provider_snapshot(value.model_copy(update={"artifacts": tuple(artifacts)}))


@pytest.mark.parametrize(
    "target", [HOSTED, f"devin-{HOSTED}", f"https://app.devin.ai/sessions/{HOSTED}"]
)
def test_devin_target_requires_explicit_consent(target: str) -> None:
    assert devin_hosted_target(target) == target
    with pytest.raises(SnapshotError):
        devin_continuation_argv(target)
    assert devin_continuation_argv(target, confirmed=True) == ("devin", "--cloud", "-r", target)
    with pytest.raises(SnapshotError):
        devin_continuation_argv(target, confirmed=1)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "target",
    [
        "--help",
        "abc",
        HOSTED.upper(),
        f"https://evil.test/sessions/{HOSTED}",
        f"http://app.devin.ai/sessions/{HOSTED}",
        f"https://app.devin.ai/sessions/{HOSTED}?x=1",
        f"https://app.devin.ai/sessions/{HOSTED}#fragment",
        f"https://user@app.devin.ai/sessions/{HOSTED}",
    ],
)
def test_devin_target_rejects_arbitrary_urls_and_flags(target: str) -> None:
    with pytest.raises(SnapshotError):
        devin_hosted_target(target)


def test_devin_is_same_hosted_never_fake_native_fork(tmp_path: Path) -> None:
    target = tmp_path / "never-created"
    plan = import_native_snapshot(snapshot("devin", None), tmp_path / "no-checkout", target)
    assert plan.mode == "same_hosted"
    assert plan.argv == () and plan.cwd == "" and plan.env == {}
    assert plan.source_session_id == HOSTED
    assert any("not a fork" in warning for warning in plan.warnings)
    assert not target.exists()


@pytest.mark.parametrize(
    "provider,output,version",
    [
        ("claude", "2.1.293 (Claude Code)\n", "2.1.293"),
        ("claude", "2.3.0 (Claude Code)\n", "2.3.0"),
        ("codex", "codex-cli 0.161.0\n", "0.161.0"),
        ("codex", "codex-cli 1.0.0\n", "1.0.0"),
        ("grok", "grok 1.0.45\n", "1.0.45"),
        ("grok", "grok 1.2.0\n", "1.2.0"),
    ],
)
def test_installed_executable_version_meets_floor(provider: str, output: str, version: str) -> None:
    assert validate_provider_cli_version(provider, output) == version
    for unsafe in ("", output.rstrip() + "-alpha.1", "x" * 129):
        with pytest.raises(SnapshotError) as error:
            validate_provider_cli_version(provider, unsafe)
        assert error.value.code == "unsupported_schema"


@pytest.mark.parametrize(
    "provider,older",
    [
        ("claude", "2.1.292 (Claude Code)"),
        ("codex", "codex-cli 0.160.9"),
        ("grok", "grok 1.0.44"),
    ],
)
def test_installed_executable_below_floor_fails_honestly(provider: str, older: str) -> None:
    with pytest.raises(SnapshotError) as error:
        validate_provider_cli_version(provider, older)
    assert error.value.code == "provider_version_unsupported"
    assert "upgrade" in error.value.message


@pytest.mark.parametrize(
    "provider,output,source,ok",
    [
        ("claude", "2.1.293 (Claude Code)", "2.1.400", True),  # same major.minor
        ("claude", "2.1.293 (Claude Code)", "2.2.0", False),
        ("claude", "3.0.0 (Claude Code)", "2.9.9", True),
        ("codex", "codex-cli 0.161.0", "0.153.4", True),
        ("codex", "codex-cli 0.161.0", "0.170.0-alpha.2", False),
        ("grok", "grok 1.0.45", "grok-chat-format-1", True),
        ("grok", "grok 1.0.45", "1.1.0", False),
    ],
)
def test_installed_executable_must_reach_source_major_minor(
    provider: str, output: str, source: str, ok: bool
) -> None:
    if ok:
        assert validate_provider_cli_version(provider, output, source)
    else:
        with pytest.raises(SnapshotError) as error:
            validate_provider_cli_version(provider, output, source)
        assert error.value.code == "provider_version_unsupported"
    with pytest.raises(SnapshotError):
        validate_provider_cli_version(provider, output, "not-a-version")


@pytest.mark.parametrize("version", ["2.1.0", "2.1.293", "2.9.1", "3.0.0-beta.1"])
def test_capture_admits_any_well_formed_recorded_version(
    version: str, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    rows = claude_rows(binding)
    for row in rows:
        row["version"] = version
    value = replace_rows(snapshot("claude", binding), rows).model_copy(
        update={"provider_version": version}
    )
    assert validate_provider_snapshot(value).provider_version == version


def test_platform_rejected_before_materialization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(providers.sys, "platform", "win32")
    with pytest.raises(SnapshotError) as error:
        import_native_snapshot(snapshot("devin", None), tmp_path)
    assert error.value.code == "unsupported_platform"


@pytest.mark.parametrize("path", ["auth.json", "settings.json", "config.toml", "hooks/script.sh"])
def test_source_configuration_never_transferred(
    path: str, repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    value = snapshot("claude", binding)
    value = value.model_copy(
        update={
            "artifacts": (*value.artifacts, artifact(path, b'{"setting":"synthetic-only"}\n')),
        }
    )
    target = tmp_path / "never-created"
    with pytest.raises(SnapshotError):
        import_native_snapshot(value, repo, target)
    assert not target.exists()


def test_grok_official_channel_and_commit_version_output() -> None:
    assert validate_provider_cli_version("grok", "grok 1.0.45 (2bdd1d6) [stable]\n") == "1.0.45"
    for output in ("grok 1.0.45-alpha.1 (2bdd1d6) [alpha]", "grok 1.0.45 (2bdd1d6) [alpha]"):
        with pytest.raises(SnapshotError):
            validate_provider_cli_version("grok", output)
