"""Static checks for the Phase 0 org-brain RLS migration."""

from __future__ import annotations

import importlib
from types import SimpleNamespace


class _Recorder:
    def __init__(self, dialect_name: str = "postgresql") -> None:
        self.dialect_name = dialect_name
        self.sql: list[str] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name=self.dialect_name))

    def execute(self, statement: str) -> None:
        self.sql.append(statement)


def _migration():
    return importlib.import_module("neura.db.migrations.versions.029_org_brain_rls")


def _run_upgrade(monkeypatch, dialect_name: str = "postgresql") -> _Recorder:
    migration = _migration()
    recorder = _Recorder(dialect_name)
    monkeypatch.setattr(migration, "op", recorder)

    migration.upgrade()

    return recorder


def _run_downgrade(monkeypatch, dialect_name: str = "postgresql") -> _Recorder:
    migration = _migration()
    recorder = _Recorder(dialect_name)
    monkeypatch.setattr(migration, "op", recorder)

    migration.downgrade()

    return recorder


def test_rls_revision_follows_org_brain_schema() -> None:
    migration = _migration()

    assert migration.revision == "029_org_brain_rls"
    assert migration.down_revision == "028_org_brain_schema"


def test_rls_upgrade_is_postgres_only(monkeypatch) -> None:
    recorder = _run_upgrade(monkeypatch, dialect_name="mysql")

    assert recorder.sql == []


def test_rls_upgrade_covers_every_phase_0_tenant_table(monkeypatch) -> None:
    migration = _migration()
    recorder = _run_upgrade(monkeypatch)

    expected_tables = {
        *migration.TENANT_SCOPED_TABLES,
        *migration.TENANT_SCOPED_TABLES_WITH_EXTRA_CHECKS,
        *migration.PERSONAL_TENANT_SCOPED_TABLES,
    }
    enable_statements = {
        statement.removeprefix("ALTER TABLE ").removesuffix(" ENABLE ROW LEVEL SECURITY")
        for statement in recorder.sql
        if statement.endswith(" ENABLE ROW LEVEL SECURITY")
    }
    force_statements = {
        statement.removeprefix("ALTER TABLE ").removesuffix(" FORCE ROW LEVEL SECURITY")
        for statement in recorder.sql
        if statement.endswith(" FORCE ROW LEVEL SECURITY")
    }

    assert enable_statements == expected_tables
    assert force_statements == expected_tables
    assert expected_tables == {
        "ambiguous_reference",
        "edges",
        "edges_personal",
        "enrich_queue",
        "entities",
        "entities_personal",
        "entity_audit_log",
        "fact_schema",
        "ingest_events",
        "person_identifier",
        "projection_dependency",
        "redactions",
        "retrieval_audit_log",
        "source_acl_state",
        "typed_facts",
    }


def test_org_tables_use_current_tenant_setting(monkeypatch) -> None:
    migration = _migration()
    recorder = _run_upgrade(monkeypatch)

    for table_name in migration.TENANT_SCOPED_TABLES:
        policy = (
            f"CREATE POLICY rls_{table_name}_tenant_isolation ON {table_name} "
            "USING (tenant_id = current_setting('app.current_tenant_id', true)) "
            "WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true))"
        )
        assert policy in recorder.sql


def test_retrieval_audit_policy_checks_both_tenant_columns(monkeypatch) -> None:
    recorder = _run_upgrade(monkeypatch)

    assert (
        "CREATE POLICY rls_retrieval_audit_log_tenant_isolation ON retrieval_audit_log "
        "USING (tenant_id = current_setting('app.current_tenant_id', true) "
        "AND asker_tenant_id = current_setting('app.current_tenant_id', true)) "
        "WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true) "
        "AND asker_tenant_id = current_setting('app.current_tenant_id', true))"
    ) in recorder.sql


def test_personal_tables_require_tenant_and_owner_settings(monkeypatch) -> None:
    migration = _migration()
    recorder = _run_upgrade(monkeypatch)

    for table_name in migration.PERSONAL_TENANT_SCOPED_TABLES:
        policy = (
            f"CREATE POLICY rls_{table_name}_tenant_owner_isolation ON {table_name} "
            "USING (tenant_id = current_setting('app.current_tenant_id', true) "
            "AND owner_user_id = current_setting('app.current_owner_user_id', true)) "
            "WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true) "
            "AND owner_user_id = current_setting('app.current_owner_user_id', true))"
        )
        assert policy in recorder.sql


def test_rls_downgrade_drops_policies_before_disabling_rls(monkeypatch) -> None:
    recorder = _run_downgrade(monkeypatch)

    for index, statement in enumerate(recorder.sql):
        if not statement.startswith("DROP POLICY"):
            continue
        table_name = statement.rsplit(" ON ", maxsplit=1)[1]
        no_force = f"ALTER TABLE {table_name} NO FORCE ROW LEVEL SECURITY"
        disable = f"ALTER TABLE {table_name} DISABLE ROW LEVEL SECURITY"
        assert recorder.sql[index + 1] == no_force
        assert recorder.sql[index + 2] == disable


def test_rls_downgrade_is_postgres_only(monkeypatch) -> None:
    recorder = _run_downgrade(monkeypatch, dialect_name="mysql")

    assert recorder.sql == []
