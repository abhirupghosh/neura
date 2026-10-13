"""Synthetic real capture-to-CLI health contracts; no employee/provider state."""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock

import pytest

from neura.sessions import capture, cli
from neura.sessions.client import SessionClient, SessionClientError
from neura.sessions.publication import NativePublisher
from tests._session_capture_helpers import skip_provider_preflight

SID = "11111111-1111-4111-8111-111111111111"
REMOTE = "https://github.com/example/synthetic-health.git"
NOTICE = "devin: hosted_unavailable (native bytes omitted).\n"


@pytest.fixture(autouse=True)
def _synthetic_histories(monkeypatch: pytest.MonkeyPatch) -> None:
    skip_provider_preflight(monkeypatch)


def poll(publisher: NativePublisher, *, watch: bool):
    return publisher.poll(
        on_notice=lambda notice: cli._render_publication_notice(notice, watch=watch)
    )


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for provider, variable in (
        ("claude", "CLAUDE_CONFIG_DIR"),
        ("codex", "CODEX_HOME"),
        ("grok", "GROK_HOME"),
    ):
        monkeypatch.setenv(variable, str(home / f".{provider}"))
    return home


def git(repo: Path, *args: str) -> str:
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Synthetic Fixture",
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
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def native(home: Path) -> Path:
    repo = home / "repo"
    repo.mkdir()
    git(repo, "init", "--initial-branch=main")
    git(repo, "remote", "add", "origin", REMOTE)
    (repo / "committed.txt").write_text("Synthetic repository content stays in Git.\n")
    git(repo, "add", "committed.txt")
    git(repo, "commit", "-m", "synthetic fixture")
    native = home / ".claude" / "projects" / "-synthetic-repo" / f"{SID}.jsonl"
    native.parent.mkdir(parents=True)
    native.write_text(
        json.dumps(
            {
                "type": "user",
                "sessionId": SID,
                "cwd": str(repo),
                "version": "2.1.293",
                "gitBranch": "main",
                "message": {"role": "user", "content": "Synthetic native health fixture."},
            }
        )
        + "\n"
    )
    return native


@pytest.mark.parametrize("watch", [False, True])
def test_empty_home_is_healthy_without_hiding_capability_notice(
    home: Path, watch: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Mock(spec=SessionClient)
    publisher = NativePublisher(api, reuse_signatures=watch)
    assert poll(publisher, watch=watch) == {"uploaded": 0, "skipped": 0, "failed": 0}
    api.upload_snapshot.assert_not_called()
    assert publisher._capture._acknowledged == set()
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == ("" if watch else NOTICE)
    assert list(home.iterdir()) == []


@pytest.mark.parametrize("watch", [False, True])
def test_real_local_upload_and_acknowledged_repeat_are_healthy(
    native: Path, watch: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Mock(spec=SessionClient)
    uploads = []
    # Version-two capture deletes each spool after upload; materialize during the call.
    api.upload_snapshot.side_effect = lambda spooled, **_: uploads.append(spooled.to_inline())
    publisher = NativePublisher(api, reuse_signatures=watch)
    assert poll(publisher, watch=watch) == {"uploaded": 1, "skipped": 0, "failed": 0}
    api.upload_snapshot.assert_called_once()
    snapshot = uploads[0]
    assert snapshot.provider == "claude" and snapshot.external_session_id == SID
    assert snapshot.git.commit_sha == git(Path(snapshot.git.source_cwd), "rev-parse", "HEAD")
    assert snapshot.git.repo_url == REMOTE and not snapshot.git.dirty
    assert len(snapshot.artifacts) == 1
    assert base64.b64decode(snapshot.artifacts[0].data_base64) == native.read_bytes()
    assert publisher._capture._acknowledged == {capture.capture_fingerprint(snapshot)}
    assert poll(publisher, watch=watch) == {"uploaded": 0, "skipped": 0, "failed": 0}
    api.upload_snapshot.assert_called_once()
    assert publisher._capture._acknowledged == {capture.capture_fingerprint(snapshot)}
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == ("" if watch else NOTICE * 2)


@pytest.mark.parametrize("watch", [False, True])
def test_rejected_local_capture_remains_an_unhealthy_omission(
    native: Path, watch: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    # A subagent metadata sidecar without its transcript is a missing dependency.
    orphan = native.with_suffix("") / "subagents" / "agent-missing123.meta.json"
    orphan.parent.mkdir(parents=True)
    orphan.write_text(json.dumps({"agentType": "Explore"}))
    api = Mock(spec=SessionClient)
    publisher = NativePublisher(api, reuse_signatures=watch)
    assert poll(publisher, watch=watch) == {"uploaded": 0, "skipped": 1, "failed": 0}
    api.upload_snapshot.assert_not_called()
    assert publisher._capture._acknowledged == set()
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == (
        "" if watch else "claude: missing_dependency (native bytes omitted).\n" + NOTICE
    )


@pytest.mark.parametrize("watch", [False, True])
def test_failed_local_upload_is_unhealthy_and_not_acknowledged(
    native: Path, watch: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Mock(spec=SessionClient)
    api.upload_snapshot.side_effect = SessionClientError("request_failed")
    publisher = NativePublisher(api, reuse_signatures=watch, retry_sleep=lambda _: None)
    assert poll(publisher, watch=watch) == {"uploaded": 0, "skipped": 0, "failed": 1}
    assert publisher._capture._acknowledged == set()
    api.upload_snapshot.side_effect = None
    assert poll(publisher, watch=watch) == {"uploaded": 1, "skipped": 0, "failed": 0}
    assert api.upload_snapshot.call_count == 2
    assert len(publisher._capture._acknowledged) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == (
        ""
        if watch
        else "upload_failed (request_failed): rejected or unavailable; native bytes omitted.\n"
        + NOTICE * 2
    )


@pytest.mark.parametrize(
    ("server_code", "label"),
    [
        ("object_storage_unavailable", "upload_failed (object_storage_unavailable)"),
        ("upload_quota_exceeded", "upload_failed (upload_quota_exceeded)"),
        # Anything outside the constant-code shape falls back to the client's code.
        ("https://r2.example/key?X-Amz-Signature=abc", "upload_failed (retryable_request)"),
        (None, "upload_failed (retryable_request)"),
    ],
)
def test_upload_failure_names_the_constant_server_code(
    native: Path, server_code, label: str, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Mock(spec=SessionClient)
    api.upload_snapshot.side_effect = SessionClientError(
        "retryable_request", server_code=server_code
    )
    publisher = NativePublisher(api, retry_sleep=lambda _: None)
    assert poll(publisher, watch=False) == {"uploaded": 0, "skipped": 0, "failed": 1}
    err = capsys.readouterr().err
    assert f"{label}: rejected or unavailable; native bytes omitted.\n" in err
    assert "example" not in err


def test_native_discovery_keeps_hosted_notice_observable(
    home: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="neura.sessions.capture"):
        assert list(capture.discover_native_sessions()) == []
    assert "Native capture unavailable: provider=devin code=hosted_unavailable" in caplog.text


@pytest.mark.parametrize("watch", [False, True])
def test_real_empty_sync_preserves_three_counter_stdout_contract(
    home: Path,
    watch: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = argparse.Namespace(sessions_command="sync", watch=watch, interval=1)
    api = Mock(spec=SessionClient)
    if watch:
        monkeypatch.setattr(cli.time, "sleep", Mock(side_effect=KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            cli._sync(api, args)
    else:
        assert cli._sync(api, args) == 0
    output = capsys.readouterr()
    assert output.out == '{"uploaded":0,"skipped":0,"failed":0}\n'
    assert output.err == ("" if watch else NOTICE)
    api.upload_snapshot.assert_not_called()


@pytest.mark.parametrize(
    ("provider", "code", "skipped"),
    [
        ("devin", "hosted_unavailable", 0),
        ("devin", "missing_dependency", 1),
        ("claude", "hosted_unavailable", 1),
        ("codex", "hosted_unavailable", 1),
        ("grok", "hosted_unavailable", 1),
        ("unknown", "hosted_unavailable", 1),
    ],
)
def test_only_exact_hosted_capability_notice_is_excluded(
    provider: str, code: str, skipped: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def capture_gap(
        *,
        home: Path | None,
        provider_roots: dict[str, Path] | None,
        on_gap: Callable[[capture.CaptureGap], None],
    ):
        on_gap(capture.CaptureGap(provider, code, "Synthetic classification fixture."))
        return iter(())

    monkeypatch.setattr(capture, "discover_native_sessions", capture_gap)
    api = Mock(spec=SessionClient)
    publisher = NativePublisher(api, reuse_signatures=True)
    assert poll(publisher, watch=True) == {"uploaded": 0, "skipped": skipped, "failed": 0}
    api.upload_snapshot.assert_not_called()
