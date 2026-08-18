"""File-access facts, repo_source, and extra tool taxonomy.

Revision ID: 009
Revises: 008

* ``telemetry_sessions.repo_source`` records how owner/name were
  resolved (``git_remote`` beats ``cwd_heuristic``). Later remotes can
  upgrade a first-write heuristic without rewriting events.
* ``telemetry_fact_file_access`` is append-only, one row per
  (event, path, access). Recomputable from ``telemetry_events.payload``.
* Taxonomy seed for Grok + Codex ``apply_patch`` / ``exec``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "009"
down_revision = "008"
branch_labels = None
depends_on = None

_TOOLS = ("claude", "codex", "grok", "cursor", "devin")
_ACCESS = ("read", "edit", "write", "search", "patch")
_REPO_SOURCES = ("git_remote", "cwd_heuristic", "mcp")

_TAXONOMY: tuple[tuple[str, str, str, str], ...] = (
    ("codex", "apply_patch", "file_edit", "filesystem"),
    ("codex", "exec", "shell", "shell"),
    ("codex", "shell", "shell", "shell"),
    ("grok", "read_file", "file_read", "filesystem"),
    ("grok", "grep", "search", "search"),
    ("grok", "run_terminal_command", "shell", "shell"),
    ("grok", "search_tool", "search", "search"),
    ("grok", "spawn_subagent", "subagent_spawn", "agent"),
    ("claude", "MultiEdit", "file_edit", "filesystem"),
    ("claude", "Grep", "search", "search"),
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.add_column("telemetry_sessions", sa.Column("repo_source", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_telemetry_sessions_repo_source",
        "telemetry_sessions",
        f"repo_source IS NULL OR {_in_list('repo_source', _REPO_SOURCES)}",
    )

    op.create_table(
        "telemetry_fact_file_access",
        sa.Column(
            "access_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("source_event_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("repo_owner", sa.Text(), nullable=True),
        sa.Column("repo_name", sa.Text(), nullable=True),
        sa.Column("path_rel", sa.Text(), nullable=False),
        sa.Column("path_abs", sa.Text(), nullable=True),
        sa.Column("access", sa.Text(), nullable=False),
        sa.Column("via", sa.Text(), nullable=False),
        sa.Column("lines_added", sa.Integer(), nullable=True),
        sa.Column("lines_removed", sa.Integer(), nullable=True),
        sa.CheckConstraint(_in_list("provider", _TOOLS), name="ck_file_access_provider"),
        sa.CheckConstraint(_in_list("access", _ACCESS), name="ck_file_access_kind"),
        sa.PrimaryKeyConstraint("access_id", "occurred_at", name="pk_telemetry_fact_file_access"),
        sa.UniqueConstraint(
            "source_event_id",
            "occurred_at",
            "path_rel",
            "access",
            name="uq_telemetry_fact_file_access",
        ),
    )
    op.create_foreign_key(
        "fk_file_access_session",
        "telemetry_fact_file_access",
        "telemetry_sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_file_access_source",
        "telemetry_fact_file_access",
        "telemetry_events",
        ["source_event_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.execute(
        "SELECT create_hypertable("
        "'telemetry_fact_file_access', 'occurred_at', "
        "chunk_time_interval => INTERVAL '7 days', "
        "if_not_exists => TRUE, "
        "migrate_data => TRUE"
        ")"
    )
    op.create_index(
        "ix_file_access_repo_path_time",
        "telemetry_fact_file_access",
        ["repo_owner", "repo_name", "path_rel", sa.text("occurred_at DESC")],
    )
    op.create_index(
        "ix_file_access_session_time",
        "telemetry_fact_file_access",
        ["session_id", sa.text("occurred_at DESC")],
    )

    for provider, raw, canonical, category in _TAXONOMY:
        op.execute(
            sa.text(
                "INSERT INTO tool_taxonomy "
                "(provider, tool_name_raw, tool_name_canonical, category) "
                "VALUES (:p, :r, :c, :cat) "
                "ON CONFLICT (provider, tool_name_raw) DO NOTHING"
            ).bindparams(p=provider, r=raw, c=canonical, cat=category)
        )


def downgrade() -> None:
    if not _is_postgres():
        return
    op.drop_table("telemetry_fact_file_access")
    op.drop_constraint("ck_telemetry_sessions_repo_source", "telemetry_sessions", type_="check")
    op.drop_column("telemetry_sessions", "repo_source")
