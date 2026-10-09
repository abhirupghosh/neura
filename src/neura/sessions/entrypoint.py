"""Employee-only entry point; no server credentials or server runtime imports."""

from __future__ import annotations

import argparse

from neura.sessions.cli import register_sessions_parser, run_sessions_command
from neura.sessions.workbench_client import (
    register_mcp_parser,
    register_workbench_parser,
    run_mcp_command,
    run_workbench_command,
)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="neura")
    subparsers = parser.add_subparsers(dest="command", required=True)
    register_sessions_parser(subparsers)
    register_workbench_parser(subparsers)
    register_mcp_parser(subparsers)
    args = parser.parse_args(argv)
    runners = {
        "sessions": run_sessions_command,
        "workbench": run_workbench_command,
        "mcp": run_mcp_command,
    }
    raise SystemExit(runners[args.command](args))
