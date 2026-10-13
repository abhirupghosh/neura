"""Client upload preflight: the publisher refuses what the server's finalize would.

Every capture the server is not known to hold passes the server's own provider check
(ProviderSessionCheck, as providers.CaptureSessionCheck, capture.preflight_capture)
before anything about it is sent, so a session the server would refuse is a capture
gap (``<provider>: <code>``, counted as skipped) with no network call, and a Codex
sub-agent thread uploads declaring the parent session its own row 0 names. Synthetic
native stores only; no provider process, network or real home.
"""

from __future__ import annotations

import copy
import os
import time
from typing import Any
from unittest.mock import Mock

import pytest

from neura.sessions import capture, publication
from neura.sessions.capture import (
    NativeSession,
    SpooledSnapshot,
    capture_fingerprint,
    capture_spooled,
    preflight_capture,
)
from neura.sessions.models import (
    CHILD_KINDS,
    INTERRUPTED_TOOL_CALLS_LABEL,
    ParentSession,
    interrupted_tool_calls_gap,
)
from neura.sessions.providers import validate_provider_files
from neura.sessions.publication import CaptureGapNotice, CaptureLimitNotice, NativePublisher
from neura.sessions.security import SnapshotError, codex_parent_session
from tests._session_capture_helpers import REMOTE, SID, Store, write
from tests._session_capture_helpers import store as capture_store

store = capture_store
TS = "2026-10-07T12:00:00Z"
PARENT = "55555555-5555-4555-8555-555555555555"
OWNER = "Owner_AbC0123456789"


def sid(index: int) -> str:
    return f"66666666-6666-4666-8666-{index:012d}"


def row(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"timestamp": TS, "type": kind, "payload": payload}


def message(role: str, text: str) -> dict[str, Any]:
    kind = "input_text" if role == "user" else "output_text"
    return row(
        "response_item",
        {"type": "message", "role": role, "content": [{"type": kind, "text": text}]},
    )


def call(call_id: str, item: str = "function_call") -> dict[str, Any]:
    if item == "custom_tool_call":
        return row(
            "response_item",
            {"type": item, "name": "apply_patch", "call_id": call_id, "input": "*** Begin"},
        )
    if item == "local_shell_call":
        return row(
            "response_item",
            {"type": item, "call_id": call_id, "status": "completed", "action": {}},
        )
    return row(
        "response_item",
        {"type": item, "name": "exec_command", "call_id": call_id, "arguments": "{}"},
    )


def output(call_id: str) -> dict[str, Any]:
    return row(
        "response_item",
        {"type": "function_call_output", "call_id": call_id, "output": "synthetic output\n"},
    )


def rollout(store: Store, session_id: str = SID, **meta: Any) -> list[dict[str, Any]]:
    """A complete Codex rollout the provider check admits (one turn, one tool call)."""
    payload = {
        "id": session_id,
        "session_id": session_id,
        "timestamp": TS,
        "cwd": str(store.repo),
        "originator": "codex_cli_rs",
        "cli_version": "0.161.0",
        "source": "cli",
        "history_mode": "legacy",
        "git": {"commit_hash": store.sha, "branch": "main", "repository_url": REMOTE},
        **meta,
    }
    return [
        row("session_meta", payload),
        row("event_msg", {"type": "task_started", "turn_id": "turn_fixture"}),
        message("user", "Inspect the committed fixture."),
        call("call_fixture"),
        output("call_fixture"),
        message("assistant", "Synthetic native answer."),
        row("event_msg", {"type": "task_complete", "turn_id": "turn_fixture"}),
    ]


def with_id(rows: list[dict[str, Any]], session_id: str) -> list[dict[str, Any]]:
    rows = copy.deepcopy(rows)
    rows[0]["payload"].update(id=session_id, session_id=session_id)
    return rows


def put(
    store: Store, rows: list[dict[str, Any]], session_id: str = SID, *, active: bool = False
) -> NativeSession:
    """Write a rollout; settled (written an hour ago) unless ``active``."""
    rows = with_id(rows, session_id)
    path = write(
        store.roots["codex"],
        f"sessions/2026/10/07/rollout-2026-10-07T12-00-00-{session_id}.jsonl",
        rows,
    )
    if not active:
        settled = time.time() - 3600
        os.utime(path, (settled, settled))
    return next(s for s in store.sessions() if s.external_session_id == session_id)


def preflighted(session: NativeSession) -> SpooledSnapshot:
    """What the publisher offers: the capture after the provider preflight."""
    snapshot = capture_spooled(session)
    try:
        preflight_capture(session, snapshot)
    except BaseException:
        snapshot.close()
        raise
    return snapshot


def subagent(store: Store, session_id: str, **meta: Any) -> list[dict[str, Any]]:
    """The shape Codex writes for a ``thread_spawn`` child: its task arrives from the
    parent as an inter-agent message, so its only conversation ``message`` is its
    final answer."""
    spawn = {
        "parent_thread_id": PARENT,
        "depth": 1,
        "agent_path": "/root/explorer",
        "agent_nickname": "Explorer",
    }
    rows = rollout(store, session_id, source={"subagent": {"thread_spawn": spawn}}, **meta)
    task = row(
        "response_item",
        {
            "type": "agent_message",
            "author": "/root",
            "recipient": "/root/explorer",
            "content": [{"type": "input_text", "text": "Inspect the fixture."}],
        },
    )
    rows = [item for item in rows if item["payload"].get("role") != "user"]
    return [rows[0], rows[1], task, *rows[2:]]


def shapes(store: Store) -> dict[str, list[dict[str, Any]]]:
    """Each shape the server's provider check judges, keyed by its expected verdict."""
    base = rollout(store)
    one_message = [item for item in base if item["payload"].get("role") != "assistant"]
    external = copy.deepcopy(base)
    external[0]["payload"]["history_base"] = {
        "thread_id": PARENT,
        "end_ordinal_exclusive": 4,
        "end_byte_offset": 2048,
    }
    orphan = [*base[:-1], output("call_never_made"), base[-1]]
    return {
        "ok": base,
        "incomplete_snapshot": one_message,
        "external_history": external,
        "orphan_output": orphan,
    }


@pytest.mark.parametrize(
    "shape", ["ok", "incomplete_snapshot", "external_history", "orphan_output"]
)
def test_preflight_verdict_is_the_server_verdict(store: Store, shape: str) -> None:
    """Capture's in-pass check and the server's ProviderSessionCheck agree exactly."""
    session = put(store, shapes(store)[shape])
    plain = capture_spooled(session)
    with plain:
        try:
            validate_provider_files(plain.manifest, plain.files)
            server = "ok"
        except SnapshotError as error:
            server = error.code
        try:
            with preflighted(session) as checked:
                preflight = "ok"
                # Identity is unchanged for every session the server admits as is.
                assert capture_fingerprint(checked) == capture_fingerprint(plain)
                assert checked.manifest == plain.manifest
        except SnapshotError as error:
            preflight = error.code
    assert preflight == server
    assert server == ("incomplete_snapshot" if shape == "orphan_output" else shape)


@pytest.mark.parametrize("item", ["function_call", "custom_tool_call", "local_shell_call"])
@pytest.mark.parametrize("position", ["final_turn", "mid_history"])
def test_interrupted_tool_calls_are_declared_and_admitted(
    store: Store, item: str, position: str
) -> None:
    rows = rollout(store)
    if position == "final_turn":
        # The source was killed mid-call: the call is the rollout's last record.
        rows = [*rows[:-1], message("user", "Run it again."), call("call_killed", item)]
    else:
        # Interrupted, then continued: Codex answers it with "aborted" wherever it is.
        rows = [*rows[:3], call("call_killed", item), *rows[3:]]
    session = put(store, rows)
    with capture_spooled(session) as plain:
        with pytest.raises(SnapshotError) as refused:
            validate_provider_files(plain.manifest, plain.files)
        assert refused.value.code == "incomplete_snapshot"  # undeclared: as before
    with preflighted(session) as checked:
        gap = interrupted_tool_calls_gap(1)
        assert checked.manifest.gaps[-1] == gap
        assert gap in checked.manifest.handoff_labels()
        assert gap.startswith(f"{INTERRUPTED_TOOL_CALLS_LABEL}: ")
        # The uploaded manifest passes the server's check unchanged.
        assert validate_provider_files(checked.manifest, checked.files) == checked.manifest


EXPECTED_PARENT = {
    "session_id": PARENT,
    "kind": "spawned_subagent",
    "role": "Explorer",
    "depth": 1,
}


def test_a_subagent_thread_uploads_declaring_the_parent_its_bytes_name(store: Store) -> None:
    """Sub-agent threads are uploaded (shown only inside their parent): the capture
    declares the parent row 0 names, and the server's check requires exactly it."""
    session = put(store, subagent(store, SID, multi_agent_version="v2"))
    with preflighted(session) as checked:
        parent = checked.manifest.parent_session
        assert parent is not None and parent.model_dump() == EXPECTED_PARENT
        assert any(label.startswith("SUB-AGENT: ") for label in checked.manifest.handoff_labels())
        assert validate_provider_files(checked.manifest, checked.files) == checked.manifest
        # A client can never claim another parent (or a parent for a root session) ...
        forged = checked.manifest.model_copy(
            update={
                "parent_session": parent.model_copy(
                    update={"session_id": "77777777-7777-4777-8777-777777777777"}
                )
            }
        )
        with pytest.raises(SnapshotError) as caught:
            validate_provider_files(forged, checked.files)
        assert caught.value.code == "unsupported_schema"
        # ... and an older CLI that never declared one is still admitted.
        older = checked.manifest.model_copy(update={"parent_session": None})
        assert validate_provider_files(older, checked.files) == older
    root = put(store, rollout(store), sid(1))
    with preflighted(root) as checked:
        assert checked.manifest.parent_session is None
        forged = checked.manifest.model_copy(
            update={"parent_session": ParentSession.model_validate(EXPECTED_PARENT)}
        )
        with pytest.raises(SnapshotError) as caught:
            validate_provider_files(forged, checked.files)
        assert caught.value.code == "unsupported_schema"


@pytest.mark.parametrize(
    ("source", "meta", "expected"),
    [
        (
            {"subagent": {"thread_spawn": {"parent_thread_id": PARENT, "depth": 2}}},
            {"multi_agent_version": "v1"},
            {"session_id": PARENT, "kind": "spawned_subagent", "role": None, "depth": 2},
        ),
        (
            "review-placeholder",
            {"parent_thread_id": PARENT},
            {"session_id": PARENT, "kind": "spawned_subagent", "role": "review", "depth": None},
        ),
        (
            {"subagent": {"other": "guardian"}},
            {"parent_thread_id": PARENT},
            {"session_id": PARENT, "kind": "spawned_subagent", "role": "guardian", "depth": None},
        ),
        ({"subagent": {"other": "guardian"}}, {}, None),
        ("cli", {"parent_thread_id": PARENT}, None),
        ("vscode", {}, None),
    ],
)
def test_every_subagent_kind_names_its_parent_like_telemetry(
    store: Store, source: Any, meta: dict, expected: dict | None
) -> None:
    """thread_spawn children, review runs and other sub-agents all record their parent
    (thread_spawn.parent_thread_id, else parent_thread_id); roots never have one."""
    if source == "review-placeholder":
        source = {"subagent": "review"}
    rows = rollout(store, source=source, **meta)
    session = put(store, rows)
    with preflighted(session) as checked:
        parent = checked.manifest.parent_session
        assert (parent.model_dump() if parent else None) == expected
        assert validate_provider_files(checked.manifest, checked.files) == checked.manifest
    assert codex_parent_session(with_id(rows, SID)[0]["payload"]) == expected


def test_kinds_match_the_telemetry_session_graph() -> None:
    from typing import get_args

    from neura.telemetry.chat_network import SessionKind

    assert set(CHILD_KINDS) == set(get_args(SessionKind)) - {"human_root"}


def publisher(store: Store, api: Mock, **options: Any) -> NativePublisher:
    return NativePublisher(
        api, home=store.home, provider_roots=store.roots, retry_sleep=lambda _: None, **options
    )


def test_refused_sessions_are_gaps_with_no_network_call(store: Store) -> None:
    put(store, rollout(store), sid(1))
    put(store, shapes(store)["incomplete_snapshot"], sid(2))
    put(store, shapes(store)["external_history"], sid(3))
    put(store, subagent(store, SID, multi_agent_version="v2"), sid(4))
    api = Mock()
    api.existing_snapshots.return_value = (OWNER, frozenset())
    notices: list = []
    counters = publisher(store, api, check_existing=True).poll(on_notice=notices.append)
    assert counters == {"uploaded": 2, "skipped": 2, "failed": 0}
    gaps = sorted(
        notice.code
        for notice in notices
        if isinstance(notice, CaptureGapNotice) and notice.provider == "codex"
    )
    assert gaps == ["external_history", "incomplete_snapshot"]
    uploaded = {
        call.args[0].manifest.external_session_id: call.args[0].manifest
        for call in api.upload_snapshot.call_args_list
    }
    assert set(uploaded) == {sid(1), sid(4)}
    assert uploaded[sid(4)].parent_session is not None
    # Only the admitted captures were ever named to the server.
    asked = [ids for (ids,), _ in api.existing_snapshots.call_args_list if ids]
    assert sum(len(ids) for ids in asked) == 2


def test_refused_sessions_never_take_a_capture_slot(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four refusals ahead of two uploadable sessions, with three capture slots: both
    upload in this poll and the cap is never reported (refusals are gaps, not offers)."""
    monkeypatch.setattr("neura.sessions.publication.MAX_CAPTURES_PER_POLL", 3)
    for index in range(4):
        put(store, shapes(store)["incomplete_snapshot"], sid(index))
    for index in range(10, 12):
        put(store, rollout(store), sid(index))
    api = Mock()
    notices: list = []
    counters = publisher(store, api).poll(on_notice=notices.append)
    assert counters == {"uploaded": 2, "skipped": 4, "failed": 0}
    assert not any(isinstance(notice, CaptureLimitNotice) for notice in notices)


def test_only_unknown_captures_pay_for_the_provider_check(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unchanged session the server already holds is skipped before the check, so
    repeat runs and watcher polls cost what they did before the preflight."""
    for index in range(3):
        put(store, rollout(store), sid(index))
    api = Mock()
    publisher_ = publisher(store, api)
    assert publisher_.poll() == {"uploaded": 3, "skipped": 0, "failed": 0}
    checks = Mock(side_effect=AssertionError("provider check on an acknowledged capture"))
    monkeypatch.setattr(publication, "admit_capture", checks)
    monkeypatch.setattr(capture, "preflight_capture", checks)
    assert publisher_.poll() == {"uploaded": 0, "skipped": 0, "failed": 0}
    checks.assert_not_called()


def test_a_preflight_crash_is_one_sessions_gap_not_the_polls(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    put(store, rollout(store), sid(1))
    put(store, rollout(store), sid(2))
    import neura.sessions.providers as providers

    real = providers.CaptureSessionCheck
    calls = {"count": 0}

    def flaky(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise IndexError("synthetic checker crash")
        return real(*args, **kwargs)

    monkeypatch.setattr(providers, "CaptureSessionCheck", flaky)
    notices: list = []
    counters = publisher(store, Mock()).poll(on_notice=notices.append)
    assert counters == {"uploaded": 1, "skipped": 1, "failed": 0}
    assert any(
        isinstance(notice, CaptureGapNotice) and notice.code == "unsupported_schema"
        for notice in notices
    )


def test_an_active_session_mid_tool_call_is_not_labelled_stopped(store: Store) -> None:
    """A session written in the last minutes is most likely still running the tool:
    it is a transient gap (never remembered), and uploads once it settles."""
    rows = [*rollout(store)[:-1], message("user", "Build it."), call("call_running")]
    session = put(store, rows, active=True)
    with capture_spooled(session) as snapshot:
        assert snapshot.manifest.source_active
        with pytest.raises(SnapshotError) as transient:
            preflight_capture(session, snapshot)
        assert transient.value.code == "incomplete_snapshot"
    api = Mock()
    watcher = publisher(store, api, reuse_signatures=True)
    assert watcher.poll() == {"uploaded": 0, "skipped": 1, "failed": 0}
    settled = time.time() - 3600
    os.utime(session.root / session.path, (settled, settled))
    assert watcher.poll() == {"uploaded": 1, "skipped": 0, "failed": 0}
    uploaded = api.upload_snapshot.call_args.args[0].manifest
    assert uploaded.gaps[-1] == interrupted_tool_calls_gap(1)


def test_a_spool_read_error_is_not_a_verdict(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    """A local read failure leaves the capture undeclared for the upload's own check
    (a failed upload), never a skipped session or a remembered refusal."""
    rows = [*rollout(store)[:-1], call("call_killed")]
    session = put(store, rows)
    with capture_spooled(session) as snapshot:
        plain = capture_fingerprint(snapshot)

        def failing(self, path: str):
            raise OSError(5, "synthetic I/O error")
            yield b""  # pragma: no cover

        monkeypatch.setattr(capture.DiskFiles, "chunks", failing)
        assert preflight_capture(session, snapshot) == plain
        assert interrupted_tool_calls_gap(1) not in snapshot.manifest.gaps
