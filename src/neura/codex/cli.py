"""``neura codex`` CLI — per-user Codex credential registration (P2 / NEURA-639).

Lets every Neura employee register their own ChatGPT-account Codex auth
with Neura so background coding sessions they trigger run on *their*
subscription/quota and attribute PRs to them (spec §Per-user Codex
credentials). Three subcommands:

* ``neura codex connect``    — read the local ``~/.codex/auth.json``,
  validate it is a ChatGPT-account login, and upload it (encrypted at rest
  server-side). Requires an explicit consent acknowledgement.
* ``neura codex status``     — show whether the caller has a connected
  credential (account id + last-refresh; never any token material).
* ``neura codex disconnect`` — soft-revoke the stored credential.

Auth: the CLI talks to Neura's authenticated API with the caller's own
personal API token (``--token`` or ``$NEURA_API_TOKEN``), which the server
resolves to the user identity the credential is filed under. The base URL
comes from ``--api-url`` or ``$NEURA_API_URL`` (default production).

Reads ``$CODEX_HOME/auth.json`` when ``CODEX_HOME`` is set (matching the
Codex CLI's own relocation behavior), else ``~/.codex/auth.json``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

_DEFAULT_API_URL = "https://api.neura.abhirupghosh.com"


def register_codex_parser(subparsers: Any) -> None:
    """Attach the ``codex`` subcommand tree to the top-level ``neura`` parser."""
    codex = subparsers.add_parser("codex", help="Manage your Codex (ChatGPT) credentials")
    codex_sub = codex.add_subparsers(dest="codex_command", required=True)

    for name, help_text in (
        ("connect", "Upload your local ~/.codex/auth.json to Neura"),
        ("status", "Show your connected Codex credential status"),
        ("disconnect", "Revoke your stored Codex credential"),
    ):
        sub = codex_sub.add_parser(name, help=help_text)
        sub.add_argument(
            "--api-url",
            default=os.environ.get("NEURA_API_URL", _DEFAULT_API_URL),
            help="Neura API base URL (env: NEURA_API_URL)",
        )
        sub.add_argument(
            "--token",
            default=os.environ.get("NEURA_API_TOKEN", ""),
            help="Your personal Neura API token (env: NEURA_API_TOKEN)",
        )
        if name == "connect":
            sub.add_argument(
                "--auth-file",
                default=None,
                help="Path to auth.json (default: $CODEX_HOME/auth.json or ~/.codex/auth.json)",
            )
            sub.add_argument(
                "--yes",
                "-y",
                action="store_true",
                help="Skip the interactive consent prompt",
            )


def _codex_auth_path(explicit: str | None) -> Path:
    """Resolve the auth.json path, honoring CODEX_HOME like the Codex CLI."""
    if explicit:
        return Path(explicit).expanduser()
    codex_home = os.environ.get("CODEX_HOME")
    base = Path(codex_home).expanduser() if codex_home else Path.home() / ".codex"
    return base / "auth.json"


def _require_token(args: argparse.Namespace) -> str:
    token = (args.token or "").strip()
    if not token:
        print(
            "error: no API token. Pass --token or set NEURA_API_TOKEN (your personal Neura token).",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return token


def _print_status(payload: dict[str, Any]) -> None:
    if payload.get("connected"):
        print("Codex credential: connected")
        if payload.get("account_id"):
            print(f"  account_id:   {payload['account_id']}")
        if payload.get("last_refresh"):
            print(f"  last_refresh: {payload['last_refresh']}")
        if payload.get("updated_at"):
            print(f"  updated_at:   {payload['updated_at']}")
    elif payload.get("revoked"):
        print("Codex credential: revoked (run `neura codex connect` to reconnect)")
    else:
        print("Codex credential: not connected")


def _request(method: str, args: argparse.Namespace, *, body: dict[str, Any] | None = None) -> int:
    """Issue one authenticated request to /api/codex/credentials."""
    import httpx

    token = _require_token(args)
    url = f"{args.api_url.rstrip('/')}/api/codex/credentials"
    headers = {"Authorization": f"Bearer {token}"}
    try:
        resp = httpx.request(method, url, headers=headers, json=body, timeout=30.0)
    except httpx.HTTPError as exc:
        print(f"error: request to {url} failed: {exc}", file=sys.stderr)
        return 1

    if resp.status_code >= 400:
        detail = ""
        try:
            detail = resp.json().get("detail", "")
        except (ValueError, AttributeError):
            detail = resp.text[:200]
        print(f"error: {resp.status_code} {detail}", file=sys.stderr)
        return 1

    _print_status(resp.json())
    return 0


def _run_connect(args: argparse.Namespace) -> int:
    auth_path = _codex_auth_path(args.auth_file)
    if not auth_path.exists():
        print(
            f"error: {auth_path} not found. Run `codex login` and sign in with ChatGPT first.",
            file=sys.stderr,
        )
        return 1

    raw = auth_path.read_text()
    try:
        auth = json.loads(raw)
    except json.JSONDecodeError:
        print(f"error: {auth_path} is not valid JSON", file=sys.stderr)
        return 1

    if auth.get("auth_mode") != "chatgpt":
        print(
            f"error: {auth_path} is not a ChatGPT-account login "
            "(auth_mode != 'chatgpt'). Re-run `codex login` and choose "
            "'Sign in with ChatGPT'.",
            file=sys.stderr,
        )
        return 1

    if not args.yes:
        print(
            "This uploads your ChatGPT-account Codex tokens to Neura "
            "(encrypted at rest).\n"
            "Sessions you trigger will run on your subscription/quota and "
            "attribute PRs to you."
        )
        answer = input("Proceed? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("Aborted.")
            return 1

    return _request("POST", args, body={"auth_json": auth, "consent": True})


def run_codex_command(args: argparse.Namespace) -> int:
    """Dispatch a ``neura codex <subcommand>`` invocation. Returns exit code."""
    command = getattr(args, "codex_command", None)
    if command == "connect":
        return _run_connect(args)
    if command == "status":
        return _request("GET", args)
    if command == "disconnect":
        return _request("DELETE", args)
    print("error: unknown codex subcommand", file=sys.stderr)
    return 2
