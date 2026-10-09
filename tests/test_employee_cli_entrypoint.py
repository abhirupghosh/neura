"""The installed entry point exposes new commands without replacing legacy commands."""

from __future__ import annotations

import pytest

from neura import cli


@pytest.mark.parametrize(
    ("argv", "runner"),
    [
        (["sessions", "list"], "run_sessions_command"),
        (["workbench", "tools"], "run_workbench_command"),
        (["mcp"], "run_mcp_command"),
    ],
)
def test_employee_commands_are_dispatched(argv, runner, monkeypatch):
    seen = []
    monkeypatch.setattr(cli, runner, lambda args: seen.append(args.command) or 0)
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 0
    assert seen == [argv[0]]


def test_help_preserves_legacy_and_employee_commands(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    output = capsys.readouterr().out
    for command in ("eval", "docs", "codex", "sessions", "workbench", "mcp"):
        assert command in output
