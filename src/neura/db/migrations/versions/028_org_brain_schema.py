"""Add Phase 0 org-brain entity graph schema.

Revision ID: 028_org_brain_schema
Revises: 027_pgvector_extension
Create Date: 2026-05-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql, postgresql
from sqlalchemy.exc import NoInspectionAvailable

from neura.db.migrations.dialect_helpers import (
    boolean_default,
    drop_updated_at_trigger,
    install_updated_at_trigger,
    updated_at_default,
)

revision = "028_org_brain_schema"
down_revision = "027_pgvector_extension"
branch_labels = None
depends_on = None

TENANT_DEFAULT = "platform"
ORG_BRAIN_TABLES = (
    "source_acl_state",
    "entities",
    "entities_personal",
    "edges",
    "edges_personal",
    "entity_audit_log",
    "person_identifier",
    "projection_dependency",
    "ambiguous_reference",
    "retrieval_audit_log",
    "redactions",
    "fact_schema",
    "typed_facts",
    "ingest_events",
    "enrich_queue",
)


def _jsonb() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _long_text() -> sa.Text:
    return sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql")


def _ciphertext() -> sa.LargeBinary:
    return sa.LargeBinary().with_variant(mysql.LONGBLOB(), "mysql")


def _indexed_ref() -> sa.String:
    return sa.String(512).with_variant(mysql.VARCHAR(255), "mysql")


def _tenant_column() -> sa.Column:
    return sa.Column("tenant_id", sa.String(64), nullable=False, server_default=TENANT_DEFAULT)


def _created_at_column() -> sa.Column:
    return sa.Column(
        "created_at",
        sa.DateTime,
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    )


def _updated_at_column() -> sa.Column:
    return sa.Column(
        "updated_at",
        sa.DateTime,
        nullable=False,
        server_default=updated_at_default(),
    )


def _table_names() -> set[str] | None:
    try:
        inspector = sa.inspect(op.get_bind())
    except NoInspectionAvailable:
        return None
    return set(inspector.get_table_names())


def _table_exists(table_name: str) -> bool:
    existing = _table_names()
    if existing is None:
        return False
    return table_name in existing


def _drop_empty_partial_tables() -> None:
    bind = op.get_bind()
    existing = _table_names()
    if existing is None:
        return
    if not any(table in existing for table in ORG_BRAIN_TABLES):
        return

    for table in reversed(ORG_BRAIN_TABLES):
        if table not in existing:
            continue
        row_count = bind.execute(sa.text(f"SELECT COUNT(*) FROM {table}")).scalar_one()
        if row_count:
            raise RuntimeError(
                f"Refusing to repair partial org-brain migration: {table} has {row_count} rows"
            )
        op.drop_table(table)


def upgrade() -> None:
    _drop_empty_partial_tables()

    if not _table_exists("source_acl_state"):
        op.create_table(
            "source_acl_state",
            sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
            _tenant_column(),
            sa.Column("source", sa.String(64), nullable=False),
            sa.Column("object_type", sa.String(64), nullable=False),
            sa.Column("object_ref", sa.String(512), nullable=False),
            sa.Column("scope_value", sa.String(512), nullable=True),
            sa.Column("acl_hash", sa.String(128), nullable=True),
            sa.Column("acl_snapshot", _jsonb(), nullable=False),
            sa.Column("metadata", _jsonb(), nullable=True),
            sa.Column(
                "refreshed_at",
                sa.DateTime,
                nullable=False,
                server_default=sa.text("CURRENT_TIMESTAMP"),
            ),
            sa.Column("stale_at", sa.DateTime, nullable=True),
            _created_at_column(),
            _updated_at_column(),
            sa.UniqueConstraint(
                "tenant_id",
                "source",
                "object_type",
                "object_ref",
                name="uq_source_acl_state_object",
            ),
            mysql_charset="utf8mb4",
            mysql_collate="utf8mb4_0900_ai_ci",
        )
        install_updated_at_trigger("source_acl_state")
        op.create_index(
            "idx_source_acl_state_source_object",
            "source_acl_state",
            ["source", "object_type", "object_ref"],
        )
        op.create_index(
            "idx_source_acl_state_tenant_source",
            "source_acl_state",
            ["tenant_id", "source", "updated_at"],
        )

    op.create_table(
        "entities",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant_column(),
        sa.Column("entity_type", sa.String(32), nullable=False),
        sa.Column("slug", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(255), nullable=False),
        sa.Column("aliases", _jsonb(), nullable=True),
        sa.Column("properties", _jsonb(), nullable=True),
        sa.Column("metadata", _jsonb(), nullable=True),
        sa.Column("source", sa.String(64), nullable=True),
        sa.Column("source_id", sa.String(255), nullable=True),
        sa.Column("source_ref", sa.String(512), nullable=True),
        sa.Column("source_acl_state_id", sa.BigInteger, nullable=True),
        sa.Column("source_acl_ref", sa.String(512), nullable=True),
        sa.Column("visibility_scope", _jsonb(), nullable=True),
        sa.Column(
            "compiled_truth_dirty",
            sa.Boolean,
            nullable=False,
            server_default=boolean_default(False),
        ),
        sa.Column("last_refresh_at", sa.DateTime, nullable=True),
        _created_at_column(),
        _updated_at_column(),
        sa.UniqueConstraint(
            "tenant_id", "entity_type", "slug", name="uq_entities_tenant_type_slug"
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    install_updated_at_trigger("entities")
    op.create_foreign_key(
        "fk_entities_source_acl_state",
        "entities",
        "source_acl_state",
        ["source_acl_state_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_entities_tenant_type_slug", "entities", ["tenant_id", "entity_type", "slug"]
    )
    op.create_index("idx_entities_source", "entities", ["tenant_id", "source", "source_id"])
    op.create_index("idx_entities_source_acl", "entities", ["source_acl_state_id"])

    op.create_table(
        "entities_personal",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant_column(),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("entity_type", sa.String(32), nullable=False),
        sa.Column("slug_hash", sa.String(128), nullable=False),
        sa.Column("source", sa.String(64), nullable=True),
        sa.Column("source_id", sa.String(255), nullable=True),
        sa.Column("source_ref", sa.String(512), nullable=True),
        sa.Column("source_acl_state_id", sa.BigInteger, nullable=True),
        sa.Column(
            "payload_ciphertext",
            _ciphertext(),
            nullable=False,
            comment="Encrypted personal payload; no plaintext properties live here.",
        ),
        sa.Column("payload_nonce", _ciphertext(), nullable=True),
        sa.Column("payload_key_id", sa.String(128), nullable=False),
        sa.Column("payload_key_version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("payload_algorithm", sa.String(64), nullable=False, server_default="pending"),
        sa.Column(
            "metadata_ciphertext",
            _ciphertext(),
            nullable=True,
            comment="Encrypted metadata envelope for personal-tier provenance.",
        ),
        _created_at_column(),
        _updated_at_column(),
        sa.UniqueConstraint(
            "tenant_id",
            "owner_user_id",
            "entity_type",
            "slug_hash",
            name="uq_entities_personal_owner_type_slug_hash",
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    install_updated_at_trigger("entities_personal")
    op.create_foreign_key(
        "fk_entities_personal_owner",
        "entities_personal",
        "users",
        ["owner_user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_entities_personal_source_acl_state",
        "entities_personal",
        "source_acl_state",
        ["source_acl_state_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_entities_personal_owner_type",
        "entities_personal",
        ["owner_user_id", "entity_type", "slug_hash"],
    )
    op.create_index(
        "idx_entities_personal_source", "entities_personal", ["tenant_id", "source", "source_id"]
    )

    op.create_table(
        "edges",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant_column(),
        sa.Column("from_entity_id", sa.String(36), nullable=False),
        sa.Column("to_entity_id", sa.String(36), nullable=False),
        sa.Column("edge_type", sa.String(64), nullable=False),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=False, server_default="0.5000"),
        sa.Column("weight", sa.Numeric(10, 4), nullable=True),
        sa.Column("source", sa.String(64), nullable=True),
        sa.Column("source_id", sa.String(255), nullable=True),
        sa.Column("source_ref", sa.String(512), nullable=True),
        sa.Column("source_acl_state_id", sa.BigInteger, nullable=True),
        sa.Column("source_acl_ref", sa.String(512), nullable=True),
        sa.Column("properties", _jsonb(), nullable=True),
        sa.Column("metadata", _jsonb(), nullable=True),
        sa.Column("valid_from", sa.DateTime, nullable=True),
        sa.Column("valid_to", sa.DateTime, nullable=True),
        _created_at_column(),
        _updated_at_column(),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    install_updated_at_trigger("edges")
    op.create_foreign_key(
        "fk_edges_from_entity",
        "edges",
        "entities",
        ["from_entity_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_edges_to_entity",
        "edges",
        "entities",
        ["to_entity_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_edges_source_acl_state",
        "edges",
        "source_acl_state",
        ["source_acl_state_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_edges_from_to_type", "edges", ["from_entity_id", "to_entity_id", "edge_type"]
    )
    op.create_index(
        "uq_edges_source_edge",
        "edges",
        ["tenant_id", "source", "source_id", "from_entity_id", "to_entity_id", "edge_type"],
        unique=True,
    )
    op.create_index("idx_edges_tenant_type", "edges", ["tenant_id", "edge_type", "created_at"])
    op.create_index("idx_edges_source", "edges", ["tenant_id", "source", "source_id"])
    op.create_index("idx_edges_source_acl", "edges", ["source_acl_state_id"])

    op.create_table(
        "edges_personal",
        sa.Column("id", sa.String(36), primary_key=True),
        _tenant_column(),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("from_entity_id", sa.String(36), nullable=False),
        sa.Column("to_entity_id", sa.String(36), nullable=False),
        sa.Column("edge_type", sa.String(64), nullable=False),
        sa.Column("source", sa.String(64), nullable=True),
        sa.Column("source_id", sa.String(255), nullable=True),
        sa.Column("source_ref", sa.String(512), nullable=True),
        sa.Column("source_acl_state_id", sa.BigInteger, nullable=True),
        sa.Column(
            "payload_ciphertext",
            _ciphertext(),
            nullable=False,
            comment="Encrypted personal edge payload; no plaintext personal properties live here.",
        ),
        sa.Column("payload_nonce", _ciphertext(), nullable=True),
        sa.Column("payload_key_id", sa.String(128), nullable=False),
        sa.Column("payload_key_version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("payload_algorithm", sa.String(64), nullable=False, server_default="pending"),
        _created_at_column(),
        _updated_at_column(),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    install_updated_at_trigger("edges_personal")
    op.create_foreign_key(
        "fk_edges_personal_owner",
        "edges_personal",
        "users",
        ["owner_user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_edges_personal_from",
        "edges_personal",
        "entities_personal",
        ["from_entity_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_edges_personal_to",
        "edges_personal",
        "entities_personal",
        ["to_entity_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_edges_personal_source_acl_state",
        "edges_personal",
        "source_acl_state",
        ["source_acl_state_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_edges_personal_owner_from_to_type",
        "edges_personal",
        ["owner_user_id", "from_entity_id", "to_entity_id", "edge_type"],
    )
    op.create_index(
        "idx_edges_personal_source", "edges_personal", ["tenant_id", "source", "source_id"]
    )

    op.create_table(
        "entity_audit_log",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant_column(),
        sa.Column("entity_id", sa.String(36), nullable=True),
        sa.Column("operation", sa.String(32), nullable=False),
        sa.Column("before_json", _jsonb(), nullable=True),
        sa.Column("after_json", _jsonb(), nullable=True),
        sa.Column("source", sa.String(64), nullable=True),
        sa.Column("source_id", sa.String(255), nullable=True),
        sa.Column("source_ref", sa.String(512), nullable=True),
        sa.Column("source_event_ts", sa.DateTime, nullable=True),
        sa.Column(
            "ingested_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("actor_user_id", sa.String(36), nullable=True),
        sa.Column("metadata", _jsonb(), nullable=True),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_foreign_key(
        "fk_entity_audit_log_entity",
        "entity_audit_log",
        "entities",
        ["entity_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_entity_audit_log_actor",
        "entity_audit_log",
        "users",
        ["actor_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_entity_audit_entity_time", "entity_audit_log", ["entity_id", "ingested_at"]
    )
    op.create_index(
        "idx_entity_audit_tenant_time", "entity_audit_log", ["tenant_id", "ingested_at"]
    )
    op.create_index(
        "idx_entity_audit_source", "entity_audit_log", ["tenant_id", "source", "source_id"]
    )

    op.create_table(
        "person_identifier",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant_column(),
        sa.Column("person_id", sa.String(36), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("source_id", sa.String(255), nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("value", sa.String(512), nullable=False),
        sa.Column(
            "identifier_type", sa.String(64), nullable=False, server_default="source_user_id"
        ),
        _created_at_column(),
        _updated_at_column(),
        sa.UniqueConstraint("tenant_id", "source", "source_id", name="uq_person_identifier_source"),
        sa.UniqueConstraint(
            "tenant_id", "provider", "value", name="uq_person_identifier_provider_value"
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    install_updated_at_trigger("person_identifier")
    op.create_foreign_key(
        "fk_person_identifier_person",
        "person_identifier",
        "entities",
        ["person_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("idx_person_identifier_person", "person_identifier", ["person_id"])
    op.create_index(
        "idx_person_identifier_provider_value", "person_identifier", ["provider", "value"]
    )

    op.create_table(
        "projection_dependency",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant_column(),
        sa.Column("projection_key", sa.String(255), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=True),
        sa.Column("entity_id", sa.String(36), nullable=True),
        sa.Column("edge_id", sa.String(36), nullable=True),
        sa.Column("source_acl_state_id", sa.BigInteger, nullable=True),
        sa.Column("dependency_type", sa.String(64), nullable=False),
        sa.Column("dependency_ref", _indexed_ref(), nullable=False),
        sa.Column("invalidated_at", sa.DateTime, nullable=True),
        _created_at_column(),
        sa.UniqueConstraint(
            "tenant_id",
            "projection_key",
            "dependency_type",
            "dependency_ref",
            name="uq_projection_dependency_ref",
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_foreign_key(
        "fk_projection_dependency_user",
        "projection_dependency",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_projection_dependency_entity",
        "projection_dependency",
        "entities",
        ["entity_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_projection_dependency_edge",
        "projection_dependency",
        "edges",
        ["edge_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_projection_dependency_source_acl_state",
        "projection_dependency",
        "source_acl_state",
        ["source_acl_state_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "idx_projection_dependency_projection",
        "projection_dependency",
        ["tenant_id", "projection_key"],
    )
    op.create_index(
        "idx_projection_dependency_user", "projection_dependency", ["tenant_id", "user_id"]
    )
    op.create_index("idx_projection_dependency_entity", "projection_dependency", ["entity_id"])
    op.create_index("idx_projection_dependency_edge", "projection_dependency", ["edge_id"])

    op.create_table(
        "ambiguous_reference",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant_column(),
        sa.Column("asker_user_id", sa.String(36), nullable=True),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("source_id", sa.String(255), nullable=True),
        sa.Column("source_ref", sa.String(512), nullable=True),
        sa.Column("reference_text", sa.String(512), nullable=False),
        sa.Column("context_excerpt", _long_text(), nullable=True),
        sa.Column("candidate_entity_ids", _jsonb(), nullable=False),
        sa.Column("confidence_per_candidate", _jsonb(), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="open"),
        sa.Column("resolved_entity_id", sa.String(36), nullable=True),
        sa.Column("resolved_by_user_id", sa.String(36), nullable=True),
        sa.Column("resolved_at", sa.DateTime, nullable=True),
        sa.Column("metadata", _jsonb(), nullable=True),
        _created_at_column(),
        _updated_at_column(),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    install_updated_at_trigger("ambiguous_reference")
    op.create_foreign_key(
        "fk_ambiguous_reference_asker",
        "ambiguous_reference",
        "users",
        ["asker_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_ambiguous_reference_resolved_entity",
        "ambiguous_reference",
        "entities",
        ["resolved_entity_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_ambiguous_reference_resolved_by",
        "ambiguous_reference",
        "users",
        ["resolved_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_ambiguous_reference_status",
        "ambiguous_reference",
        ["tenant_id", "status", "created_at"],
    )
    op.create_index(
        "idx_ambiguous_reference_source",
        "ambiguous_reference",
        ["tenant_id", "source", "source_id"],
    )
    op.create_index(
        "idx_ambiguous_reference_asker", "ambiguous_reference", ["asker_user_id", "created_at"]
    )

    op.create_table(
        "retrieval_audit_log",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant_column(),
        sa.Column("asker_user_id", sa.String(36), nullable=False),
        sa.Column("asker_tenant_id", sa.String(64), nullable=False, server_default=TENANT_DEFAULT),
        sa.Column("query_text", _long_text(), nullable=False),
        sa.Column("retrieved_chunk_ids", _jsonb(), nullable=True),
        sa.Column("retrieved_page_ids", _jsonb(), nullable=True),
        sa.Column("retrieved_entity_ids", _jsonb(), nullable=True),
        sa.Column("source_acl_state_ids", _jsonb(), nullable=True),
        sa.Column("purpose", sa.String(64), nullable=True),
        sa.Column("metadata", _jsonb(), nullable=True),
        sa.Column(
            "retrieved_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_foreign_key(
        "fk_retrieval_audit_log_asker",
        "retrieval_audit_log",
        "users",
        ["asker_user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "idx_retrieval_audit_user_time",
        "retrieval_audit_log",
        ["asker_user_id", "retrieved_at"],
    )
    op.create_index(
        "idx_retrieval_audit_tenant_time",
        "retrieval_audit_log",
        ["tenant_id", "retrieved_at"],
    )

    op.create_table(
        "redactions",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant_column(),
        sa.Column("target_table", sa.String(64), nullable=False),
        sa.Column("target_type", sa.String(64), nullable=False),
        sa.Column("target_id", sa.String(255), nullable=False),
        sa.Column("affected_user_id", sa.String(36), nullable=True),
        sa.Column("redacted_by_user_id", sa.String(36), nullable=False),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("legal_basis", sa.String(255), nullable=False),
        sa.Column("reason", _long_text(), nullable=True),
        sa.Column("tombstone_ref", sa.String(512), nullable=True),
        sa.Column("metadata", _jsonb(), nullable=True),
        sa.Column(
            "redacted_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_foreign_key(
        "fk_redactions_affected_user",
        "redactions",
        "users",
        ["affected_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_redactions_redacted_by",
        "redactions",
        "users",
        ["redacted_by_user_id"],
        ["id"],
    )
    op.create_index(
        "idx_redactions_target", "redactions", ["tenant_id", "target_type", "target_id"]
    )
    op.create_index(
        "idx_redactions_user", "redactions", ["tenant_id", "affected_user_id", "redacted_at"]
    )
    op.create_index(
        "idx_redactions_redacted_by", "redactions", ["redacted_by_user_id", "redacted_at"]
    )

    op.create_table(
        "fact_schema",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant_column(),
        sa.Column("fact_key", sa.String(128), nullable=False),
        sa.Column("value_type", sa.String(64), nullable=False, server_default="json"),
        sa.Column(
            "merge_policy",
            sa.String(64),
            nullable=False,
            server_default="highest_confidence_latest",
        ),
        sa.Column("policy", _jsonb(), nullable=True),
        sa.Column("source_authority", _jsonb(), nullable=True),
        sa.Column("description", _long_text(), nullable=True),
        _created_at_column(),
        _updated_at_column(),
        sa.UniqueConstraint("tenant_id", "fact_key", name="uq_fact_schema_tenant_key"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    install_updated_at_trigger("fact_schema")
    op.create_index("idx_fact_schema_key", "fact_schema", ["tenant_id", "fact_key"])

    op.create_table(
        "typed_facts",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant_column(),
        sa.Column("entity_id", sa.String(36), nullable=False),
        sa.Column("fact_key", sa.String(128), nullable=False),
        sa.Column("value", _jsonb(), nullable=False),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=False, server_default="0.5000"),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("source_id", sa.String(255), nullable=True),
        sa.Column("source_ref", sa.String(512), nullable=True),
        sa.Column("source_event_ts", sa.DateTime, nullable=True),
        sa.Column("source_acl_state_id", sa.BigInteger, nullable=True),
        sa.Column("valid_from", sa.DateTime, nullable=True),
        sa.Column("valid_to", sa.DateTime, nullable=True),
        sa.Column("metadata", _jsonb(), nullable=True),
        sa.Column(
            "ingested_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        _updated_at_column(),
        sa.UniqueConstraint(
            "tenant_id",
            "entity_id",
            "fact_key",
            "source",
            "source_id",
            name="uq_typed_facts_source_fact",
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    install_updated_at_trigger("typed_facts")
    op.create_foreign_key(
        "fk_typed_facts_entity",
        "typed_facts",
        "entities",
        ["entity_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_typed_facts_source_acl_state",
        "typed_facts",
        "source_acl_state",
        ["source_acl_state_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_typed_facts_entity_key", "typed_facts", ["entity_id", "fact_key"])
    op.create_index("idx_typed_facts_source", "typed_facts", ["tenant_id", "source", "source_id"])
    op.create_index("idx_typed_facts_acl", "typed_facts", ["source_acl_state_id"])

    op.create_table(
        "ingest_events",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant_column(),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("source_id", sa.String(255), nullable=True),
        sa.Column("source_ref", sa.String(512), nullable=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("event_payload", _jsonb(), nullable=False),
        sa.Column("source_acl_state_id", sa.BigInteger, nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime, nullable=True),
        sa.Column("locked_at", sa.DateTime, nullable=True),
        sa.Column("locked_by", sa.String(128), nullable=True),
        sa.Column("processed_at", sa.DateTime, nullable=True),
        sa.Column("error_message", _long_text(), nullable=True),
        sa.Column("metadata", _jsonb(), nullable=True),
        _created_at_column(),
        _updated_at_column(),
        sa.UniqueConstraint(
            "tenant_id", "source", "idempotency_key", name="uq_ingest_events_idempotency"
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    install_updated_at_trigger("ingest_events")
    op.create_foreign_key(
        "fk_ingest_events_source_acl_state",
        "ingest_events",
        "source_acl_state",
        ["source_acl_state_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_ingest_events_queue", "ingest_events", ["tenant_id", "status", "next_attempt_at"]
    )
    op.create_index(
        "idx_ingest_events_source", "ingest_events", ["tenant_id", "source", "source_id"]
    )

    op.create_table(
        "enrich_queue",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant_column(),
        sa.Column("ingest_event_id", sa.BigInteger, nullable=True),
        sa.Column("entity_id", sa.String(36), nullable=True),
        sa.Column("edge_id", sa.String(36), nullable=True),
        sa.Column("job_type", sa.String(64), nullable=False),
        sa.Column("priority", sa.Integer, nullable=False, server_default="100"),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime, nullable=True),
        sa.Column("locked_at", sa.DateTime, nullable=True),
        sa.Column("locked_by", sa.String(128), nullable=True),
        sa.Column("completed_at", sa.DateTime, nullable=True),
        sa.Column("error_message", _long_text(), nullable=True),
        sa.Column("payload", _jsonb(), nullable=True),
        sa.Column("metadata", _jsonb(), nullable=True),
        _created_at_column(),
        _updated_at_column(),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    install_updated_at_trigger("enrich_queue")
    op.create_foreign_key(
        "fk_enrich_queue_ingest_event",
        "enrich_queue",
        "ingest_events",
        ["ingest_event_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_enrich_queue_entity",
        "enrich_queue",
        "entities",
        ["entity_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_enrich_queue_edge",
        "enrich_queue",
        "edges",
        ["edge_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_enrich_queue_status_tenant",
        "enrich_queue",
        ["tenant_id", "status", "priority", "next_attempt_at"],
    )
    op.create_index("idx_enrich_queue_ingest_event", "enrich_queue", ["ingest_event_id"])
    op.create_index("idx_enrich_queue_entity", "enrich_queue", ["entity_id", "status"])


def downgrade() -> None:
    for table in (
        "enrich_queue",
        "ingest_events",
        "typed_facts",
        "fact_schema",
        "ambiguous_reference",
        "person_identifier",
        "projection_dependency",
        "redactions",
        "retrieval_audit_log",
        "entity_audit_log",
        "edges_personal",
        "edges",
        "entities_personal",
        "entities",
        "source_acl_state",
    ):
        drop_updated_at_trigger(table)

    op.drop_table("enrich_queue")
    op.drop_table("ingest_events")
    op.drop_table("typed_facts")
    op.drop_table("fact_schema")
    op.drop_table("ambiguous_reference")
    op.drop_table("person_identifier")
    op.drop_table("projection_dependency")
    op.drop_table("redactions")
    op.drop_table("retrieval_audit_log")
    op.drop_table("entity_audit_log")
    op.drop_table("edges_personal")
    op.drop_table("edges")
    op.drop_table("entities_personal")
    op.drop_table("entities")
    op.drop_table("source_acl_state")
