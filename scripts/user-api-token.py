#!/usr/bin/env python3
"""List, create, or revoke a user's personal API tokens by email.

Operator-driven token management for users in the ``users`` /
``user_api_tokens`` tables — the same tokens that authenticate against
``/api/*`` (via ``api_auth_dependency``) and hosted MCP servers such as
``/mcp/agent-workbench``. Reuses the connection pattern in
``scripts/seed_users.py`` (``DATABASE_URL`` or ``POSTGRES_*`` env vars).

Usage:
    # List active tokens (id, name, fingerprint). Never prints a raw value.
    uv run python scripts/user-api-token.py --email user@example.com

    # Create: generate a fresh 64-char hex token, print it once.
    uv run python scripts/user-api-token.py --email user@example.com --create --name "laptop"

    # Revoke one token by id.
    uv run python scripts/user-api-token.py --email user@example.com --revoke --token-id <id>

Exits non-zero if the user doesn't exist or if mutually exclusive actions
were requested. ``--email`` is required so a bulk operation can never
happen by accident.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import secrets
import sys
import uuid
from urllib.parse import parse_qs, urlparse, urlunparse

import asyncpg

MAX_ACTIVE = 10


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


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _fingerprint(token: str) -> str:
    return _hash(token)[:12]


async def fetch_user(
    conn: asyncpg.Connection,
    email: str,
) -> tuple[str, str, bool] | None:
    """Return ``(id, email, is_active)`` or ``None`` if missing."""
    row = await conn.fetchrow(
        "SELECT id, email, is_active FROM users WHERE email = $1",
        email,
    )
    if row is None:
        return None
    return row["id"], row["email"], row["is_active"]


async def list_tokens(conn: asyncpg.Connection, email: str) -> int:
    row = await fetch_user(conn, email)
    if row is None:
        print(f"ERROR: no user found with email={email!r}", file=sys.stderr)
        return 1
    uid, email_db, is_active = row
    active = "active" if is_active else "INACTIVE"
    tokens = await conn.fetch(
        "SELECT id, name, fingerprint, issued_at, last_used_at "
        "FROM user_api_tokens WHERE user_id = $1 AND revoked_at IS NULL "
        "ORDER BY issued_at DESC",
        uid,
    )
    print(f"user_id={uid}")
    print(f"email={email_db}")
    print(f"status={active}")
    if not tokens:
        print("tokens=<none>")
        return 0
    print(f"tokens={len(tokens)}")
    for token in tokens:
        print(
            f"  id={token['id']} name={token['name']!r} "
            f"fingerprint={token['fingerprint']} issued_at={token['issued_at']} "
            f"last_used_at={token['last_used_at']}"
        )
    return 0


async def create_token(conn: asyncpg.Connection, email: str, name: str) -> int:
    row = await fetch_user(conn, email)
    if row is None:
        print(f"ERROR: no user found with email={email!r}", file=sys.stderr)
        return 1
    uid, email_db, _is_active = row
    count = await conn.fetchval(
        "SELECT COUNT(*) FROM user_api_tokens WHERE user_id = $1 AND revoked_at IS NULL",
        uid,
    )
    if int(count or 0) >= MAX_ACTIVE:
        print(
            f"ERROR: {email_db} already has {MAX_ACTIVE} active tokens",
            file=sys.stderr,
        )
        return 1
    new_token = secrets.token_hex(32)
    token_id = str(uuid.uuid4())
    display_name = (name or "").strip() or "Untitled token"
    display_name = display_name[:64]
    digest = _hash(new_token)
    await conn.execute(
        "INSERT INTO user_api_tokens "
        "(id, user_id, name, token_hash, fingerprint, issued_at, created_at) "
        "VALUES ($1, $2, $3, $4, $5, NOW(), NOW())",
        token_id,
        uid,
        display_name,
        digest,
        digest[:12],
    )
    print(f"user_id={uid}")
    print(f"email={email_db}")
    print(f"token_id={token_id}")
    print(f"name={display_name}")
    print(f"fingerprint={digest[:12]}")
    print(f"api_token={new_token}")
    return 0


async def revoke_token(conn: asyncpg.Connection, email: str, token_id: str) -> int:
    row = await fetch_user(conn, email)
    if row is None:
        print(f"ERROR: no user found with email={email!r}", file=sys.stderr)
        return 1
    uid, email_db, _is_active = row
    existing = await conn.fetchrow(
        "SELECT id, token_hash, revoked_at FROM user_api_tokens WHERE id = $1 AND user_id = $2",
        token_id,
        uid,
    )
    if existing is None:
        print(
            f"ERROR: token {token_id} not found for {email_db}",
            file=sys.stderr,
        )
        return 1
    if existing["revoked_at"] is None:
        await conn.execute(
            "UPDATE user_api_tokens SET revoked_at = NOW() "
            "WHERE id = $1 AND user_id = $2 AND revoked_at IS NULL",
            token_id,
            uid,
        )
    leftover = await conn.fetchrow("SELECT api_token FROM users WHERE id = $1", uid)
    raw_legacy = leftover["api_token"] if leftover is not None else None
    if raw_legacy and _hash(raw_legacy) == existing["token_hash"]:
        await conn.execute(
            "UPDATE users SET api_token = NULL, api_token_issued_at = NULL WHERE id = $1",
            uid,
        )
    print(f"REVOKED: token_id={token_id} for {email_db} (user_id={uid})")
    return 0


async def _main_async() -> None:
    parser = argparse.ArgumentParser(
        description="List, create, or revoke a user's personal API tokens.",
    )
    parser.add_argument(
        "--email",
        required=True,
        help="The user's email address. Required for every operation.",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--create",
        action="store_true",
        help="Mint an additional token and print the raw value once.",
    )
    group.add_argument(
        "--rotate",
        action="store_true",
        help="Deprecated alias for --create. Does not revoke existing tokens.",
    )
    group.add_argument(
        "--revoke",
        action="store_true",
        help="Revoke one token. Requires --token-id.",
    )
    parser.add_argument(
        "--name",
        default="",
        help="Optional label used with --create.",
    )
    parser.add_argument(
        "--token-id",
        default="",
        help="Token id to revoke (from the default list output).",
    )
    args = parser.parse_args()

    if args.revoke and not args.token_id:
        print("ERROR: --revoke requires --token-id", file=sys.stderr)
        sys.exit(2)

    try:
        conn = await get_connection()
    except Exception as exc:  # noqa: BLE001 — surfaced to operator
        print(f"ERROR: cannot connect to Postgres: {exc}", file=sys.stderr)
        sys.exit(1)

    try:
        if args.create or args.rotate:
            rc = await create_token(conn, args.email, args.name)
        elif args.revoke:
            rc = await revoke_token(conn, args.email, args.token_id)
        else:
            rc = await list_tokens(conn, args.email)
    finally:
        await conn.close()

    sys.exit(rc)


def main() -> None:
    asyncio.run(_main_async())


if __name__ == "__main__":
    main()
