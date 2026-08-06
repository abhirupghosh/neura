#!/usr/bin/env python3
"""Print, rotate, or revoke a user's API token by email.

Operator-driven token management for users in the ``users`` table —
the same tokens that authenticate against ``/api/*`` (via
``api_auth_dependency``) and hosted MCP servers such as
``/mcp/agent-workbench``, ``/mcp/docs``, and ``/mcp/todo`` (via the
shared MCP bearer middleware). Reuses the connection pattern in
``scripts/seed_users.py`` (``DATABASE_URL`` or ``POSTGRES_*`` env vars).

Usage:
    # Print the current token for a user (None if revoked).
    uv run python scripts/user-api-token.py --email user@example.com

    # Rotate: generate a fresh 64-char hex token, update the row,
    # print the new value. This is the only time the new token is
    # surfaced — capture it before the script exits.
    uv run python scripts/user-api-token.py --email user@example.com --rotate

    # Revoke: set api_token = NULL.
    uv run python scripts/user-api-token.py --email user@example.com --revoke

Exits non-zero if the user doesn't exist or if multiple mutually
exclusive actions were requested. ``--email`` is required so a bulk
operation can never happen by accident.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import sys
from urllib.parse import parse_qs, urlparse, urlunparse

import asyncpg


def _normalize_asyncpg_dsn(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.scheme.startswith("postgres"):
        raise ValueError("DATABASE_URL must use a Postgres URL scheme")
    scheme = "postgres" if parsed.scheme == "postgres" else "postgresql"
    return urlunparse(parsed._replace(scheme=scheme))


def _resolve_ssl(url: str) -> str | bool | None:
    explicit = os.environ.get("POSTGRES_SSL", "").strip()
    if explicit:
        return explicit
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    value = (query.get("ssl") or query.get("sslmode") or [""])[0]
    if value == "disable":
        return False
    if value:
        return value
    if parsed.hostname and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        return "require"
    return None


async def get_connection() -> asyncpg.Connection:
    """Connect to Postgres using ``DATABASE_URL`` / ``POSTGRES_*`` env vars."""
    url = os.environ.get("DATABASE_URL") or ""
    if url:
        return await asyncpg.connect(dsn=_normalize_asyncpg_dsn(url), ssl=_resolve_ssl(url))
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    database = os.environ.get("POSTGRES_DATABASE", "neura")
    return await asyncpg.connect(
        host=host,
        port=int(port),
        user=os.environ.get("POSTGRES_USER", "neura"),
        password=os.environ.get("POSTGRES_PASSWORD", ""),
        database=database,
        ssl=_resolve_ssl(f"postgresql://{host}:{port}/{database}"),
    )


async def fetch_user(
    conn: asyncpg.Connection,
    email: str,
) -> tuple[str, str, bool, str | None] | None:
    """Return ``(id, email, is_active, api_token)`` or ``None`` if missing."""
    row = await conn.fetchrow(
        "SELECT id, email, is_active, api_token FROM users WHERE email = $1",
        email,
    )
    if row is None:
        return None
    return row["id"], row["email"], row["is_active"], row["api_token"]


async def show_token(conn: asyncpg.Connection, email: str) -> int:
    row = await fetch_user(conn, email)
    if row is None:
        print(f"ERROR: no user found with email={email!r}", file=sys.stderr)
        return 1
    uid, email_db, is_active, token = row
    active = "active" if is_active else "INACTIVE"
    if token:
        print(f"user_id={uid}")
        print(f"email={email_db}")
        print(f"status={active}")
        print(f"api_token={token}")
    else:
        print(f"user_id={uid}")
        print(f"email={email_db}")
        print(f"status={active}")
        print("api_token=<unset>")
    return 0


async def rotate_token(conn: asyncpg.Connection, email: str) -> int:
    row = await fetch_user(conn, email)
    if row is None:
        print(f"ERROR: no user found with email={email!r}", file=sys.stderr)
        return 1
    uid, email_db, _is_active, _old = row
    # 64-char hex token (256 bits), matches User.generate_api_token().
    new_token = secrets.token_hex(32)
    await conn.execute(
        "UPDATE users SET api_token = $1, updated_at = CURRENT_TIMESTAMP WHERE id = $2",
        new_token,
        uid,
    )
    print(
        f"WARNING: every existing MCP / API consumer using {email_db}'s previous "
        f"token will get 401 until they pick up the new value.",
        file=sys.stderr,
    )
    print(f"user_id={uid}")
    print(f"email={email_db}")
    print(f"api_token={new_token}")
    return 0


async def revoke_token(conn: asyncpg.Connection, email: str) -> int:
    row = await fetch_user(conn, email)
    if row is None:
        print(f"ERROR: no user found with email={email!r}", file=sys.stderr)
        return 1
    uid, email_db, _is_active, _old = row
    await conn.execute(
        "UPDATE users SET api_token = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = $1",
        uid,
    )
    print(f"REVOKED: api_token cleared for {email_db} (user_id={uid})")
    return 0


async def _main_async() -> None:
    parser = argparse.ArgumentParser(
        description="Print, rotate, or revoke a user's API token by email.",
    )
    parser.add_argument(
        "--email",
        required=True,
        help="The user's email address. Required for every operation.",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--rotate",
        action="store_true",
        help="Generate a fresh token and replace the existing one.",
    )
    group.add_argument(
        "--revoke",
        action="store_true",
        help="Clear the api_token column (set to NULL).",
    )
    args = parser.parse_args()

    try:
        conn = await get_connection()
    except Exception as exc:  # noqa: BLE001 — surfaced to operator
        print(f"ERROR: cannot connect to Postgres: {exc}", file=sys.stderr)
        sys.exit(1)

    try:
        if args.rotate:
            rc = await rotate_token(conn, args.email)
        elif args.revoke:
            rc = await revoke_token(conn, args.email)
        else:
            rc = await show_token(conn, args.email)
    finally:
        await conn.close()

    sys.exit(rc)


def main() -> None:
    asyncio.run(_main_async())


if __name__ == "__main__":
    main()
