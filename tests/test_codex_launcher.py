"""Recipient-policy Codex launcher: runs the generated sh script against a fake codex."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from neura.sessions.models import CODEX_RECIPIENT_POLICY, codex_launcher_path
from neura.sessions.providers import codex_launcher_script

SID = "11111111-1111-4111-8111-111111111111"
FAKE = """#!/bin/sh
if [ "${1:-}" = --version ]; then echo 'codex-cli 0.161.0'; exit 0; fi
python3 - "$@" <<'PY'
import json, os, sys
with open(os.environ["FAKE_CODEX_LOG"], "w") as log:
    json.dump({"argv": sys.argv[1:], "home": os.environ.get("CODEX_HOME")}, log)
PY
"""


@pytest.fixture
def launcher(tmp_path: Path) -> Path:
    home = tmp_path / "isolated home's" / "codex-import"
    (home / "bin").mkdir(parents=True)
    path = Path(codex_launcher_path(str(home)))
    path.write_bytes(codex_launcher_script(home))
    path.chmod(0o500)
    real = tmp_path / "real-bin"
    real.mkdir()
    (real / "codex").write_text(FAKE)
    (real / "codex").chmod(0o700)
    return path


def run(launcher: Path, *args: str, path: str | None = None, **env: str):
    log = launcher.parents[3] / "fake.json"
    log.unlink(missing_ok=True)
    environment = {
        "PATH": path or f"{launcher.parent}:{launcher.parents[3] / 'real-bin'}:/usr/bin:/bin",
        "FAKE_CODEX_LOG": str(log),
        "CODEX_HOME": "/somewhere/else",
        **env,
    }
    result = subprocess.run(
        [str(launcher), *args], env=environment, capture_output=True, text=True, timeout=30
    )
    called = json.loads(log.read_text()) if log.exists() else None
    return result, called


def home_of(launcher: Path) -> str:
    return str(launcher.parent.parent)


def test_fork_always_runs_with_recipient_policy_and_pinned_home(launcher: Path) -> None:
    result, called = run(launcher, "fork", SID)
    assert result.returncode == 0, result.stderr
    assert called == {"argv": ["fork", *CODEX_RECIPIENT_POLICY, SID], "home": home_of(launcher)}


def test_prepared_plan_argv_runs_as_printed_without_doubling_flags(launcher: Path) -> None:
    result, called = run(launcher, "fork", *CODEX_RECIPIENT_POLICY, SID)
    assert result.returncode == 0, result.stderr
    assert called["argv"] == ["fork", *CODEX_RECIPIENT_POLICY, SID]
    equals = ["--sandbox=workspace-write", "--ask-for-approval=on-request"]
    result, called = run(launcher, "resume", *equals, '--config=approvals_reviewer="user"', SID)
    assert called["argv"] == ["resume", *CODEX_RECIPIENT_POLICY, SID]


@pytest.mark.parametrize("command", ["fork", "resume"])
def test_no_daemon_is_always_forced_and_never_doubled(launcher: Path, command: str) -> None:
    """--no-daemon pins the TUI to its embedded app server (codex 0.161
    tui/src/daemon_startup.rs exclusion), never a shared background server that could
    serve restored dynamic tools. Passed by the recipient it is dropped, since clap
    refuses a repeated flag."""
    assert CODEX_RECIPIENT_POLICY[-1] == "--no-daemon"
    for extra in ([], ["--no-daemon"], ["--no-daemon", "--no-daemon"]):
        result, called = run(launcher, command, *extra, SID)
        assert result.returncode == 0, result.stderr
        assert called["argv"] == [command, *CODEX_RECIPIENT_POLICY, SID]
        assert called["argv"].count("--no-daemon") == 1


@pytest.mark.parametrize(
    "args,forwarded",
    [
        (["resume"], ["resume"]),
        (["resume", "--last"], ["resume", "--last"]),
        (["resume", "--all", "--include-non-interactive"], None),
        (["fork", SID, "-m", "gpt-x", "--search"], ["fork", SID, "--model", "gpt-x", "--search"]),
        (["resume", SID, "--model=gpt-x"], None),
        (["resume", SID, "--", "-starts with a dash", "--yolo"], None),
        (["resume", SID, "continue the task"], None),
    ],
)
def test_recipient_choices_that_keep_the_policy_pass(
    launcher: Path, args: list[str], forwarded: list[str] | None
) -> None:
    result, called = run(launcher, *args)
    assert result.returncode == 0, result.stderr
    expected = forwarded or args
    assert called["argv"] == [expected[0], *CODEX_RECIPIENT_POLICY, *expected[1:]]


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["exec", "resume", SID],
        ["app-server"],
        ["sandbox", "linux", "sh"],
        ["--yolo", "resume", SID],
        ["fork", "--sandbox", "danger-full-access", SID],
        ["fork", "-s", "danger-full-access", SID],
        ["fork", "-sdanger-full-access", SID],
        ["fork", "--sandbox=danger-full-access", SID],
        ["fork", "--ask-for-approval", "never", SID],
        ["fork", "-a", "never", SID],
        ["fork", "--ask-for-approval=never", SID],
        ["fork", "--dangerously-bypass-approvals-and-sandbox", SID],
        ["fork", "--yolo", SID],
        ["fork", "--approve-for-me", SID],
        ["fork", "--dangerously-bypass-hook-trust", SID],
        ["fork", "-c", 'approval_policy="never"', SID],
        ["fork", "-c", 'sandbox_mode="danger-full-access"', SID],
        ["fork", "-c", 'approvals_reviewer="auto_review"', SID],
        ["fork", "--config=default_permissions=x", SID],
        ["fork", "-p", "permissive", SID],
        ["fork", "--profile", "permissive", SID],
        ["resume", "--remote", "ws://127.0.0.1:1", SID],
        ["resume", "-C", "/", SID],
        ["resume", "--enable", "some_feature", SID],
        ["resume", "--add-dir", "/", SID],
        ["resume", SID, "-m"],
        ["resume", SID, "--model=-x"],
        ["resume", "--sandbox"],
        ["resume", "--no-daemon=false", SID],
    ],
)
def test_overrides_bypasses_and_other_commands_are_refused(launcher: Path, args: list[str]) -> None:
    result, called = run(launcher, *args)
    assert result.returncode == 2 and called is None
    assert result.stderr.startswith("neura codex launcher:")
    assert "no codex executable" not in result.stderr


@pytest.mark.parametrize("command", ["login", "logout", "--help"])
def test_account_and_help_commands_pass_through_in_the_isolated_home(
    launcher: Path, command: str
) -> None:
    result, called = run(launcher, command, "--with-api-key")
    assert result.returncode == 0, result.stderr
    assert called == {"argv": [command, "--with-api-key"], "home": home_of(launcher)}


def test_version_check_reaches_the_real_codex(launcher: Path) -> None:
    result, _ = run(launcher, "--version")
    assert result.stdout == "codex-cli 0.161.0\n"


def test_launcher_never_resolves_to_itself(launcher: Path, tmp_path: Path) -> None:
    result, called = run(launcher, "fork", SID, path=f"{launcher.parent}/:relative:/usr/bin:/bin")
    assert result.returncode == 2 and called is None
    assert "no codex executable" in result.stderr
    # A copy of the launcher elsewhere on PATH is refused rather than looping.
    alias = tmp_path / "alias"
    alias.mkdir()
    (alias / "codex").symlink_to(launcher)
    result, called = run(launcher, "fork", SID, path=f"{alias}:/usr/bin:/bin")
    assert result.returncode == 2 and called is None
    assert "recursively" in result.stderr


def test_launcher_is_owner_read_execute_only(launcher: Path) -> None:
    assert stat.S_IMODE(launcher.stat().st_mode) == 0o500
    assert os.access(launcher, os.X_OK)


def test_missing_real_codex_is_a_launch_failure_not_a_version_verdict(launcher: Path) -> None:
    """The version check runs through the launcher; when no real codex is on PATH the
    launcher refuses, which must read as launch_failed, not unsupported_schema."""
    from neura.sessions import cli
    from neura.sessions.client import SessionClientError

    env = {"PATH": str(launcher.parent), "HOME": home_of(launcher)}
    with pytest.raises(SessionClientError) as caught:
        cli._check_provider_version("codex", env, None, executable=str(launcher))
    assert caught.value.code == "launch_failed"
