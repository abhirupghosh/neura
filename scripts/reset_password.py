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

Reads connection info from DATABASE_URL or POSTGRES_HOST/PORT/USER/
PASSWORD/DATABASE.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import uuid
from urllib.parse import parse_qs, urlparse, urlunparse

import asyncpg
import bcrypt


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


async def _connect() -> asyncpg.Connection:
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


def _bcrypt_hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=10)).decode()


async def reset_better_auth(conn: asyncpg.Connection, email: str, password: str) -> None:
    pw_hash = _bcrypt_hash(password)
    async with conn.transaction():
        row = await conn.fetchrow('SELECT id, name FROM "user" WHERE email = $1', email)
        if row is None:
            user_id = str(uuid.uuid4())
            name = email.split("@", 1)[0]
            await conn.execute(
                'INSERT INTO "user" (id, email, name, "emailVerified", role, "isActive") '
                "VALUES ($1, $2, $3, true, 'admin', true)",
                user_id,
                email,
                name,
            )
            print(f"  CREATE user (id={user_id}, email={email})")
        else:
            user_id = row["id"]
            print(f"  FOUND user (id={user_id})")

        account_row = await conn.fetchrow(
            'SELECT id FROM account WHERE "userId" = $1 AND "providerId" = \'credential\'',
            user_id,
        )
        if account_row is None:
            await conn.execute(
                'INSERT INTO account (id, "userId", "accountId", "providerId", password) '
                "VALUES ($1, $2, $3, 'credential', $4)",
                str(uuid.uuid4()),
                user_id,
                email,
                pw_hash,
            )
            print("  CREATE account (providerId=credential)")
        else:
            await conn.execute(
                'UPDATE account SET password = $1, "updatedAt" = NOW() WHERE id = $2',
                pw_hash,
                account_row["id"],
            )
            print("  UPDATE account.password")


async def reset_legacy(conn: asyncpg.Connection, email: str, password: str) -> None:
    pw_hash = _bcrypt_hash(password)
    status = await conn.execute(
        "UPDATE users SET password_hash = $1 WHERE email = $2",
        pw_hash,
        email,
    )
    updated = int(status.split()[-1])
    if updated == 0:
        print(f"  WARN: no row in legacy `users` table for {email}")
    else:
        print("  UPDATE users.password_hash")


async def _main_async() -> None:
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
        conn = await _connect()
    except Exception as exc:
        print(f"ERROR: cannot connect to Postgres: {exc}", file=sys.stderr)
        sys.exit(1)

    try:
        print(f"Resetting Better Auth credential for {args.email}...")
        await reset_better_auth(conn, args.email, args.password)
        if args.legacy:
            print(f"Resetting legacy users.password_hash for {args.email}...")
            await reset_legacy(conn, args.email, args.password)
        print("Done. You can now sign in at /login → 'Sign in with password'.")
    finally:
        await conn.close()


def main() -> None:
    asyncio.run(_main_async())


if __name__ == "__main__":
    main()
