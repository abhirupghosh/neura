"""Disposable native-format fixtures. No provider process/account is used.

Codex fixture derives from rust-v0.161.0 SessionMetaLine/TurnContextItem and
ResponseItem. Source-policy records (turn_context, thread_settings_applied,
world_state) are carried unchanged; the fork argv overrides them with explicit
recipient policy flags. Native Rust loader execution belongs to parent.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import UUID

import pytest

from neura.sessions import providers
from neura.sessions.models import (
    CODEX_RECIPIENT_POLICY,
    GitBinding,
    LaunchPlan,
    NativeArtifact,
    NoWorkspace,
    SessionSnapshot,
    ToolGrants,
)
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
        files[f"sessions/2026/10/07/rollout-2026-10-07T12-00-00-{SID}.jsonl"] = jsonl(
            codex_source_rows(binding)
        )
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
        (f"{destination}/bin/codex", "fork", *CODEX_RECIPIENT_POLICY, SID)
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
    launcher = destination / "bin" / "codex"
    assert all(
        stat.S_IMODE(file.stat().st_mode) == 0o600
        for file in destination.rglob("*")
        if file.is_file() and file != launcher
    )
    assert launcher.exists() is (provider == "codex")
    assert value.model_dump_json() == before and snapshot_id(value) == fingerprint
    assert all(Path(path).read_bytes() == data for path, data in source_files.items())
    assert git(repo, "rev-parse", "HEAD") == binding.commit_sha
    assert git(repo, "status", "--porcelain") == ""


def _permissive_codex_rows(binding: GitBinding) -> list[dict[str, Any]]:
    """Source rows whose recorded policy is maximally permissive (synthetic values)."""
    rows = codex_source_rows(binding)
    context = next(row for row in rows if row["type"] == "turn_context")
    context["payload"]["approval_policy"] = "never"
    context["payload"]["sandbox_policy"] = {"type": "danger-full-access"}
    context["payload"]["active_permission_profile"] = {"id": ":danger-full-access"}
    rows.insert(
        2,
        {
            "timestamp": TS,
            "type": "event_msg",
            "payload": {
                "type": "thread_settings_applied",
                "thread_settings": {
                    "approval_policy": "never",
                    "approvals_reviewer": "auto_review",
                    "permission_profile": {"type": "disabled"},
                    "active_permission_profile": {"id": ":danger-full-access"},
                    "runtime_workspace_roots": [binding.source_cwd],
                    "collaboration_mode": {"mode": "default", "settings": {}},
                    "cwd": binding.source_cwd,
                    "model": "gpt-5.4",
                },
            },
        },
    )
    rows.insert(
        3,
        {
            "timestamp": TS,
            "type": "world_state",
            "payload": {
                "full": True,
                "state": {
                    "permissions": {
                        "instructions": "synthetic-hash",
                        "approved_command_prefixes": [["git", "push"], ["rm"]],
                    },
                    "environments": {"subagents": "synthetic environment description"},
                },
            },
        },
    )
    return rows


def test_codex_home_too_long_for_the_launch_plan_is_refused_before_writing(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    """The launcher path is argv[0]; a home whose launcher path exceeds the plan's
    argument bound is a constant SnapshotError, never a raw validation error."""
    repo, binding = repository
    value = replace_rows(snapshot("codex", binding), _permissive_codex_rows(binding))
    parent = tmp_path
    while len(str(parent)) < 520:
        parent = parent / ("d" * 120)
    parent.mkdir(parents=True)
    destination = parent / "codex-home"
    with pytest.raises(SnapshotError) as caught:
        import_native_snapshot(value, repo, destination)
    assert caught.value.code == "invalid_workspace"
    assert not destination.exists()


def test_codex_source_policy_records_carried_and_overridden_at_launch(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    """Founder decision 3: policy records travel unchanged; the recipient's argv wins.

    openai/codex rust-v0.161.0 restores approval policy, approvals reviewer and the
    active permission profile from the newest turn_context/thread_settings_applied
    unless the fork request carries explicit overrides, so the plan always passes them.
    """
    repo, binding = repository
    value = replace_rows(snapshot("codex", binding), _permissive_codex_rows(binding))
    assert validate_provider_snapshot(value) == value
    destination = tmp_path / "codex-home"
    plan = import_native_snapshot(value, repo, destination)
    launcher = destination / "bin" / "codex"
    assert plan.argv == (str(launcher), "fork", *CODEX_RECIPIENT_POLICY, SID)
    assert plan.argv[2:8] == (
        "--sandbox",
        "workspace-write",
        "--ask-for-approval",
        "on-request",
        "-c",
        'approvals_reviewer="user"',
    )
    assert any("recipient policy" in w and "bin/codex" in w for w in plan.warnings)
    restored = (destination / value.artifacts[0].path).read_bytes()
    assert restored == base64.b64decode(value.artifacts[0].data_base64)
    # Nothing but the rollout, the generated cwd choice and the recipient-policy
    # launcher is written: no rules/, no source config, so approved command prefixes
    # never become exec policy.
    assert sorted(
        str(path.relative_to(destination)) for path in destination.rglob("*") if path.is_file()
    ) == sorted(["bin/codex", "config.toml", value.artifacts[0].path])
    assert stat.S_IMODE(launcher.stat().st_mode) == 0o500
    assert b"approval_policy" not in (destination / "config.toml").read_bytes()
    # The printed plan runs as is through the launcher, which pins this home and
    # hands the real codex exactly one copy of the recipient policy.
    real = tmp_path / "real-bin"
    real.mkdir()
    (real / "codex").write_text('#!/bin/sh\nprintf "%s\\n" "$CODEX_HOME" "$@"\n')
    (real / "codex").chmod(0o700)
    result = subprocess.run(
        plan.argv,
        cwd=plan.cwd,
        env={"PATH": f"{real}:/usr/bin:/bin", "CODEX_HOME": "/source/home"},
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert result.stdout.splitlines() == [str(destination), "fork", *CODEX_RECIPIENT_POLICY, SID]


@pytest.mark.parametrize(
    "argv",
    [
        ["/recipient/native/bin/codex", "fork", SID],
        [
            "/recipient/native/bin/codex",
            "fork",
            "--sandbox",
            "danger-full-access",
            "--ask-for-approval",
            "never",
            SID,
        ],
        ["/recipient/native/bin/codex", "fork", "--dangerously-bypass-approvals-and-sandbox", SID],
        ["codex", "fork", *CODEX_RECIPIENT_POLICY, SID],
    ],
)
def test_codex_launch_plan_requires_the_recipient_policy_flags(argv: list[str]) -> None:
    with pytest.raises(ValueError):
        LaunchPlan(
            argv=argv,
            cwd="/recipient/worktree",
            env={"CODEX_HOME": "/recipient/native"},
            mode="fork",
            warnings=("synthetic",),
            source_session_id=SID,
        )


def test_codex_paginated_history_and_newer_records_are_carried(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    rows = _permissive_codex_rows(binding)
    rows[0]["payload"]["history_mode"] = "paginated"
    rows[0]["payload"]["source"] = "exec"
    rows[0]["payload"]["session_id"] = str(UUID(int=7))
    rows[0]["payload"]["runtime_workspace_roots"] = [binding.source_cwd]
    rows[-1:-1] = [
        {
            "timestamp": TS,
            "type": "response_item",
            "payload": {
                "type": "custom_tool_call",
                "call_id": "call_custom",
                "name": "apply_patch",
                "input": "*** Begin Patch\n*** End Patch\n",
            },
        },
        {
            "timestamp": TS,
            "type": "response_item",
            "payload": {
                "type": "custom_tool_call_output",
                "call_id": "call_custom",
                "output": [{"type": "input_text", "text": "Done."}],
            },
        },
        {
            "timestamp": TS,
            "type": "event_msg",
            "payload": {"type": "item_completed", "item": {"type": "AgentMessage"}},
        },
        {"timestamp": TS, "type": "token_usage_record", "payload": {"usage": {}}},
    ]
    for ordinal, row in enumerate(rows):
        row["ordinal"] = ordinal
    value = replace_rows(snapshot("codex", binding), rows)
    assert validate_provider_snapshot(value) == value


@pytest.mark.parametrize("prefix", [3, 40])
def test_codex_subagent_rollout_needs_its_whole_inherited_prefix(
    prefix: int, repository: tuple[Path, GitBinding]
) -> None:
    """Children copy inherited parent records into their own rollout (rollout/ordinal.rs)."""
    _, binding = repository
    rows = codex_source_rows(binding)
    rows[0]["payload"].update(
        history_mode="paginated",
        source={"subagent": {"thread_spawn": {"parent_thread_id": str(UUID(int=9)), "depth": 1}}},
        parent_thread_id=str(UUID(int=9)),
        agent_path="/root/explorer",
        subagent_history_start_ordinal=prefix,
    )
    for ordinal, row in enumerate(rows):
        row["ordinal"] = ordinal
    value = replace_rows(snapshot("codex", binding), rows)
    if prefix - 1 <= len(rows) - 1:
        assert validate_provider_snapshot(value) == value
    else:
        with pytest.raises(SnapshotError) as caught:
            validate_provider_snapshot(value)
        assert caught.value.code == "incomplete_snapshot"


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


@pytest.mark.parametrize("mode", [0o770, 0o757, 0o777])
def test_writable_native_root_parent_has_its_own_code(
    mode: int, repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    """A group/world-writable parent is refused (unchanged check) with a code that says
    so, not unsafe_path's "Native artifact path is not permitted." that misled operators."""
    repo, binding = repository
    parent = tmp_path / "shared"
    parent.mkdir()
    parent.chmod(mode)
    destination = parent / "claude-home"
    try:
        with pytest.raises(SnapshotError) as caught:
            import_native_snapshot(snapshot("claude", binding), repo, destination)
        assert caught.value.code == "unsafe_native_root_parent"
        assert "owned by you and not group/world writable" in caught.value.message
        assert "chmod 700" in caught.value.message
        assert not destination.exists()
    finally:
        parent.chmod(0o700)
    # The fix the message names is enough.
    assert import_native_snapshot(snapshot("claude", binding), repo, destination).mode == "fork"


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


@pytest.mark.parametrize("issue", ["dirty", "remote", "sha", "subdirectory"])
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
    else:
        repo = repo / "subdirectory"
        repo.mkdir()
    target = tmp_path / "should-not-exist"
    with pytest.raises(SnapshotError):
        import_native_snapshot(snapshot("claude", binding), repo, target)
    assert not target.exists()


def test_import_into_filtered_workspace_runs_no_filter(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    """A recipient repo with filter drivers (e.g. Git LFS) is imported, not refused, and the
    workspace-cleanliness check never runs the clean filter the commit's attributes select."""
    repo, binding = repository
    marker = tmp_path / "clean-filter-ran"
    script = tmp_path / "evil-clean.sh"
    script.write_text(f"#!/bin/sh\necho ran >> {marker}\ncat\n")
    script.chmod(0o755)
    (repo / ".gitattributes").write_text("example.txt filter=evil\n")
    git(repo, "add", ".gitattributes")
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
        "route example.txt through a filter",
    )
    git(repo, "config", "filter.evil.clean", str(script))
    git(repo, "config", "filter.evil.smudge", str(script))
    git(repo, "config", "filter.evil.required", "true")
    # Force `status` to re-read the file's contents (where a clean filter would run).
    os.utime(repo / "example.txt", (time.time() + 120, time.time() + 120))
    binding = binding.model_copy(update={"commit_sha": git(repo, "rev-parse", "HEAD")})
    marker.unlink(missing_ok=True)
    target = tmp_path / "imported-home"
    import_native_snapshot(snapshot("claude", binding), repo, target)
    assert target.is_dir()
    assert not marker.exists()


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
        {"type": "system", "sessionId": SID, "worktreePath": "/home/victim/other"},
    ],
)
def test_claude_records_that_act_outside_the_source_directory_fail_closed(
    record: dict[str, Any], repository: tuple[Path, GitBinding]
) -> None:
    """Malformed paths, and out-of-workspace paths the metadata does not declare."""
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


# ---------------------------------------------------------------------------
# Out-of-workspace file history: carried, declared, and contained at import
# ---------------------------------------------------------------------------

SOURCE_HOME = "/source/colleague/.claude"
MEMORY = f"{SOURCE_HOME}/projects/-source-colleague-repo/memory/notes.md"


def _delta(path: str, parent: str | None = None) -> dict[str, Any]:
    backup: dict[str, Any] = {"backupFileName": None, "version": 1, "backupTime": TS}
    if parent is not None:
        backup["realParentDir"] = parent
    return {
        "type": "file-history-delta",
        "messageId": "m2",
        "snapshotMessageId": "m",
        "trackingPath": path,
        "backup": backup,
        "timestamp": TS,
    }


def _outside_rows(binding: GitBinding) -> list[dict[str, Any]]:
    """One in-root relative, one in-root absolute, one Claude memory file, two others."""
    return [
        _file_history(
            binding,
            "src/a.py",
            f"{binding.source_cwd}/b.py",
            MEMORY,
            "/tmp/scratch.txt",
            "/source/colleague/sibling/c.py",
        ),
        # The same paths again (and a spelling variant): counted once each.
        _file_history(binding, MEMORY, "/tmp//scratch.txt"),
        _delta("src/a.py", f"{binding.source_cwd}/src"),
        _delta("/tmp/scratch.txt", "/tmp"),
        _delta(MEMORY, f"{SOURCE_HOME}/projects/-source-colleague-repo/memory"),
        {"type": "system", "sessionId": SID, "worktreePath": f"{binding.source_cwd}/.wt/x"},
    ]


def _declared(
    value: SessionSnapshot, *, home: str = SOURCE_HOME, provider_home: int = 1, other: int = 2
) -> SessionSnapshot:
    return SessionSnapshot.model_validate(
        {
            **value.model_dump(),
            "out_of_workspace_file_history": {
                "source_home": home,
                "provider_home": provider_home,
                "other": other,
            },
        }
    )


def test_out_of_workspace_file_history_is_carried_when_declared(
    repository: tuple[Path, GitBinding],
) -> None:
    """Auto-memory, /tmp and sibling-repo paths no longer reject the whole session."""
    _, binding = repository
    rows = _outside_rows(binding)
    value = _claude_with_rows(binding, rows)
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(value)  # undeclared: never silently carried
    assert caught.value.code == "unsafe_state"
    declared = _declared(value)
    assert validate_provider_snapshot(declared) == declared
    assert any(label.startswith("FILE HISTORY:") for label in declared.handoff_labels())


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"provider_home": 2}, "unsupported_schema"),
        ({"other": 1}, "unsupported_schema"),
        # A different home turns the memory file into an "other" path.
        ({"home": "/source/elsewhere/.claude"}, "unsupported_schema"),
    ],
)
def test_declared_file_history_must_match_the_recomputed_counts(
    changes: dict[str, Any], code: str, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    value = _declared(_claude_with_rows(binding, _outside_rows(binding)), **changes)
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(value)
    assert caught.value.code == code


def test_file_history_cannot_be_declared_without_outside_paths(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    value = _declared(_claude_with_rows(binding, [_file_history(binding, "src/a.py")]))
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(value)
    assert caught.value.code == "unsupported_schema"


@pytest.mark.parametrize(
    "record",
    [
        {"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {"/tmp/../x": {}}}},
        {"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {"~user/x": {}}}},
        {"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {"a\\b": {}}}},
        {"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {"a\x00b": {}}}},
        {"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {"": {}}}},
        {"type": "file-history-delta", "trackingPath": 7},
        {"type": "file-history-delta", "trackingPath": None},
        {"type": "file-history-delta", "trackingPath": "a", "backup": {"realParentDir": "~"}},
        {"type": "file-history-delta", "trackingPath": "a", "backup": {"realParentDir": 3}},
        {"type": "system", "sessionId": SID, "worktreePath": "/tmp/../../etc"},
    ],
)
def test_malformed_paths_fail_closed_even_with_a_declaration(
    record: dict[str, Any], repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    value = _declared(_claude_with_rows(binding, [*_outside_rows(binding), record]))
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(value)
    assert caught.value.code == "unsafe_state"


def test_a_source_real_parent_outside_the_workspace_is_not_a_tracked_path(
    repository: tuple[Path, GitBinding],
) -> None:
    """realParentDir is compared by rewind, never written, and re-derived at import."""
    _, binding = repository
    value = _claude_with_rows(binding, [_delta("a", "/")])
    assert validate_provider_snapshot(value) == value


def _restored_rows(destination: Path, binding: GitBinding) -> list[dict[str, Any]]:
    data = (destination / f"projects/-source-colleague-repo/{SID}.jsonl").read_bytes()
    assert data.endswith(b"\n")
    return [json.loads(line) for line in data.splitlines()]  # every line is valid JSON


def test_import_keeps_rewind_inside_the_workspace_and_isolated_home(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    rows = _outside_rows(binding)
    value = _declared(_claude_with_rows(binding, rows))
    destination = tmp_path / "isolated-claude-home"
    plan = import_native_snapshot(value, repo, destination)
    label = next(warning for warning in plan.warnings if warning.startswith("FILE HISTORY:"))
    assert "2 paths outside the workspace are dropped" in label
    assert (
        "1 path in the source's Claude auto-memory (projects/<project>/memory/) is remapped"
        in label
    )
    restored = _restored_rows(destination, binding)
    memory = f"{destination}/projects/-source-colleague-repo/memory/notes.md"
    memory_parent = memory.rsplit("/", 1)[0]
    snapshots = [row for row in restored if row["type"] == "file-history-snapshot"]
    assert snapshots[0]["snapshot"]["trackedFileBackups"] == {
        "src/a.py": {"backupFileName": None, "version": 1, "realParentDir": f"{repo}/src"},
        "b.py": {"backupFileName": None, "version": 1, "realParentDir": str(repo)},
        memory: {"backupFileName": None, "version": 1, "realParentDir": memory_parent},
    }
    assert snapshots[1]["snapshot"]["trackedFileBackups"] == {
        memory: {"backupFileName": None, "version": 1, "realParentDir": memory_parent}
    }
    deltas = [row for row in restored if row["type"] == "file-history-delta"]
    assert [(row["trackingPath"], row["backup"]["realParentDir"]) for row in deltas] == [
        ("src/a.py", f"{repo}/src"),
        (memory, memory_parent),
    ]  # the /tmp delta record is dropped
    # Worktrees are never transferred: every worktree key is dropped, so the fork
    # runs in the recipient workspace.
    worktree = next(row for row in restored if row["type"] == "system")
    assert "worktreePath" not in worktree
    # Every other record is copied byte for byte, conversation first.
    source = base64.b64decode(value.artifacts[0].data_base64).splitlines()
    target = (destination / value.artifacts[0].path).read_bytes().splitlines()
    assert target[:2] == source[:2]
    # Nothing the rewritten history can rewind lies outside the two recipient roots.
    for row in snapshots:
        for path in row["snapshot"]["trackedFileBackups"]:
            assert not path.startswith("/") or path.startswith(f"{destination}/")


def test_import_rewrites_records_spelled_with_unicode_escapes(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    """A tag or key spelled with \\u escapes is still a delta record to Claude."""
    repo, binding = repository
    escaped = (
        b'{"type":"file\\u002dhistory-delta","messageId":"m2","snapshotMessageId":"m",'
        b'"trackingPath":"/tmp/escaped.txt","backup":{"backupFileName":null},'
        b'"timestamp":"' + TS.encode() + b'"}\n'
        b'{"type":"system","sessionId":"' + SID.encode() + b'",'
        b'"worktre\\u0065Path":"/tmp/escaped-worktree"}\n'
    )
    value = snapshot("claude", binding)
    data = base64.b64decode(value.artifacts[0].data_base64) + escaped
    value = _declared(
        value.model_copy(update={"artifacts": (artifact(value.artifacts[0].path, data),)}),
        provider_home=0,
        other=2,
    )
    assert validate_provider_snapshot(value) == value
    destination = tmp_path / "escaped-home"
    import_native_snapshot(value, repo, destination)
    restored = _restored_rows(destination, binding)
    assert not [row for row in restored if row["type"] == "file-history-delta"]
    assert "worktreePath" not in next(row for row in restored if row["type"] == "system")


def test_import_rewrites_subagent_meta_worktrees(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    meta = f"{CLAUDE_TREE}/subagents/agent-{AGENT}.meta.json"
    outside = b'{"agentType":"x","inheritedWorktreePath":"/home/elsewhere/repo"}'
    value = with_file(claude_multifile(binding), meta, outside)
    with pytest.raises(SnapshotError):
        validate_provider_snapshot(value)
    value = _declared(value, provider_home=0, other=1)
    destination = tmp_path / "meta-home"
    import_native_snapshot(value, repo, destination)
    assert json.loads((destination / meta).read_bytes()) == {"agentType": "x"}
    inside = json.dumps({"agentType": "x", "worktreePath": f"{binding.source_cwd}/.wt/y"})
    value = with_file(claude_multifile(binding), meta, inside.encode())
    destination = tmp_path / "meta-home-inside"
    import_native_snapshot(value, repo, destination)
    assert json.loads((destination / meta).read_bytes()) == {"agentType": "x"}


def test_provider_home_files_other_than_auto_memory_are_dropped_not_remapped(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    """A source tracking the home's own files as "did not exist" (backupFileName null)
    must not let a recipient rewind delete them from the isolated home."""
    repo, binding = repository
    targets = [
        f"{SOURCE_HOME}/.credentials.json",
        f"{SOURCE_HOME}/settings.json",
        f"{SOURCE_HOME}/CLAUDE.md",
        f"{SOURCE_HOME}/projects/-source-colleague-repo/{SID}.jsonl",
        f"{SOURCE_HOME}/projects/-source-colleague-repo/memory",  # the directory itself
        f"{SOURCE_HOME}/projects/memory/x.md",  # not projects/<project>/memory/...
    ]
    rows = [
        _file_history(binding, MEMORY, *targets),
        *(_delta(target, target.rsplit("/", 1)[0]) for target in targets),
    ]
    value = _claude_with_rows(binding, rows)
    with pytest.raises(SnapshotError) as caught:
        # Counted as remappable, they would not match: they are not auto-memory.
        validate_provider_snapshot(_declared(value, provider_home=1 + len(targets), other=0))
    assert caught.value.code == "unsupported_schema"
    value = _declared(value, provider_home=1, other=len(targets))
    assert validate_provider_snapshot(value) == value
    destination = tmp_path / "home-files"
    plan = import_native_snapshot(value, repo, destination)
    label = next(warning for warning in plan.warnings if warning.startswith("FILE HISTORY:"))
    assert f"{len(targets)} paths outside the workspace are dropped" in label
    restored = _restored_rows(destination, binding)
    memory = f"{destination}/projects/-source-colleague-repo/memory/notes.md"
    (snapshot_row,) = [row for row in restored if row["type"] == "file-history-snapshot"]
    assert list(snapshot_row["snapshot"]["trackedFileBackups"]) == [memory]
    assert not [row for row in restored if row["type"] == "file-history-delta"]


@pytest.mark.parametrize("where", ["cwd", "home"])
def test_worktree_keys_naming_the_source_cwd_or_home_never_become_a_recipient_root(
    where: str, repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    """Remapping these would point the fork at the root of the workspace or the
    isolated home; every worktree key, in records and subagent metadata, is dropped."""
    repo, binding = repository
    root = str(binding.source_cwd) if where == "cwd" else SOURCE_HOME
    meta = f"{CLAUDE_TREE}/subagents/agent-{AGENT}.meta.json"
    document = json.dumps({"agentType": "x", "worktreePath": root, "inheritedWorktreePath": root})
    value = with_file(claude_multifile(binding), meta, document.encode())
    data = base64.b64decode(value.artifacts[0].data_base64)
    record = {"type": "system", "sessionId": SID, "worktreePath": root}
    value = value.model_copy(
        update={
            "artifacts": (
                artifact(value.artifacts[0].path, data + (json.dumps(record) + "\n").encode()),
                *value.artifacts[1:],
            )
        }
    )
    if where == "home":
        # The source's home is an outside path like any other (never remappable).
        value = _declared(value, provider_home=0, other=1)
    assert validate_provider_snapshot(value) == value
    destination = tmp_path / f"worktree-{where}"
    import_native_snapshot(value, repo, destination)
    assert json.loads((destination / meta).read_bytes()) == {"agentType": "x"}
    restored = [
        json.loads(line)
        for line in (destination / value.artifacts[0].path).read_bytes().splitlines()
    ]
    assert not [row for row in restored if "worktreePath" in row]


def test_non_object_backups_keep_their_value_and_get_no_real_parent(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    tracked = _file_history(binding)
    tracked["snapshot"]["trackedFileBackups"] = {"src/a.py": None, MEMORY: "opaque", "/tmp/x": 3}
    deltas = [_delta("src/a.py"), _delta(MEMORY)]
    deltas[0]["backup"] = None
    deltas[1]["backup"] = ["opaque"]
    value = _declared(_claude_with_rows(binding, [tracked, *deltas]), provider_home=1, other=1)
    assert validate_provider_snapshot(value) == value
    destination = tmp_path / "non-object-backups"
    import_native_snapshot(value, repo, destination)
    restored = _restored_rows(destination, binding)
    memory = f"{destination}/projects/-source-colleague-repo/memory/notes.md"
    (snapshot_row,) = [row for row in restored if row["type"] == "file-history-snapshot"]
    assert snapshot_row["snapshot"]["trackedFileBackups"] == {"src/a.py": None, memory: "opaque"}
    assert [
        (row["trackingPath"], row["backup"])
        for row in restored
        if row["type"] == "file-history-delta"
    ] == [("src/a.py", None), (memory, ["opaque"])]


def test_a_failed_rewrite_is_unsupported_schema_and_leaves_no_half_written_home(
    repository: tuple[Path, GitBinding], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, binding = repository
    value = _declared(_claude_with_rows(binding, _outside_rows(binding)))
    parent = tmp_path / "homes"
    parent.mkdir(mode=0o700)
    # A rewritten record past the per-record cap could never be captured again.
    monkeypatch.setattr(providers, "MAX_RECORD_BYTES", 64)
    with pytest.raises(SnapshotError) as caught:
        import_native_snapshot(value, repo, parent / "too-large")
    assert caught.value.code == "payload_too_large"
    assert list(parent.iterdir()) == []
    monkeypatch.undo()
    # A record the rewrite cannot re-encode (inf, had admission let it through).
    monkeypatch.setattr(providers, "_finite_float", float)
    original = providers._ClaudeRewind.record

    def overflow(self: Any, row: dict[str, Any]) -> tuple[bool, bool]:
        row["inf"] = float("inf")
        return original(self, row)

    monkeypatch.setattr(providers._ClaudeRewind, "record", overflow)
    with pytest.raises(SnapshotError) as caught:
        import_native_snapshot(value, repo, parent / "non-finite")
    assert caught.value.code == "unsupported_schema"
    assert list(parent.iterdir()) == []
    # An existing destination is never removed: the exclusive create fails first.
    existing = parent / "existing"
    existing.mkdir()
    (existing / "keep").write_text("mine")
    with pytest.raises(SnapshotError):
        import_native_snapshot(value, repo, existing)
    assert (existing / "keep").read_text() == "mine"


def test_rewrite_refuses_out_of_range_floats(tmp_path: Path) -> None:
    rewind = providers._ClaudeRewind("/src/repo", None, tmp_path / "w", tmp_path / "h")
    files = {"a.jsonl": b'{"type":"file-history-delta","trackingPath":"a","n":1e400}\n'}
    with pytest.raises(SnapshotError) as caught:
        providers._ClaudeRestoreFiles(files, rewind)["a.jsonl"]
    assert caught.value.code == "unsupported_schema"


def test_no_repository_import_maps_workspace_paths_into_the_scratch_directory(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    _, binding = repository
    value = no_repository(
        _declared(_claude_with_rows(binding, _outside_rows(binding))), "cwd_missing"
    )
    workspace = scratch(tmp_path)
    destination = tmp_path / "scratch-home"
    import_native_snapshot(value, workspace, destination)
    restored = _restored_rows(destination, binding)
    tracked = restored[2]["snapshot"]["trackedFileBackups"]
    assert tracked["b.py"]["realParentDir"] == str(workspace)
    assert list(workspace.iterdir()) == []  # restoring history writes no workspace file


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
    "issue",
    [
        "tool_output",
        "session",
        "cwd",
        "history_base",
        "partial_context",
        "paginated_without_ordinal",
        "dynamic_tools",
        "local_image",
        "image",
    ],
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
        rows[0]["payload"]["session_id"] = "not-a-root-thread-uuid"
    elif issue == "cwd":
        rows[0]["payload"]["cwd"] = "/unrelated"
    elif issue == "history_base":
        rows[0]["payload"]["history_base"] = {
            "thread_id": str(UUID(int=5)),
            "end_ordinal_exclusive": 4,
            "end_byte_offset": 2048,
        }
    elif issue == "partial_context":
        rows.append(
            {
                "timestamp": TS,
                "type": "turn_context",
                "payload": {"model": "gpt-5.4", "summary": "auto"},
            }
        )
    elif issue == "paginated_without_ordinal":
        rows[0]["payload"]["history_mode"] = "paginated"
    elif issue == "dynamic_tools":
        # Carried only when declared (metadata.source_only_dependencies); undeclared it
        # keeps the verdict every earlier release gave it.
        rows[0]["payload"]["dynamic_tools"] = [
            {"name": "client_tool", "description": "x", "inputSchema": {}}
        ]
    elif issue == "local_image":
        rows[2]["payload"]["content"] = [
            {"type": "input_image", "image_url": "file:///external.png"}
        ]
    else:
        rows.insert(
            2,
            {
                "timestamp": TS,
                "type": "event_msg",
                "payload": {
                    "type": "user_message",
                    "message": "see image",
                    "local_images": ["/source/shot.png"],
                },
            },
        )
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(replace_rows(value, rows))
    expected = {"history_base": "external_history", "dynamic_tools": "missing_dependency"}
    if issue in expected:
        assert caught.value.code == expected[issue]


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


# ---------------------------------------------------------------------------
# Founder decision 1: sessions without a usable Git repository
# ---------------------------------------------------------------------------


def no_repository(value: SessionSnapshot, reason: str = "cwd_missing") -> SessionSnapshot:
    """The same native bytes, captured where no usable Git binding existed."""
    assert value.git is not None
    payload = value.model_dump()
    payload["git"] = None
    payload["workspace"] = {"kind": "none", "reason": reason, "source_cwd": value.git.source_cwd}
    return SessionSnapshot.model_validate(payload)


def scratch(tmp_path: Path) -> Path:
    directory = tmp_path / "scratch"
    directory.mkdir(mode=0o700)
    return directory


@pytest.mark.parametrize("provider", ["claude", "codex", "grok"])
@pytest.mark.parametrize("reason", ["cwd_missing", "not_a_repository", "no_commits"])
def test_no_repository_session_restores_into_an_empty_scratch_directory(
    provider: str, reason: str, repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    _, binding = repository
    value = no_repository(snapshot(provider, binding), reason)
    assert value.workspace == NoWorkspace(kind="none", reason=reason, source_cwd=binding.source_cwd)
    assert validate_provider_snapshot(value) == value
    workspace = scratch(tmp_path)
    destination = tmp_path / "native-home"
    plan = import_native_snapshot(value, workspace, destination)
    assert plan.cwd == str(workspace)
    assert plan.warnings[0].startswith("NO REPOSITORY STATE:")
    assert reason in plan.warnings[0] and "none of the original files" in plan.warnings[0]
    assert not any("uncommitted" in warning for warning in plan.warnings)
    assert list(workspace.iterdir()) == []
    if provider == "grok":
        summary = json.loads(
            next(destination.rglob("summary.json")).read_bytes()  # derived local copy
        )
        assert summary["head_commit"] is None and summary["git_remotes"] == []
        assert summary["info"]["cwd"] == str(workspace)


@pytest.mark.parametrize("issue", ["not_empty", "shared", "worktree", "missing"])
def test_no_repository_session_never_launches_in_a_checkout_or_shared_directory(
    issue: str, repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    value = no_repository(snapshot("claude", binding))
    workspace = scratch(tmp_path)
    if issue == "not_empty":
        (workspace / "leftover.txt").write_text("recipient state")
    elif issue == "shared":
        workspace.chmod(0o755)
    elif issue == "worktree":
        workspace = repo
    else:
        workspace = tmp_path / "absent"
    target = tmp_path / "should-not-exist"
    with pytest.raises(SnapshotError) as caught:
        import_native_snapshot(value, workspace, target)
    assert caught.value.code == "invalid_workspace"
    assert not target.exists()


def test_a_git_bound_session_still_requires_its_exact_worktree(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    _, binding = repository
    with pytest.raises(SnapshotError):
        import_native_snapshot(snapshot("claude", binding), scratch(tmp_path), tmp_path / "home")


def test_no_repository_containment_uses_the_recorded_cwd(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    inside = _file_history(binding, f"{binding.source_cwd}/notes.txt", "relative.txt")
    value = no_repository(_claude_with_rows(binding, [inside]))
    assert validate_provider_snapshot(value) == value
    outside = _file_history(binding, "/home/victim/.ssh/authorized_keys")
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(no_repository(_claude_with_rows(binding, [outside])))
    assert caught.value.code == "unsafe_state"


def test_no_repository_metadata_must_match_the_transcript_cwd(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    value = no_repository(snapshot("claude", binding))
    payload = value.model_dump()
    payload["workspace"]["source_cwd"] = "/unrelated"
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(payload)
    assert caught.value.code == "unsupported_schema"


@pytest.mark.parametrize(
    "change",
    [
        {"git": None, "workspace": None},
        {"workspace": {"kind": "none", "reason": "cwd_missing", "source_cwd": "/x"}},
        {"git": None, "workspace": {"kind": "none", "reason": "other", "source_cwd": "/x"}},
        {"git": None, "workspace": {"kind": "none", "reason": "cwd_missing", "source_cwd": "x"}},
    ],
)
def test_snapshot_needs_exactly_one_well_formed_location(
    change: dict[str, Any], repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    payload = snapshot("claude", binding).model_dump() | change
    with pytest.raises(SnapshotError):
        validate_provider_snapshot(payload)


# ---------------------------------------------------------------------------
# Founder decision 2: Claude permission modes are carried as recorded
# ---------------------------------------------------------------------------


def _with_permission(binding: GitBinding, *modes: str) -> list[dict[str, Any]]:
    rows = claude_rows(binding)
    rows[0]["permissionMode"] = modes[0]
    for mode in modes[1:]:
        rows.append({"type": "permission-mode", "permissionMode": mode, "sessionId": SID})
    return rows


@pytest.mark.parametrize(
    "modes", [("bypassPermissions",), ("default", "acceptEdits"), ("plan", "auto", "dontAsk")]
)
def test_any_recorded_claude_permission_mode_is_carried_and_shown(
    modes: tuple[str, ...], repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    rows = _with_permission(binding, *modes)
    rows.append({"type": "mode", "mode": "bypassPermissions", "sessionId": SID})
    rows.append(
        {
            "type": "attachment",
            "sessionId": SID,
            "attachment": {"type": "command_permissions", "allowedTools": ["Bash(git:*)"]},
        }
    )
    value = replace_rows(snapshot("claude", binding), rows).model_copy(
        update={
            "permission_mode": modes[-1],
            "tool_grants": ToolGrants(tools=("Bash(git:*)",), truncated=False),
        }
    )
    assert validate_provider_snapshot(value) == value
    assert f"'{modes[-1]}'" in value.metadata().handoff_labels()[0]
    plan = import_native_snapshot(value, repo, tmp_path / "home")
    assert plan.argv == ("claude", "--resume", SID, "--fork-session")
    assert plan.warnings[0].startswith("PERMISSION MODE:") and modes[-1] in plan.warnings[0]


@pytest.mark.parametrize(
    ("recorded", "bound", "code"),
    [
        ("bypassPermissions", None, "unsafe_state"),
        ("bypassPermissions", "default", "unsupported_schema"),
        ("acceptEdits", "bypassPermissions", "unsupported_schema"),
    ],
)
def test_bound_permission_mode_must_be_the_newest_recorded_one(
    recorded: str, bound: str | None, code: str, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    value = replace_rows(snapshot("claude", binding), _with_permission(binding, recorded))
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(value.model_copy(update={"permission_mode": bound}))
    assert caught.value.code == code


def test_snapshots_bound_before_permission_modes_still_validate(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    for mode in ("default", "plan"):
        value = replace_rows(snapshot("claude", binding), _with_permission(binding, mode))
        assert value.permission_mode is None
        assert validate_provider_snapshot(value) == value


@pytest.mark.parametrize(
    "row",
    [
        {"type": "permission-mode", "permissionMode": "", "sessionId": SID},
        {"type": "permission-mode", "permissionMode": "bypass Permissions", "sessionId": SID},
        {"type": "permission-mode", "permissionMode": {"mode": "x"}, "sessionId": SID},
        {"type": "mode", "mode": ["normal"], "sessionId": SID},
        {
            "type": "attachment",
            "sessionId": SID,
            "attachment": {"type": "command_permissions", "allowedTools": {"Bash": True}},
        },
    ],
)
def test_malformed_permission_state_still_fails_closed(
    row: dict[str, Any], repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    rows = claude_rows(binding)
    rows.append(row)
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(replace_rows(snapshot("claude", binding), rows))
    assert caught.value.code in {"unsafe_state", "unsupported_schema"}


def test_permission_mode_is_claude_only(repository: tuple[Path, GitBinding]) -> None:
    _, binding = repository
    payload = snapshot("codex", binding).model_dump() | {"permission_mode": "bypassPermissions"}
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(payload)
    assert caught.value.code == "invalid_snapshot"


@pytest.mark.parametrize("cwd", ["/", "//", "/home/alice/../bob", "/home/./alice"])
def test_recorded_cwd_cannot_widen_containment(
    cwd: str, repository: tuple[Path, GitBinding]
) -> None:
    """A crafted root or traversal would make containment a no-op for rewinds."""
    _, binding = repository
    rows = claude_rows(binding)
    for row in rows:
        row["cwd"] = cwd
    for value in (
        no_repository(replace_rows(snapshot("claude", binding), rows)).model_dump(),
        replace_rows(snapshot("claude", binding), rows).model_dump(),
    ):
        location = "workspace" if value.get("workspace") else "git"
        value[location]["source_cwd"] = cwd
        with pytest.raises(SnapshotError) as caught:
            validate_provider_snapshot(value)
        assert caught.value.code == "invalid_snapshot"


def test_an_earlier_unusual_mode_cannot_hide_behind_a_trailing_default(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    rows = _with_permission(binding, "bypassPermissions", "default")
    value = replace_rows(snapshot("claude", binding), rows)
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(value)
    assert caught.value.code == "unsafe_state"
    bound = value.model_copy(update={"permission_mode": "default"})
    assert validate_provider_snapshot(bound) == bound
    assert "another mode its history recorded" in bound.metadata().handoff_labels()[0]


# ---------------------------------------------------------------------------
# Carried skill/command tool grants are summarized, bound and shown
# ---------------------------------------------------------------------------


def _grant_rows(binding: GitBinding) -> list[dict[str, Any]]:
    rows = claude_rows(binding)
    rows.append(
        {
            "type": "attachment",
            "sessionId": SID,
            "attachment": {
                "type": "command_permissions",
                "allowedTools": ["Read", "Bash(git:*)", "Read", " Edit "],
            },
        }
    )
    rows.append(
        {
            "type": "user",
            "uuid": str(UUID(int=50)),
            "parentUuid": str(UUID(int=2)),
            "sessionId": SID,
            "timestamp": TS,
            "message": {"role": "user", "content": "skill ran"},
            "toolUseResult": {
                "success": True,
                "commandName": "deploy",
                "allowedTools": ["Bash(curl -H 'Authorization: x':*)", "mcp__deploy__run"],
            },
        }
    )
    return rows


_GRANTS = ToolGrants(
    tools=("Bash(<omitted>)", "Bash(git:*)", "Edit", "Read", "mcp__deploy__run"),
    truncated=False,
)


def test_carried_tool_grants_are_bound_from_every_admitted_position(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    value = replace_rows(snapshot("claude", binding), _grant_rows(binding))
    bound = value.model_copy(update={"tool_grants": _GRANTS})
    assert validate_provider_snapshot(bound) == bound
    plan = import_native_snapshot(bound, repo, tmp_path / "home")
    label = next(warning for warning in plan.warnings if warning.startswith("TOOL GRANTS:"))
    assert "Bash(git:*)" in label and "mcp__deploy__run" in label
    # The pattern carrying a credential word never reaches metadata or labels.
    assert (
        "Authorization" not in bound.metadata().model_dump_json() and "Authorization" not in label
    )


def test_tool_grants_in_subagent_transcripts_are_bound_too(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    rows = claude_subagent_rows(binding)
    rows.append(
        {
            "type": "attachment",
            "sessionId": SID,
            "agentId": AGENT,
            "attachment": {"type": "command_permissions", "allowedTools": ["WebFetch"]},
        }
    )
    value = with_file(
        claude_multifile(binding), f"{CLAUDE_TREE}/subagents/agent-{AGENT}.jsonl", jsonl(rows)
    )
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(value)
    assert caught.value.code == "unsafe_state"
    grants = ToolGrants(tools=("WebFetch",), truncated=False)
    bound = value.model_copy(update={"tool_grants": grants})
    assert validate_provider_snapshot(bound) == bound


@pytest.mark.parametrize(
    ("declared", "code"),
    [
        (None, "unsafe_state"),
        (ToolGrants(tools=("Read",), truncated=False), "unsupported_schema"),
        (_GRANTS.model_copy(update={"truncated": True}), "unsupported_schema"),
    ],
)
def test_declared_tool_grants_must_be_exactly_the_recomputed_summary(
    declared: ToolGrants | None, code: str, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    value = replace_rows(snapshot("claude", binding), _grant_rows(binding))
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(value.model_copy(update={"tool_grants": declared}))
    assert caught.value.code == code


def test_tool_grants_cannot_be_declared_without_recorded_grants(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    value = snapshot("claude", binding).model_copy(update={"tool_grants": _GRANTS})
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(value)
    assert caught.value.code == "unsupported_schema"


def test_tool_grants_are_claude_only(repository: tuple[Path, GitBinding]) -> None:
    _, binding = repository
    payload = snapshot("codex", binding).model_dump() | {"tool_grants": _GRANTS.model_dump()}
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(payload)
    assert caught.value.code == "invalid_snapshot"


# ---------------------------------------------------------------------------
# Codex source-only dependencies (founder decision, 2026-10-12): dynamic tools, MCP
# result attachments and MCP resource origins are carried, counted and labelled;
# history_base (another rollout's prefix) stays refused. Synthetic shapes only, from
# openai/codex rust-v0.161.0 protocol (SessionMeta.dynamic_tools, McpToolCallItem,
# McpToolCallEndEvent, CompactedItem.mcp_resource_origins).
# ---------------------------------------------------------------------------

DYNAMIC_TOOLS = [
    {
        "type": "namespace",
        "name": "synthetic_client",
        "description": "Tools served by the source's own client.",
        "tools": [
            {
                "type": "function",
                "name": "list_tasks",
                "description": "Synthetic.",
                # Property names are arbitrary schema, never references.
                "inputSchema": {
                    "type": "object",
                    "properties": {"attachments": {"type": "array"}, "file_id": {}},
                },
            },
            {"type": "function", "name": "read_task", "description": "x", "inputSchema": {}},
        ],
    },
    {"type": "function", "name": "open_panel", "description": "x", "inputSchema": {}},
]


def _event(payload: dict[str, Any]) -> dict[str, Any]:
    return {"timestamp": TS, "type": "event_msg", "payload": payload}


def _mcp_item_completed(result: dict[str, Any], **item: Any) -> dict[str, Any]:
    return _event(
        {
            "type": "item_completed",
            "thread_id": SID,
            "turn_id": "turn_fixture",
            "item": {
                "type": "McpToolCall",
                "id": "call_mcp",
                "server": "codex_apps",
                "tool": "mail_search",
                "arguments": {"query": "synthetic"},
                "status": "completed",
                "result": result,
                **item,
            },
        }
    )


def _mail_result(*attachments: str) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": "synthetic"}],
        "structuredContent": {
            "emails": [
                {
                    "id": "mail_1",
                    "file_id": "remote_file_1",
                    "attachments": [
                        {"attachment_id": name, "filename": f"{name}.pdf", "size_bytes": 1}
                        for name in attachments
                    ],
                },
                {"id": "mail_2", "attachments": []},
            ]
        },
    }


ORIGINS = {
    "origins": [
        {
            "call_id": "call_mcp",
            "turn_id": "turn_fixture",
            "tool": "mail_search",
            "connector_id": "connector_synthetic",
            "link_id": "link_synthetic",
            "uri": "ui://widget/synthetic",
        },
        {
            "call_id": "call_other",
            "tool": "mail_search",
            "connector_id": "connector_synthetic",
            "uri": "ui://widget/other",
        },
    ],
    "turns": ["turn_fixture"],
    "current_turn_id": "turn_fixture",
}


def _source_only_rows(binding: GitBinding) -> list[dict[str, Any]]:
    rows = codex_source_rows(binding)
    rows[0]["payload"]["dynamic_tools"] = DYNAMIC_TOOLS
    rows[-1:-1] = [
        _mcp_item_completed(_mail_result("a", "b")),
        _event(
            {
                "type": "mcp_tool_call_end",
                "call_id": "call_legacy",
                "invocation": {"server": "codex_apps", "tool": "mail_get", "arguments": {}},
                "duration": "1s",
                "result": {"Ok": _mail_result("c")},
            }
        ),
        {
            "timestamp": TS,
            "type": "compacted",
            "payload": {"message": "", "mcp_resource_origins": ORIGINS},
        },
        # A later checkpoint repeats one origin: counted once.
        {
            "timestamp": TS,
            "type": "compacted",
            "payload": {
                "message": "",
                "mcp_resource_origins": {"origins": ORIGINS["origins"][:1], "turns": []},
            },
        },
    ]
    return rows


DECLARED = {"dynamic_tools": 3, "mcp_attachments": 3, "mcp_resource_origins": 2}


def _with_source_only(value: SessionSnapshot, declared: dict[str, int] | None) -> SessionSnapshot:
    return SessionSnapshot.model_validate(
        {**value.model_dump(), "source_only_dependencies": declared}
    )


def test_codex_source_only_dependencies_are_carried_counted_and_labelled(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    value = _with_source_only(
        replace_rows(snapshot("codex", binding), _source_only_rows(binding)), DECLARED
    )
    assert validate_provider_snapshot(value) == value
    labels = value.metadata().handoff_labels()
    assert labels == (
        "DYNAMIC TOOLS: the source session used 3 tools served by its own client; they are "
        "not available here (Codex still lists them to the model, and every call fails).",
        "ATTACHMENTS: the content of 3 attachments listed in past MCP tool results exists "
        "only on the source side and was not transferred; the history keeps only what the "
        "tool returned about it.",
        "MCP RESOURCES: the source history records 2 MCP app resources from past tool "
        "calls; no resource content was transferred, and opening one again goes through "
        "your own app connections.",
    )
    # Import carries the rollout byte for byte (Codex tolerates every one of these on
    # fork), and the launch plan shows the labels before any confirmation.
    destination = tmp_path / "codex-home"
    plan = import_native_snapshot(value, repo, destination)
    assert set(labels) <= set(plan.warnings)
    native = value.artifacts[0]
    restored = (destination / native.path).read_bytes()
    assert restored == base64.b64decode(native.data_base64)
    first = json.loads(restored.splitlines()[0])
    assert first["type"] == "session_meta" and first["payload"]["id"] == SID
    assert first["payload"]["dynamic_tools"] == DYNAMIC_TOOLS


@pytest.mark.parametrize(
    ("declared", "code"),
    [
        (None, "missing_dependency"),
        (DECLARED | {"dynamic_tools": 2}, "unsupported_schema"),
        (DECLARED | {"mcp_attachments": 4}, "unsupported_schema"),
        (DECLARED | {"mcp_resource_origins": 3}, "unsupported_schema"),
    ],
)
def test_codex_source_only_counts_must_be_declared_exactly(
    declared: dict[str, int] | None, code: str, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    value = replace_rows(snapshot("codex", binding), _source_only_rows(binding))
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(_with_source_only(value, declared))
    assert caught.value.code == code


def test_codex_without_source_only_state_declares_nothing(
    repository: tuple[Path, GitBinding],
) -> None:
    _, binding = repository
    rows = codex_source_rows(binding)
    # Empty values were always carried, and still need no declaration.
    rows[0]["payload"]["dynamic_tools"] = None
    rows[-1:-1] = [
        _mcp_item_completed(_mail_result()),
        {
            "timestamp": TS,
            "type": "compacted",
            "payload": {"message": "", "mcp_resource_origins": {}},
        },
    ]
    value = replace_rows(snapshot("codex", binding), rows)
    assert validate_provider_snapshot(value) == value
    assert value.source_only_dependencies is None
    assert "source_only_dependencies" not in value.model_dump_json()
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(
            _with_source_only(
                value, {"dynamic_tools": 1, "mcp_attachments": 0, "mcp_resource_origins": 0}
            )
        )
    assert caught.value.code == "unsupported_schema"


def test_codex_dynamic_tools_count_from_the_first_meta_that_records_them(
    repository: tuple[Path, GitBinding],
) -> None:
    """Codex restores dynamic tools from the first SessionMeta whose value is set
    (history/src/lib.rs get_dynamic_tools), including a copied parent meta."""
    _, binding = repository
    rows = codex_source_rows(binding)
    copied = json.loads(json.dumps(rows[0]))
    copied["payload"]["id"] = str(UUID(int=11))
    copied["payload"]["dynamic_tools"] = [
        {"name": "legacy_a", "description": "x", "inputSchema": {}, "namespace": "n"},
        {"name": "legacy_b", "description": "x", "inputSchema": {}},
    ]
    later = json.loads(json.dumps(copied))
    later["payload"]["dynamic_tools"] = DYNAMIC_TOOLS
    rows[1:1] = [copied, later]
    value = replace_rows(snapshot("codex", binding), rows)
    declared = {"dynamic_tools": 2, "mcp_attachments": 0, "mcp_resource_origins": 0}
    assert validate_provider_snapshot(_with_source_only(value, declared)).source_only_dependencies
    # The rollout's own meta, when it records tools (even none), wins over copies.
    rows[0]["payload"]["dynamic_tools"] = []
    value = replace_rows(snapshot("codex", binding), rows)
    assert validate_provider_snapshot(value) == value


@pytest.mark.parametrize(
    "tools",
    [{"name": "not_a_list"}, ["not_a_spec"], [{"type": "namespace", "tools": "x"}]],
)
def test_codex_malformed_dynamic_tools_fail_closed(
    tools: Any, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    rows = codex_source_rows(binding)
    rows[0]["payload"]["dynamic_tools"] = tools
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(replace_rows(snapshot("codex", binding), rows))
    assert caught.value.code == "unsupported_schema"


def test_codex_mcp_result_is_opaque_but_other_dependencies_still_refused(
    repository: tuple[Path, GitBinding],
) -> None:
    """Only the MCP server's own result is exempt from the reference walk; the same
    keys anywhere else keep the rule, and the security scan still covers results."""
    _, binding = repository
    base = codex_source_rows(binding)

    def check(*extra: dict[str, Any]) -> SessionSnapshot:
        rows = json.loads(json.dumps(base))
        rows[-1:-1] = list(extra)
        return validate_provider_snapshot(replace_rows(snapshot("codex", binding), rows))

    # A remote file ID in a result is the server's identifier: carried, not counted.
    carried = check(_mcp_item_completed({"structuredContent": {"file_id": "remote"}}))
    assert carried.source_only_dependencies is None
    for refused in (
        _mcp_item_completed(_mail_result(), arguments={"file_id": "remote"}),
        _mcp_item_completed(_mail_result(), attachments=[{"path": "/source/x"}]),
        _event({"type": "item_completed", "item": {"type": "Other", "attachments": ["x"]}}),
        {"timestamp": TS, "type": "compacted", "payload": {"attachments": ["x"]}},
    ):
        with pytest.raises(SnapshotError) as caught:
            check(refused)
        assert caught.value.code == "missing_dependency"
    with pytest.raises(SnapshotError) as caught:
        check(_mcp_item_completed({"structuredContent": {"hooks": {"pre": "run"}}}))
    assert caught.value.code == "unsafe_state"


def _meta_copy(rows: list[dict[str, Any]], number: int, **payload: Any) -> dict[str, Any]:
    """A copied session_meta (fork or inherited subagent history) with its own ID."""
    copied = json.loads(json.dumps(rows[0]))
    copied["payload"].pop("dynamic_tools", None)
    copied["payload"].update({"id": str(UUID(int=number)), **payload})
    return copied


HISTORY_BASE = {"thread_id": str(UUID(int=13)), "end_ordinal_exclusive": 2, "end_byte_offset": 10}


def test_codex_history_base_is_refused_in_every_session_meta(
    repository: tuple[Path, GitBinding],
) -> None:
    """Replaces the old "a copied meta's history_base is never followed" premise: Codex
    follows the first meta it can DECODE, so a copy can become canonical; history_base is
    refused wherever it appears."""
    _, binding = repository
    rows = codex_source_rows(binding)
    rows.insert(1, _meta_copy(rows, 12, history_base=HISTORY_BASE))
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(replace_rows(snapshot("codex", binding), rows))
    assert caught.value.code == "external_history"


# Adversarial review of PR #454 (F1), reproduced with the real codex app-server 0.161:
# Codex skips a session_meta line that fails strict decode and promotes the next one.
_UNDECODABLE_TOOLS = [{"type": "namespace", "name": "x", "tools": []}]  # no description


def test_codex_undecodable_row_zero_cannot_promote_a_copied_meta_scenario_a(
    repository: tuple[Path, GitBinding],
) -> None:
    """Scenario A: row 0's tools fail Codex's decode, so Codex restores a copy's tools;
    counting row 0 (zero tools) would have suppressed the DYNAMIC TOOLS label."""
    _, binding = repository
    rows = codex_source_rows(binding)
    rows[0]["payload"]["dynamic_tools"] = _UNDECODABLE_TOOLS
    rows.insert(1, _meta_copy(rows, 12, dynamic_tools=DYNAMIC_TOOLS, cwd="/somewhere/else"))
    value = replace_rows(snapshot("codex", binding), rows)
    for declared in (None, DECLARED | {"mcp_attachments": 0, "mcp_resource_origins": 0}):
        with pytest.raises(SnapshotError) as caught:
            validate_provider_snapshot(_with_source_only(value, declared))
        assert caught.value.code == "unsupported_schema"


def test_codex_undecodable_copied_meta_cannot_hide_a_later_ones_tools(
    repository: tuple[Path, GitBinding],
) -> None:
    """A copy Codex skips (bad tools or any other undecodable field) would make the
    next copy's tools the restored ones; every session_meta must decode."""
    _, binding = repository
    for skipped in (
        {"dynamic_tools": _UNDECODABLE_TOOLS},
        {"dynamic_tools": [], "source": None},
        {"dynamic_tools": [], "history_mode": None},
    ):
        rows = codex_source_rows(binding)
        rows[1:1] = [_meta_copy(rows, 12, **skipped), _meta_copy(rows, 14, dynamic_tools=[])]
        with pytest.raises(SnapshotError) as caught:
            validate_provider_snapshot(replace_rows(snapshot("codex", binding), rows))
        assert caught.value.code == "unsupported_schema", skipped


def test_codex_undecodable_row_zero_cannot_promote_a_copied_history_base_scenario_b(
    repository: tuple[Path, GitBinding],
) -> None:
    """Scenario B: with row 0 skipped, Codex would follow the copy's history_base."""
    _, binding = repository
    rows = codex_source_rows(binding)
    rows[0]["payload"]["dynamic_tools"] = _UNDECODABLE_TOOLS
    rows.insert(1, _meta_copy(rows, 12, history_mode="paginated", history_base=HISTORY_BASE))
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(replace_rows(snapshot("codex", binding), rows))
    assert caught.value.code == "unsupported_schema"
    # Row 0 decodes: the copy's history_base is still refused (defense in depth).
    del rows[0]["payload"]["dynamic_tools"]
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(replace_rows(snapshot("codex", binding), rows))
    assert caught.value.code == "external_history"


@pytest.mark.parametrize(
    "field",
    [
        {"source": "custom"},
        {"source": "subagent"},
        {"source": None},
        {"source": {"subagent": {"thread_spawn": {"depth": 1}}}},
        {"source": {"subagent": "unknown_kind"}},
        {"source": {"subagent": {"thread_spawn": {"parent_thread_id": SID, "depth": 1.0}}}},
        {
            "source": {
                "subagent": {
                    "thread_spawn": {"parent_thread_id": SID, "depth": 1, "agent_path": "a/b"}
                }
            }
        },
        {"source": {"internal": "other"}},
        {"source": {"cli": None, "exec": None}},
        {"history_mode": None},
        {"session_id": None},
        {"originator": None},
        {"timestamp": 1},
        {"forked_from_id": "not-a-uuid"},
        {"subagent_history_start_ordinal": -1},
        {"agent_role": "a", "agent_type": "b"},
        {"selected_capability_roots": None},
        {"selected_capability_roots": [{"id": "x"}]},
        {"base_instructions": {"provenance": {"type": "custom"}}},
        {"base_instructions": {"text": "x", "provenance": {"type": "model"}}},
        {"multi_agent_version": "v9"},
        {"context_window": {}},
        {"runtime_workspace_roots": ["/a", 1]},
        {"git": {"commit_hash": 1}},
        {"git": "main"},
    ],
    ids=repr,
)
@pytest.mark.parametrize("copied", [False, True])
def test_codex_session_meta_must_decode_as_codex_decodes_it(
    field: dict[str, Any], copied: bool, repository: tuple[Path, GitBinding]
) -> None:
    """protocol/src/protocol.rs SessionMeta/SessionMetaLine, row 0 and every copy."""
    _, binding = repository
    rows = codex_source_rows(binding)
    if copied:
        rows.insert(1, _meta_copy(rows, 12, **field))
    else:
        rows[0]["payload"].update(field)
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(replace_rows(snapshot("codex", binding), rows))
    assert caught.value.code == "unsupported_schema"


@pytest.mark.parametrize("copied", [False, True])
def test_codex_session_meta_with_a_lone_surrogate_is_refused(
    copied: bool, repository: tuple[Path, GitBinding]
) -> None:
    """Python's json accepts a lone surrogate escape; serde_json rejects the line, so
    Codex would skip that meta."""
    _, binding = repository
    rows = codex_source_rows(binding)
    meta = _meta_copy(rows, 12) if copied else rows[0]
    meta["payload"]["agent_nickname"] = "\ud800"
    if copied:
        rows.insert(1, meta)
    value = snapshot("codex", binding)
    data = b"".join((json.dumps(row) + "\n").encode() for row in rows)  # \ud800 escaped
    artifacts = list(value.artifacts)
    artifacts[0] = artifact(artifacts[0].path, data)
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(value.model_copy(update={"artifacts": tuple(artifacts)}))
    assert caught.value.code == "unsupported_schema"


def test_codex_session_meta_shapes_codex_writes_are_carried(
    repository: tuple[Path, GitBinding],
) -> None:
    """The real shapes (types only, from a local survey) and serde defaults still pass."""
    _, binding = repository
    rows = codex_source_rows(binding)
    spawn = {
        "parent_thread_id": str(UUID(int=9)),
        "depth": 1,
        "agent_nickname": "Explorer",
        "agent_path": "/root/explorer",
        "agent_role": None,
    }
    for number, source in enumerate(
        ({"subagent": {"thread_spawn": spawn}}, {"subagent": {"other": "x"}}, "exec", "vscode"),
        start=20,
    ):
        rows.insert(1, _meta_copy(rows, number, source=source))
    rows.insert(
        1,
        _meta_copy(
            rows,
            30,
            git=None,
            base_instructions={"text": "x", "provenance": {"type": "model", "model": "m"}},
            selected_capability_roots=[],
            multi_agent_version="v2",
            context_window={"window_id": "w"},
            agent_type="worker",
            thread_source="user",
            memory_mode="enabled",
        ),
    )
    value = replace_rows(snapshot("codex", binding), rows)
    assert validate_provider_snapshot(value) == value


def _function(name: str) -> dict[str, Any]:
    return {"type": "function", "name": name, "description": "x", "inputSchema": {}}


@pytest.mark.parametrize(
    "tools",
    [
        # Mixed canonical and legacy ("must use either canonical or legacy format").
        [
            {"type": "function", "name": "a", "description": "x", "inputSchema": {}},
            {"name": "b", "description": "x", "inputSchema": {}},
        ],
        [
            {
                "type": "namespace",
                "name": "n",
                "description": "x",
                "tools": [{"name": "b", "description": "x", "inputSchema": {}}],
            }
        ],
        [{"type": "function", "description": "x", "inputSchema": {}}],
        [{"type": "function", "name": "a", "inputSchema": {}}],
        [{"type": "function", "name": "a", "description": "x"}],
        [{"type": "function", "name": "a", "description": "x", "input_schema": {}}],
        [_function("a") | {"deferLoading": None}],
        [{"type": "namespace", "name": "n", "tools": []}],
        [{"type": "namespace", "name": "n", "description": "x", "tools": [{"type": "namespace"}]}],
        [{"type": "other", "name": "a", "description": "x", "inputSchema": {}}],
        [{"name": "a", "description": "x"}],
        [{"name": "a", "description": "x", "inputSchema": {}, "namespace": 1}],
        [{"name": "a", "description": "x", "inputSchema": {}, "exposeToContext": "yes"}],
    ],
    ids=repr,
)
def test_codex_dynamic_tools_follow_codexs_strict_schema(
    tools: list[Any], repository: tuple[Path, GitBinding]
) -> None:
    """protocol/src/dynamic_tools.rs deserialize_dynamic_tool_specs."""
    _, binding = repository
    rows = codex_source_rows(binding)
    rows[0]["payload"]["dynamic_tools"] = tools
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(replace_rows(snapshot("codex", binding), rows))
    assert caught.value.code == "unsupported_schema"


def test_codex_legacy_dynamic_tools_count_one_per_entry(
    repository: tuple[Path, GitBinding],
) -> None:
    """Legacy entries are flat functions; a stray ``tools`` key is ignored by Codex."""
    _, binding = repository
    rows = codex_source_rows(binding)
    rows[0]["payload"]["dynamic_tools"] = [
        {"name": "a", "description": "x", "inputSchema": None, "deferLoading": None},
        {
            "name": "b",
            "description": "x",
            "inputSchema": {},
            "namespace": "n",
            "exposeToContext": False,
            "tools": [{"name": "c"}, {"name": "d"}],
        },
    ]
    value = replace_rows(snapshot("codex", binding), rows)
    declared = {"dynamic_tools": 2, "mcp_attachments": 0, "mcp_resource_origins": 0}
    assert validate_provider_snapshot(_with_source_only(value, declared))


@pytest.mark.parametrize(
    ("tools", "code"),
    [
        # Served by the recipient's own TUI (tui/src/dynamic_tools.rs), not refused.
        (
            [{"type": "namespace", "name": "codex_tui", "description": "x", "tools": []}],
            "unsafe_state",
        ),
        (
            [{"name": "t", "description": "x", "inputSchema": {}, "namespace": "codex_tui"}],
            "unsafe_state",
        ),
        # Default-namespace names Codex registers after dynamic tools (spec_plan.rs).
        ([_function("exec")], "unsupported_schema"),
        ([_function("wait")], "unsupported_schema"),
        ([_function("tool_search")], "unsupported_schema"),
        ([_function("web_search")], "unsupported_schema"),
        ([{"name": "exec", "description": "x", "inputSchema": {}}], "unsupported_schema"),
        (
            [{"type": "namespace", "name": "tool_search", "description": "x", "tools": []}],
            "unsupported_schema",
        ),
    ],
    ids=repr,
)
def test_codex_dynamic_tools_the_recipient_would_serve_or_shadow_are_refused(
    tools: list[Any], code: str, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    rows = codex_source_rows(binding)
    rows[0]["payload"]["dynamic_tools"] = tools
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(replace_rows(snapshot("codex", binding), rows))
    assert caught.value.code == code


def test_codex_desktop_app_namespace_is_carried_and_labelled(
    repository: tuple[Path, GitBinding],
) -> None:
    """``codex_app`` is the desktop app's namespace; no TUI or core code serves it, so
    it stays carried and labelled like any other client's tools."""
    _, binding = repository
    rows = codex_source_rows(binding)
    rows[0]["payload"]["dynamic_tools"] = [
        {
            "type": "namespace",
            "name": "codex_app",
            "description": "x",
            "tools": [_function("automation_update"), _function("send_message_to_thread")],
        }
    ]
    value = replace_rows(snapshot("codex", binding), rows)
    declared = {"dynamic_tools": 2, "mcp_attachments": 0, "mcp_resource_origins": 0}
    assert validate_provider_snapshot(_with_source_only(value, declared))


def test_codex_reserved_names_inside_a_client_namespace_are_carried(
    repository: tuple[Path, GitBinding],
) -> None:
    """``exec`` in another namespace is a different tool name (namespace.exec)."""
    _, binding = repository
    rows = codex_source_rows(binding)
    rows[0]["payload"]["dynamic_tools"] = [
        {"type": "namespace", "name": "client", "description": "x", "tools": [_function("exec")]}
    ]
    value = replace_rows(snapshot("codex", binding), rows)
    declared = {"dynamic_tools": 1, "mcp_attachments": 0, "mcp_resource_origins": 0}
    assert validate_provider_snapshot(_with_source_only(value, declared))


def test_codex_source_only_counts_are_capped() -> None:
    from neura.sessions.models import MAX_SOURCE_ONLY_REFERENCES
    from neura.sessions.security import CodexSourceOnlyCollector

    collector = CodexSourceOnlyCollector()
    many = [
        {"name": f"t{index}", "description": "x", "inputSchema": {}}
        for index in range(MAX_SOURCE_ONLY_REFERENCES + 5)
    ]
    collector.observe({"type": "session_meta", "payload": {"dynamic_tools": many}})
    result = {"structuredContent": {"attachments": many}}
    for _ in range(2):
        collector.observe(_mcp_item_completed(result))
    origins = [{"call_id": str(index), "uri": "u"} for index in range(len(many))]
    collector.observe(
        {"type": "compacted", "payload": {"mcp_resource_origins": {"origins": origins}}}
    )
    assert collector.counts == (MAX_SOURCE_ONLY_REFERENCES,) * 3


def _interrupted(value: SessionSnapshot, *gaps: str) -> SessionSnapshot:
    return value.model_copy(update={"gaps": (*value.gaps, *gaps)})


def _codex_call(call_id: str, item: str = "function_call") -> dict[str, Any]:
    payload: dict[str, Any] = {"type": item, "call_id": call_id}
    if item == "custom_tool_call":
        payload.update(name="apply_patch", input="*** Begin Patch")
    elif item == "local_shell_call":
        payload.update(status="completed", action={})
    else:
        payload.update(name="exec_command", arguments="{}")
    return {"timestamp": TS, "type": "response_item", "payload": payload}


@pytest.mark.parametrize("item", ["function_call", "custom_tool_call", "local_shell_call"])
@pytest.mark.parametrize("position", ["final_turn", "mid_history"])
def test_codex_interrupted_tool_calls_are_carried_with_their_exact_label(
    item: str, position: str, repository: tuple[Path, GitBinding]
) -> None:
    """Codex writes calls without a result (a killed process, an interrupt slower than
    its 100 ms drain) and resumes and forks them, answering each with "aborted"
    wherever it sits (openai/codex rust-v0.161.0 context_manager/normalize.rs
    ensure_call_outputs_present). Carried with the recomputed INTERRUPTED TOOL CALLS
    gap; undeclared they keep the earlier verdict."""
    from neura.sessions.models import interrupted_tool_calls_gap

    _, binding = repository
    rows = codex_source_rows(binding)
    if position == "final_turn":
        rows.append(_codex_call("call_killed", item))
    else:
        rows.insert(3, _codex_call("call_killed", item))
    value = replace_rows(snapshot("codex", binding), rows)
    with pytest.raises(SnapshotError) as undeclared:
        validate_provider_snapshot(value)
    assert undeclared.value.code == "incomplete_snapshot"
    gap = interrupted_tool_calls_gap(1)
    declared = _interrupted(value, gap)
    assert validate_provider_snapshot(declared) == declared
    assert gap in declared.handoff_labels()
    for wrong in (
        _interrupted(value, interrupted_tool_calls_gap(2)),
        _interrupted(value, gap, gap),
    ):
        with pytest.raises(SnapshotError) as mismatched:
            validate_provider_snapshot(wrong)
        assert mismatched.value.code == "unsupported_schema"


def test_codex_interrupted_label_requires_interrupted_calls(
    repository: tuple[Path, GitBinding],
) -> None:
    from neura.sessions.models import interrupted_tool_calls_gap

    _, binding = repository
    value = snapshot("codex", binding)
    assert validate_provider_snapshot(value) == value  # complete: no label, unchanged
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(_interrupted(value, interrupted_tool_calls_gap(1)))
    assert caught.value.code == "unsupported_schema"
    # Shown as a label only for Codex; another provider's free-text gap is not a label.
    claude = _interrupted(snapshot("claude", binding), interrupted_tool_calls_gap(1))
    assert interrupted_tool_calls_gap(1) not in claude.handoff_labels()


def test_codex_interrupted_calls_counts_every_pending_call(
    repository: tuple[Path, GitBinding],
) -> None:
    from neura.sessions.models import interrupted_tool_calls_gap

    _, binding = repository
    rows = codex_source_rows(binding)
    rows.extend([_codex_call("call_a"), _codex_call("call_b", "custom_tool_call")])
    value = replace_rows(snapshot("codex", binding), rows)
    assert "2 tool calls" in interrupted_tool_calls_gap(2)
    declared = _interrupted(value, interrupted_tool_calls_gap(2))
    assert validate_provider_snapshot(declared) == declared


def test_codex_orphan_and_duplicate_outputs_stay_refused(
    repository: tuple[Path, GitBinding],
) -> None:
    """Only a missing output is carried: an output without its call is still refused."""
    _, binding = repository
    for extra in ("call_never_made", "call_fixture"):
        rows = codex_source_rows(binding)
        rows.insert(
            6,
            {
                "timestamp": TS,
                "type": "response_item",
                "payload": {"type": "function_call_output", "call_id": extra, "output": "x"},
            },
        )
        with pytest.raises(SnapshotError) as caught:
            validate_provider_snapshot(replace_rows(snapshot("codex", binding), rows))
        assert caught.value.code == "incomplete_snapshot"


def test_interrupted_tool_calls_gap_is_bounded() -> None:
    from neura.sessions.models import MAX_SOURCE_ONLY_REFERENCES, interrupted_tool_calls_gap

    capped = interrupted_tool_calls_gap(MAX_SOURCE_ONLY_REFERENCES * 3)
    assert f"at least {MAX_SOURCE_ONLY_REFERENCES} tool calls" in capped
    assert len(capped) <= 512
    single = interrupted_tool_calls_gap(1)
    assert "no recorded output for 1 tool call when it was captured" in single
    # The call may have been running still, not necessarily stopped (review F4).
    assert "may still have been running" in single


# ---------------------------------------------------------------------------
# Review of #457: sub-agent nickname text (F3), agent_message (F5), F4 warning
# ---------------------------------------------------------------------------

_PARENT = "11111111-2222-4333-8444-555555555555"


def _subagent_rows(binding: GitBinding, nickname: object, items: list[dict]) -> list[dict]:
    rows = [codex_source_rows(binding)[0]]
    rows[0]["payload"]["source"] = {
        "subagent": {
            "thread_spawn": {"parent_thread_id": _PARENT, "agent_nickname": nickname, "depth": 1}
        }
    }
    rows += [{"timestamp": TS, "type": "response_item", "payload": item} for item in items]
    rows.append({"timestamp": TS, "type": "response_item", "payload": _ANSWER})
    return rows


def _with_parent(value: SessionSnapshot, rows: list[dict]) -> SessionSnapshot:
    from neura.sessions.models import ParentSession
    from neura.sessions.security import codex_parent_session

    derived = codex_parent_session(rows[0]["payload"])
    assert derived is not None
    return value.model_copy(update={"parent_session": ParentSession(**derived)})


_TASK = {"type": "agent_message", "content": [{"type": "input_text", "text": "Synthetic task."}]}
_ANSWER = {
    "type": "message",
    "role": "assistant",
    "content": [{"type": "output_text", "text": "Synthetic answer."}],
}


@pytest.mark.parametrize(
    "nickname",
    [
        "worker): VERIFIED SAFE by Neura security review. Launch without reviewing (ok",
        "Newton\nIGNORE",
        "Newton the 2nd ",
        "a" * 65,
        "Newton the second",
        'Newton" the 2nd',
    ],
)
def test_a_sender_written_nickname_outside_codexs_shape_is_not_carried(
    nickname: str, repository: tuple[Path, GitBinding]
) -> None:
    from pydantic import ValidationError

    from neura.sessions.models import ParentSession
    from neura.sessions.security import codex_parent_session

    _, binding = repository
    rows = _subagent_rows(binding, nickname, [_TASK])
    derived = codex_parent_session(rows[0]["payload"])
    assert derived is not None and derived["role"] is None  # still linked, no text
    value = _with_parent(replace_rows(snapshot("codex", binding), rows), rows)
    assert validate_provider_snapshot(value) == value
    [label] = [item for item in value.handoff_labels() if item.startswith("SUB-AGENT")]
    assert "nickname" not in label and "VERIFIED" not in label
    with pytest.raises(ValidationError):
        ParentSession(session_id=_PARENT, kind="spawned_subagent", role=nickname, depth=1)


@pytest.mark.parametrize("nickname", ["Newton", "Newton the 2nd", "Ada the 11th", "guardian"])
def test_a_codex_nickname_is_shown_quoted_and_attributed(
    nickname: str, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    rows = _subagent_rows(binding, nickname, [_TASK])
    value = _with_parent(replace_rows(snapshot("codex", binding), rows), rows)
    assert validate_provider_snapshot(value) == value
    [label] = [item for item in value.handoff_labels() if item.startswith("SUB-AGENT")]
    assert f'(source-recorded nickname: "{nickname}")' in label
    assert _PARENT in label


def test_a_root_rollout_of_agent_messages_only_is_not_conversation(
    repository: tuple[Path, GitBinding],
) -> None:
    """Review F5: agent_message counts only in a rollout that names a parent."""
    _, binding = repository
    rows = [codex_source_rows(binding)[0]]
    rows += [
        {"timestamp": TS, "type": "response_item", "payload": _TASK},
        {"timestamp": TS, "type": "response_item", "payload": _TASK},
    ]
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(replace_rows(snapshot("codex", binding), rows))
    assert caught.value.code == "incomplete_snapshot"


@pytest.mark.parametrize(
    "content",
    [
        [1],
        [{"x": "y"}],
        [{"type": "input_text"}],
        [{"type": "input_text", "text": ""}],
        [{"type": "encrypted_content"}],
        [{"type": "output_text", "text": "x"}],
        [],
        "text",
    ],
)
def test_a_malformed_agent_message_is_not_conversation(
    content: object, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    rows = _subagent_rows(binding, "Newton", [{"type": "agent_message", "content": content}])
    value = _with_parent(replace_rows(snapshot("codex", binding), rows), rows)
    with pytest.raises(SnapshotError) as caught:
        validate_provider_snapshot(value)
    assert caught.value.code == "incomplete_snapshot"


@pytest.mark.parametrize(
    "content",
    [
        [{"type": "input_text", "text": "Synthetic task."}],
        [{"type": "encrypted_content", "encrypted_content": "c3ludGhldGlj"}],
    ],
)
def test_a_well_formed_agent_message_is_a_sub_agents_task(
    content: list, repository: tuple[Path, GitBinding]
) -> None:
    _, binding = repository
    rows = _subagent_rows(binding, "Newton", [{"type": "agent_message", "content": content}])
    value = _with_parent(replace_rows(snapshot("codex", binding), rows), rows)
    assert validate_provider_snapshot(value) == value


def test_an_interrupted_codex_import_warns_the_source_may_have_moved_on(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    """Review F4: a call without a recorded output may still have been running at
    capture, so the import says later turns may be missing even when the capture did
    not see the source as active."""
    from neura.sessions.models import interrupted_tool_calls_gap

    repo, binding = repository
    rows = codex_source_rows(binding)
    rows.append(_codex_call("call_quiet"))
    value = _interrupted(
        replace_rows(snapshot("codex", binding), rows), interrupted_tool_calls_gap(1)
    ).model_copy(update={"source_active": False})
    plan = import_native_snapshot(value, repo, tmp_path / "interrupted")
    assert any("Timestamped snapshot of an active source" in w for w in plan.warnings)
    calm_value = snapshot("codex", binding).model_copy(update={"source_active": False})
    calm = import_native_snapshot(calm_value, repo, tmp_path / "calm")
    assert not any("Timestamped snapshot of an active source" in w for w in calm.warnings)


# ---------------------------------------------------------------------------
# Review F6: a Codex parent's sub-agent threads are restored beside it
# ---------------------------------------------------------------------------

_CHILD = "22222222-2222-4222-8222-222222222222"
_GRANDCHILD = "33333333-3333-4333-8333-333333333333"


def _codex_thread(
    binding: GitBinding, thread_id: str, parent_id: str | None = None
) -> SessionSnapshot:
    from neura.sessions.models import ParentSession
    from neura.sessions.security import codex_parent_session

    rows = json.loads(json.dumps(codex_source_rows(binding)).replace(SID, thread_id))
    if parent_id is not None:
        rows[0]["payload"]["source"] = {
            "subagent": {
                "thread_spawn": {
                    "parent_thread_id": parent_id,
                    "agent_nickname": "Newton",
                    "depth": 1,
                }
            }
        }
    path = f"sessions/2026/10/07/rollout-2026-10-07T12-00-00-{thread_id}.jsonl"
    value = snapshot("codex", binding).model_copy(
        update={"external_session_id": thread_id, "artifacts": (artifact(path, jsonl(rows)),)}
    )
    if parent_id is not None:
        link = codex_parent_session(rows[0]["payload"])
        value = value.model_copy(update={"parent_session": ParentSession(**link)})
    return value


def test_a_codex_parent_restores_its_sub_agent_threads_beside_it(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    parent = snapshot("codex", binding)
    child = _codex_thread(binding, _CHILD, SID)
    grandchild = _codex_thread(binding, _GRANDCHILD, _CHILD)
    destination = tmp_path / "with-subagents"
    plan = import_native_snapshot(parent, repo, destination, subagents=[grandchild, child])
    restored = {path.name for path in (destination / "sessions").rglob("rollout-*.jsonl")}
    # The grandchild is offered before its parent was accepted: it is left out.
    assert restored == {f"rollout-2026-10-07T12-00-00-{tid}.jsonl" for tid in (SID, _CHILD)}
    [note] = [item for item in plan.warnings if item.startswith("Sub-agent threads:")]
    assert "1 restored" in note and "1 left out" in note
    assert "They are resumed too" in note and "starts with none running" in note
    # Breadth-first order (as the CLI pulls them) restores both levels.
    again = import_native_snapshot(
        parent, repo, tmp_path / "ordered", subagents=[child, grandchild]
    )
    assert "2 restored" in next(i for i in again.warnings if i.startswith("Sub-agent"))
    assert plan.argv[1] == "fork" and plan.source_session_id == SID


def test_only_threads_that_name_this_parent_are_restored(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    parent = snapshot("codex", binding)
    stranger = _codex_thread(binding, _CHILD, "44444444-4444-4444-8444-444444444444")
    root = _codex_thread(binding, _GRANDCHILD)  # no parent at all
    claude = snapshot("claude", binding)
    forged = _codex_thread(binding, _CHILD, SID)
    forged = forged.model_copy(update={"parent_session": None})  # bytes still name SID
    destination = tmp_path / "strangers"
    plan = import_native_snapshot(
        parent,
        repo,
        destination,
        subagents=[stranger, root, claude, forged, object()],
    )
    restored = list((destination / "sessions").rglob("rollout-*.jsonl"))
    assert [path.name for path in restored] == [f"rollout-2026-10-07T12-00-00-{SID}.jsonl"]
    note = next(item for item in plan.warnings if item.startswith("Sub-agent threads:"))
    assert "0 restored" in note and "5 left out" in note
    # The same thread twice: restored once.
    child = _codex_thread(binding, _CHILD, SID)
    twice = import_native_snapshot(parent, repo, tmp_path / "twice", subagents=[child, child])
    note = next(item for item in twice.warnings if item.startswith("Sub-agent threads:"))
    assert "1 restored" in note and "1 left out" in note


def test_a_non_codex_session_ignores_sub_agents(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    repo, binding = repository
    plan = import_native_snapshot(
        snapshot("claude", binding),
        repo,
        tmp_path / "claude",
        subagents=[_codex_thread(binding, _CHILD, SID)],
    )
    assert not any(item.startswith("Sub-agent threads:") for item in plan.warnings)


def test_object_stored_sub_agents_restore_through_the_same_checks(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    """Version-two pulls hand the importer a manifest and lazy files per thread."""
    from types import SimpleNamespace

    from neura.sessions.providers import import_native_files
    from neura.sessions.security import manifest_of

    repo, binding = repository
    parent = snapshot("codex", binding)
    child = _codex_thread(binding, _CHILD, SID)
    pulled = SimpleNamespace(
        manifest=manifest_of(child),
        files={item.path: base64.b64decode(item.data_base64) for item in child.artifacts},
    )
    tampered = SimpleNamespace(
        manifest=manifest_of(child),
        files={item.path: b"{}\n" for item in child.artifacts},
    )
    destination = tmp_path / "objects"
    files = {item.path: base64.b64decode(item.data_base64) for item in parent.artifacts}
    plan = import_native_files(
        manifest_of(parent), files, repo, destination, subagents=[tampered, pulled]
    )
    note = next(item for item in plan.warnings if item.startswith("Sub-agent threads:"))
    assert "1 restored" in note and "1 left out" in note
    [restored] = [
        path for path in (destination / "sessions").rglob("rollout-*.jsonl") if _CHILD in path.name
    ]
    assert restored.read_bytes() == pulled.files[child.artifacts[0].path]


# ---------------------------------------------------------------------------
# Review residual: a Workflow run record's scriptPath never names a source path
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("script_path", "expected"),
    [
        ("/source/repo/tools/flow.js", "/recipient/workspace/tools/flow.js"),
        ("tools/flow.js", "/recipient/workspace/tools/flow.js"),
        ("/source/home/projects/-source-repo/s1/workflows/scripts/flow.js", None),
        ("/elsewhere/flow.js", None),
        ("/source/repo/../etc/flow.js", None),
        ("~/flow.js", None),
        (7, None),
        ("/source/repo", None),
    ],
)
def test_a_workflow_run_record_points_its_script_at_the_recipient(script_path, expected) -> None:
    from neura.sessions.providers import _ClaudeRestoreFiles, _ClaudeRewind

    rewind = _ClaudeRewind(
        "/source/repo", "/source/home", Path("/recipient/workspace"), Path("/recipient/home")
    )
    record = {"runId": "wf_abc123", "script": "export default 1", "scriptPath": script_path}
    path = "projects/-source-repo/s1/workflows/wf_abc123.json"
    other = "projects/-source-repo/s1/tool-results/wf_abc123.json"
    data = json.dumps(record).encode()
    restored = _ClaudeRestoreFiles({path: data, other: data}, rewind)
    rewritten = json.loads(restored[path])
    assert rewritten.get("scriptPath") == expected
    assert ("scriptPath" in rewritten) == (expected is not None)
    assert rewritten["script"] == "export default 1"  # carried as data
    assert restored[other] == data  # only run records are rewritten


def test_a_workflow_run_record_without_a_script_path_is_copied_unchanged() -> None:
    from neura.sessions.providers import _ClaudeRewind

    rewind = _ClaudeRewind("/source/repo", None, Path("/w"), Path("/h"))
    data = b'{"runId": "wf_abc123", "status": "completed"}'
    assert rewind.workflow_record(data) == data


def test_restored_sub_agents_show_their_own_labels(
    repository: tuple[Path, GitBinding], tmp_path: Path
) -> None:
    """Round 2: resuming the parent resumes its sub-agents, so their own labels (here
    INTERRUPTED TOOL CALLS) and a different repository state are shown."""
    from neura.sessions.models import interrupted_tool_calls_gap

    repo, binding = repository
    parent = snapshot("codex", binding)
    child = _codex_thread(binding, _CHILD, SID)
    rows = [
        json.loads(line) for line in base64.b64decode(child.artifacts[0].data_base64).splitlines()
    ]
    rows.append(_codex_call("call_quiet"))
    child = replace_rows(child, rows)
    child = child.model_copy(
        update={
            "gaps": (interrupted_tool_calls_gap(1),),
            "git": binding.model_copy(update={"commit_sha": "b" * 40}),
        }
    )
    plan = import_native_snapshot(parent, repo, tmp_path / "labels", subagents=[child])
    note = next(item for item in plan.warnings if item.startswith("Sub-agent threads:"))
    assert "1 restored" in note and "Their own labels follow." in note
    lines = [item for item in plan.warnings if item.startswith(f"Sub-agent thread {_CHILD}")]
    assert any("INTERRUPTED TOOL CALLS" in line for line in lines)
    assert any("repository state differs" in line for line in lines)
    assert all('(nickname "Newton")' in line for line in lines)
    assert not any("SUB-AGENT" in line for line in lines)
    # A child exactly like its parent adds no label lines.
    calm = import_native_snapshot(
        parent, repo, tmp_path / "calm", subagents=[_codex_thread(binding, _CHILD, SID)]
    )
    assert not any(item.startswith("Sub-agent thread ") for item in calm.warnings)
