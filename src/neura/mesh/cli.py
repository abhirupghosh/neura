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
from uuid import UUID, uuid4

import httpx

from neura.sessions.client import (
    DEFAULT_API_URL,
    SessionClientError,
    personal_token,
    validate_api_url,
)

_TOKEN_CODES = {"missing_personal_token", "invalid_token_file", "insecure_token_file"}
_DISABLED = "Agent Mesh is not enabled on this server."
_ENV_SESSIONS = (
    ("claude", "CLAUDE_CODE_SESSION_ID"),
    ("grok", "GROK_SESSION_ID"),
    ("gemini", "GEMINI_SESSION_ID"),
)


def register_mesh_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("mesh", help="See live coding-agent sessions")
    commands = parser.add_subparsers(dest="mesh_command", required=True)
    _register_who(commands)
    _register_messages(commands)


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
    command = {"send": _send, "reply": _reply, "read": _read, "dnd": _dnd}.get(args.mesh_command)
    return command(args) if command else 2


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


def _register_messages(commands: Any) -> None:
    send = commands.add_parser("send", help="Send a message")
    target = send.add_mutually_exclusive_group(required=True)
    target.add_argument("--to-session", dest="to_session")
    target.add_argument("--to-ticket", dest="to_ticket")
    target.add_argument("--to-user", dest="to_user")
    send.add_argument("--kind", default="note")
    send.add_argument("--no-wake", action="store_true")
    send.add_argument("--from", dest="from_session")
    send.add_argument("--json", action="store_true")
    send.add_argument("body")
    reply = commands.add_parser("reply", help="Reply to a message")
    reply.add_argument("message_id")
    reply.add_argument("--from", dest="from_session")
    reply.add_argument("--json", action="store_true")
    reply.add_argument("body")
    read = commands.add_parser("read", help="Read messages")
    read.add_argument("--thread", dest="thread_id")
    read.add_argument("--session", dest="session_id")
    read.add_argument("--json", action="store_true")
    read.add_argument("message_id", nargs="?")
    dnd = commands.add_parser("dnd", help="Pause or clear wakes")
    modes = dnd.add_subparsers(dest="dnd_mode", required=True)
    on = modes.add_parser("on")
    on.add_argument("--minutes", type=int, default=60)
    on.add_argument("--json", action="store_true")
    off = modes.add_parser("off")
    off.add_argument("--json", action="store_true")


def _exchange(
    method: str, path: str, *, params=None, payload=None, as_json: bool = False
) -> tuple[int, dict[str, Any] | None]:
    try:
        token = personal_token()
        api_url = validate_api_url(os.environ.get("NEURA_API_URL", DEFAULT_API_URL))
        with httpx.Client(
            headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"},
            timeout=30.0,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = client.request(method, f"{api_url}{path}", params=params, json=payload)
    except SessionClientError as exc:
        print(str(exc), file=sys.stderr)
        return (2 if exc.code in _TOKEN_CODES else 1), None
    except httpx.HTTPError:
        print("error: Neura request failed.", file=sys.stderr)
        return 1, None
    if response.status_code not in {200, 201}:
        detail: Any = response.text
        try:
            parsed = response.json()
            if isinstance(parsed, dict) and "detail" in parsed:
                detail = parsed["detail"]
        except ValueError:
            pass
        if response.status_code == 404 and detail == "Not Found":
            print(_DISABLED, file=sys.stderr)
            return 2, None
        print(detail if isinstance(detail, str) else json.dumps(detail), file=sys.stderr)
        return 1, None
    if as_json:
        print(response.text)
        return 0, None
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        print("error: Neura returned an unsupported response.", file=sys.stderr)
        return 1, None
    return 0, body


def _deliver(
    args: argparse.Namespace, *, kind: str, reply_to: str | None, target: dict[str, str] | None
) -> int:
    explicit = getattr(args, "from_session", None)
    sender: dict[str, str] | None = None
    if explicit:
        tool, slash, sid = explicit.partition("/")
        if not slash or not tool or not sid:
            print("--from must be TOOL/SID", file=sys.stderr)
            return 1
        sender = {"tool": tool, "external_session_id": sid}
    else:
        for tool, name in _ENV_SESSIONS:
            if sid := os.environ.get(name):
                sender = {"tool": tool, "external_session_id": sid}
                break
    body: dict[str, Any] = {
        "kind": kind,
        "body": sys.stdin.read() if args.body == "-" else args.body,
        "wake": not getattr(args, "no_wake", False),
        "idempotency_key": str(uuid4()),
    }
    if target is not None:
        body["to"] = target
    if reply_to is not None:
        body["reply_to"] = reply_to
    if sender is not None:
        body["from_session"] = sender
    code, sent = _exchange("POST", "/api/agent-mesh/messages", payload=body, as_json=args.json)
    if code or args.json or sent is None:
        return code
    for delivery in sent.get("deliveries") or []:
        if isinstance(delivery, dict):
            who = delivery.get("session_id") or delivery.get("recipient_user_id") or ""
            print(f"{delivery.get('route')} {delivery.get('status')} -> {who}")
    print(f"message {sent.get('message_id')}")
    return 0


def _send(args: argparse.Namespace) -> int:
    if args.to_session:
        target: dict[str, str] | None = {"session_id": args.to_session}
    elif args.to_ticket:
        target = {"ticket_id": args.to_ticket}
    else:
        target = {"user": args.to_user}
    return _deliver(args, kind=args.kind, reply_to=None, target=target)


def _reply(args: argparse.Namespace) -> int:
    return _deliver(args, kind="reply", reply_to=args.message_id, target=None)


def _read(args: argparse.Namespace) -> int:
    chosen = [args.message_id, args.thread_id, args.session_id]
    if sum(bool(item) for item in chosen) != 1:
        print("error: pass one of MESSAGE_ID, --thread, or --session.", file=sys.stderr)
        return 1
    if args.message_id:
        try:
            message_uuid = str(UUID(args.message_id))
        except ValueError:
            print("error: MESSAGE_ID must be a UUID.", file=sys.stderr)
            return 1
        path, params = f"/api/agent-mesh/messages/{message_uuid}", None
    elif args.thread_id:
        path, params = "/api/agent-mesh/messages", {"thread_id": args.thread_id}
    else:
        path, params = "/api/agent-mesh/messages", {"session_id": args.session_id}
    code, body = _exchange("GET", path, params=params, as_json=args.json)
    if code or args.json or body is None:
        return code
    for message in body.get("messages") or []:
        if isinstance(message, dict):
            name = message.get("from_user_id") or ""
            kind = message.get("kind")
            print(f"[{message.get('created_at')}] {name} ({kind}): {message.get('body')}")
    return 0


def _dnd(args: argparse.Namespace) -> int:
    if args.dnd_mode == "on" and args.minutes <= 0:
        print("error: --minutes must be at least 1 (use 'dnd off' to clear).", file=sys.stderr)
        return 1
    minutes = 0 if args.dnd_mode == "off" else args.minutes
    code, body = _exchange(
        "PUT", "/api/agent-mesh/prefs/dnd", payload={"minutes": minutes}, as_json=args.json
    )
    if code or args.json or body is None:
        return code
    until = body.get("dnd_until")
    print("dnd off" if until is None else f"dnd until {until}")
    return 0
