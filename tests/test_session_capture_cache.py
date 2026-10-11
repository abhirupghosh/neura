"""Acknowledged native capture cache characterization and regressions."""

from __future__ import annotations

import base64
import os
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from neura.sessions import capture, cli
from neura.sessions.capture import capture_fingerprint
from neura.sessions.models import SessionSnapshot
from neura.sessions.publication import CaptureLimitNotice, NativePublisher
from neura.sessions.security import SnapshotError
from tests._session_capture_helpers import (
    CHECKPOINT,
    OTHER,
    REMOTE,
    SID,
    Store,
    claude,
    codex,
    git,
    grok,
    write,
)
from tests._session_capture_helpers import store as capture_store

store = capture_store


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
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
    read.reset_mock()
    binding.reset_mock()
    process.reset_mock()
    start, cpu = time.perf_counter(), time.process_time()
    assert store.snapshots(capture_state=state, on_gap=lambda _: None) == []
    wall, cpu = time.perf_counter() - start, time.process_time() - cpu
    print(
        f"cached unchanged: reads={read.call_count} witnesses={binding.call_count} "
        f"git_processes={process.call_count} wall={wall:.6f}s cpu={cpu:.6f}s"
    )
    assert read.call_count == 0 and binding.call_count == 1 and process.call_count == 6


def acknowledge(store: Store, state: capture._NativeCapture) -> list[SessionSnapshot]:
    return store.snapshots(capture_state=state, on_gap=lambda _: None)


@pytest.mark.parametrize("provider", ["claude", "codex", "grok"])
def test_cache_requires_acknowledgement_and_retains_exact_bytes(
    store: Store, monkeypatch, provider
):
    primary = {"claude": claude, "codex": codex, "grok": grok}[provider](store)
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    scan = state._scan(on_gap=lambda _: None)
    offer = scan._next_offer()
    assert offer is not None
    scan._abandon(offer)
    scan.close()
    unacknowledged = [offer.snapshot]
    assert not state._cache._entries
    uploaded = acknowledge(store, state)
    assert uploaded == unacknowledged
    artifact = next(
        a
        for a in uploaded[0].artifacts
        if a.path == primary.relative_to(store.roots[provider]).as_posix()
    )
    assert base64.b64decode(artifact.data_base64) == primary.read_bytes()
    assert len(state._cache._entries) == 1
    read = Mock(wraps=capture._capture_artifact)
    monkeypatch.setattr(capture, "_capture_artifact", read)
    assert store.snapshots(capture_state=state, on_gap=lambda _: None) == []
    assert read.call_count == 0
    state._acknowledged.clear()
    scan = state._scan(on_gap=lambda _: None)
    offer = scan._next_offer()
    assert offer is not None
    scan._abandon(offer)
    scan.close()
    assert read.call_count > 0 and not state._cache._entries


@pytest.mark.parametrize("change", ["inode", "mtime", "ctime", "content", "source", "root"])
def test_cache_invalidates_native_changes(store: Store, monkeypatch, change):
    primary = claude(store)
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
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
    snapshots = acknowledge(store, state)
    assert read.call_count > 0
    assert len(snapshots) == (1 if change in {"content", "source"} else 0)
    assert len(state._cache._entries) == 1
    if snapshots:
        assert base64.b64decode(snapshots[0].artifacts[0].data_base64) == primary.read_bytes()
    read.reset_mock()
    assert acknowledge(store, state) == [] and read.call_count == 0


@pytest.mark.parametrize("change", ["head", "branch", "dirty", "remote", "repository"])
def test_cache_invalidates_git_changes(store: Store, monkeypatch, change):
    claude(store)
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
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
    snapshots = acknowledge(store, state)
    assert read.call_count > 0 and len(snapshots) == (0 if change == "branch" else 1)
    if snapshots:
        assert snapshots[0].git.commit_sha == git(store.repo, "rev-parse", "HEAD")
        assert snapshots[0].git.dirty == (change in {"dirty", "repository"})
    read.reset_mock()
    assert acknowledge(store, state) == [] and read.call_count == 0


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
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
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
    snapshots = store.snapshots(capture_state=state, on_gap=gaps.append)
    assert read.call_count > 0
    if change == "add":
        assert snapshots == [] and any(g.code == "missing_dependency" for g in gaps)
        assert not state._cache._entries
    else:
        assert len(snapshots) == (1 if change in {"modify", "remove"} else 0)


@pytest.mark.parametrize(
    "unsafe",
    ["file_symlink", "parent_symlink", "root_symlink", "hardlink", "outside_home", "secret"],
)
def test_acknowledged_cache_still_rejects_unsafe_native_state(store: Store, unsafe):
    primary = claude(store)
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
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
    assert store.snapshots(capture_state=state, on_gap=gaps.append) == []
    assert any(g.provider == "claude" and g.code != "hosted_unavailable" for g in gaps)


def test_cache_upload_failure_retries_and_watch_cache_is_local(store: Store, monkeypatch):
    claude(store)
    monkeypatch.setattr("neura.sessions.publication.MAX_UPLOAD_ATTEMPTS", 1)
    api = Mock()
    publisher = NativePublisher(
        api,
        reuse_signatures=True,
        home=store.home,
        provider_roots=store.roots,
        retry_sleep=lambda _: None,
    )
    api.upload_snapshot.side_effect = cli.SessionClientError("retryable_request")
    assert publisher.poll() == {
        "uploaded": 0,
        "skipped": 0,
        "failed": 1,
    }
    assert not publisher._capture._acknowledged and not publisher._capture._cache._entries
    api.upload_snapshot.side_effect = None
    assert publisher.poll() == {
        "uploaded": 1,
        "skipped": 0,
        "failed": 0,
    }
    assert publisher._capture._acknowledged and publisher._capture._cache._entries
    read = Mock(wraps=capture.read_native_artifact)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    assert publisher.poll() == {
        "uploaded": 0,
        "skipped": 0,
        "failed": 0,
    }
    assert read.call_count == 0 and api.upload_snapshot.call_count == 2
    created = []

    class FakePublisher:
        def __init__(self, client, *, reuse_signatures):
            self.client = client
            self.reuse_signatures = reuse_signatures
            self.calls = 0
            created.append(self)

        def poll(self, *, on_notice):
            self.calls += 1
            return {"uploaded": 0, "skipped": 0, "failed": 0}

    monkeypatch.setattr(cli, "NativePublisher", FakePublisher)
    monkeypatch.setattr(
        cli.time, "sleep", Mock(side_effect=[None, KeyboardInterrupt, KeyboardInterrupt])
    )
    args = cli.argparse.Namespace(sessions_command="sync", watch=True, interval=30)
    for _ in range(2):
        with pytest.raises(KeyboardInterrupt):
            cli._sync(api, args)
    assert [publisher.calls for publisher in created] == [2, 1]
    assert all(publisher.reuse_signatures for publisher in created)
    assert created[0] is not created[1]


def test_exact_poll_cap_reports_limit_without_peeking_or_pruning(store: Store, monkeypatch):
    for sid in (SID, OTHER, CHECKPOINT):
        claude(store, sid=sid)
    api = Mock()
    publisher = NativePublisher(
        api,
        reuse_signatures=True,
        home=store.home,
        provider_roots=store.roots,
        retry_sleep=lambda _: None,
    )
    state = publisher._capture
    assert publisher.poll() == {"uploaded": 3, "skipped": 0, "failed": 0}
    assert any(session.external_session_id == CHECKPOINT for session in state._cache._entries)

    claude(store, sid=SID, message={"role": "user", "content": "changed first session"})
    claude(store, sid=OTHER, message={"role": "user", "content": "changed second session"})
    claude(store, sid=CHECKPOINT).unlink()
    monkeypatch.setattr("neura.sessions.publication.MAX_CAPTURES_PER_POLL", 2)
    notices = []

    assert publisher.poll(on_notice=notices.append) == {
        "uploaded": 2,
        "skipped": 1,
        "failed": 0,
    }
    assert notices == [CaptureLimitNotice()]
    assert any(session.external_session_id == CHECKPOINT for session in state._cache._entries)


def test_cache_eviction_and_only_complete_scan_prunes_vanished(store: Store, monkeypatch):
    primary, vanished = claude(store), claude(store, sid=OTHER)
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
    assert len(state._cache._entries) == 2
    vanished.unlink()
    claude(store, sid=CHECKPOINT)
    scan = state._scan(on_gap=lambda _: None)
    offer = scan._next_offer()
    assert offer is not None
    scan._abandon(offer)
    scan.close()
    assert any(s.external_session_id == OTHER for s in state._cache._entries)
    acknowledge(store, state)
    assert len(state._cache._entries) == 2 and all(
        s.external_session_id != OTHER for s in state._cache._entries
    )
    primary.unlink()
    monkeypatch.setattr(capture, "_SCAN_LIMIT", 1)
    assert acknowledge(store, state) == []
    assert (
        len(state._cache._entries) == 2
    )  # An incomplete discovery must not prune unseen sessions.
    monkeypatch.setattr(capture, "_SCAN_LIMIT", 10000)
    acknowledge(store, state)
    assert len(state._cache._entries) == 1
    monkeypatch.setattr(capture, "_CACHE_LIMIT", 1)
    claude(store)
    acknowledge(store, state)
    assert len(state._cache._entries) == 1


def test_uncertain_cached_witness_falls_back_to_stable_capture(store: Store, monkeypatch):
    claude(store)
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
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
    assert acknowledge(store, state) == []
    assert read.call_count > 0 and len(state._cache._entries) == 1


def test_cache_reprobes_git_when_repository_changes_between_hits(store: Store, monkeypatch):
    claude(store)
    claude(store, sid=OTHER)
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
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
    snapshots = acknowledge(store, state)
    assert len(snapshots) == 1 and snapshots[0].external_session_id == OTHER
    assert snapshots[0].git.dirty is True


def test_uncertain_large_repository_guard_falls_back_without_gap(store: Store, monkeypatch):
    claude(store)
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
    for n in range(25):
        (store.repo / f"ignored-{n}").write_text("synthetic stat guard boundary")
    monkeypatch.setattr(capture, "_SCAN_LIMIT", 20)
    signature = Mock(wraps=capture._repository_signature)
    read = Mock(wraps=capture.read_native_artifact)
    monkeypatch.setattr(capture, "_repository_signature", signature)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    snapshots = acknowledge(store, state)
    assert len(snapshots) == 1 and snapshots[0].git.dirty
    assert read.call_count > 0 and signature.call_count > 0


def test_cache_identity_includes_home_and_session_path(store: Store, monkeypatch):
    codex(store)
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
    codex(store, archived=True)
    capture_artifact = Mock(wraps=capture._capture_artifact)
    monkeypatch.setattr(capture, "_capture_artifact", capture_artifact)
    snapshots = acknowledge(store, state)
    assert len(snapshots) == 1 and snapshots[0].artifacts[0].path.startswith("archived_sessions/")
    assert capture_artifact.call_count > 0 and len(state._cache._entries) == 2
    home = store.home / "isolated"
    home.mkdir()
    isolated = capture._NativeCapture(reuse_signatures=True, home=home)
    assert store.snapshots(capture_state=isolated, on_gap=lambda _: None) == []
    assert not isolated._cache._entries


def test_cache_invalidates_source_host_metadata(store: Store, monkeypatch):
    claude(store)
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
    monkeypatch.setattr(capture.socket, "gethostname", lambda: "synthetic-new-source")
    snapshots = acknowledge(store, state)
    assert len(snapshots) == 1 and snapshots[0].source_hostname == "synthetic-new-source"


def test_oversized_guard_once_per_poll_retains_full_capture_and_recovers(store: Store, monkeypatch):
    (store.repo / ".gitignore").write_text(".venv/\n")
    git(store.repo, "add", ".gitignore")
    git(store.repo, "commit", "-m", "synthetic ignored dependencies")
    ignored = store.repo / ".venv"
    ignored.mkdir()
    for number in range(10050):
        (ignored / str(number)).touch()
    for number in range(30):
        claude(store, sid=f"44444444-4444-4444-8444-{number:012d}")
    api = Mock()
    publisher = NativePublisher(
        api,
        reuse_signatures=True,
        home=store.home,
        provider_roots=store.roots,
        retry_sleep=lambda _: None,
    )
    state = publisher._capture
    baseline = acknowledge(store, state)
    assert len(baseline) == len(state._acknowledged) == len(state._cache._entries) == 30
    original_acknowledged = set(state._acknowledged)
    expected = {s.external_session_id: s.artifacts for s in baseline}
    signature = Mock(wraps=capture._repository_signature)
    read = Mock(wraps=capture.read_native_artifact)
    full_capture = capture.capture_one
    captured = []

    def full(session, **kwargs):
        snapshot = full_capture(session, **kwargs)
        captured.append(snapshot)
        return snapshot

    monkeypatch.setattr(capture, "_repository_signature", signature)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    monkeypatch.setattr(capture, "capture_one", full)
    for poll in range(2):
        signature.reset_mock()
        read.reset_mock()
        captured.clear()
        start, cpu = time.perf_counter(), time.process_time()
        assert publisher.poll() == {
            "uploaded": 0,
            "skipped": 0,
            "failed": 0,
        }
        wall, cpu = time.perf_counter() - start, time.process_time() - cpu
        print(
            f"oversized poll={poll}: guards={signature.call_count} reads={read.call_count} "
            f"full_captures={len(captured)} wall={wall:.6f}s cpu={cpu:.6f}s"
        )
        assert signature.call_count == 1 and read.call_count == 60
        assert len(captured) == 30 and len(state._cache._entries) == 30
        assert {s.external_session_id: s.artifacts for s in captured} == expected
        assert all(s.complete and capture_fingerprint(s) in original_acknowledged for s in captured)
        assert state._acknowledged == original_acknowledged and api.upload_snapshot.call_count == 0
    for path in ignored.iterdir():
        path.unlink()
    ignored.rmdir()
    signature.reset_mock()
    read.reset_mock()
    captured.clear()
    assert acknowledge(store, state) == []
    assert signature.call_count > 1 and read.call_count == 0 and captured == []


def test_oversized_guard_survives_yields_without_acknowledging_failed_upload(
    store: Store, monkeypatch
):
    for sid in (SID, OTHER, CHECKPOINT):
        claude(store, sid=sid)
    api = Mock()
    publisher = NativePublisher(
        api,
        reuse_signatures=True,
        home=store.home,
        provider_roots=store.roots,
        retry_sleep=lambda _: None,
    )
    state = publisher._capture
    acknowledge(store, state)
    original_acknowledged = set(state._acknowledged)
    claude(store, sid=OTHER, message={"role": "user", "content": "synthetic changed history"})
    signature = Mock(side_effect=SnapshotError("payload_too_large"))
    read = Mock(wraps=capture.read_native_artifact)
    monkeypatch.setattr(capture, "_repository_signature", signature)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    monkeypatch.setattr("neura.sessions.publication.MAX_UPLOAD_ATTEMPTS", 1)
    api.upload_snapshot.side_effect = cli.SessionClientError("retryable_request")
    for poll in range(2):
        signature.reset_mock()
        read.reset_mock()
        assert publisher.poll() == {
            "uploaded": 0,
            "skipped": 0,
            "failed": 1,
        }
        assert signature.call_count == 1 and read.call_count == 6
        assert (
            api.upload_snapshot.call_count == poll + 1
            and state._acknowledged == original_acknowledged
        )
        assert len(state._cache._entries) == 2
        assert all(s.external_session_id != OTHER for s in state._cache._entries)


def test_oversized_guard_does_not_suppress_native_omission(store: Store, monkeypatch):
    for sid in (SID, OTHER, CHECKPOINT):
        claude(store, sid=sid)
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
    original_acknowledged = set(state._acknowledged)
    claude(
        store,
        sid=OTHER,
        message={"role": "user", "content": "Authorization: Bearer synthetic-secret-value"},
    )
    signature = Mock(side_effect=SnapshotError("payload_too_large"))
    monkeypatch.setattr(capture, "_repository_signature", signature)
    gaps = []
    assert store.snapshots(capture_state=state, on_gap=gaps.append) == []
    assert signature.call_count == 1
    assert any(g.provider == "claude" and g.code == "secret_detected" for g in gaps)
    assert state._acknowledged == original_acknowledged and len(state._cache._entries) == 2


@pytest.mark.parametrize("code", ["git_failed", "unstable_capture", "unsafe_path"])
def test_other_guard_failures_are_not_memoized(store: Store, monkeypatch, code):
    claude(store)
    claude(store, sid=OTHER)
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
    signature = Mock(side_effect=SnapshotError(code))
    read = Mock(wraps=capture.read_native_artifact)
    monkeypatch.setattr(capture, "_repository_signature", signature)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    gaps = []
    assert store.snapshots(capture_state=state, on_gap=gaps.append) == []
    assert signature.call_count == 2 and read.call_count == 4
    assert len(state._cache._entries) == 2
    assert all(g.provider == "devin" for g in gaps)


def test_oversized_guard_does_not_disqualify_other_repositories(store: Store, monkeypatch):
    claude(store)
    claude(store, sid=OTHER)
    other = store.home / "other-repo"
    git(store.home, "clone", "--no-hardlinks", str(store.repo), str(other))
    git(other, "remote", "set-url", "origin", REMOTE)
    small = replace(store, repo=other)
    claude(small, sid=CHECKPOINT)
    claude(small, sid="44444444-4444-4444-8444-444444444444")
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
    signature = capture._repository_signature

    def guard(paths):
        if store.repo in paths:
            raise SnapshotError("payload_too_large")
        return signature(paths)

    probe = Mock(side_effect=guard)
    read = Mock(wraps=capture.read_native_artifact)
    monkeypatch.setattr(capture, "_repository_signature", probe)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    assert acknowledge(store, state) == []
    paths = [c.args[0] for c in probe.call_args_list]
    assert sum(store.repo in p for p in paths) == 1
    assert sum(other in p for p in paths) == 3
    assert read.call_count == 4 and len(state._cache._entries) == 4


@pytest.mark.parametrize("change", ["order", "external_path"])
def test_oversized_guard_is_keyed_by_exact_path_tuple(store: Store, monkeypatch, change):
    metadata = store.home / "external-metadata"
    metadata.mkdir()
    claude(store)
    claude(store, sid=OTHER)
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    acknowledge(store, state)
    original_git = capture._git
    queries = 0

    def paths(cwd, *args, **kwargs):
        nonlocal queries
        result = original_git(cwd, *args, **kwargs)
        if "--git-common-dir" in args:
            queries += 1
            if queries == 2:
                if change == "order":
                    return "\n".join(reversed(result.splitlines()))
                return result + "\n" + str(metadata)
        return result

    signature = Mock(side_effect=SnapshotError("payload_too_large"))
    monkeypatch.setattr(capture, "_git", paths)
    monkeypatch.setattr(capture, "_repository_signature", signature)
    assert acknowledge(store, state) == []
    assert signature.call_count == 2
    assert signature.call_args_list[0].args[0] != signature.call_args_list[1].args[0]


@pytest.mark.parametrize(
    "change", ["linked_head", "linked_index", "common_ref", "external_metadata"]
)
def test_cache_invalidates_external_git_metadata_between_hits(store: Store, monkeypatch, change):
    main_repo = store.repo
    if change == "external_metadata":
        metadata = store.home / "external-git"
        git(store.repo, "init", "--separate-git-dir", str(metadata))
    else:
        linked = store.home / "linked-worktree"
        git(main_repo, "worktree", "add", "-b", "synthetic-worktree", str(linked))
        store = replace(store, repo=linked)
        metadata = Path(git(linked, "rev-parse", "--absolute-git-dir"))
    assert not metadata.is_relative_to(store.repo)
    git(main_repo, "commit", "--allow-empty", "-m", "synthetic alternate HEAD")
    alternate = git(main_repo, "rev-parse", "HEAD")
    for sid in (SID, OTHER):
        claude(store, sid=sid, gitBranch=git(store.repo, "symbolic-ref", "--short", "HEAD"))
    state = capture._NativeCapture(
        reuse_signatures=True, home=store.home, provider_roots=store.roots
    )
    baseline = acknowledge(store, state)
    assert len(baseline) == 2
    signature = capture._repository_signature
    probes = []

    def changed(paths):
        probes.append(paths)
        if len(probes) == 3:
            if change == "linked_head":
                git(store.repo, "checkout", "--detach", alternate)
            elif change == "linked_index":
                git(store.repo, "update-index", "--force-remove", "committed.txt")
            elif change == "common_ref":
                git(main_repo, "update-ref", "refs/heads/synthetic-worktree", alternate)
            else:
                git(
                    store.repo,
                    "remote",
                    "set-url",
                    "origin",
                    "https://github.com/example/other.git",
                )
        return signature(paths)

    read = Mock(wraps=capture.read_native_artifact)
    monkeypatch.setattr(capture, "_repository_signature", changed)
    monkeypatch.setattr(capture, "read_native_artifact", read)
    snapshots = acknowledge(store, state)
    assert len(probes) == 5 and all(metadata in p for p in probes)
    assert read.call_count == 2 and len(snapshots) == 1
    snapshot = snapshots[0]
    assert snapshot.external_session_id == OTHER and snapshot.artifacts == baseline[1].artifacts
    if change in {"linked_head", "common_ref"}:
        assert snapshot.git.commit_sha == alternate
    elif change == "linked_index":
        assert snapshot.git.dirty is True
    else:
        assert snapshot.git.repo_url == "https://github.com/example/other.git"
    refreshed = acknowledge(store, state)
    assert len(refreshed) == 1 and refreshed[0].external_session_id == SID
    assert refreshed[0].artifacts == baseline[0].artifacts
    read.reset_mock()
    assert acknowledge(store, state) == [] and read.call_count == 0
