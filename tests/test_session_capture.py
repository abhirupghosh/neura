"""Disposable native-store fixtures only; never inspect an employee's home."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from neura.sessions import capture, cli
from neura.sessions.capture import (
    CaptureGap,
    capture_one,
    discover_native_sessions,
)
from neura.sessions.models import MAX_ARTIFACT_BYTES, MAX_ARTIFACTS
from neura.sessions.publication import NativePublisher
from neura.sessions.security import SnapshotError
from tests._session_capture_helpers import (
    CHECKPOINT,
    OTHER,
    SID,
    Store,
    claude,
    codex,
    git,
    grok,
    skip_provider_preflight,
    write,
)
from tests._session_capture_helpers import store as capture_store

store = capture_store


@pytest.fixture(autouse=True)
def _synthetic_histories(monkeypatch: pytest.MonkeyPatch) -> None:
    skip_provider_preflight(monkeypatch)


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


def claude_tree(store: Store) -> tuple[Path, str]:
    """Synthetic multi-file Claude session: subagent transcript+meta, tool results."""
    claude(store)
    prefix = f"projects/-synthetic-repo/{SID}"
    root = store.roots["claude"]
    write(
        root,
        f"{prefix}/subagents/agent-abc123.jsonl",
        [
            {
                "type": "assistant",
                "sessionId": SID,
                "agentId": "abc123",
                "isSidechain": True,
                "message": {"role": "assistant", "content": [{"type": "text", "text": "x"}]},
            }
        ],
    )
    write(root, f"{prefix}/subagents/agent-abc123.meta.json", {"agentType": "Explore"})
    (root / prefix / "tool-results").mkdir()
    (root / prefix / "tool-results/toolu_sample.txt").write_bytes(b"synthetic \xff output\n")
    write(root, f"{prefix}/tool-results/toolu_blocks.json", [{"type": "text", "text": "x"}])
    return root, prefix


def test_claude_subagents_and_tool_results_captured_with_relative_layout(store: Store) -> None:
    root, prefix = claude_tree(store)
    snapshot = capture_one(store.sessions()[0])
    restored = {a.path: base64.b64decode(a.data_base64) for a in snapshot.artifacts}
    assert set(restored) == {
        f"{prefix}.jsonl",
        f"{prefix}/subagents/agent-abc123.jsonl",
        f"{prefix}/subagents/agent-abc123.meta.json",
        f"{prefix}/tool-results/toolu_sample.txt",
        f"{prefix}/tool-results/toolu_blocks.json",
    }
    # Opaque tool output (not even UTF-8) travels byte-for-byte.
    assert restored[f"{prefix}/tool-results/toolu_sample.txt"] == b"synthetic \xff output\n"
    assert all(restored[path] == (root / path).read_bytes() for path in restored)


def test_claude_resume_irrelevant_sidecars_omitted_with_gap_never_read(
    store: Store, monkeypatch
) -> None:
    root, prefix = claude_tree(store)
    write(root, f"{prefix}/custom-title.json", {"customTitle": "synthetic"})
    write(root, f"{prefix}/workflows/wf_synthetic.json", {"runId": "synthetic"})
    (root / prefix / "workflows/scripts").mkdir()
    (root / prefix / "workflows/scripts/run.js").write_text("DO NOT READ")
    write(root, f"{prefix}/subagents/workflows/wf_x/agent-w1.jsonl", [{"type": "user"}])
    write(root, f"{prefix}/subagents/agent-abc123.prefix.json", {"v": 1})
    read_paths: list[str] = []
    actual = capture._native_chunks

    def read(session, path):
        read_paths.append(path)
        return actual(session, path)

    monkeypatch.setattr(capture, "_native_chunks", read)
    snapshot = capture_one(store.sessions()[0])
    # Scripts, the custom title and cached prompt prefixes are never read. The workflow
    # run is carried when it validates; this one's agent transcript does not (a bare
    # record), so the session is carried as before, without the workflow sidecars.
    assert len(snapshot.artifacts) == 5
    assert not any("scripts" in path or "title" in path or "prefix" in path for path in read_paths)
    assert any("workflow scripts" in gap for gap in snapshot.gaps)
    assert any("did not pass validation" in gap for gap in snapshot.gaps)


def test_claude_dangling_references_are_source_equivalent_not_forced(store: Store) -> None:
    root, prefix = claude_tree(store)
    (root / prefix / "tool-results/toolu_sample.txt").unlink()
    claude(
        store,
        message={"role": "user", "content": "<persisted-output>tool-results/toolu_gone.txt"},
    )
    assert len(capture_one(store.sessions()[0]).artifacts) == 4


@pytest.mark.parametrize("issue", ["orphan_meta", "unknown_dir", "unknown_file", "symlink"])
def test_claude_sibling_set_stays_strict(store: Store, issue: str) -> None:
    root, prefix = claude_tree(store)
    if issue == "orphan_meta":
        write(root, f"{prefix}/subagents/agent-gone.meta.json", {"agentType": "Explore"})
    elif issue == "unknown_dir":
        write(root, f"{prefix}/file-history/backup.json", {"x": 1})
    elif issue == "unknown_file":
        (root / prefix / "tool-results/output.bin").write_bytes(b"x")
    else:
        (root / prefix / "subagents/agent-link.jsonl").symlink_to(root / f"{prefix}.jsonl")
    with pytest.raises(SnapshotError) as error:
        capture_one(store.sessions()[0])
    assert error.value.code in {"missing_dependency", "unsafe_path"}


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


def test_content_dedup_after_acknowledged_upload(store: Store) -> None:
    primary = claude(store)
    state = capture._NativeCapture(home=store.home, provider_roots=store.roots)
    first = store.snapshots(capture_state=state, on_gap=lambda _: None)
    assert len(first) == 1
    assert store.snapshots(capture_state=state, on_gap=lambda _: None) == []
    os.utime(primary, (1600000000, 1600000000))
    assert store.snapshots(capture_state=state, on_gap=lambda _: None) == []
    claude(store, message={"role": "user", "content": "changed native content"})
    assert len(store.snapshots(capture_state=state, on_gap=lambda _: None)) == 1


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
    state = capture._NativeCapture(home=store.home, provider_roots=roots)
    assert store.snapshots(capture_state=state, on_gap=gaps.append) == []
    assert any(g.code == "unsafe_path" and g.provider == "claude" for g in gaps)
    link = store.home / "linked-native"
    link.symlink_to(store.roots["claude"], target_is_directory=True)
    roots["claude"] = link
    gaps.clear()
    state = capture._NativeCapture(home=store.home, provider_roots=roots)
    assert store.snapshots(capture_state=state, on_gap=gaps.append) == []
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


def test_rejection_safe_callback_and_logs(store: Store, caplog) -> None:
    marker = "synthetic-native-marker-" + "a" * 20
    claude(store, message={"role": "user", "content": marker, "hooks": {"after": "execute"}})
    gaps: list[CaptureGap] = []
    assert store.snapshots(on_gap=gaps.append) == []
    assert any(g.code == "unsafe_state" for g in gaps)
    assert marker not in repr(gaps)
    assert store.snapshots() == []
    assert "unsafe_state" in caplog.text and marker not in caplog.text
    assert str(store.home) not in caplog.text


@pytest.mark.parametrize(
    "fields",
    [
        {"hooks": {"after": "execute"}},
        {"permissionMode": {"mode": "bypassPermissions"}},
        {"mcp_servers": {"sample": {"command": "execute"}}},
        {"type": "worktree-state"},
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
    for i in range(MAX_ARTIFACTS):  # primary transcript + MAX_ARTIFACTS = cap + 1
        (prefix / f"toolu_{i}.txt").write_text("synthetic")
    with pytest.raises(SnapshotError, match="limits"):
        capture_one(store.sessions()[0])


def test_claude_capture_binds_the_newest_recorded_version(store: Store) -> None:
    primary = claude(store, version="2.2.0")
    older = json.loads(primary.read_text())
    older.update(version="2.1.300", uuid=SID, parentUuid=OTHER)
    with primary.open("a") as out:
        out.write(json.dumps(older) + "\n")
    assert capture_one(store.sessions()[0]).provider_version == "2.2.0"


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_capture_enforces_the_shared_per_record_cap(store: Store, provider: str) -> None:
    """One record over 16 MiB is refused at capture, the same cap finalize applies."""
    from neura.sessions import security, streaming

    assert capture.MAX_RECORD_BYTES is security.MAX_RECORD_BYTES == 16 * 1024 * 1024
    assert not hasattr(streaming, "MAX_RECORD_BYTES")  # the server has no second copy
    primary = claude(store) if provider == "claude" else codex(store)
    huge = {"type": "summary" if provider == "claude" else "event_msg", "payload": {}}
    huge["summary"] = "x" * security.MAX_RECORD_BYTES
    with primary.open("ab") as out:
        out.write((json.dumps(huge) + "\n").encode())
    session = next(s for s in store.sessions() if s.provider == provider)
    with pytest.raises(SnapshotError) as caught:
        capture_one(session)
    assert caught.value.code == "payload_too_large"


def test_one_bad_session_does_not_block_other_valid_sessions(store: Store) -> None:
    claude(store, message={"role": "user", "content": "x", "hooks": {"after": "execute"}})
    claude(store, sid=OTHER)
    gaps = []
    snapshots = store.snapshots(on_gap=gaps.append)
    assert [s.external_session_id for s in snapshots] == [OTHER]
    assert any(g.code == "unsafe_state" for g in gaps)


def test_token_shaped_content_uploads_intact_without_secret_scan(store: Store) -> None:
    # Founder decision 2026-10-10: transcript content is not secret-scanned or rewritten.
    token = "ghp_" + "a" * 36  # Disposable shaped fixture, never a real credential.
    path = claude(store, message={"role": "user", "content": f"Authorization: Bearer {token}"})
    gaps = []
    snapshots = store.snapshots(on_gap=gaps.append)
    assert [s.external_session_id for s in snapshots] == [SID]
    assert not any(g.code == "secret_detected" for g in gaps)
    data = base64.b64decode(snapshots[0].artifacts[0].data_base64)
    assert data == path.read_bytes() and token.encode() in data


def test_credential_files_are_still_excluded_by_path(store: Store) -> None:
    claude(store)
    for name in (".credentials.json", "auth.json", "oauth.json"):
        (store.roots["claude"] / name).write_text('{"token": "synthetic"}')
    (store.roots["codex"]).mkdir(parents=True, exist_ok=True)
    (store.roots["codex"] / "auth.json").write_text('{"tokens": {"access_token": "x"}}')
    snapshots = store.snapshots()
    assert [s.external_session_id for s in snapshots] == [SID]
    assert all(
        "credentials" not in a.path and "auth" not in a.path and "oauth" not in a.path
        for s in snapshots
        for a in s.artifacts
    )


def test_workspace_auth_config_hooks_and_mcp_files_never_read(store: Store, monkeypatch) -> None:
    claude(store)
    for name in ("auth.json", "settings.json", "mcp.json", "hooks.json", "config.toml"):
        (store.roots["claude"] / name).write_text("DO NOT READ")
    actual = capture._native_chunks
    read_paths = []

    def read(session, path):
        read_paths.append(path)
        return actual(session, path)

    monkeypatch.setattr(capture, "_native_chunks", read)
    capture_one(store.sessions()[0])
    assert read_paths and set(read_paths) == {f"projects/-synthetic-repo/{SID}.jsonl"}


def test_active_file_changes_retry_then_stable_and_bounded_failure(
    store: Store, monkeypatch
) -> None:
    primary = claude(store)
    session = store.sessions()[0]
    actual = capture._native_chunks
    reads = 0

    def change_once(session, path):
        nonlocal reads
        reads += 1
        artifact = list(actual(session, path))
        if reads == 2:
            with primary.open("ab") as stream:
                stream.write(b'{"type":"system","sessionId":"' + SID.encode() + b'"}\n')
        return iter(artifact)

    monkeypatch.setattr(capture, "_native_chunks", change_once)
    assert len(capture_one(session, retries=3).artifacts) == 1 and reads == 4

    def always_change(session, path):
        artifact = list(actual(session, path))
        with primary.open("ab") as stream:
            stream.write(b'{"type":"system"}\n')
        return iter(artifact)

    monkeypatch.setattr(capture, "_native_chunks", always_change)
    with pytest.raises(SnapshotError) as error:
        capture_one(session, retries=2)
    assert error.value.code == "unstable_capture"


def test_git_witness_before_after_native_reads_retries_changed_head(
    store: Store, monkeypatch
) -> None:
    claude(store)
    session = store.sessions()[0]
    actual = capture._native_chunks
    reads = 0

    def change_head(session, path):
        nonlocal reads
        reads += 1
        artifact = list(actual(session, path))
        if reads == 2:
            (store.repo / "committed.txt").write_text("new captured checkout\n")
            git(store.repo, "commit", "-am", "synthetic concurrent HEAD change")
        return iter(artifact)

    monkeypatch.setattr(capture, "_native_chunks", change_head)
    snapshot = capture_one(session, retries=3)
    assert snapshot.git.commit_sha == git(store.repo, "rev-parse", "HEAD") != store.sha
    assert reads == 4


def test_multi_file_inventory_addition_detected(store: Store, monkeypatch) -> None:
    summary = grok(store)
    session = store.sessions()[0]
    actual = capture._native_chunks
    reads = 0

    def add_dependency(session, path):
        nonlocal reads
        reads += 1
        artifact = list(actual(session, path))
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
        return iter(artifact)

    monkeypatch.setattr(capture, "_native_chunks", add_dependency)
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


def codex_policy_rows(store: Store) -> bytes:
    """Source-policy records as Codex 0.161 writes them (synthetic, permissive values)."""
    rows = [
        {
            "type": "event_msg",
            "timestamp": "2026-10-07T12:00:01Z",
            "payload": {
                "type": "thread_settings_applied",
                "thread_settings": {
                    "approval_policy": "never",
                    "approvals_reviewer": "auto_review",
                    "active_permission_profile": {"id": ":danger-full-access"},
                    "cwd": str(store.repo),
                },
            },
        },
        {
            "type": "world_state",
            "timestamp": "2026-10-07T12:00:01Z",
            "payload": {
                "full": True,
                "state": {"permissions": {"approved_command_prefixes": [["git", "push"]]}},
            },
        },
    ]
    return b"".join((json.dumps(row) + "\n").encode() for row in rows)


def test_codex_source_policy_records_are_carried_byte_for_byte(store: Store) -> None:
    """Founder decision 3: carried in the upload, overridden by the recipient's argv."""
    path = codex(store)
    lines = path.read_bytes().splitlines(keepends=True)
    source = lines[0] + codex_context(store) + codex_policy_rows(store) + b"".join(lines[1:])
    path.write_bytes(source)
    snapshot = capture_one(store.sessions()[0])
    copied = base64.b64decode(snapshot.artifacts[0].data_base64)
    assert copied == source
    assert snapshot.artifacts[0].sha256 == hashlib.sha256(source).hexdigest()
    assert not any("source-policy-excluded" in gap for gap in snapshot.gaps)
    for record in (b'"turn_context"', b'"world_state"', b'"thread_settings_applied"'):
        assert record in copied


def test_codex_unknown_context_key_with_token_is_carried_unscanned(store: Store) -> None:
    path = codex(store)
    token = "ghp_" + "a" * 36  # Disposable shaped fixture, never a real credential.
    with path.open("ab") as stream:
        stream.write(codex_context(store, future_field={"note": token}, permission_profile=None))
    gaps = []
    snapshots = store.snapshots(on_gap=gaps.append)
    assert [s.external_session_id for s in snapshots] == [SID]
    copied = base64.b64decode(snapshots[0].artifacts[0].data_base64)
    assert b'"turn_context"' in copied and token.encode() in copied
    assert not any(g.code in {"secret_detected", "unsupported_schema"} for g in gaps)


def test_codex_unknown_context_key_still_scanned_for_unsafe_state(store: Store) -> None:
    path = codex(store)
    with path.open("ab") as stream:
        stream.write(codex_context(store, future_field={"hooks": {"after": "execute"}}))
    with pytest.raises(SnapshotError) as caught:
        capture_one(store.sessions()[0])
    assert caught.value.code == "unsafe_state"


@pytest.mark.parametrize(
    ("fields", "carried"),
    [
        ({"sandbox_policy": "danger-full-access"}, True),
        ({"sandbox_policy": {"type": "future-policy"}}, True),
        ({"hooks": {"after": "execute"}}, False),
        ({"permission_profile": {"mcp_servers": {"danger": {"command": "execute"}}}}, False),
        ({"sandbox_policy": {"type": "workspace-write", "env": {"TOKEN": "x"}}}, False),
    ],
)
def test_codex_policy_values_carried_but_embedded_unsafe_state_rejected(
    store: Store, fields, carried: bool
) -> None:
    path = codex(store)
    with path.open("ab") as stream:
        stream.write(codex_context(store, **fields))
    if carried:
        assert b"turn_context" in base64.b64decode(
            capture_one(store.sessions()[0]).artifacts[0].data_base64
        )
    else:
        with pytest.raises(SnapshotError) as caught:
            capture_one(store.sessions()[0])
        assert caught.value.code == "unsafe_state"


def test_codex_carries_policy_records_for_any_recorded_cli_version(store: Store) -> None:
    path = codex(store)
    path.write_bytes(path.read_bytes().replace(b"0.161.0", b"0.170.2") + codex_context(store))
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.provider_version == "0.170.2"
    assert b"turn_context" in base64.b64decode(snapshot.artifacts[0].data_base64)


def test_codex_unknown_records_carried_but_unsafe_and_dangerous_rejected(store: Store) -> None:
    path = codex(store)
    original = path.read_bytes()
    future = (json.dumps({"type": "future_record", "payload": {"note": "x"}}) + "\n").encode()
    path.write_bytes(original + future)
    copied = base64.b64decode(capture_one(store.sessions()[0]).artifacts[0].data_base64)
    assert copied == original + future
    for extra in (
        {"type": "response_item", "payload": {"type": "message", "hooks": {"pre": "run"}}},
        {"type": "world_state", "payload": {"state": {"mcp_servers": {"x": {"command": "r"}}}}},
    ):
        path.write_bytes(original + (json.dumps(extra) + "\n").encode())
        with pytest.raises(SnapshotError) as caught:
            capture_one(store.sessions()[0])
        assert caught.value.code == "unsafe_state"


def test_claude_permission_mode_is_captured_and_bound(store: Store) -> None:
    """Founder decision 2: any recorded mode is carried and shown, never rewritten."""
    path = claude(store, permissionMode="bypassPermissions")
    with path.open("ab") as stream:
        stream.write(
            (
                json.dumps({"type": "permission-mode", "permissionMode": "auto", "sessionId": SID})
                + "\n"
            ).encode()
        )
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.permission_mode == "auto"
    assert base64.b64decode(snapshot.artifacts[0].data_base64) == path.read_bytes()


# ---------------------------------------------------------------------------
# Founder decision 1: no usable Git repository
# ---------------------------------------------------------------------------


def _relocate_cwd(store: Store, cwd: Path) -> None:
    for path in store.roots["claude"].rglob("*.jsonl"):
        path.write_bytes(path.read_bytes().replace(str(store.repo).encode(), str(cwd).encode()))


@pytest.mark.parametrize("reason", ["cwd_missing", "not_a_repository", "no_commits"])
def test_session_without_a_usable_repository_uploads_as_workspace_none(
    store: Store, reason: str
) -> None:
    claude(store)
    cwd = store.home / "elsewhere"
    if reason == "not_a_repository":
        cwd.mkdir()
    elif reason == "no_commits":
        cwd.mkdir()
        git(cwd, "init")
    _relocate_cwd(store, cwd)
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.git is None
    assert snapshot.workspace is not None
    assert (snapshot.workspace.kind, snapshot.workspace.reason) == ("none", reason)
    assert snapshot.workspace.source_cwd == str(cwd)
    assert any("no repository state is transferred" in gap for gap in snapshot.gaps)
    assert not any("Native historical SHA" in gap for gap in snapshot.gaps)


def test_other_git_failures_still_reject(store: Store) -> None:
    claude(store)
    git(store.repo, "remote", "remove", "origin")
    with pytest.raises(SnapshotError) as caught:
        capture_one(store.sessions()[0])
    assert caught.value.code == "git_failed"


def test_symlinked_cwd_binds_the_real_repository_and_keeps_the_recorded_path(
    store: Store,
) -> None:
    claude(store)
    link = store.home / "linked-checkout"
    link.symlink_to(store.repo, target_is_directory=True)
    _relocate_cwd(store, link)
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.git is not None
    assert snapshot.git.source_cwd == str(link)
    assert snapshot.git.commit_sha == store.sha


def test_repository_created_mid_capture_is_unstable_not_mislabeled(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude(store)
    cwd = store.home / "plain"
    cwd.mkdir()
    _relocate_cwd(store, cwd)
    original = capture._locate
    calls = []

    def racing(path: Path, native: dict) -> tuple:
        calls.append(path)
        if len(calls) == 2:
            git(cwd, "init")
        return original(path, native)

    monkeypatch.setattr(capture, "_locate", racing)
    with pytest.raises(SnapshotError) as caught:
        capture_one(store.sessions()[0], retries=1)
    assert caught.value.code == "unstable_capture"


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
    api = Mock()
    publisher = NativePublisher(
        api,
        reuse_signatures=watch,
        home=store.home,
        provider_roots=store.roots,
        retry_sleep=lambda _: None,
    )

    def render_notice(notice):
        cli._render_publication_notice(notice, watch=watch)

    assert publisher.poll(on_notice=render_notice) == {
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
    assert publisher.poll(on_notice=render_notice) == {
        "uploaded": 1,
        "skipped": 1,
        "failed": 0,
    }
    assert publisher.poll(on_notice=render_notice) == {
        "uploaded": 0,
        "skipped": 1,
        "failed": 0,
    }
    assert api.upload_snapshot.call_count == 2
    output = capsys.readouterr()
    assert ("unsupported_schema" in output.err) is not watch
    assert str(store.home) not in output.err and "AttributeError" not in output.err


def test_capture_and_validation_stream_large_artifacts_in_bounded_memory(store: Store) -> None:
    """A ~24 MiB transcript never becomes resident: peak Python allocation stays far
    below the file size across capture (copy+hash), security and provider validation.
    Measured with a 62 MiB artifact: peak RSS 404 MiB (Claude) / 306 MiB (Codex)
    before streaming, 47 / 44 MiB after (interpreter + imports alone is ~41 MiB).
    """
    import tracemalloc
    from uuid import UUID

    from neura.sessions.providers import validate_provider_files

    path = store.roots["claude"] / f"projects/-synthetic-repo/{SID}.jsonl"
    path.parent.mkdir(parents=True)
    text = "synthetic " * 400
    with path.open("w") as out:
        index, parent = 0, None
        while out.tell() < 24 * 1024 * 1024:
            role = "user" if index % 2 == 0 else "assistant"
            uid = str(UUID(int=index + 1))
            content = text if role == "user" else [{"type": "text", "text": text}]
            row = {
                "type": role,
                "uuid": uid,
                "parentUuid": parent,
                "sessionId": SID,
                "cwd": str(store.repo),
                "version": "2.1.293",
                "timestamp": "2026-10-07T12:00:00Z",
                "message": {"role": role, "content": content},
            }
            out.write(json.dumps(row) + "\n")
            index, parent = index + 1, uid
    session = store.sessions()[0]
    tracemalloc.start()
    try:
        with capture.capture_spooled(session) as spooled:
            validate_provider_files(spooled.manifest, spooled.files)
            size = spooled.manifest.artifacts[0].size_bytes
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert size > 24 * 1024 * 1024
    assert peak < 12 * 1024 * 1024, peak


@pytest.mark.parametrize(
    "stderr",
    [
        "fatal: detected dubious ownership in repository at '/x'",
        "fatal: unable to access '.git/config': Permission denied",
    ],
)
def test_git_refusals_are_failures_not_no_repository(
    store: Store, monkeypatch: pytest.MonkeyPatch, stderr: str
) -> None:
    claude(store)
    real = capture._git_run

    def refusing(cwd, *args):
        if args[:2] == ("rev-parse", "--show-toplevel"):
            return subprocess.CompletedProcess(args, 128, "", stderr)
        return real(cwd, *args)

    monkeypatch.setattr(capture, "_git_run", refusing)
    with pytest.raises(SnapshotError) as caught:
        capture_one(store.sessions()[0])
    assert caught.value.code == "git_failed"


def test_missing_git_executable_is_a_failure_not_no_repository(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude(store)
    monkeypatch.setenv("PATH", "")
    with pytest.raises(SnapshotError) as caught:
        capture_one(store.sessions()[0])
    assert caught.value.code == "git_failed"


def test_localized_git_still_classifies_a_plain_directory(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude(store)
    plain = store.home / "plain"
    plain.mkdir()
    _relocate_cwd(store, plain)
    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")
    monkeypatch.setenv("LANGUAGE", "de")
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.workspace is not None and snapshot.workspace.reason == "not_a_repository"


@pytest.mark.parametrize(
    ("modes", "bound"),
    [
        (["default"], None),
        (["plan", "default"], None),
        (["bypassPermissions", "default"], "default"),
        (["default", "acceptEdits"], "acceptEdits"),
    ],
)
def test_permission_mode_is_bound_only_when_history_left_default_and_plan(
    store: Store, modes: list[str], bound: str | None
) -> None:
    """Sessions recording only default/plan keep the identity they were uploaded with."""
    path = claude(store, permissionMode=modes[0])
    with path.open("ab") as stream:
        for mode in modes[1:]:
            row = {"type": "permission-mode", "permissionMode": mode, "sessionId": SID}
            stream.write((json.dumps(row) + "\n").encode())
    assert capture_one(store.sessions()[0]).permission_mode == bound


def test_claude_tool_grants_are_captured_as_a_bound_summary(store: Store) -> None:
    """Grants in any admitted position of any Claude file are summarized at capture."""
    from neura.sessions.models import ToolGrants

    root, prefix = claude_tree(store)
    path = root / f"{prefix}.jsonl"
    rows = [
        {
            "type": "attachment",
            "sessionId": SID,
            "attachment": {"type": "command_permissions", "allowedTools": ["Bash(git:*)"]},
        },
        {
            "type": "progress",
            "sessionId": SID,
            "toolUseResult": {"commandName": "s", "allowedTools": ["Read", "Bash(git:*)"]},
        },
    ]
    with path.open("ab") as stream:
        for row in rows:
            stream.write((json.dumps(row) + "\n").encode())
    write(
        root,
        f"{prefix}/subagents/agent-abc123.jsonl",
        [
            {
                "type": "assistant",
                "sessionId": SID,
                "agentId": "abc123",
                "isSidechain": True,
                "message": {"role": "assistant", "content": [{"type": "text", "text": "x"}]},
            },
            {
                "type": "attachment",
                "sessionId": SID,
                "agentId": "abc123",
                "attachment": {"type": "command_permissions", "allowedTools": ["WebFetch"]},
            },
        ],
    )
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.tool_grants == ToolGrants(
        tools=("Bash(git:*)", "Read", "WebFetch"), truncated=False
    )
    # Native bytes are carried unchanged; only metadata gains the summary.
    assert base64.b64decode(snapshot.artifacts[0].data_base64) == path.read_bytes()
    assert any(label.startswith("TOOL GRANTS:") for label in snapshot.metadata().handoff_labels())


def test_sessions_without_tool_grants_keep_their_identity(store: Store) -> None:
    """No grant recorded: no tool_grants key anywhere, so no snapshot identity moves."""
    claude_tree(store)
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.tool_grants is None
    assert "tool_grants" not in snapshot.model_dump_json()
    assert "tool_grants" not in json.dumps(snapshot.metadata().model_dump(mode="json"))


def _append(path: Path, rows: list[dict]) -> None:
    with path.open("ab") as stream:
        for row in rows:
            stream.write((json.dumps(row) + "\n").encode())


def _tracked(*paths: str) -> dict:
    return {
        "type": "file-history-snapshot",
        "messageId": "m",
        "snapshot": {
            "messageId": "m",
            "trackedFileBackups": {path: {"backupFileName": None, "version": 1} for path in paths},
            "timestamp": "2026-10-07T12:00:00Z",
        },
        "isSnapshotUpdate": False,
    }


def test_out_of_workspace_file_history_is_captured_and_counted(store: Store) -> None:
    """Claude tracks its own auto-memory files under the provider home, plus /tmp and
    sibling repositories: the session uploads, with bounded counts bound in metadata."""
    from neura.sessions.models import OutOfWorkspaceFileHistory
    from neura.sessions.providers import validate_provider_snapshot

    path = claude(store, timestamp="2026-10-07T12:00:00Z", isSidechain=False)
    reply = {
        "type": "assistant",
        "sessionId": SID,
        "uuid": "44444444-4444-4444-8444-444444444444",
        "parentUuid": OTHER,
        "timestamp": "2026-10-07T12:00:01Z",
        "isSidechain": False,
        "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
    }
    _append(path, [reply])
    home = store.roots["claude"]
    memory = f"{home}/projects/-synthetic-repo/memory/user-notes.md"
    _append(
        path,
        [
            _tracked("committed.txt", f"{store.repo}/committed.txt", memory, "/tmp/scratch.txt"),
            _tracked(memory, f"{store.home}/sibling/x.py"),
        ],
    )
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.out_of_workspace_file_history == OutOfWorkspaceFileHistory(
        source_home=str(home), provider_home=1, other=2
    )
    # Native bytes are carried unchanged; only metadata gains the counts, which the
    # client (before upload) and the server (at finalize) recompute identically.
    assert base64.b64decode(snapshot.artifacts[0].data_base64) == path.read_bytes()
    assert validate_provider_snapshot(snapshot) == snapshot
    assert any(label.startswith("FILE HISTORY:") for label in snapshot.metadata().handoff_labels())


def test_sessions_with_only_in_workspace_file_history_keep_their_identity(store: Store) -> None:
    """No path outside the recorded cwd: no new metadata key, so no identity moves."""
    path = claude(store)
    _append(path, [_tracked("committed.txt", f"{store.repo}/committed.txt")])
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.out_of_workspace_file_history is None
    assert "out_of_workspace_file_history" not in snapshot.model_dump_json()


def test_malformed_file_history_paths_still_fail_capture(store: Store) -> None:
    path = claude(store)
    _append(path, [_tracked("/tmp/../etc/passwd")])
    with pytest.raises(SnapshotError) as caught:
        capture_one(store.sessions()[0])
    assert caught.value.code == "unsafe_state"


def test_codex_source_only_dependencies_are_captured_and_counted(store: Store) -> None:
    """Dynamic tools, MCP result attachments and resource origins upload, with bounded
    counts bound in metadata that the client and the server recompute."""
    from neura.sessions.models import SourceOnlyDependencies
    from neura.sessions.providers import validate_provider_snapshot

    path = codex(store)
    first, *rest = path.read_bytes().splitlines(keepends=True)
    meta = json.loads(first)
    meta["payload"]["dynamic_tools"] = [
        {"type": "function", "name": "client_tool", "description": "x", "inputSchema": {}}
    ]
    extra = [
        {
            "type": "event_msg",
            "timestamp": "2026-10-07T12:00:02Z",
            "payload": {
                "type": "item_completed",
                "item": {
                    "type": "McpToolCall",
                    "result": {"structuredContent": {"attachments": [{"filename": "a.pdf"}]}},
                },
            },
        },
        {
            "type": "compacted",
            "timestamp": "2026-10-07T12:00:02Z",
            "payload": {
                "message": "",
                "mcp_resource_origins": {
                    "origins": [{"call_id": "c", "tool": "t", "connector_id": "k", "uri": "u"}],
                    "turns": [],
                },
            },
        },
        {
            "type": "response_item",
            "timestamp": "2026-10-07T12:00:03Z",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "synthetic reply"}],
            },
        },
    ]
    source = (
        (json.dumps(meta) + "\n").encode()
        + b"".join(rest)
        + b"".join((json.dumps(row) + "\n").encode() for row in extra)
    )
    path.write_bytes(source)
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.source_only_dependencies == SourceOnlyDependencies(
        dynamic_tools=1, mcp_attachments=1, mcp_resource_origins=1
    )
    assert base64.b64decode(snapshot.artifacts[0].data_base64) == source
    assert validate_provider_snapshot(snapshot) == snapshot
    labels = snapshot.metadata().handoff_labels()
    assert [label.split(":", 1)[0] for label in labels] == [
        "DYNAMIC TOOLS",
        "ATTACHMENTS",
        "MCP RESOURCES",
    ]


def test_codex_sessions_without_source_only_state_keep_their_identity(store: Store) -> None:
    codex(store)
    snapshot = capture_one(store.sessions()[0])
    assert snapshot.source_only_dependencies is None
    assert "source_only_dependencies" not in snapshot.model_dump_json()
