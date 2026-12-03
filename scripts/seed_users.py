#!/usr/bin/env python3
"""Seed or reset default users in the database.

Usage:
    uv run python scripts/seed_users.py              # Insert if missing
    uv run python scripts/seed_users.py --reset      # Delete and re-insert
    uv run python scripts/seed_users.py --list       # Show existing users

Requires DATABASE_URL or POSTGRES_* env vars, plus NEURA_BOOTSTRAP_ADMIN_EMAIL and
NEURA_BOOTSTRAP_ADMIN_PASSWORD for the admin account to create.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import sys
import uuid
from urllib.parse import parse_qs, urlparse, urlunparse

import asyncpg
import bcrypt


def seed_users() -> list[dict[str, str | None]]:
    """The bootstrap admin from the environment; there are no default credentials."""
    email = os.environ.get("NEURA_BOOTSTRAP_ADMIN_EMAIL", "").strip()
    password = os.environ.get("NEURA_BOOTSTRAP_ADMIN_PASSWORD", "")
    if not email or not password:
        sys.exit("Set NEURA_BOOTSTRAP_ADMIN_EMAIL and NEURA_BOOTSTRAP_ADMIN_PASSWORD.")
    return [
        {"email": email, "name": "Admin", "password": password, "role": "admin", "agent_slot": None}
    ]


def _normalize_asyncpg_dsn(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.scheme.startswith("postgres"):
        raise ValueError("DATABASE_URL must use a Postgres URL scheme")
    scheme = "postgresql"
    if parsed.scheme == "postgres":
        scheme = "postgres"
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
    """Connect to Postgres using env vars (same precedence as neura.config)."""
    url = os.environ.get("DATABASE_URL") or ""
    if url:
        return await asyncpg.connect(
            dsn=_normalize_asyncpg_dsn(url),
            ssl=_resolve_ssl(url),
        )
    return await asyncpg.connect(
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        user=os.environ.get("POSTGRES_USER", "neura"),
        password=os.environ.get("POSTGRES_PASSWORD", ""),
        database=os.environ.get("POSTGRES_DATABASE", "neura"),
        ssl=_resolve_ssl(
            "postgresql://"
            f"{os.environ.get('POSTGRES_HOST', 'localhost')}:"
            f"{os.environ.get('POSTGRES_PORT', '5432')}/"
            f"{os.environ.get('POSTGRES_DATABASE', 'neura')}"
        ),
    )


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


async def seed(conn: asyncpg.Connection, *, reset: bool = False) -> None:
    async with conn.transaction():
        for user in seed_users():
            if reset:
                await conn.execute("DELETE FROM users WHERE email = $1", user["email"])

            existing = await conn.fetchval("SELECT id FROM users WHERE email = $1", user["email"])
            if existing:
                print(f"  SKIP {user['email']} (already exists)")
                continue

            uid = str(uuid.uuid4())
            token = secrets.token_hex(32)
            pw_hash = hash_password(user["password"])
            await conn.execute(
                "INSERT INTO users "
                "(id, email, name, password_hash, api_token, role, agent_slot, is_active) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, true)",
                uid,
                user["email"],
                user["name"],
                pw_hash,
                token,
                user["role"],
                user["agent_slot"],
            )
            print(f"  CREATE {user['email']} (role={user['role']}, id={uid})")


async def list_users(conn: asyncpg.Connection) -> None:
    rows = await conn.fetch(
        "SELECT id, email, name, role, agent_slot, is_active FROM users ORDER BY email"
    )
    if not rows:
        print("  No users found.")
        return
    for row in rows:
        active = "active" if row["is_active"] else "inactive"
        slot = f", slot={row['agent_slot']}" if row["agent_slot"] else ""
        print(
            f"  {row['email']} ({row['name']}) - role={row['role']}, {active}{slot}, id={row['id']}"
        )


async def _main_async() -> None:
    parser = argparse.ArgumentParser(description="Seed default users")
    parser.add_argument("--reset", action="store_true", help="Delete and re-create seed users")
    parser.add_argument("--list", action="store_true", help="List existing users")
    args = parser.parse_args()

    try:
        conn = await get_connection()
    except Exception as e:
        print(f"ERROR: Cannot connect to Postgres: {e}", file=sys.stderr)
        sys.exit(1)

    try:
        if args.list:
            print("Users:")
            await list_users(conn)
        else:
            action = "Resetting" if args.reset else "Seeding"
            print(f"{action} users...")
            await seed(conn, reset=args.reset)
            print("Done.")
    finally:
        await conn.close()


def main() -> None:
    asyncio.run(_main_async())


if __name__ == "__main__":
    main()
