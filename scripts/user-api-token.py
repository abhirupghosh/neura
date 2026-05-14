#!/usr/bin/env python3
"""Print, rotate, or revoke a user's API token by email.

Operator-driven token management for users in the ``users`` table —
the same tokens that authenticate against ``/api/*`` (via
``api_auth_dependency``) and ``/mcp/design-system`` (via the MCP
server's bearer middleware). Reuses the connection pattern in
``scripts/seed_users.py`` (``DATABASE_URL`` or ``MYSQL_*`` env vars).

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
import os
import secrets
import sys
from urllib.parse import urlparse

import pymysql


def get_connection() -> pymysql.connections.Connection:
    """Connect to MySQL using ``DATABASE_URL`` / ``MYSQL_*`` env vars."""
    url = os.environ.get("DATABASE_URL") or os.environ.get("MYSQL_URL") or ""
    if url:
        parsed = urlparse(url)
        return pymysql.connect(
            host=parsed.hostname or "localhost",
            port=parsed.port or 3306,
            user=parsed.username or "root",
            password=parsed.password or "",
            database=parsed.path.lstrip("/") or "neura",
        )
    return pymysql.connect(
        host=os.environ.get("MYSQL_HOST", "localhost"),
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=os.environ.get("MYSQL_USER", "root"),
        password=os.environ.get("MYSQL_PASSWORD", ""),
        database=os.environ.get("MYSQL_DATABASE", "neura"),
    )


def fetch_user(
    conn: pymysql.connections.Connection,
    email: str,
) -> tuple[str, str, bool, str | None] | None:
    """Return ``(id, email, is_active, api_token)`` or ``None`` if missing."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, email, is_active, api_token FROM users WHERE email = %s",
            (email,),
        )
        row = cur.fetchone()
        return row  # type: ignore[return-value]


def show_token(conn: pymysql.connections.Connection, email: str) -> int:
    row = fetch_user(conn, email)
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


def rotate_token(conn: pymysql.connections.Connection, email: str) -> int:
    row = fetch_user(conn, email)
    if row is None:
        print(f"ERROR: no user found with email={email!r}", file=sys.stderr)
        return 1
    uid, email_db, _is_active, _old = row
    # 64-char hex token (256 bits), matches User.generate_api_token().
    new_token = secrets.token_hex(32)
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE users SET api_token = %s, updated_at = CURRENT_TIMESTAMP WHERE id = %s",
            (new_token, uid),
        )
    conn.commit()
    print(
        f"WARNING: every existing MCP / API consumer using {email_db}'s previous "
        f"token will get 401 until they pick up the new value.",
        file=sys.stderr,
    )
    print(f"user_id={uid}")
    print(f"email={email_db}")
    print(f"api_token={new_token}")
    return 0


def revoke_token(conn: pymysql.connections.Connection, email: str) -> int:
    row = fetch_user(conn, email)
    if row is None:
        print(f"ERROR: no user found with email={email!r}", file=sys.stderr)
        return 1
    uid, email_db, _is_active, _old = row
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE users SET api_token = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = %s",
            (uid,),
        )
    conn.commit()
    print(f"REVOKED: api_token cleared for {email_db} (user_id={uid})")
    return 0


def main() -> None:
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
        conn = get_connection()
    except Exception as exc:  # noqa: BLE001 — surfaced to operator
        print(f"ERROR: cannot connect to MySQL: {exc}", file=sys.stderr)
        sys.exit(1)

    try:
        if args.rotate:
            rc = rotate_token(conn, args.email)
        elif args.revoke:
            rc = revoke_token(conn, args.email)
        else:
            rc = show_token(conn, args.email)
    finally:
        conn.close()

    sys.exit(rc)


if __name__ == "__main__":
    main()
