#!/usr/bin/env python3
"""Reset (or set) a user's email/password credential for Better Auth.

Neura's auth lives in two places:
  1. The legacy ``users`` table — holds an API token + a bcrypt password_hash
     used by FastAPI's bearer-token endpoints.
  2. Better Auth's ``user`` + ``account`` tables — holds the credentials the
     web UI's "Sign in with password" flow actually verifies.

Setting a password via the web UI requires updating ``account.password`` for
the ``providerId='credential'`` row tied to that user. This script:

  - Looks up (or creates) the Better Auth ``user`` row by email.
  - Upserts the matching ``account`` row with a fresh bcrypt hash that is
    cost-10 to match the ``bcryptjs`` settings in ``auth-server/src/auth.ts``.
  - Optionally also updates the legacy ``users.password_hash`` so both auth
    paths agree.

Usage:
    uv run python scripts/reset_password.py <email> <new-password>
    uv run python scripts/reset_password.py <email> <new-password> --legacy

Reads connection info from DATABASE_URL/MYSQL_URL or MYSQL_HOST/PORT/USER/
PASSWORD/DATABASE — same precedence as ``neura.config``.
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from urllib.parse import urlparse

import bcrypt
import pymysql


def _connect() -> pymysql.Connection:
    url = os.environ.get("DATABASE_URL") or os.environ.get("MYSQL_URL") or ""
    if url:
        if url.startswith("mysql+pymysql://"):
            url = "mysql://" + url[len("mysql+pymysql://") :]
        elif url.startswith("mysql+aiomysql://"):
            url = "mysql://" + url[len("mysql+aiomysql://") :]
        parsed = urlparse(url)
        return pymysql.connect(
            host=parsed.hostname or "localhost",
            port=parsed.port or 3306,
            user=parsed.username or "root",
            password=parsed.password or "",
            database=(parsed.path or "/neura").lstrip("/") or "neura",
        )
    return pymysql.connect(
        host=os.environ.get("MYSQL_HOST", "localhost"),
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=os.environ.get("MYSQL_USER", "neura"),
        password=os.environ.get("MYSQL_PASSWORD", ""),
        database=os.environ.get("MYSQL_DATABASE", "neura"),
    )


def _bcrypt_hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=10)).decode()


def reset_better_auth(conn: pymysql.Connection, email: str, password: str) -> None:
    pw_hash = _bcrypt_hash(password)
    with conn.cursor() as cur:
        cur.execute("SELECT id, name FROM user WHERE email = %s", (email,))
        row = cur.fetchone()
        if row is None:
            user_id = str(uuid.uuid4())
            name = email.split("@", 1)[0]
            cur.execute(
                "INSERT INTO user (id, email, name, emailVerified, role, isActive) "
                "VALUES (%s, %s, %s, 1, 'admin', 1)",
                (user_id, email, name),
            )
            print(f"  CREATE user (id={user_id}, email={email})")
        else:
            user_id = row[0]
            print(f"  FOUND user (id={user_id})")

        cur.execute(
            "SELECT id FROM account WHERE userId = %s AND providerId = 'credential'",
            (user_id,),
        )
        account_row = cur.fetchone()
        if account_row is None:
            cur.execute(
                "INSERT INTO account (id, userId, accountId, providerId, password) "
                "VALUES (%s, %s, %s, 'credential', %s)",
                (str(uuid.uuid4()), user_id, email, pw_hash),
            )
            print("  CREATE account (providerId=credential)")
        else:
            cur.execute(
                "UPDATE account SET password = %s, updatedAt = NOW() WHERE id = %s",
                (pw_hash, account_row[0]),
            )
            print("  UPDATE account.password")
    conn.commit()


def reset_legacy(conn: pymysql.Connection, email: str, password: str) -> None:
    pw_hash = _bcrypt_hash(password)
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE users SET password_hash = %s WHERE email = %s",
            (pw_hash, email),
        )
        if cur.rowcount == 0:
            print(f"  WARN: no row in legacy `users` table for {email}")
        else:
            print("  UPDATE users.password_hash")
    conn.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description="Reset a user's password.")
    parser.add_argument("email", help="Account email (must exist or will be created)")
    parser.add_argument("password", help="New password")
    parser.add_argument(
        "--legacy",
        action="store_true",
        help="Also update legacy users.password_hash (for FastAPI bearer auth)",
    )
    args = parser.parse_args()

    if "@" not in args.email:
        print("ERROR: invalid email", file=sys.stderr)
        sys.exit(2)

    try:
        conn = _connect()
    except Exception as exc:
        print(f"ERROR: cannot connect to MySQL: {exc}", file=sys.stderr)
        sys.exit(1)

    try:
        print(f"Resetting Better Auth credential for {args.email}...")
        reset_better_auth(conn, args.email, args.password)
        if args.legacy:
            print(f"Resetting legacy users.password_hash for {args.email}...")
            reset_legacy(conn, args.email, args.password)
        print("Done. You can now sign in at /login → 'Sign in with password'.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
