#!/usr/bin/env python3
"""Seed an agent environment with a test user and credentials.

Usage:
    MYSQL_DATABASE=neura__agent_1 uv run python scripts/seed-agent-user.py \
        --slot agent-1 \
        --password <generated>

Outputs JSON with the created user details (consumed by agent-env.sh).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from neura.config import get_settings
from neura.db.connection import DatabasePool
from neura.db.models.user import User


async def seed(slot: str, password: str) -> dict:
    """Create agent and admin users for the given slot."""
    settings = get_settings()
    pool = DatabasePool(
        host=settings.MYSQL_HOST,
        port=settings.MYSQL_PORT,
        user=settings.MYSQL_USER,
        password=settings.MYSQL_PASSWORD,
        db=settings.MYSQL_DATABASE,
    )
    await pool.connect()

    try:
        # Agent user
        user_id = User.generate_id()
        api_token = User.generate_api_token()
        email = f"{slot}@neura.local"
        name = f"Agent {slot}"
        password_hash = User.hash_password(password)

        await pool.execute(
            "INSERT INTO users "
            "(id, email, name, password_hash, api_token, role, agent_slot, is_active) "
            "VALUES (%s, %s, %s, %s, %s, 'agent', %s, TRUE) "
            "ON DUPLICATE KEY UPDATE "
            "password_hash = VALUES(password_hash), "
            "api_token = VALUES(api_token), "
            "is_active = TRUE",
            (user_id, email, name, password_hash, api_token, slot),
        )

        # Admin user
        admin_id = User.generate_id()
        admin_token = User.generate_api_token()
        admin_email = f"admin-{slot}@neura.local"
        admin_password_hash = User.hash_password(f"admin-{password}")

        await pool.execute(
            "INSERT INTO users "
            "(id, email, name, password_hash, api_token, role, agent_slot, is_active) "
            "VALUES (%s, %s, %s, %s, %s, 'admin', %s, TRUE) "
            "ON DUPLICATE KEY UPDATE "
            "password_hash = VALUES(password_hash), "
            "api_token = VALUES(api_token), "
            "is_active = TRUE",
            (admin_id, admin_email, f"Admin {slot}", admin_password_hash, admin_token, slot),
        )

        # Re-read rows to get actual IDs (upsert may keep the original ID)
        agent_rows = await pool.execute(
            "SELECT id, api_token FROM users WHERE email = %s", (email,)
        )
        admin_rows = await pool.execute(
            "SELECT id, api_token FROM users WHERE email = %s", (admin_email,)
        )

        return {
            "agent_user": {
                "id": agent_rows[0]["id"] if agent_rows else user_id,
                "email": email,
                "name": name,
                "api_token": agent_rows[0]["api_token"] if agent_rows else api_token,
                "role": "agent",
            },
            "admin_user": {
                "id": admin_rows[0]["id"] if admin_rows else admin_id,
                "email": admin_email,
                "name": f"Admin {slot}",
                "api_token": admin_rows[0]["api_token"] if admin_rows else admin_token,
                "role": "admin",
            },
        }
    finally:
        await pool.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed an agent environment with test users")
    parser.add_argument("--slot", required=True, help="Agent slot ID")
    parser.add_argument("--password", required=True, help="Password for agent user")
    args = parser.parse_args()

    result = asyncio.run(seed(args.slot, args.password))

    json.dump(result, sys.stdout, indent=2)
    print()  # trailing newline


if __name__ == "__main__":
    main()
