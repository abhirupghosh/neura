#!/usr/bin/env python3
"""Seed or reset default users in the database.

Usage:
    uv run python scripts/seed_users.py              # Insert if missing
    uv run python scripts/seed_users.py --reset      # Delete and re-insert
    uv run python scripts/seed_users.py --list       # Show existing users

Requires DATABASE_URL or MYSQL_* env vars to be set.
"""

from __future__ import annotations

import argparse
import secrets
import sys
import uuid

import bcrypt
import pymysql

# Default users to seed
SEED_USERS = [
    {
        "email": "abhirup.ghosh@abhirupghosh.com",
        "name": "Abhirup Ghosh",
        "password": "***REMOVED***",
        "role": "admin",
        "agent_slot": None,
    },
    {
        "email": "test@abhirupghosh.com",
        "name": "Test User",
        "password": "***REMOVED***",
        "role": "admin",
        "agent_slot": None,
    },
    {
        "email": "agent@abhirupghosh.com",
        "name": "Neura Agent",
        "password": "***REMOVED***",
        "role": "agent",
        "agent_slot": "default",
    },
]


def get_connection() -> pymysql.Connection:
    """Connect to MySQL using env vars (same precedence as neura.config)."""
    import os
    from urllib.parse import urlparse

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


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def seed(conn: pymysql.Connection, *, reset: bool = False) -> None:
    with conn.cursor() as cur:
        for user in SEED_USERS:
            if reset:
                cur.execute("DELETE FROM users WHERE email = %s", (user["email"],))

            # Check if user exists
            cur.execute("SELECT id FROM users WHERE email = %s", (user["email"],))
            if cur.fetchone():
                print(f"  SKIP {user['email']} (already exists)")
                continue

            uid = str(uuid.uuid4())
            token = secrets.token_hex(32)
            pw_hash = hash_password(user["password"])
            cur.execute(
                "INSERT INTO users "
                "(id, email, name, password_hash, api_token, role, agent_slot, is_active) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, 1)",
                (
                    uid,
                    user["email"],
                    user["name"],
                    pw_hash,
                    token,
                    user["role"],
                    user["agent_slot"],
                ),
            )
            print(f"  CREATE {user['email']} (role={user['role']}, id={uid})")

    conn.commit()


def list_users(conn: pymysql.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute("SELECT id, email, name, role, agent_slot, is_active FROM users ORDER BY email")
        rows = cur.fetchall()
        if not rows:
            print("  No users found.")
            return
        for row in rows:
            active = "active" if row[5] else "inactive"
            slot = f", slot={row[4]}" if row[4] else ""
            print(f"  {row[1]} ({row[2]}) — role={row[3]}, {active}{slot}, id={row[0]}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed default users")
    parser.add_argument("--reset", action="store_true", help="Delete and re-create seed users")
    parser.add_argument("--list", action="store_true", help="List existing users")
    args = parser.parse_args()

    try:
        conn = get_connection()
    except Exception as e:
        print(f"ERROR: Cannot connect to MySQL: {e}", file=sys.stderr)
        sys.exit(1)

    try:
        if args.list:
            print("Users:")
            list_users(conn)
        else:
            action = "Resetting" if args.reset else "Seeding"
            print(f"{action} users...")
            seed(conn, reset=args.reset)
            print("Done.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
