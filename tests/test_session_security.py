from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from neura.sessions.models import GitBinding, NativeArtifact, SessionSnapshot
from neura.sessions.security import (
    MAX_RECORD_BYTES,
    LineSplitter,
    NativeSessionCheck,
    SnapshotError,
    canonical_repo_identity,
    decrypt_snapshot,
    encrypt_snapshot,
    parse_native_record,
    read_native_artifact,
    snapshot_id,
    validate_snapshot,
)

SID = "11111111-1111-4111-8111-111111111111"
CHECKPOINT = "22222222-2222-4222-8222-222222222222"
CLAUDE_PATH = f"projects/-synthetic-sample/{SID}.jsonl"
GROK_PREFIX = f"sessions/%2Fsynthetic%2Fsample/{SID}"


def artifact(path: str, data: bytes) -> NativeArtifact:
    return NativeArtifact(
        path=path,
        data_base64=base64.b64encode(data).decode("ascii"),
        sha256=hashlib.sha256(data).hexdigest(),
    )


def json_artifact(path: str, value: dict, *, jsonl: bool = False) -> NativeArtifact:
    return artifact(path, (json.dumps(value) + ("\n" if jsonl else "")).encode())


def native_snapshot(provider: str = "claude", artifacts: list | None = None) -> SessionSnapshot:
    if artifacts is None:
        artifacts = [
            json_artifact(
                CLAUDE_PATH,
                {
                    "type": "user",
                    "sessionId": SID,
                    "message": {"role": "user", "content": "synthetic conversation"},
                },
                jsonl=True,
            )
        ]
    return SessionSnapshot(
        provider=provider,
        external_session_id=SID,
        provider_version="synthetic-v1",
        captured_at=datetime(2026, 10, 7, tzinfo=UTC),
        git=GitBinding(
            repo_url="https://github.com/example/sample.git",
            commit_sha="a" * 40,
            source_cwd="/synthetic/sample",
            dirty=True,
        ),
        artifacts=artifacts,
        complete=True,
        gaps=["No dirty workspace content."],
        source_hostname="synthetic-host",
        source_active=False,
    )


def test_native_bytes_unchanged_and_snapshot_id_is_not_logical_id() -> None:
    snapshot = native_snapshot()
    validated = validate_snapshot(snapshot)
    assert validated == snapshot
    assert validated.artifacts[0].data_base64 == snapshot.artifacts[0].data_base64
    assert len(snapshot_id(snapshot)) == 64 and snapshot_id(snapshot) != SID
    changed = snapshot.model_copy(update={"captured_at": datetime(2026, 10, 8, tzinfo=UTC)})
    assert snapshot_id(changed) != snapshot_id(snapshot)


@pytest.mark.parametrize(
    "path",
    [
        "../auth.json",
        "/auth.json",
        "projects/../auth.json",
        "projects\\auth.json",
        "projects//x.jsonl",
        "auth.json",
        "settings.json",
        "file-history/backup.json",
    ],
)
def test_traversal_and_machine_files_rejected(path: str) -> None:
    original = native_snapshot()
    bad = original.artifacts[0].model_copy(update={"path": path})
    with pytest.raises(SnapshotError):
        validate_snapshot(original.model_copy(update={"artifacts": (bad,)}))


def test_integrity_duplicate_paths_incomplete_schema_and_count() -> None:
    snapshot = native_snapshot()
    bad = snapshot.artifacts[0].model_copy(update={"sha256": "f" * 64})
    with pytest.raises(SnapshotError, match="integrity"):
        validate_snapshot(snapshot.model_copy(update={"artifacts": (bad,)}))
    for updates in (
        {"complete": False},
        {"artifacts": snapshot.artifacts * 2},
        {"artifacts": snapshot.artifacts * 33},
        {"schema_version": 2},
    ):
        with pytest.raises(SnapshotError):
            validate_snapshot(snapshot.model_copy(update=updates))


def test_token_shaped_content_is_not_scanned_or_rewritten() -> None:
    # Founder decision 2026-10-10: content is not secret-scanned; bytes stay native.
    secret = "ghp_" + "a" * 36  # Disposable shaped fixture, never a real token.
    bad = json_artifact(
        CLAUDE_PATH,
        {
            "type": "user",
            "sessionId": SID,
            "message": {"content": secret},
        },
        jsonl=True,
    )
    snapshot = native_snapshot(artifacts=[bad])
    validated = validate_snapshot(snapshot)
    assert validated.artifacts[0].data_base64 == bad.data_base64
    assert secret.encode() in base64.b64decode(validated.artifacts[0].data_base64)


@pytest.mark.parametrize(
    "extra",
    [
        {"permissionMode": {"mode": "bypassPermissions"}},
        {"permissionMode": "bypass Permissions"},
        {"hooks": {"after": "execute"}},
        {"mcp_servers": {"external": {"command": "execute"}}},
        {"sandbox_policy": {"type": "danger-full-access"}},
    ],
)
def test_unsafe_permission_configuration_rejected(extra: dict) -> None:
    bad = json_artifact(
        CLAUDE_PATH,
        {
            "type": "user",
            "sessionId": SID,
            "message": {"content": "synthetic"},
            **extra,
        },
        jsonl=True,
    )
    with pytest.raises(SnapshotError):
        validate_snapshot(native_snapshot(artifacts=[bad]))


@pytest.mark.parametrize(
    ("provider", "record", "carried"),
    [
        ("claude", {"permissionMode": "bypassPermissions"}, True),
        ("claude", {"permissionMode": "dontAsk"}, True),
        (
            "claude",
            {"attachment": {"type": "command_permissions", "allowedTools": ["Bash(git:*)"]}},
            True,
        ),
        (
            "claude",
            {"toolUseResult": {"commandName": "s", "success": True, "allowedTools": ["Read"]}},
            True,
        ),
        ("claude", {"attachment": {"allowedTools": ["Bash(*)"]}}, False),
        ("claude", {"x": {"allowedTools": ["Bash(*)"]}}, False),
        (
            "claude",
            {"attachment": {"type": "command_permissions", "allowedTools": [{"t": "Bash"}]}},
            False,
        ),
        ("claude", {"permission_mode": "bypassPermissions"}, False),
        ("claude", {"PERMISSION_MODE": "bypassPermissions"}, False),
        ("claude", {"sandbox_policy": {"type": "danger-full-access"}}, False),
        ("codex", {"payload": {"approval_policy": "never"}}, True),
        ("codex", {"payload": {"sandbox_policy": {"type": "danger-full-access"}}}, True),
        ("codex", {"payload": {"sandbox_policy": {"hooks": {"pre": "run"}}}}, False),
        ("codex", {"payload": {"permissionMode": "bypassPermissions", "env": {"A": "b"}}}, False),
        ("codex", {"payload": {"allowedTools": ["Bash"]}}, False),
        ("grok", {"permissionMode": "bypassPermissions"}, False),
        (None, {"approval_policy": "never"}, False),
    ],
)
def test_permission_state_is_carried_per_provider_founder_decisions(
    provider: str | None, record: dict, carried: bool
) -> None:
    line = json.dumps({"type": "user", **record}).encode()
    if carried:
        assert parse_native_record(line, provider)["type"] == "user"
    else:
        with pytest.raises(SnapshotError) as caught:
            parse_native_record(line, provider)
        assert caught.value.code == "unsafe_state"


def test_truncated_jsonl_dangerous_or_malformed_record_and_oversized_file_rejected() -> None:
    for data in (
        b'{"type":"user"}',
        b'{"type":"worktree-state"}\n',
        b'{"type":"relocated"}\n',
        b'{"type":"Not A Tag"}\n',
        b"x" * (1024 * 1024 + 1),
        b'{"type":"user","type":"assistant"}\n',
    ):
        with pytest.raises(SnapshotError):
            validate_snapshot(native_snapshot(artifacts=[artifact(CLAUDE_PATH, data)]))


def test_unknown_well_formed_record_type_is_carried_but_still_scanned() -> None:
    carried = b'{"type":"new-future-record","sessionId":"' + SID.encode() + b'"}\n'
    assert validate_snapshot(native_snapshot(artifacts=[artifact(CLAUDE_PATH, carried)]))
    unsafe = b'{"type":"new-future-record","hooks":{"after":"run"}}\n'
    with pytest.raises(SnapshotError) as error:
        validate_snapshot(native_snapshot(artifacts=[artifact(CLAUDE_PATH, unsafe)]))
    assert error.value.code == "unsafe_state"


TREE = f"projects/-synthetic-sample/{SID}"
USER = {"type": "user", "sessionId": SID, "message": {"role": "user", "content": "x"}}
MAIN = artifact(CLAUDE_PATH, (json.dumps(USER) + "\n").encode())


@pytest.mark.parametrize(
    "path,data,code",
    [
        (f"{TREE}/tool-results/toolu_x.json", b'{"no_type": 1}', "unsupported_schema"),
        (f"{TREE}/tool-results/toolu_x.json", b'[{"type":"text","env":{"A":"1"}}]', "unsafe_state"),
        (f"{TREE}/tool-results/toolu_x.bin", b"x", "unsafe_path"),
        (f"{TREE}/subagents/agent-a1.meta.json", b'{"agentType":"Explore"}', "missing_dependency"),
        (
            f"{TREE}/subagents/agent-a1.jsonl",
            b'{"type":"system","agentId":"b2"}\n',
            "unsupported_schema",
        ),
        (f"{TREE}/workflows/wf.json", b"{}", "unsafe_path"),
        (f"projects/-other/{SID}/tool-results/toolu_x.txt", b"x", "unsafe_path"),
    ],
)
def test_claude_sibling_content_rules(path: str, data: bytes, code: str) -> None:
    with pytest.raises(SnapshotError) as error:
        validate_snapshot(native_snapshot(artifacts=[MAIN, artifact(path, data)]))
    assert error.value.code == code


def test_claude_tool_result_text_is_opaque_and_json_blocks_are_admitted() -> None:
    value = native_snapshot(
        artifacts=[
            MAIN,
            artifact(f"{TREE}/tool-results/toolu_a.txt", b"\xff\xfe not utf-8"),
            artifact(f"{TREE}/tool-results/toolu_b.json", b'[{"type":"text","text":"x"}]'),
        ]
    )
    assert validate_snapshot(value) == value


def test_streaming_check_is_chunking_invariant_and_caps_one_record() -> None:
    rows = b"".join((json.dumps({**USER, "n": n}) + "\n").encode() for n in range(50))
    value = native_snapshot(artifacts=[artifact(CLAUDE_PATH, rows)])
    for size in (1, 7, len(rows)):
        check = NativeSessionCheck(value.metadata(), (CLAUDE_PATH,))
        for offset in range(0, len(rows), size):
            check.feed(CLAUDE_PATH, rows[offset : offset + size])
        check.end(CLAUDE_PATH)
        check.finish()
    splitter = LineSplitter(limit=8)
    assert splitter.feed(b"abc\nde") == [b"abc"] and splitter.partial
    with pytest.raises(SnapshotError) as error:
        splitter.feed(b"fghijkl")
    assert error.value.code == "payload_too_large"
    check = NativeSessionCheck(value.metadata(), (CLAUDE_PATH,))
    with pytest.raises(SnapshotError) as error:
        check.feed(CLAUDE_PATH, b"x" * (MAX_RECORD_BYTES + 1))
    assert error.value.code == "payload_too_large"
    check = NativeSessionCheck(value.metadata(), (CLAUDE_PATH,))
    check.feed(CLAUDE_PATH, rows[:-1])
    with pytest.raises(SnapshotError) as error:
        check.end(CLAUDE_PATH)
    assert error.value.code == "incomplete_snapshot"


def _codex_meta(sid: str, **payload: object) -> dict[str, object]:
    """A session_meta Codex 0.161 decodes (security.codex_session_meta)."""
    stamp = "2026-10-07T12:00:00Z"
    fields = {"timestamp": stamp, "cwd": "/synthetic", "originator": "o", "cli_version": "0.161.0"}
    return {"timestamp": stamp, "type": "session_meta", "payload": {"id": sid} | fields | payload}


def test_codex_native_meta_id_required() -> None:
    path = f"sessions/2026/10/07/rollout-2026-10-07T12-00-00-{SID}.jsonl"
    good = json_artifact(path, _codex_meta(SID), jsonl=True)
    assert validate_snapshot(native_snapshot("codex", [good])).provider == "codex"
    bad = json_artifact(path, _codex_meta(CHECKPOINT), jsonl=True)
    with pytest.raises(SnapshotError):
        validate_snapshot(native_snapshot("codex", [bad]))


def test_codex_session_meta_codex_cannot_decode_is_refused_by_the_security_pass() -> None:
    """Codex skips an undecodable session_meta and promotes the next decodable one, so
    the security pass (capture, client and server) refuses it, row 0 or a copy."""
    path = f"sessions/2026/10/07/rollout-2026-10-07T12-00-00-{SID}.jsonl"
    copy = "22222222-2222-4222-8222-222222222222"
    undecodable = {"dynamic_tools": [{"type": "namespace", "name": "x", "tools": []}]}
    for rows in (
        [_codex_meta(SID, **undecodable)],
        [_codex_meta(SID), _codex_meta(copy, **undecodable)],
        [_codex_meta(SID), _codex_meta(copy, source=None)],
        [_codex_meta(SID, cli_version=None)],
    ):
        data = b"".join((json.dumps(row) + "\n").encode() for row in rows)
        with pytest.raises(SnapshotError) as caught:
            validate_snapshot(native_snapshot("codex", [artifact(path, data)]))
        assert caught.value.code == "unsupported_schema"


def test_grok_official_envelope_checkpoint_dependency() -> None:
    checkpoint_ref = f"compaction_checkpoints/{CHECKPOINT}.json"
    files = [
        json_artifact(
            f"{GROK_PREFIX}/summary.json",
            {
                "info": {"id": SID, "cwd": "/synthetic/sample"},
                "chat_format_version": 1,
            },
        ),
        json_artifact(
            f"{GROK_PREFIX}/updates.jsonl",
            {
                "timestamp": 1791374400,
                "method": "_x.ai/session/update",
                "params": {
                    "sessionId": SID,
                    "update": {
                        "sessionUpdate": "compaction_checkpoint",
                        "checkpoint_id": CHECKPOINT,
                        "checkpoint_file": checkpoint_ref,
                        "schema_version": 1,
                    },
                },
            },
            jsonl=True,
        ),
        json_artifact(
            f"{GROK_PREFIX}/chat_history.jsonl",
            {
                "type": "user",
                "content": "synthetic conversation",
            },
            jsonl=True,
        ),
        json_artifact(
            f"{GROK_PREFIX}/{checkpoint_ref}",
            {
                "checkpoint_id": CHECKPOINT,
                "schema_version": 1,
                "compacted_history": [],
            },
        ),
    ]
    assert validate_snapshot(native_snapshot("grok", files)).provider == "grok"
    with pytest.raises(SnapshotError) as caught:
        validate_snapshot(native_snapshot("grok", files[:-1]))
    assert caught.value.code == "missing_dependency"


def test_devin_snapshot_is_metadata_only() -> None:
    snapshot = native_snapshot().model_copy(update={"provider": "devin", "git": None})
    with pytest.raises(SnapshotError):
        validate_snapshot(snapshot)
    assert validate_snapshot(snapshot.model_copy(update={"artifacts": ()})).git is None


def test_encryption_fails_closed_and_revalidates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SESSION_STATE_ENCRYPTION_KEY", raising=False)
    with pytest.raises(SnapshotError, match="encryption"):
        encrypt_snapshot(native_snapshot())
    for key in ("", "not-a-key", "!" * 44):
        with pytest.raises(SnapshotError):
            encrypt_snapshot(native_snapshot(), key=key)
    key = Fernet.generate_key().decode()
    ciphertext = encrypt_snapshot(native_snapshot(), key=key)
    assert b"synthetic conversation" not in ciphertext
    assert decrypt_snapshot(ciphertext, key=key) == native_snapshot()
    with pytest.raises(SnapshotError):
        decrypt_snapshot(ciphertext[:-1], key=key)


def test_no_follow_reader_rejects_symlink_and_hardlink(tmp_path: Path) -> None:
    snapshot = native_snapshot()
    path = tmp_path / CLAUDE_PATH
    path.parent.mkdir(parents=True)
    path.write_bytes(base64.b64decode(snapshot.artifacts[0].data_base64))
    assert read_native_artifact(tmp_path, CLAUDE_PATH) == snapshot.artifacts[0]
    symlink_path = path.with_name(f"{CHECKPOINT}.jsonl")
    symlink_path.symlink_to(path)
    with pytest.raises(SnapshotError):
        read_native_artifact(tmp_path, str(symlink_path.relative_to(tmp_path)))
    symlink_path.unlink()
    symlink_path.hardlink_to(path)
    with pytest.raises(SnapshotError):
        read_native_artifact(tmp_path, CLAUDE_PATH)


@pytest.mark.parametrize(
    "url",
    [
        "https://user:synthetic@github.com/example/sample.git",
        "file:///workspace/repo",
        "https://github.com/example/sample?token=synthetic",
        "-c core.hooksPath=malicious",
    ],
)
def test_repository_identity_never_accepts_credentials(url: str) -> None:
    with pytest.raises(SnapshotError):
        canonical_repo_identity(url)
    assert canonical_repo_identity("git@github.com:example/sample.git") == (
        "github.com/example/sample"
    )


def test_claude_path_classification_and_bounded_distinct_counts(monkeypatch) -> None:
    from neura.sessions import security
    from neura.sessions.security import ClaudePathCollector, classify_claude_path

    cwd, home = "/src/repo", "/src/.claude"
    assert classify_claude_path("a/./b", cwd, home) == ("workspace", ("a", "b"))
    assert classify_claude_path("/src/repo//a", cwd, home) == ("workspace", ("a",))
    assert classify_claude_path("/src/repository/a", cwd, home)[0] == "other"
    assert classify_claude_path("/src/.claude/projects/p/memory/m.md", cwd, home) == (
        "provider_home",
        ("projects", "p", "memory", "m.md"),
    )
    assert classify_claude_path("/src/.claude/x", cwd, None)[0] == "other"
    assert classify_claude_path("/src/.claude/projects/p/memory/m.md", cwd, None)[0] == "other"
    memory = f"{home}/projects/p/memory/m.md"
    monkeypatch.setattr(security, "MAX_OUT_OF_WORKSPACE_PATHS", 3)
    paths = [f"/tmp/{index}" for index in range(5)] + ["/tmp//0", memory]

    def counts(order: list[str]) -> tuple[int, int]:
        collector = ClaudePathCollector(cwd, home)
        for path in order:
            collector.observe({"type": "file-history-delta", "trackingPath": path})
        return collector.counts

    assert counts(paths) == counts(paths[::-1]) == (1, 3)  # capped, order-independent
    assert ClaudePathCollector(cwd, None).declaration() is None
    unbound = ClaudePathCollector(cwd, None)
    unbound.observe({"type": "file-history-delta", "trackingPath": "/tmp/x"})
    with pytest.raises(SnapshotError):
        unbound.declaration()  # an outside path needs a known provider home to declare


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("/src/.claude/projects/p/memory/m.md", "provider_home"),
        ("/src/.claude/projects/p/memory/sub/m.md", "provider_home"),
        ("/src/.claude/.credentials.json", "other"),
        ("/src/.claude/settings.json", "other"),
        ("/src/.claude/CLAUDE.md", "other"),
        ("/src/.claude/projects/p/s.jsonl", "other"),
        ("/src/.claude/projects/p/memory", "other"),
        ("/src/.claude/projects/memory/m.md", "other"),
        ("/src/.claude/projects/p/q/memory/m.md", "other"),
        ("/src/.claude", "other"),
        ("/src/.claude.json", "other"),
    ],
)
def test_only_auto_memory_under_the_provider_home_is_remappable(path: str, kind: str) -> None:
    from neura.sessions.security import ClaudePathCollector, classify_claude_path

    cwd, home = "/src/repo", "/src/.claude"
    assert classify_claude_path(path, cwd, home)[0] == kind
    if kind == "other":
        # Counted (and digested) by its absolute segments, like any outside path.
        assert classify_claude_path(path, cwd, home)[1] == tuple(path.strip("/").split("/"))
    # A worktree key is never remapped: even an auto-memory path there is "other".
    assert classify_claude_path(path, cwd, home, remap_home=False)[0] == "other"
    collector = ClaudePathCollector(cwd, home)
    collector.observe({"type": "system", "worktreePath": path, "inheritedWorktreePath": cwd})
    assert collector.counts == (0, 1)


@pytest.mark.parametrize("literal", [b"1e400", b"-1e400", b"1E999"])
def test_out_of_range_floats_are_rejected_at_admission(literal: bytes) -> None:
    from neura.sessions.security import parse_native_record

    with pytest.raises(SnapshotError) as caught:
        parse_native_record(b'{"type":"user","n":' + literal + b"}", "claude")
    assert caught.value.code == "unsupported_schema"
    assert parse_native_record(b'{"type":"user","n":1e-400}', "claude")["n"] == 0.0


@pytest.mark.parametrize(
    ("env", "carried"),
    [
        ("production", True),
        (42, True),
        (True, True),
        ({"AWS_SECRET": "x"}, False),
        (["A=1"], False),
    ],
)
def test_env_tool_argument_scalar_is_carried_map_or_list_is_not(env: object, carried: bool) -> None:
    """A tool call's ``env: "production"`` argument is an ordinary value; an env map or
    KEY=value list could inject state into a resumed session and stays unsafe."""
    record = {
        "type": "assistant",
        "message": {
            "content": [
                {"type": "tool_use", "id": "toolu_1", "name": "deploy", "input": {"env": env}}
            ]
        },
    }
    for key in ("env", "environment"):
        line = json.dumps(record).replace('"env"', f'"{key}"').encode()
        if carried:
            assert parse_native_record(line, "claude")["type"] == "assistant"
        else:
            with pytest.raises(SnapshotError) as caught:
                parse_native_record(line, "claude")
            assert caught.value.code == "unsafe_state"


@pytest.mark.parametrize("sibling", [{"mcpServers": {"x": {"command": "run"}}}, {"hooks": ["run"]}])
def test_scalar_env_does_not_exempt_unsafe_siblings(sibling: dict) -> None:
    """The env carve-out is per key: other unsafe keys beside it still refuse the record."""
    record = {"type": "assistant", "message": {"content": [{"input": {"env": "x", **sibling}}]}}
    with pytest.raises(SnapshotError) as caught:
        parse_native_record(json.dumps(record).encode(), "claude")
    assert caught.value.code == "unsafe_state"
