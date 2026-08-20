"""Knowledge-touch hypertable, file-access view, session_repos (P2 / #351).

Revision ID: 011
Revises: 010

* ``telemetry_fact_knowledge_touch`` is the append-only file graph
  (open ``kind``, first value ``file``). Unique on
  ``(source_event_id, occurred_at, namespace, locator, action)``.
* ``009`` ``telemetry_fact_file_access`` is copied, dropped, and
  recreated as ``WHERE kind='file'`` view so hotspot queries keep
  working.
* ``telemetry_session_repos`` records launch primary + extra repos.
  Scalar session ``repo_*`` stays first-wins / launch cwd.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "011"
down_revision = "010"
branch_labels = None
depends_on = None

_TOOLS = ("claude", "codex", "grok", "cursor", "devin")
_ACTIONS = ("read", "edit", "write", "search", "patch", "create", "delete", "rename")
_ROLES = ("primary", "extra")
_REPO_SOURCES = ("git_remote", "cwd_heuristic", "mcp", "path_prefix")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_table(
        "telemetry_fact_knowledge_touch",
        sa.Column(
            "touch_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("source_event_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False, server_default=sa.text("'file'")),
        sa.Column("namespace", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("locator", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=True),
        sa.Column("via", sa.Text(), nullable=False),
        sa.Column("from_locator", sa.Text(), nullable=True),
        sa.Column("extras", postgresql.JSONB(), nullable=True),
        sa.CheckConstraint(_in_list("provider", _TOOLS), name="ck_knowledge_touch_provider"),
        sa.CheckConstraint(_in_list("action", _ACTIONS), name="ck_knowledge_touch_action"),
        sa.PrimaryKeyConstraint(
            "touch_id", "occurred_at", name="pk_telemetry_fact_knowledge_touch"
        ),
        sa.UniqueConstraint(
            "source_event_id",
            "occurred_at",
            "namespace",
            "locator",
            "action",
            name="uq_telemetry_fact_knowledge_touch",
        ),
    )
    op.create_foreign_key(
        "fk_knowledge_touch_session",
        "telemetry_fact_knowledge_touch",
        "telemetry_sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_knowledge_touch_source",
        "telemetry_fact_knowledge_touch",
        "telemetry_events",
        ["source_event_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.execute(
        "SELECT create_hypertable("
        "'telemetry_fact_knowledge_touch', 'occurred_at', "
        "chunk_time_interval => INTERVAL '7 days', "
        "if_not_exists => TRUE, "
        "migrate_data => TRUE"
        ")"
    )
    op.create_index(
        "ix_knowledge_touch_ns_locator_time",
        "telemetry_fact_knowledge_touch",
        ["namespace", "locator", sa.text("occurred_at DESC")],
    )
    op.create_index(
        "ix_knowledge_touch_session_time",
        "telemetry_fact_knowledge_touch",
        ["session_id", sa.text("occurred_at DESC")],
    )

    op.execute(
        """
        INSERT INTO telemetry_fact_knowledge_touch (
            source_event_id, session_id, user_id, provider, occurred_at,
            kind, namespace, locator, action, via, extras
        )
        SELECT
            source_event_id, session_id, user_id, provider, occurred_at,
            'file',
            CASE
                WHEN repo_owner IS NOT NULL AND repo_owner <> ''
                 AND repo_name IS NOT NULL AND repo_name <> ''
                THEN repo_owner || '/' || repo_name
                ELSE COALESCE(repo_name, '')
            END,
            path_rel,
            access,
            via,
            jsonb_strip_nulls(jsonb_build_object(
                'path_abs', path_abs,
                'lines_added', lines_added,
                'lines_removed', lines_removed,
                'repo_owner', repo_owner,
                'repo_name', repo_name
            ))
        FROM telemetry_fact_file_access
        """
    )

    # Timescale hypertable: plain DROP TABLE without CASCADE leaves
    # chunk/compression leftovers and fails upgrade. 011 has not been
    # applied in production (head is still 009).
    op.execute("DROP TABLE IF EXISTS telemetry_fact_file_access CASCADE")
    op.execute(
        """
        CREATE VIEW telemetry_fact_file_access AS
        SELECT
            touch_id AS access_id,
            source_event_id,
            session_id,
            user_id,
            provider,
            occurred_at,
            COALESCE(
                extras->>'repo_owner',
                CASE WHEN namespace LIKE '%/%'
                     THEN split_part(namespace, '/', 1) END
            ) AS repo_owner,
            COALESCE(
                extras->>'repo_name',
                CASE WHEN namespace LIKE '%/%'
                     THEN substr(namespace, position('/' IN namespace) + 1)
                     ELSE NULLIF(namespace, '') END
            ) AS repo_name,
            locator AS path_rel,
            extras->>'path_abs' AS path_abs,
            action AS access,
            via,
            NULLIF(extras->>'lines_added', '')::integer AS lines_added,
            NULLIF(extras->>'lines_removed', '')::integer AS lines_removed
        FROM telemetry_fact_knowledge_touch
        WHERE kind = 'file'
        """
    )

    op.create_table(
        "telemetry_session_repos",
        sa.Column("session_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("repo_owner", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("repo_name", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column(
            "first_seen",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(_in_list("role", _ROLES), name="ck_session_repos_role"),
        sa.CheckConstraint(
            f"source IS NULL OR {_in_list('source', _REPO_SOURCES)}",
            name="ck_session_repos_source",
        ),
        sa.PrimaryKeyConstraint("session_id", "repo_name", name="pk_telemetry_session_repos"),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["telemetry_sessions.id"],
            name="fk_session_repos_session",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_session_repos_repo",
        "telemetry_session_repos",
        ["repo_name", "repo_owner"],
    )
    op.execute(
        """
        INSERT INTO telemetry_session_repos (
            session_id, repo_owner, repo_name, role, source, first_seen
        )
        SELECT
            id,
            COALESCE(repo_owner, ''),
            repo_name,
            'primary',
            repo_source,
            COALESCE(started_at, created_at)
        FROM telemetry_sessions
        WHERE repo_name IS NOT NULL AND repo_name <> ''
        """
    )


def downgrade() -> None:
    if not _is_postgres():
        return
    op.drop_table("telemetry_session_repos")
    op.execute("DROP VIEW IF EXISTS telemetry_fact_file_access")
    op.drop_table("telemetry_fact_knowledge_touch")
    # Recreate the 009 hypertable shape so a downgrade is not a data-loss
    # cliff for the hotspot view. Historical rows copied into
    # knowledge_touch are not restored.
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
        sa.CheckConstraint(
            "access IN ('read','edit','write','search','patch')",
            name="ck_file_access_kind",
        ),
        sa.PrimaryKeyConstraint("access_id", "occurred_at", name="pk_telemetry_fact_file_access"),
    )
