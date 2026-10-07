"""Disposable native-store fixtures only; never inspect an employee's home."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from neura.sessions import capture, cli
from neura.sessions.capture import (
    CaptureGap,
    NativeSession,
    capture_all,
    capture_fingerprint,
    capture_one,
    discover_native_sessions,
)
from neura.sessions.models import MAX_ARTIFACT_BYTES, SessionSnapshot
from neura.sessions.security import SnapshotError

SID = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
CHECKPOINT = "33333333-3333-4333-8333-333333333333"
REMOTE = "https://github.com/example/synthetic-native-session.git"


@dataclass
class Store:
    home: Path
    repo: Path
    roots: dict[str, Path]
    sha: str

    def sessions(self) -> list[NativeSession]:
        return list(
            discover_native_sessions(
                home=self.home, provider_roots=self.roots, on_gap=lambda _: None
            )
        )

    def snapshots(self, **kwargs) -> list[SessionSnapshot]:
        return list(capture_all(home=self.home, provider_roots=self.roots, **kwargs))


def git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "HOME": str(repo.parent),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Disposable Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            "-C",
            str(repo),
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Store:
    for variable in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "GROK_HOME"):
        monkeypatch.delenv(variable, raising=False)
    home = tmp_path / "home"
    home.mkdir()
    repo = home / "repo"
    repo.mkdir()
    git(repo, "init", "--initial-branch=main")
    git(repo, "remote", "add", "origin", REMOTE)
    (repo / "committed.txt").write_text("synthetic committed repository file\n")
    git(repo, "add", "committed.txt")
    git(repo, "commit", "-m", "synthetic fixture")
    roots = {provider: home / f".{provider}" for provider in ("claude", "codex", "grok")}
    for root in roots.values():
        root.mkdir()
    return Store(home, repo, roots, git(repo, "rev-parse", "HEAD"))


def write(root: Path, path: str, rows: list[dict] | dict) -> Path:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(rows, list):
        target.write_bytes(b"".join((json.dumps(row) + "\n").encode() for row in rows))
    else:
        target.write_text(json.dumps(rows))
    return target


def claude(store: Store, sid: str = SID, **fields) -> Path:
    return write(
        store.roots["claude"],
        f"projects/-synthetic-repo/{sid}.jsonl",
        [
            {
                "type": "user",
                "sessionId": sid,
                "uuid": OTHER,
                "parentUuid": None,
                "cwd": str(store.repo),
                "version": "2.1.293",
                "gitBranch": "main",
                "message": {"role": "user", "content": "synthetic native conversation"},
                **fields,
            }
        ],
    )


def codex(store: Store, *, archived: bool = False, commit: str | None = None) -> Path:
    directory = "archived_sessions" if archived else "sessions/2026/10/07"
    return write(
        store.roots["codex"],
        f"{directory}/rollout-2026-10-07T12-00-00-{SID}.jsonl",
        [
            {
                "type": "session_meta",
                "timestamp": "2026-10-07T12:00:00Z",
                "payload": {
                    "id": SID,
                    "cwd": str(store.repo),
                    "cli_version": "0.161.0",
                    "timestamp": "2026-10-07T12:00:00Z",
                    "source": "cli",
                    "originator": "codex_cli_rs",
                    "git": {
                        "commit_hash": commit or store.sha,
                        "branch": "main",
                        "repository_url": REMOTE,
                    },
                },
            },
            {
                "type": "response_item",
                "timestamp": "2026-10-07T12:00:01Z",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "synthetic native conversation",
                        }
                    ],
                },
            },
        ],
    )


def grok(store: Store, *, checkpoint: bool = False, format_version: int = 1) -> Path:
    root = store.roots["grok"]
    prefix = f"sessions/%2Fsynthetic%2Frepo/{SID}"
    summary = write(
        root,
        f"{prefix}/summary.json",
        {
            "info": {"id": SID, "cwd": str(store.repo)},
            "chat_format_version": format_version,
            "num_chat_messages": 1,
            "head_commit": store.sha,
            "head_branch": "main",
            "git_remotes": [REMOTE],
        },
    )
    update = {
        "sessionUpdate": "user_message_chunk",
        "content": {
            "type": "text",
            "text": "synthetic native conversation",
        },
    }
    if checkpoint:
        ref = f"compaction_checkpoints/{CHECKPOINT}.json"
        update = {
            "sessionUpdate": "compaction_checkpoint",
            "checkpoint_id": CHECKPOINT,
            "checkpoint_file": ref,
            "schema_version": 1,
        }
        write(
            root,
            f"{prefix}/{ref}",
            {
                "checkpoint_id": CHECKPOINT,
                "schema_version": 1,
                "compacted_history": [],
            },
        )
    write(
        root,
        f"{prefix}/updates.jsonl",
        [
            {
                "method": "_x.ai/session/update",
                "timestamp": 1791374400,
                "params": {"sessionId": SID, "update": update},
            }
        ],
    )
    write(
        root,
        f"{prefix}/chat_history.jsonl",
        [
            {
                "type": "user",
                "content": "synthetic native conversation",
            }
        ],
    )
    return summary


def test_discover_all_providers_and_archived_rollouts_without_opt_in(store: Store) -> None:
    claude(store)
    codex(store, archived=True)
    grok(store)
    gaps: list[CaptureGap] = []
    sessions = list(
        discover_native_sessions(home=store.home, provider_roots=store.roots, on_gap=gaps.append)
    )
    assert {session.provider for session in sessions} == {"claude", "codex", "grok"}
    assert next(s for s in sessions if s.provider == "codex").path.startswith("archived_sessions/")
    assert [(gap.provider, gap.code) for gap in gaps] == [("devin", "hosted_unavailable")]


def test_claude_preserves_exact_bytes_hashes_and_capture_time_sha(store: Store) -> None:
    primary = claude(store)
    original = primary.read_bytes()
    snapshot = capture_one(store.sessions()[0])
    assert base64.b64decode(snapshot.artifacts[0].data_base64) == original
    assert snapshot.artifacts[0].sha256 == hashlib.sha256(original).hexdigest()
    assert snapshot.external_session_id == SID and snapshot.provider_version == "2.1.293"
    assert snapshot.git.commit_sha == store.sha and not snapshot.git.dirty
    assert any("historical SHA unavailable" in gap for gap in snapshot.gaps)
    assert snapshot.captured_at == datetime.fromtimestamp(primary.stat().st_mtime_ns / 1e9, UTC)


def test_historical_native_sha_never_replaced_by_current_head(store: Store) -> None:
    codex(store)
    (store.repo / "committed.txt").write_text("newer committed state\n")
    git(store.repo, "commit", "-am", "synthetic newer fixture")
    current = git(store.repo, "rev-parse", "HEAD")
    assert current != store.sha
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.git.commit_sha == store.sha
    assert any("Native SHA differs" in gap for gap in snapshot.gaps)
    assert not any("historical SHA unavailable" in gap for gap in snapshot.gaps)


def test_unavailable_historical_sha_is_omitted_not_fabricated(store: Store) -> None:
    codex(store, commit="f" * 40)
    with pytest.raises(SnapshotError) as error:
        capture_one(store.sessions()[0])
    assert error.value.code in {"missing_commit", "git_failed"}


def test_claude_native_historical_sha_is_preserved_when_recorded(store: Store) -> None:
    claude(store, gitCommit=store.sha)
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.git.commit_sha == store.sha
    assert not any("historical SHA unavailable" in gap for gap in snapshot.gaps)


def test_grok_native_auxiliaries_and_checkpoint_preserved(store: Store) -> None:
    grok(store, checkpoint=True)
    snapshot = capture_one(store.sessions()[0])
    assert len(snapshot.artifacts) == 4 and snapshot.provider == "grok"
    assert {Path(a.path).name for a in snapshot.artifacts} == {
        "summary.json",
        "updates.jsonl",
        "chat_history.jsonl",
        f"{CHECKPOINT}.json",
    }


@pytest.mark.parametrize(
    "missing", ["updates.jsonl", "chat_history.jsonl", f"compaction_checkpoints/{CHECKPOINT}.json"]
)
def test_grok_missing_native_dependency_omitted(store: Store, missing: str) -> None:
    summary = grok(store, checkpoint=True)
    (summary.parent / missing).unlink()
    gaps = []
    assert store.snapshots(on_gap=gaps.append) == []
    assert any(g.code == "missing_dependency" for g in gaps)


def test_grok_incomplete_chat_count_and_legacy_format_rejected(store: Store) -> None:
    summary = grok(store)
    data = json.loads(summary.read_bytes())
    data["num_chat_messages"] = 2
    summary.write_text(json.dumps(data))
    with pytest.raises(SnapshotError, match="incomplete"):
        capture_one(store.sessions()[0])
    grok(store, format_version=0)
    with pytest.raises(SnapshotError, match="Unsupported"):
        capture_one(store.sessions()[0])


def test_unknown_grok_auxiliary_is_not_read_or_shipped(store: Store) -> None:
    summary = grok(store)
    (summary.parent / "rewind_points").mkdir()
    (summary.parent / "rewind_points" / "backup.txt").write_text("DO NOT TRANSFER WORKSPACE")
    with pytest.raises(SnapshotError) as error:
        capture_one(store.sessions()[0])
    assert error.value.code == "missing_dependency"


def test_claude_subagents_and_external_tool_results_are_complete(store: Store) -> None:
    claude(
        store,
        agentId="abc123",
        message={"role": "user", "content": "tool-results/toolu_sample.txt"},
    )
    prefix = f"projects/-synthetic-repo/{SID}"
    root = store.roots["claude"]
    write(
        root,
        f"{prefix}/subagents/agent-abc123.jsonl",
        [
            {
                "type": "assistant",
                "sessionId": SID,
                "message": {"role": "assistant", "content": "synthetic"},
            }
        ],
    )
    write(root, f"{prefix}/subagents/agent-abc123.meta.json", {"agentType": "Explore"})
    tool = root / prefix / "tool-results/toolu_sample.txt"
    tool.parent.mkdir()
    tool.write_text("synthetic native output\n")
    assert len(capture_one(store.sessions()[0]).artifacts) == 4
    tool.unlink()
    with pytest.raises(SnapshotError) as error:
        capture_one(store.sessions()[0])
    assert error.value.code == "missing_dependency"


def test_claude_missing_subagent_rejected(store: Store) -> None:
    claude(store, agentId="missing123")
    with pytest.raises(SnapshotError) as error:
        capture_one(store.sessions()[0])
    assert error.value.code == "missing_dependency"


def test_backfill_existing_old_native_sessions_not_telemetry(store: Store) -> None:
    primary = claude(store)
    second = claude(store, sid=OTHER)
    for path in (primary, second):
        os.utime(path, (1600000000, 1600000000))
    (store.home / "session-digests.json").write_text('{"summary":"not native state"}')
    snapshots = store.snapshots(on_gap=lambda _: None)
    assert {s.external_session_id for s in snapshots} == {SID, OTHER}
    assert all(not s.source_active for s in snapshots)
    primary.unlink()
    second.unlink()
    assert store.snapshots(on_gap=lambda _: None) == []


def test_content_dedup_after_acknowledged_upload_and_retry_failed_upload(store: Store) -> None:
    primary = claude(store)
    seen: set[str] = set()
    first = store.snapshots(seen=seen, on_gap=lambda _: None)
    assert len(first) == 1 and not seen
    assert len(store.snapshots(seen=seen, on_gap=lambda _: None)) == 1
    seen.add(capture_fingerprint(first[0]))
    os.utime(primary, (1600000000, 1600000000))
    assert store.snapshots(seen=seen, on_gap=lambda _: None) == []
    claude(store, message={"role": "user", "content": "changed native content"})
    assert len(store.snapshots(seen=seen, on_gap=lambda _: None)) == 1


def test_dirty_source_and_recipient_contents_never_become_artifacts(store: Store) -> None:
    claude(store)
    (store.repo / "committed.txt").write_text("SOURCE DIRTY PRIVATE FILE BYTES")
    (store.repo / "untracked.txt").write_text("SOURCE UNTRACKED PRIVATE FILE BYTES")
    recipient = store.home / "recipient"
    recipient.mkdir()
    (recipient / "dirty.txt").write_text("RECIPIENT PRIVATE FILE BYTES")
    before = (recipient / "dirty.txt").read_bytes()
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.git.dirty and snapshot.git.commit_sha == store.sha
    assert all(a.path.startswith("projects/") for a in snapshot.artifacts)
    raw = b"".join(base64.b64decode(a.data_base64) for a in snapshot.artifacts)
    assert b"PRIVATE FILE BYTES" not in raw
    assert (recipient / "dirty.txt").read_bytes() == before


def test_relocated_native_roots_under_disposable_home(store: Store, monkeypatch) -> None:
    relocated = store.home / "relocated-claude"
    store.roots["claude"].rename(relocated)
    store.roots["claude"] = relocated
    claude(store)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(relocated))
    assert next(discover_native_sessions(home=store.home, on_gap=lambda _: None)).root == relocated
    assert capture_one(store.sessions()[0]).provider == "claude"


def test_explicit_home_never_calls_real_home(store: Store, monkeypatch) -> None:
    claude(store)

    def forbidden():
        pytest.fail("Capture with synthetic home must not inspect employee home")

    monkeypatch.setattr(Path, "home", forbidden)
    assert len(store.snapshots(on_gap=lambda _: None)) == 1


def test_root_outside_home_and_symlinked_root_omitted(store: Store, tmp_path: Path) -> None:
    outside = tmp_path / "external-native"
    outside.mkdir()
    gaps = []
    roots = dict(store.roots, claude=outside)
    assert list(capture_all(home=store.home, provider_roots=roots, on_gap=gaps.append)) == []
    assert any(g.code == "unsafe_path" and g.provider == "claude" for g in gaps)
    link = store.home / "linked-native"
    link.symlink_to(store.roots["claude"], target_is_directory=True)
    roots["claude"] = link
    gaps.clear()
    assert list(capture_all(home=store.home, provider_roots=roots, on_gap=gaps.append)) == []
    assert any(g.code == "unsafe_path" for g in gaps)


def test_symlink_hardlink_and_path_escape_rejected(store: Store) -> None:
    primary = claude(store)
    session = store.sessions()[0]
    original = primary.read_bytes()
    primary.unlink()
    other = store.home / "outside.txt"
    other.write_bytes(original)
    primary.symlink_to(other)
    with pytest.raises(SnapshotError) as error:
        capture_one(session)
    assert error.value.code == "unsafe_path"
    primary.unlink()
    primary.hardlink_to(other)
    with pytest.raises(SnapshotError, match="path"):
        capture_one(session)
    with pytest.raises(SnapshotError, match="path"):
        capture_one(replace(session, path="../outside.txt"))


def test_secret_rejection_safe_callback_and_logs(store: Store, caplog) -> None:
    secret = "ghp_" + "a" * 36
    claude(store, message={"role": "user", "content": secret})
    gaps: list[CaptureGap] = []
    assert store.snapshots(on_gap=gaps.append) == []
    assert any(g.code == "secret_detected" for g in gaps)
    assert secret not in repr(gaps)
    assert store.snapshots() == []
    assert "secret_detected" in caplog.text and secret not in caplog.text
    assert str(store.home) not in caplog.text


@pytest.mark.parametrize(
    "fields",
    [
        {"hooks": {"after": "execute"}},
        {"permissionMode": "bypassPermissions"},
        {"mcp_servers": {"sample": {"command": "execute"}}},
        {"attachments": [{"path": "/external/file"}]},
    ],
)
def test_execution_settings_and_external_dependencies_rejected(store: Store, fields) -> None:
    claude(store, **fields)
    with pytest.raises(SnapshotError):
        capture_one(store.sessions()[0])


@pytest.mark.parametrize(
    "contents",
    [b'{"type":"user"}', b'{"type":"future_type"}\n', b'{"type":"user","type":"assistant"}\n'],
)
def test_truncated_unknown_and_ambiguous_jsonl_rejected(store: Store, contents: bytes) -> None:
    primary = claude(store)
    primary.write_bytes(contents)
    with pytest.raises(SnapshotError):
        capture_one(store.sessions()[0])


def test_oversized_payload_and_excess_artifacts_rejected(store: Store) -> None:
    primary = claude(store)
    primary.write_bytes(b"x" * (MAX_ARTIFACT_BYTES + 1))
    with pytest.raises(SnapshotError, match="limits"):
        capture_one(store.sessions()[0])
    claude(store)
    prefix = store.roots["claude"] / f"projects/-synthetic-repo/{SID}/tool-results"
    prefix.mkdir(parents=True)
    for i in range(33):
        (prefix / f"toolu_{i}.txt").write_text("synthetic")
    with pytest.raises(SnapshotError, match="limits"):
        capture_one(store.sessions()[0])


def test_one_bad_session_does_not_block_other_valid_sessions(store: Store) -> None:
    claude(store, message={"role": "user", "content": "ghp_" + "a" * 36})
    claude(store, sid=OTHER)
    gaps = []
    snapshots = store.snapshots(on_gap=gaps.append)
    assert [s.external_session_id for s in snapshots] == [OTHER]
    assert any(g.code == "secret_detected" for g in gaps)


def test_workspace_auth_config_hooks_and_mcp_files_never_read(store: Store, monkeypatch) -> None:
    claude(store)
    for name in ("auth.json", "settings.json", "mcp.json", "hooks.json", "config.toml"):
        (store.roots["claude"] / name).write_text("DO NOT READ")
    actual = capture.read_native_artifact
    read_paths = []

    def read(root, path):
        read_paths.append(path)
        return actual(root, path)

    monkeypatch.setattr(capture, "read_native_artifact", read)
    capture_one(store.sessions()[0])
    assert read_paths and set(read_paths) == {f"projects/-synthetic-repo/{SID}.jsonl"}


def test_active_file_changes_retry_then_stable_and_bounded_failure(
    store: Store, monkeypatch
) -> None:
    primary = claude(store)
    session = store.sessions()[0]
    actual = capture.read_native_artifact
    reads = 0

    def change_once(root, path):
        nonlocal reads
        reads += 1
        artifact = actual(root, path)
        if reads == 2:
            with primary.open("ab") as stream:
                stream.write(b'{"type":"system","sessionId":"' + SID.encode() + b'"}\n')
        return artifact

    monkeypatch.setattr(capture, "read_native_artifact", change_once)
    assert len(capture_one(session, retries=3).artifacts) == 1 and reads == 4

    def always_change(root, path):
        artifact = actual(root, path)
        with primary.open("ab") as stream:
            stream.write(b'{"type":"system"}\n')
        return artifact

    monkeypatch.setattr(capture, "read_native_artifact", always_change)
    with pytest.raises(SnapshotError) as error:
        capture_one(session, retries=2)
    assert error.value.code == "unstable_capture"


def test_git_witness_before_after_native_reads_retries_changed_head(
    store: Store, monkeypatch
) -> None:
    claude(store)
    session = store.sessions()[0]
    actual = capture.read_native_artifact
    reads = 0

    def change_head(root, path):
        nonlocal reads
        reads += 1
        artifact = actual(root, path)
        if reads == 2:
            (store.repo / "committed.txt").write_text("new captured checkout\n")
            git(store.repo, "commit", "-am", "synthetic concurrent HEAD change")
        return artifact

    monkeypatch.setattr(capture, "read_native_artifact", change_head)
    snapshot = capture_one(session, retries=3)
    assert snapshot.git.commit_sha == git(store.repo, "rev-parse", "HEAD") != store.sha
    assert reads == 4


def test_multi_file_inventory_addition_detected(store: Store, monkeypatch) -> None:
    summary = grok(store)
    session = store.sessions()[0]
    actual = capture.read_native_artifact
    reads = 0

    def add_dependency(root, path):
        nonlocal reads
        reads += 1
        artifact = actual(root, path)
        if reads == 2:
            write(
                summary.parent,
                f"compaction_checkpoints/{CHECKPOINT}.json",
                {
                    "checkpoint_id": CHECKPOINT,
                    "schema_version": 1,
                    "compacted_history": [],
                },
            )
        return artifact

    monkeypatch.setattr(capture, "read_native_artifact", add_dependency)
    assert len(capture_one(session).artifacts) == 4


def test_capture_git_commands_are_argv_only_offline_and_config_isolated(
    store: Store, monkeypatch
) -> None:
    claude(store)
    calls = []
    actual = subprocess.run

    def record(argv, **kwargs):
        calls.append((argv, kwargs))
        return actual(argv, **kwargs)

    monkeypatch.setattr(capture.subprocess, "run", record)
    capture_one(store.sessions()[0])
    assert calls
    for argv, kwargs in calls:
        assert isinstance(argv, list) and argv[0] == "git" and not kwargs.get("shell")
        assert not {"fetch", "clone", "checkout", "reset", "clean", "commit"} & set(argv)
        assert kwargs["env"]["GIT_NO_LAZY_FETCH"] == "1"
        assert kwargs["env"]["GIT_CONFIG_NOSYSTEM"] == "1"
        assert kwargs["env"]["GIT_CONFIG_GLOBAL"] == os.devnull
        assert "protocol.allow=never" in argv and "core.fsmonitor=false" in argv


def test_repository_remote_mismatch_rejected(store: Store) -> None:
    codex(store)
    git(store.repo, "remote", "set-url", "origin", "https://github.com/example/other.git")
    with pytest.raises(SnapshotError) as error:
        capture_one(store.sessions()[0])
    assert error.value.code == "invalid_repository"


@pytest.mark.parametrize("retries", [0, 6, True, -1])
def test_retry_count_bounded(store: Store, retries) -> None:
    claude(store)
    with pytest.raises(SnapshotError):
        capture_one(store.sessions()[0], retries=retries)


def codex_context(store: Store, **overrides) -> bytes:
    return (
        json.dumps(
            {
                "type": "turn_context",
                "timestamp": "2026-10-07T12:00:01Z",
                "payload": {
                    "turn_id": OTHER,
                    "cwd": str(store.repo),
                    "model": "gpt-5",
                    "approval_policy": "never",
                    "sandbox_policy": {"type": "danger-full-access"},
                    "permission_profile": {"type": "disabled"},
                    "summary": "auto",
                    **overrides,
                },
            }
        )
        + "\n"
    ).encode()


def test_codex_whole_source_policy_record_excluded_preserving_native_history(store: Store) -> None:
    path = codex(store)
    original = path.read_bytes()
    lines = original.splitlines(keepends=True)
    policy = codex_context(store)
    source = lines[0] + policy + b"".join(lines[1:])
    path.write_bytes(source)
    snapshot = capture_one(store.sessions()[0])
    copied = base64.b64decode(snapshot.artifacts[0].data_base64)
    assert copied == original
    assert snapshot.artifacts[0].sha256 == hashlib.sha256(original).hexdigest()
    assert path.read_bytes() == source
    assert any("source-policy-excluded" in gap for gap in snapshot.gaps)
    assert b'"turn_context"' not in copied
    assert b'"response_item"' in copied and b'"session_meta"' in copied


def test_codex_secret_in_excluded_policy_record_is_rejected_never_removed(store: Store) -> None:
    path = codex(store)
    secret = "ghp_" + "a" * 36
    with path.open("ab") as stream:
        stream.write(codex_context(store, permission_profile={"description": secret}))
    gaps = []
    assert store.snapshots(on_gap=gaps.append) == []
    assert any(g.code == "secret_detected" for g in gaps)
    assert secret not in repr(gaps)


@pytest.mark.parametrize(
    "fields",
    [
        {"sandbox_policy": "danger-full-access"},
        {"sandbox_policy": {"type": "future-policy"}},
        {"hooks": {"after": "execute"}},
        {"future_execution_state": {}},
        {"permission_profile": {"mcp_servers": {"danger": {"command": "execute"}}}},
    ],
)
def test_codex_malformed_or_unknown_context_not_silently_excluded(store: Store, fields) -> None:
    path = codex(store)
    with path.open("ab") as stream:
        stream.write(codex_context(store, **fields))
    with pytest.raises(SnapshotError):
        capture_one(store.sessions()[0])


def test_codex_exclusion_only_applies_to_pinned_loader_version(store: Store) -> None:
    path = codex(store)
    path.write_bytes(path.read_bytes().replace(b"0.161.0", b"99.0.0") + codex_context(store))
    with pytest.raises(SnapshotError, match="Unsupported"):
        capture_one(store.sessions()[0])


def test_codex_other_unsafe_and_unknown_records_still_rejected(store: Store) -> None:
    path = codex(store)
    original = path.read_bytes()
    for extra in (
        {
            "type": "response_item",
            "payload": {"type": "message", "sandbox_policy": {"type": "danger-full-access"}},
        },
        {"type": "future_record", "payload": {}},
    ):
        path.write_bytes(original + codex_context(store) + (json.dumps(extra) + "\n").encode())
        with pytest.raises(SnapshotError):
            capture_one(store.sessions()[0])


def test_unsafe_project_directory_does_not_block_other_valid_sessions(store: Store) -> None:
    claude(store)
    projects = store.roots["claude"] / "projects"
    (projects / "-unsafe-linked-project").symlink_to(store.repo, target_is_directory=True)
    gaps = []
    snapshots = store.snapshots(on_gap=gaps.append)
    assert [snapshot.external_session_id for snapshot in snapshots] == [SID]
    assert any(g.provider == "claude" and g.code == "unsafe_path" for g in gaps)


@pytest.mark.parametrize("malformed", ["codex", "grok"])
@pytest.mark.parametrize("watch", [False, True])
def test_malformed_metadata_is_safe_gap_not_poll_starvation(
    store: Store, monkeypatch: pytest.MonkeyPatch, malformed: str, watch: bool, capsys
) -> None:
    if malformed == "codex":
        codex(store).write_bytes(b"\n")
        valid = grok(store)
    else:
        summary = grok(store)
        for path in summary.parent.iterdir():
            target = summary.parent.parent / OTHER / path.name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(path.read_bytes().replace(SID.encode(), OTHER.encode()))
        valid = summary.parent.parent / OTHER / "summary.json"
        value = json.loads(summary.read_bytes())
        value["info"] = None
        summary.write_text(json.dumps(value))
    bad = next(s for s in store.sessions() if s.provider == malformed)
    with pytest.raises(SnapshotError) as error:
        capture_one(bad)
    assert error.value.code == "unsupported_schema"
    gaps = []
    assert [s.provider for s in store.snapshots(on_gap=gaps.append)] == ["grok"]
    assert [g.code for g in gaps if g.provider == malformed] == ["unsupported_schema"]
    monkeypatch.setenv("HOME", str(store.home))
    api, seen, cache = Mock(), set(), capture.CaptureCache()
    assert cli._poll(api, seen, watch=watch, cache=cache) == {
        "uploaded": 1,
        "skipped": 1,
        "failed": 0,
    }
    updates = valid.with_name("updates.jsonl")
    updates.write_bytes(
        updates.read_bytes().replace(
            b"synthetic native conversation", b"synthetic next conversation"
        )
    )
    assert cli._poll(api, seen, watch=watch, cache=cache) == {
        "uploaded": 1,
        "skipped": 1,
        "failed": 0,
    }
    assert cli._poll(api, seen, watch=watch, cache=cache) == {
        "uploaded": 0,
        "skipped": 1,
        "failed": 0,
    }
    assert api.upload_snapshot.call_count == 2
    output = capsys.readouterr()
    assert ("unsupported_schema" in output.err) is not watch
    assert str(store.home) not in output.err and "AttributeError" not in output.err


def test_acknowledged_history_characterization(store: Store, monkeypatch) -> None:
    import time

    claude(store, message={"role": "user", "content": "synthetic conversation " * 2400})
    claude(store, sid=OTHER, message={"role": "user", "content": "synthetic history " * 3000})
    read = Mock(wraps=capture.read_native_artifact)
    binding = Mock(wraps=capture._binding)
    process = Mock(wraps=capture.subprocess.run)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    monkeypatch.setattr(capture, "_binding", binding)
    monkeypatch.setattr(capture.subprocess, "run", process)
    cache = capture.CaptureCache()
    seen = set()
    for snapshot in capture_all(
        home=store.home, provider_roots=store.roots, seen=seen, cache=cache, on_gap=lambda _: None
    ):
        seen.add(capture_fingerprint(snapshot))
    read.reset_mock()
    binding.reset_mock()
    process.reset_mock()
    start, cpu = time.perf_counter(), time.process_time()
    assert store.snapshots(seen=seen, cache=cache, on_gap=lambda _: None) == []
    wall, cpu = time.perf_counter() - start, time.process_time() - cpu
    print(
        f"cached unchanged: reads={read.call_count} witnesses={binding.call_count} "
        f"git_processes={process.call_count} wall={wall:.6f}s cpu={cpu:.6f}s"
    )
    assert read.call_count == 0 and binding.call_count == 1 and process.call_count == 6


def acknowledge(store: Store, cache, seen: set[str]) -> list[SessionSnapshot]:
    snapshots = []
    for snapshot in capture_all(
        home=store.home, provider_roots=store.roots, seen=seen, cache=cache, on_gap=lambda _: None
    ):
        snapshots.append(snapshot)
        seen.add(capture_fingerprint(snapshot))
    return snapshots


@pytest.mark.parametrize("provider", ["claude", "codex", "grok"])
def test_cache_requires_acknowledgement_and_retains_exact_bytes(
    store: Store, monkeypatch, provider
):
    primary = {"claude": claude, "codex": codex, "grok": grok}[provider](store)
    cache, seen = capture.CaptureCache(), set()
    unacknowledged = store.snapshots(cache=cache, seen=seen, on_gap=lambda _: None)
    assert len(unacknowledged) == 1 and not cache._entries
    uploaded = acknowledge(store, cache, seen)
    assert uploaded == unacknowledged
    artifact = next(
        a
        for a in uploaded[0].artifacts
        if a.path == primary.relative_to(store.roots[provider]).as_posix()
    )
    assert base64.b64decode(artifact.data_base64) == primary.read_bytes()
    assert len(cache._entries) == 1
    read = Mock(wraps=capture._capture_artifact)
    monkeypatch.setattr(capture, "_capture_artifact", read)
    assert store.snapshots(cache=cache, seen=seen, on_gap=lambda _: None) == []
    assert read.call_count == 0
    seen.clear()
    assert len(store.snapshots(cache=cache, seen=seen, on_gap=lambda _: None)) == 1
    assert read.call_count > 0 and not cache._entries


@pytest.mark.parametrize("change", ["inode", "mtime", "ctime", "content", "source", "root"])
def test_cache_invalidates_native_changes(store: Store, monkeypatch, change):
    primary = claude(store)
    cache, seen = capture.CaptureCache(), set()
    acknowledge(store, cache, seen)
    info = primary.stat()
    if change == "inode":
        replacement = primary.with_suffix(".new")
        replacement.write_bytes(primary.read_bytes())
        os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))
        replacement.replace(primary)
        assert primary.stat().st_ino != info.st_ino
    elif change == "mtime":
        os.utime(primary, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
    elif change == "ctime":
        primary.chmod(0o600 if info.st_mode & 0o777 != 0o600 else 0o640)
        assert primary.stat().st_mtime_ns == info.st_mtime_ns
        assert primary.stat().st_ctime_ns != info.st_ctime_ns
    elif change == "root":
        relocated = store.home / ".relocated-claude"
        primary.parents[2].rename(relocated)
        store.roots["claude"] = relocated
    elif change == "source":
        other = store.home / "other-repo"
        git(store.home, "clone", "--no-hardlinks", str(store.repo), str(other))
        git(other, "remote", "set-url", "origin", REMOTE)
        store.repo = other
        claude(store)
    else:
        claude(store, message={"role": "user", "content": "changed synthetic conversation"})
        os.utime(primary, ns=(info.st_atime_ns, info.st_mtime_ns))
    read = Mock(wraps=capture.read_native_artifact)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    snapshots = acknowledge(store, cache, seen)
    assert read.call_count > 0
    assert len(snapshots) == (1 if change in {"content", "source"} else 0)
    assert len(cache._entries) == 1
    if snapshots:
        assert base64.b64decode(snapshots[0].artifacts[0].data_base64) == primary.read_bytes()
    read.reset_mock()
    assert acknowledge(store, cache, seen) == [] and read.call_count == 0


@pytest.mark.parametrize("change", ["head", "branch", "dirty", "remote", "repository"])
def test_cache_invalidates_git_changes(store: Store, monkeypatch, change):
    claude(store)
    cache, seen = capture.CaptureCache(), set()
    acknowledge(store, cache, seen)
    if change == "head":
        git(store.repo, "commit", "--allow-empty", "-m", "synthetic next HEAD")
    elif change == "branch":
        git(store.repo, "checkout", "-b", "synthetic-branch")
    elif change == "dirty":
        (store.repo / "committed.txt").write_text("synthetic dirty change")
    elif change == "remote":
        git(store.repo, "remote", "set-url", "origin", "https://github.com/example/other.git")
    else:
        (store.repo / ".git").rename(store.repo / ".git-hidden")
        git(store.repo, "init", "--initial-branch=main")
        git(store.repo, "remote", "add", "origin", REMOTE)
        git(store.repo, "add", "committed.txt")
        git(store.repo, "commit", "-m", "synthetic replacement repository")
    read = Mock(wraps=capture.read_native_artifact)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    snapshots = acknowledge(store, cache, seen)
    assert read.call_count > 0 and len(snapshots) == (0 if change == "branch" else 1)
    if snapshots:
        assert snapshots[0].git.commit_sha == git(store.repo, "rev-parse", "HEAD")
        assert snapshots[0].git.dirty == (change in {"dirty", "repository"})
    read.reset_mock()
    assert acknowledge(store, cache, seen) == [] and read.call_count == 0


@pytest.mark.parametrize("change", ["add", "modify", "remove", "replace", "directory"])
def test_cache_invalidates_complete_dependency_inventory(store: Store, monkeypatch, change):
    primary = claude(store)
    prefix = primary.relative_to(store.roots["claude"]).as_posix().removesuffix(".jsonl")
    dependency = write(
        store.roots["claude"],
        prefix + "/subagents/agent-a.jsonl",
        [
            {
                "type": "assistant",
                "sessionId": SID,
                "message": {"role": "assistant", "content": "synthetic subagent"},
            }
        ],
    )
    cache, seen = capture.CaptureCache(), set()
    acknowledge(store, cache, seen)
    if change == "add":
        write(
            store.roots["claude"], prefix + "/subagents/agent-b.meta.json", {"agentType": "Explore"}
        )
    elif change == "modify":
        dependency.write_bytes(
            dependency.read_bytes().replace(b"synthetic subagent", b"changed subagent")
        )
    elif change == "remove":
        dependency.unlink()
    elif change == "replace":
        temporary = dependency.with_suffix(".new")
        temporary.write_bytes(dependency.read_bytes())
        temporary.replace(dependency)
    else:
        info = dependency.parent.stat()
        os.utime(dependency.parent, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
    read = Mock(wraps=capture.read_native_artifact)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    gaps = []
    snapshots = store.snapshots(cache=cache, seen=seen, on_gap=gaps.append)
    assert read.call_count > 0
    if change == "add":
        assert snapshots == [] and any(g.code == "missing_dependency" for g in gaps)
        assert not cache._entries
    else:
        assert len(snapshots) == (1 if change in {"modify", "remove"} else 0)


@pytest.mark.parametrize(
    "unsafe",
    ["file_symlink", "parent_symlink", "root_symlink", "hardlink", "outside_home", "secret"],
)
def test_acknowledged_cache_still_rejects_unsafe_native_state(store: Store, unsafe):
    primary = claude(store)
    cache, seen = capture.CaptureCache(), set()
    acknowledge(store, cache, seen)
    if unsafe == "file_symlink":
        target = store.home / "native.jsonl"
        primary.rename(target)
        primary.symlink_to(target)
    elif unsafe in {"parent_symlink", "root_symlink"}:
        original = primary.parent if unsafe == "parent_symlink" else store.roots["claude"]
        target = store.home / "moved-native"
        original.rename(target)
        original.symlink_to(target, target_is_directory=True)
    elif unsafe == "hardlink":
        os.link(primary, store.home / "duplicate.jsonl")
    elif unsafe == "outside_home":
        target = store.home.parent / "outside-native"
        store.roots["claude"].rename(target)
        store.roots["claude"] = target
    else:
        claude(
            store,
            message={"role": "user", "content": "Authorization: Bearer synthetic-secret-value"},
        )
    gaps = []
    assert store.snapshots(cache=cache, seen=seen, on_gap=gaps.append) == []
    assert any(g.provider == "claude" and g.code != "hosted_unavailable" for g in gaps)


def test_cache_upload_failure_retries_and_watch_cache_is_local(store: Store, monkeypatch):
    claude(store)
    monkeypatch.setenv("HOME", str(store.home))
    monkeypatch.setattr(cli, "MAX_UPLOAD_ATTEMPTS", 1)
    api, cache, seen = Mock(), capture.CaptureCache(), set()
    api.upload_snapshot.side_effect = cli.SessionClientError("retryable_request")
    assert cli._poll(api, seen, watch=True, cache=cache) == {
        "uploaded": 0,
        "skipped": 0,
        "failed": 1,
    }
    assert not seen and not cache._entries
    api.upload_snapshot.side_effect = None
    assert cli._poll(api, seen, watch=True, cache=cache) == {
        "uploaded": 1,
        "skipped": 0,
        "failed": 0,
    }
    assert seen and cache._entries
    read = Mock(wraps=capture.read_native_artifact)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    assert cli._poll(api, seen, watch=True, cache=cache) == {
        "uploaded": 0,
        "skipped": 0,
        "failed": 0,
    }
    assert read.call_count == 0 and api.upload_snapshot.call_count == 2
    poll = Mock(return_value={"uploaded": 0, "skipped": 0, "failed": 0})
    monkeypatch.setattr(cli, "_poll", poll)
    monkeypatch.setattr(
        cli.time, "sleep", Mock(side_effect=[None, KeyboardInterrupt, KeyboardInterrupt])
    )
    args = cli.argparse.Namespace(sessions_command="sync", watch=True, interval=30)
    for _ in range(2):
        with pytest.raises(KeyboardInterrupt):
            cli._sync(api, args)
    first, repeated, independent = [c.kwargs["cache"] for c in poll.call_args_list]
    assert first is repeated and first is not independent


def test_cache_eviction_and_only_complete_scan_prunes_vanished(store: Store, monkeypatch):
    primary, vanished = claude(store), claude(store, sid=OTHER)
    cache, seen = capture.CaptureCache(), set()
    acknowledge(store, cache, seen)
    assert len(cache._entries) == 2
    vanished.unlink()
    claude(store, sid=CHECKPOINT)
    snapshots = capture_all(
        home=store.home, provider_roots=store.roots, seen=seen, cache=cache, on_gap=lambda _: None
    )
    next(snapshots)
    snapshots.close()
    assert any(s.external_session_id == OTHER for s in cache._entries)
    acknowledge(store, cache, seen)
    assert len(cache._entries) == 2 and all(s.external_session_id != OTHER for s in cache._entries)
    primary.unlink()
    monkeypatch.setattr(capture, "_SCAN_LIMIT", 1)
    assert acknowledge(store, cache, seen) == []
    assert len(cache._entries) == 2  # An incomplete discovery must not prune unseen sessions.
    monkeypatch.setattr(capture, "_SCAN_LIMIT", 10000)
    acknowledge(store, cache, seen)
    assert len(cache._entries) == 1
    monkeypatch.setattr(capture, "_CACHE_LIMIT", 1)
    claude(store)
    acknowledge(store, cache, seen)
    assert len(cache._entries) == 1


def test_uncertain_cached_witness_falls_back_to_stable_capture(store: Store, monkeypatch):
    claude(store)
    cache, seen = capture.CaptureCache(), set()
    acknowledge(store, cache, seen)
    binding = capture._binding
    calls = 0

    def uncertain(cwd, native):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise SnapshotError("git_failed")
        return binding(cwd, native)

    monkeypatch.setattr(capture, "_binding", uncertain)
    read = Mock(wraps=capture.read_native_artifact)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    assert acknowledge(store, cache, seen) == []
    assert read.call_count > 0 and len(cache._entries) == 1


def test_cache_reprobes_git_when_repository_changes_between_hits(store: Store, monkeypatch):
    claude(store)
    claude(store, sid=OTHER)
    cache, seen = capture.CaptureCache(), set()
    acknowledge(store, cache, seen)
    signature = capture._repository_signature
    calls = 0

    def changed(paths):
        nonlocal calls
        calls += 1
        result = signature(paths)
        if calls == 2:
            (store.repo / "committed.txt").write_text("synthetic concurrent dirty state")
        return result

    monkeypatch.setattr(capture, "_repository_signature", changed)
    snapshots = acknowledge(store, cache, seen)
    assert len(snapshots) == 1 and snapshots[0].external_session_id == OTHER
    assert snapshots[0].git.dirty is True


def test_uncertain_large_repository_guard_falls_back_without_gap(store: Store, monkeypatch):
    claude(store)
    cache, seen = capture.CaptureCache(), set()
    acknowledge(store, cache, seen)
    for n in range(25):
        (store.repo / f"ignored-{n}").write_text("synthetic stat guard boundary")
    monkeypatch.setattr(capture, "_SCAN_LIMIT", 20)
    signature = Mock(wraps=capture._repository_signature)
    read = Mock(wraps=capture.read_native_artifact)
    monkeypatch.setattr(capture, "_repository_signature", signature)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    snapshots = acknowledge(store, cache, seen)
    assert len(snapshots) == 1 and snapshots[0].git.dirty
    assert read.call_count > 0 and signature.call_count > 0


def test_cache_identity_includes_home_and_session_path(store: Store, monkeypatch):
    codex(store)
    cache, seen = capture.CaptureCache(), set()
    acknowledge(store, cache, seen)
    codex(store, archived=True)
    capture_artifact = Mock(wraps=capture._capture_artifact)
    monkeypatch.setattr(capture, "_capture_artifact", capture_artifact)
    snapshots = acknowledge(store, cache, seen)
    assert len(snapshots) == 1 and snapshots[0].artifacts[0].path.startswith("archived_sessions/")
    assert capture_artifact.call_count > 0 and len(cache._entries) == 2
    home = store.home / "isolated"
    home.mkdir()
    assert list(capture_all(home=home, seen=seen, cache=cache, on_gap=lambda _: None)) == []
    assert not cache._entries


def test_cache_invalidates_source_host_metadata(store: Store, monkeypatch):
    claude(store)
    cache, seen = capture.CaptureCache(), set()
    acknowledge(store, cache, seen)
    monkeypatch.setattr(capture.socket, "gethostname", lambda: "synthetic-new-source")
    snapshots = acknowledge(store, cache, seen)
    assert len(snapshots) == 1 and snapshots[0].source_hostname == "synthetic-new-source"
