"""Add Neura database-view saved views and annotations.

Revision ID: 055_database_views
Revises: 054
Create Date: 2026-06-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from neura.db.migrations.dialect_helpers import (
    drop_updated_at_trigger,
    install_updated_at_trigger,
)

revision = "055_database_views"
down_revision = "054"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_table(
        "database_saved_views",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=True),
        sa.Column("owner_user_id", sa.String(36), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "resource_families",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "filter_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "sort_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "group_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "display_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("layout", sa.Text(), nullable=False, server_default="table"),
        sa.Column("created_by_user_id", sa.String(36), nullable=False),
        sa.Column("updated_by_user_id", sa.String(36), nullable=True),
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
        sa.CheckConstraint("scope IN ('personal', 'project')", name="ck_dsv_scope"),
        sa.CheckConstraint("layout IN ('table')", name="ck_dsv_layout"),
        sa.CheckConstraint(
            "((scope = 'personal' AND owner_user_id IS NOT NULL AND project_id IS NULL) "
            "OR (scope = 'project' AND project_id IS NOT NULL))",
            name="ck_dsv_scope_owner_project",
        ),
    )
    op.create_foreign_key(
        "fk_dsv_project",
        "database_saved_views",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_dsv_owner",
        "database_saved_views",
        "users",
        ["owner_user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_dsv_created_by",
        "database_saved_views",
        "users",
        ["created_by_user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_dsv_updated_by",
        "database_saved_views",
        "users",
        ["updated_by_user_id"],
        ["id"],
    )
    op.create_index("idx_dsv_owner", "database_saved_views", ["owner_user_id", "created_at"])
    op.create_index("idx_dsv_project", "database_saved_views", ["project_id", "created_at"])
    op.execute(
        "CREATE UNIQUE INDEX uq_dsv_personal_owner_name "
        "ON database_saved_views (owner_user_id, lower(name)) "
        "WHERE scope = 'personal'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_dsv_project_name "
        "ON database_saved_views (project_id, lower(name)) "
        "WHERE scope = 'project'"
    )
    install_updated_at_trigger("database_saved_views")

    op.create_table(
        "database_saved_view_overrides",
        sa.Column("saved_view_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("filter_json", postgresql.JSONB(), nullable=True),
        sa.Column("sort_json", postgresql.JSONB(), nullable=True),
        sa.Column("group_json", postgresql.JSONB(), nullable=True),
        sa.Column("display_json", postgresql.JSONB(), nullable=True),
        sa.Column("layout", sa.Text(), nullable=True),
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
        sa.PrimaryKeyConstraint("saved_view_id", "user_id"),
        sa.CheckConstraint("layout IS NULL OR layout IN ('table')", name="ck_dsvo_layout"),
    )
    op.create_foreign_key(
        "fk_dsvo_saved_view",
        "database_saved_view_overrides",
        "database_saved_views",
        ["saved_view_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_dsvo_user",
        "database_saved_view_overrides",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("idx_dsvo_user", "database_saved_view_overrides", ["user_id"])
    install_updated_at_trigger("database_saved_view_overrides")

    op.create_table(
        "database_resource_project_links",
        sa.Column("resource_family", sa.Text(), nullable=False),
        sa.Column("resource_id", sa.Text(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("resolution_source", sa.Text(), nullable=False),
        sa.Column("repo_full_name", sa.Text(), nullable=True),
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
        sa.PrimaryKeyConstraint(
            "resource_family",
            "resource_id",
            "project_id",
            name="pk_database_resource_project_links",
        ),
    )
    op.create_foreign_key(
        "fk_drpl_project",
        "database_resource_project_links",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "idx_drpl_project_family",
        "database_resource_project_links",
        ["project_id", "resource_family"],
    )
    op.create_index(
        "idx_drpl_resource",
        "database_resource_project_links",
        ["resource_family", "resource_id"],
    )
    install_updated_at_trigger("database_resource_project_links")

    op.create_table(
        "database_annotation_fields",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=True),
        sa.Column("owner_user_id", sa.String(36), nullable=True),
        sa.Column("resource_family", sa.Text(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("value_type", sa.Text(), nullable=False),
        sa.Column(
            "validation_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_by_user_id", sa.String(36), nullable=False),
        sa.Column("updated_by_user_id", sa.String(36), nullable=True),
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
        sa.CheckConstraint("scope IN ('personal', 'project')", name="ck_daf_scope"),
        sa.CheckConstraint(
            "value_type IN ('text', 'number', 'bool', 'datetime', 'enum', 'json', "
            "'relation', 'url', 'duration', 'currency')",
            name="ck_daf_value_type",
        ),
        sa.CheckConstraint(
            "resource_family IN ('telemetry_session', 'code_session', 'agent_session', "
            "'browser_run')",
            name="ck_daf_resource_family",
        ),
        sa.CheckConstraint(
            "((scope = 'personal' AND owner_user_id IS NOT NULL AND project_id IS NULL) "
            "OR (scope = 'project' AND project_id IS NOT NULL))",
            name="ck_daf_scope_owner_project",
        ),
    )
    op.create_foreign_key(
        "fk_daf_project",
        "database_annotation_fields",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_daf_owner",
        "database_annotation_fields",
        "users",
        ["owner_user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_daf_created_by",
        "database_annotation_fields",
        "users",
        ["created_by_user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_daf_updated_by",
        "database_annotation_fields",
        "users",
        ["updated_by_user_id"],
        ["id"],
    )
    op.create_index("idx_daf_project", "database_annotation_fields", ["project_id"])
    op.create_index("idx_daf_owner", "database_annotation_fields", ["owner_user_id"])
    op.execute(
        "CREATE UNIQUE INDEX uq_daf_personal_slug "
        "ON database_annotation_fields (owner_user_id, resource_family, lower(slug)) "
        "WHERE scope = 'personal'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_daf_project_slug "
        "ON database_annotation_fields (project_id, resource_family, lower(slug)) "
        "WHERE scope = 'project'"
    )
    install_updated_at_trigger("database_annotation_fields")

    op.create_table(
        "database_annotation_values",
        sa.Column("field_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("resource_family", sa.Text(), nullable=False),
        sa.Column("resource_id", sa.Text(), nullable=False),
        sa.Column("value_json", postgresql.JSONB(), nullable=True),
        sa.Column("updated_by_user_id", sa.String(36), nullable=False),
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
        sa.PrimaryKeyConstraint(
            "field_id",
            "resource_family",
            "resource_id",
            name="pk_database_annotation_values",
        ),
        sa.CheckConstraint(
            "resource_family IN ('telemetry_session', 'code_session', 'agent_session', "
            "'browser_run')",
            name="ck_dav_resource_family",
        ),
    )
    op.create_foreign_key(
        "fk_dav_field",
        "database_annotation_values",
        "database_annotation_fields",
        ["field_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_dav_updated_by",
        "database_annotation_values",
        "users",
        ["updated_by_user_id"],
        ["id"],
    )
    op.create_index(
        "idx_dav_resource",
        "database_annotation_values",
        ["resource_family", "resource_id"],
    )
    install_updated_at_trigger("database_annotation_values")

    op.add_column("browser_test_runs", sa.Column("project_id", sa.String(36), nullable=True))
    op.create_foreign_key(
        "fk_browser_test_runs_project",
        "browser_test_runs",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_browser_test_runs_project", "browser_test_runs", ["project_id"])


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_index("idx_browser_test_runs_project", table_name="browser_test_runs")
    op.drop_constraint("fk_browser_test_runs_project", "browser_test_runs", type_="foreignkey")
    op.drop_column("browser_test_runs", "project_id")

    drop_updated_at_trigger("database_annotation_values")
    op.drop_index("idx_dav_resource", table_name="database_annotation_values")
    op.drop_constraint("fk_dav_updated_by", "database_annotation_values", type_="foreignkey")
    op.drop_constraint("fk_dav_field", "database_annotation_values", type_="foreignkey")
    op.drop_table("database_annotation_values")

    drop_updated_at_trigger("database_annotation_fields")
    op.drop_index("uq_daf_project_slug", table_name="database_annotation_fields")
    op.drop_index("uq_daf_personal_slug", table_name="database_annotation_fields")
    op.drop_index("idx_daf_owner", table_name="database_annotation_fields")
    op.drop_index("idx_daf_project", table_name="database_annotation_fields")
    op.drop_constraint("fk_daf_updated_by", "database_annotation_fields", type_="foreignkey")
    op.drop_constraint("fk_daf_created_by", "database_annotation_fields", type_="foreignkey")
    op.drop_constraint("fk_daf_owner", "database_annotation_fields", type_="foreignkey")
    op.drop_constraint("fk_daf_project", "database_annotation_fields", type_="foreignkey")
    op.drop_table("database_annotation_fields")

    drop_updated_at_trigger("database_resource_project_links")
    op.drop_index("idx_drpl_resource", table_name="database_resource_project_links")
    op.drop_index("idx_drpl_project_family", table_name="database_resource_project_links")
    op.drop_constraint("fk_drpl_project", "database_resource_project_links", type_="foreignkey")
    op.drop_table("database_resource_project_links")

    drop_updated_at_trigger("database_saved_view_overrides")
    op.drop_index("idx_dsvo_user", table_name="database_saved_view_overrides")
    op.drop_constraint("fk_dsvo_user", "database_saved_view_overrides", type_="foreignkey")
    op.drop_constraint("fk_dsvo_saved_view", "database_saved_view_overrides", type_="foreignkey")
    op.drop_table("database_saved_view_overrides")

    drop_updated_at_trigger("database_saved_views")
    op.drop_index("uq_dsv_project_name", table_name="database_saved_views")
    op.drop_index("uq_dsv_personal_owner_name", table_name="database_saved_views")
    op.drop_index("idx_dsv_project", table_name="database_saved_views")
    op.drop_index("idx_dsv_owner", table_name="database_saved_views")
    op.drop_constraint("fk_dsv_updated_by", "database_saved_views", type_="foreignkey")
    op.drop_constraint("fk_dsv_created_by", "database_saved_views", type_="foreignkey")
    op.drop_constraint("fk_dsv_owner", "database_saved_views", type_="foreignkey")
    op.drop_constraint("fk_dsv_project", "database_saved_views", type_="foreignkey")
    op.drop_table("database_saved_views")
