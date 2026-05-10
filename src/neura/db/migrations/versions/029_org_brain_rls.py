"""Enable Phase 0 org-brain row-level security policies.

Revision ID: 029_org_brain_rls
Revises: 028_org_brain_schema
Create Date: 2026-05-10
"""

from __future__ import annotations

from alembic import op

revision = "029_org_brain_rls"
down_revision = "028_org_brain_schema"
branch_labels = None
depends_on = None

TENANT_SETTING = "app.current_tenant_id"
OWNER_USER_SETTING = "app.current_owner_user_id"

TENANT_SCOPED_TABLES = (
    "source_acl_state",
    "entities",
    "edges",
    "entity_audit_log",
    "person_identifier",
    "projection_dependency",
    "ambiguous_reference",
    "redactions",
    "fact_schema",
    "typed_facts",
    "ingest_events",
    "enrich_queue",
)

TENANT_SCOPED_TABLES_WITH_EXTRA_CHECKS = {
    "retrieval_audit_log": (
        "tenant_id = current_setting('app.current_tenant_id', true) "
        "AND asker_tenant_id = current_setting('app.current_tenant_id', true)"
    ),
}

PERSONAL_TENANT_SCOPED_TABLES = (
    "entities_personal",
    "edges_personal",
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _tenant_policy_name(table_name: str) -> str:
    return f"rls_{table_name}_tenant_isolation"


def _personal_policy_name(table_name: str) -> str:
    return f"rls_{table_name}_tenant_owner_isolation"


def _tenant_clause() -> str:
    return f"tenant_id = current_setting('{TENANT_SETTING}', true)"


def _owner_clause() -> str:
    return f"{_tenant_clause()} AND owner_user_id = current_setting('{OWNER_USER_SETTING}', true)"


def _enable_rls(table_name: str) -> None:
    op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY")


def _disable_rls(table_name: str) -> None:
    op.execute(f"ALTER TABLE {table_name} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table_name} DISABLE ROW LEVEL SECURITY")


def upgrade() -> None:
    if not _is_postgres():
        return

    for table_name in TENANT_SCOPED_TABLES:
        clause = _tenant_clause()
        _enable_rls(table_name)
        op.execute(
            f"CREATE POLICY {_tenant_policy_name(table_name)} ON {table_name} "
            f"USING ({clause}) WITH CHECK ({clause})"
        )

    for table_name, clause in TENANT_SCOPED_TABLES_WITH_EXTRA_CHECKS.items():
        _enable_rls(table_name)
        op.execute(
            f"CREATE POLICY {_tenant_policy_name(table_name)} ON {table_name} "
            f"USING ({clause}) WITH CHECK ({clause})"
        )

    for table_name in PERSONAL_TENANT_SCOPED_TABLES:
        clause = _owner_clause()
        _enable_rls(table_name)
        op.execute(
            f"CREATE POLICY {_personal_policy_name(table_name)} ON {table_name} "
            f"USING ({clause}) WITH CHECK ({clause})"
        )


def downgrade() -> None:
    if not _is_postgres():
        return

    for table_name in reversed(PERSONAL_TENANT_SCOPED_TABLES):
        op.execute(f"DROP POLICY IF EXISTS {_personal_policy_name(table_name)} ON {table_name}")
        _disable_rls(table_name)

    for table_name in reversed(tuple(TENANT_SCOPED_TABLES_WITH_EXTRA_CHECKS)):
        op.execute(f"DROP POLICY IF EXISTS {_tenant_policy_name(table_name)} ON {table_name}")
        _disable_rls(table_name)

    for table_name in reversed(TENANT_SCOPED_TABLES):
        op.execute(f"DROP POLICY IF EXISTS {_tenant_policy_name(table_name)} ON {table_name}")
        _disable_rls(table_name)
