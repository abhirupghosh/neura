"""Disposable native-store fixtures; never inspect an employee home."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from neura.sessions.capture import NativeSession, _NativeCapture, discover_native_sessions
from neura.sessions.models import SessionSnapshot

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

    def snapshots(
        self,
        *,
        capture_state: _NativeCapture | None = None,
        on_gap=None,
    ) -> list[SessionSnapshot]:
        state = (
            capture_state
            if capture_state is not None
            else _NativeCapture(home=self.home, provider_roots=self.roots)
        )
        scan = state._scan(on_gap=on_gap)
        snapshots: list[SessionSnapshot] = []
        try:
            while offer := scan._next_offer():
                # Each offer's spool is deleted once the scan advances: materialize first.
                snapshots.append(offer.snapshot.to_inline())
                scan._acknowledge(offer)
        finally:
            scan.close()
        return snapshots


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


def skip_provider_preflight(monkeypatch: pytest.MonkeyPatch) -> None:
    """Publisher captures without the provider half of the preflight.

    Synthetic stores are not real provider histories (one record, no assistant turn),
    so the server's provider check would refuse them. Capture keeps its security
    admission in the same pass; the preflight itself is covered in
    tests/test_native_session_preflight.py.
    """
    import neura.sessions.providers as providers
    from neura.sessions.security import NativeSessionCheck

    def security_only(metadata, paths, *, claude_home=None, declare=None):
        return NativeSessionCheck(metadata, paths, claude_home=claude_home)

    monkeypatch.setattr(providers, "CaptureSessionCheck", security_only)
