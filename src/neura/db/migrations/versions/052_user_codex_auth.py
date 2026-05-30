"""Add the per-user Codex credential store (project 015, P2 / NEURA-639).

Revision ID: 052
Revises: 051
Create Date: 2026-05-30

P2 (runtime matrix + per-user credentials) of project 015 (Background
Coding Harness). Per the project spec
``docs/projects/015-background-coding-harness/spec.md`` §Per-user Codex
credentials and ADR-0022 §8, this migration ships ``user_codex_auth`` —
one row per Neura user holding their ChatGPT-account Codex auth so that a
background coding session runs on the *actor's* own subscription/quota
(dissolving the shared-account quota wall surfaced in P0) and attributes
PRs to them.

Column semantics:

* ``user_id`` — PK and FK to ``users.id`` (``VARCHAR(36)``, migration
  004), ``ON DELETE CASCADE``. Unlike ``code_sessions.actor_user_id``
  (which holds an *external* trigger identity and has no FK), this table
  keys on a genuine Neura user — the employee who ran ``neura codex
  connect``.
* ``auth_json_encrypted`` — the full ``~/.codex/auth.json`` blob,
  JSON-serialized then encrypted at rest with the Fernet key in
  ``CODEX_TOKEN_ENCRYPTION_KEY`` (Infisical-held). Ciphertext only — the
  plaintext tokens are never stored or logged. (Spec names AES-256-GCM;
  we reuse the codebase-wide Fernet helper at ``neura.codex.crypto`` —
  authenticated AES — for consistency with the other per-credential
  stores and the boot-time key validation already wired in
  ``bootstrap.py``.)
* ``account_id`` — the ChatGPT ``tokens.account_id`` (a UUID), stored in
  plaintext purely for ``neura codex status`` display + audit; it is not
  a secret.
* ``last_refresh`` — mirrors the auth.json ``last_refresh`` timestamp so
  the refresh-cadence seam (P0 finding) is observable without decrypting.
* ``revoked_at`` — soft-revocation marker. ``neura codex disconnect``
  stamps it; the dispatch path treats a revoked row as "no credentials"
  (falls back to the shared path) rather than deleting history.

Postgres-only — guarded by ``_is_postgres()``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "052"
down_revision = "051"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_table(
        "user_codex_auth",
        sa.Column("user_id", sa.String(36), primary_key=True),
        sa.Column("auth_json_encrypted", sa.Text(), nullable=False),
        sa.Column("account_id", sa.Text(), nullable=True),
        sa.Column("last_refresh", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_user_codex_auth_user",
        "user_codex_auth",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_constraint(
        "fk_user_codex_auth_user",
        "user_codex_auth",
        type_="foreignkey",
    )
    op.drop_table("user_codex_auth")
