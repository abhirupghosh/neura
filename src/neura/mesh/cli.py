"""``neura mesh`` commands. ``who`` lists live coding-agent sessions.

Later slices add subcommands on the same parser. Auth and the API origin are the
personal token and ``NEURA_API_URL`` handling from ``neura.sessions.client``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

import httpx

from neura.sessions.client import (
    DEFAULT_API_URL,
    SessionClientError,
    personal_token,
    validate_api_url,
)

_TOKEN_CODES = {"missing_personal_token", "invalid_token_file", "insecure_token_file"}
_DISABLED = "Agent Mesh is not enabled on this server."


def register_mesh_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("mesh", help="See live coding-agent sessions")
    commands = parser.add_subparsers(dest="mesh_command", required=True)
    _register_who(commands)


def _register_who(commands: Any) -> None:
    who = commands.add_parser("who", help="List live coding-agent sessions")
    who.add_argument("--ticket", help="Ticket id, owner/repo#number")
    who.add_argument("--repo", help="Repository, owner/name")
    who.add_argument("--user", help="Owner email; applied locally to owner.email")
    who.add_argument("--tool", help="Coding tool")
    who.add_argument("--json", action="store_true", help="Print the sessions response body")


def run_mesh_command(args: argparse.Namespace) -> int:
    if args.mesh_command == "who":
        return _who(args)
    return 2


def _who(args: argparse.Namespace) -> int:
    try:
        token = personal_token()
        api_url = validate_api_url(os.environ.get("NEURA_API_URL", DEFAULT_API_URL))
    except SessionClientError as exc:
        print(str(exc), file=sys.stderr)
        return 2 if exc.code in _TOKEN_CODES else 1
    params = {
        key: value
        for key, value in {
            "ticket_id": args.ticket,
            "repo": args.repo,
            "tool": args.tool,
        }.items()
        if value
    }
    try:
        with httpx.Client(
            headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"},
            timeout=30.0,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = client.get(f"{api_url}/api/agent-mesh/sessions", params=params)
    except httpx.HTTPError:
        print("error: Neura request failed.", file=sys.stderr)
        return 1
    if response.status_code == 404:
        print(_DISABLED, file=sys.stderr)
        return 2
    if response.status_code != 200:
        print("error: Neura request failed.", file=sys.stderr)
        return 1
    if args.json and not args.user:
        print(response.text)
        return 0
    try:
        payload = response.json()
    except ValueError:
        print("error: Neura returned an unsupported response.", file=sys.stderr)
        return 1
    if not isinstance(payload, dict):
        print("error: Neura returned an unsupported response.", file=sys.stderr)
        return 1
    if args.user:
        payload = _filter_user(payload, args.user)
    if args.json:
        print(json.dumps(payload))
        return 0
    for host in payload.get("hosts") or []:
        if not isinstance(host, dict):
            continue
        for session in host.get("sessions") or []:
            if isinstance(session, dict):
                print(_line(host, session))
    return 0


def _filter_user(payload: dict[str, Any], email: str) -> dict[str, Any]:
    wanted = email.casefold()
    hosts = [
        host
        for host in payload.get("hosts") or []
        if isinstance(host, dict)
        and str((host.get("owner") or {}).get("email") or "").casefold() == wanted
    ]
    return {**payload, "hosts": hosts}


def _line(host: dict[str, Any], session: dict[str, Any]) -> str:
    ticket = session.get("ticket_id") or ""
    repo = session.get("repo") or ""
    if isinstance(ticket, str) and "#" in ticket:
        target = ticket
    elif repo:
        target = f"{repo}#-"
    else:
        target = "-"
    owner = str((host.get("owner") or {}).get("name") or "")
    return (
        f"{owner}  {host.get('hostname') or ''}  {session.get('tool') or ''}  "
        f"{session.get('state') or ''}  {session.get('reach') or ''}  {target}  "
        f"{session.get('session_id')}"
    )
