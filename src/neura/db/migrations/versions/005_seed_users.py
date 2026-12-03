"""Seed the bootstrap admin user.

Revision ID: 005
Revises: 004
Create Date: 2026-03-04

Creates one admin from NEURA_BOOTSTRAP_ADMIN_EMAIL and NEURA_BOOTSTRAP_ADMIN_PASSWORD
when both are set; otherwise seeds nothing. There are no default credentials.
"""

from __future__ import annotations

import os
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


# Fixed UUID so downgrade only removes the row this migration inserted.
_ADMIN_ID = "a0000000-0000-0000-0000-000000000001"


def _bootstrap_users() -> list[dict[str, str | None]]:
    email = os.environ.get("NEURA_BOOTSTRAP_ADMIN_EMAIL", "").strip()
    password = os.environ.get("NEURA_BOOTSTRAP_ADMIN_PASSWORD", "")
    if not email or not password:
        return []
    return [
        {
            "id": _ADMIN_ID,
            "email": email,
            "name": "Admin",
            "password": password,
            "role": "admin",
            "agent_slot": None,
        }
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
    for u in _bootstrap_users():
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
    conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": _ADMIN_ID})
