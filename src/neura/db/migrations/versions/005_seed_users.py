"""Seed initial users (admin, test, agent).

Revision ID: 005
Revises: 004
Create Date: 2026-03-04

Uses bcrypt hashes generated at migration-creation time.
Passwords are documented in CLAUDE.md for agent self-service.
"""

from __future__ import annotations

import secrets

import bcrypt
from alembic import op

revision = "005"
down_revision = "004"
branch_labels = None
depends_on = None


def _hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def _token() -> str:
    return secrets.token_hex(32)


# Fixed UUIDs ensure consistent IDs across environments (dev, staging, prod).
# Downgrade deletes by ID so it only removes rows this migration actually inserted.
_USERS = [
    {
        "id": "a0000000-0000-0000-0000-000000000001",
        "email": "abhirup.ghosh@abhirupghosh.com",
        "name": "Abhirup Ghosh",
        "password": "***REMOVED***",
        "role": "admin",
        "agent_slot": None,
    },
    {
        "id": "a0000000-0000-0000-0000-000000000002",
        "email": "test@abhirupghosh.com",
        "name": "Test User",
        "password": "***REMOVED***",
        "role": "admin",
        "agent_slot": None,
    },
    {
        "id": "a0000000-0000-0000-0000-000000000003",
        "email": "agent@abhirupghosh.com",
        "name": "Neura Agent",
        "password": "***REMOVED***",
        "role": "agent",
        "agent_slot": "default",
    },
]


def upgrade() -> None:
    from sqlalchemy import text

    conn = op.get_bind()
    is_postgres = conn.dialect.name == "postgresql"
    # MySQL: ``INSERT IGNORE`` swallows duplicate-key errors silently.
    # Postgres: ``INSERT ... ON CONFLICT DO NOTHING`` is the equivalent.
    # Boolean ``is_active`` literal also differs (TINYINT(1)=1 vs BOOLEAN=true).
    if is_postgres:
        sql = (
            "INSERT INTO users "
            "(id, email, name, password_hash, api_token, role, agent_slot, is_active) "
            "VALUES (:id, :email, :name, :password_hash, :api_token, :role, :agent_slot, true) "
            "ON CONFLICT (id) DO NOTHING"
        )
    else:
        sql = (
            "INSERT IGNORE INTO users "
            "(id, email, name, password_hash, api_token, role, agent_slot, is_active) "
            "VALUES (:id, :email, :name, :password_hash, :api_token, :role, :agent_slot, 1)"
        )
    for u in _USERS:
        conn.execute(
            text(sql),
            {
                "id": u["id"],
                "email": u["email"],
                "name": u["name"],
                "password_hash": _hash(u["password"]),
                "api_token": _token(),
                "role": u["role"],
                "agent_slot": u["agent_slot"],
            },
        )


def downgrade() -> None:
    from sqlalchemy import text

    conn = op.get_bind()
    for u in _USERS:
        conn.execute(
            text("DELETE FROM users WHERE id = :id"),
            {"id": u["id"]},
        )
