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
    SnapshotError,
    canonical_repo_identity,
    decrypt_snapshot,
    encrypt_snapshot,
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
        {"permissionMode": "bypassPermissions"},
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


def test_truncated_jsonl_unknown_record_and_oversized_file_rejected() -> None:
    for data in (
        b'{"type":"user"}',
        b'{"type":"new_future_record"}\n',
        b"x" * (1024 * 1024 + 1),
        b'{"type":"user","type":"assistant"}\n',
    ):
        with pytest.raises(SnapshotError):
            validate_snapshot(native_snapshot(artifacts=[artifact(CLAUDE_PATH, data)]))


def test_codex_native_meta_id_required() -> None:
    path = f"sessions/2026/10/07/rollout-2026-10-07T12-00-00-{SID}.jsonl"
    good = json_artifact(path, {"type": "session_meta", "payload": {"id": SID}}, jsonl=True)
    assert validate_snapshot(native_snapshot("codex", [good])).provider == "codex"
    bad = json_artifact(path, {"type": "session_meta", "payload": {"id": CHECKPOINT}}, jsonl=True)
    with pytest.raises(SnapshotError):
        validate_snapshot(native_snapshot("codex", [bad]))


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
