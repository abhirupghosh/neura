"""Static checks for the Phase 0 org-brain schema migration."""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


class _Recorder:
    def __init__(self) -> None:
        self.tables: dict[str, tuple[Any, ...]] = {}
        self.indexes: dict[str, tuple[str, tuple[str, ...], bool]] = {}
        self.foreign_keys: dict[str, tuple[str, str, tuple[str, ...], tuple[str, ...]]] = {}
        self.dropped_tables: list[str] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name="mysql"))

    def create_table(self, name: str, *items: Any, **kwargs: Any) -> None:
        self.tables[name] = items

    def create_index(
        self,
        name: str,
        table_name: str,
        columns: list[str],
        unique: bool = False,
        **kwargs: Any,
    ) -> None:
        self.indexes[name] = (table_name, tuple(columns), unique)

    def create_foreign_key(
        self,
        name: str,
        source_table: str,
        referent_table: str,
        local_cols: list[str],
        remote_cols: list[str],
        **kwargs: Any,
    ) -> None:
        self.foreign_keys[name] = (
            source_table,
            referent_table,
            tuple(local_cols),
            tuple(remote_cols),
        )

    def drop_table(self, name: str) -> None:
        self.dropped_tables.append(name)

    def execute(self, statement: str) -> None:
        raise AssertionError(f"unexpected SQL in mysql-mode static test: {statement}")


def _migration():
    return importlib.import_module("neura.db.migrations.versions.028_org_brain_schema")


def _columns(items: tuple[Any, ...]) -> dict[str, sa.Column]:
    return {item.name: item for item in items if isinstance(item, sa.Column)}


def _unique_constraints(items: tuple[Any, ...]) -> dict[str, tuple[str, ...]]:
    constraints = {}
    for item in items:
        if isinstance(item, sa.UniqueConstraint):
            pending_colargs = getattr(item, "_pending_colargs", ())
            constraints[item.name] = tuple(str(column) for column in pending_colargs)
    return constraints


def _run_upgrade(monkeypatch) -> _Recorder:
    migration = _migration()
    recorder = _Recorder()
    monkeypatch.setattr(migration, "op", recorder)
    monkeypatch.setattr("neura.db.migrations.dialect_helpers.op", recorder)

    migration.upgrade()

    return recorder


def test_org_brain_revision_creates_required_tables(monkeypatch) -> None:
    recorder = _run_upgrade(monkeypatch)

    assert set(recorder.tables) == {
        "ambiguous_reference",
        "edges",
        "edges_personal",
        "entities",
        "entities_personal",
        "enrich_queue",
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


def test_tenant_scoped_tables_default_to_neura(monkeypatch) -> None:
    recorder = _run_upgrade(monkeypatch)

    for table_name, items in recorder.tables.items():
        columns = _columns(items)
        assert columns["tenant_id"].nullable is False, table_name
        assert str(columns["tenant_id"].server_default.arg) == "platform", table_name


def test_personal_tables_use_ciphertext_payloads(monkeypatch) -> None:
    recorder = _run_upgrade(monkeypatch)

    personal_entities = _columns(recorder.tables["entities_personal"])
    personal_edges = _columns(recorder.tables["edges_personal"])

    for columns in (personal_entities, personal_edges):
        assert "payload_ciphertext" in columns
        assert "payload_key_id" in columns
        assert "payload_key_version" in columns
        assert "payload_algorithm" in columns
        assert "properties" not in columns
        assert "metadata" not in columns

    assert "metadata_ciphertext" in personal_entities


def test_json_columns_compile_to_postgres_jsonb(monkeypatch) -> None:
    recorder = _run_upgrade(monkeypatch)
    postgres_dialect = postgresql.dialect()

    entities = _columns(recorder.tables["entities"])
    typed_facts = _columns(recorder.tables["typed_facts"])
    assert isinstance(entities["properties"].type.dialect_impl(postgres_dialect), postgresql.JSONB)
    assert isinstance(typed_facts["value"].type.dialect_impl(postgres_dialect), postgresql.JSONB)


def test_required_constraints_and_indexes_are_present(monkeypatch) -> None:
    recorder = _run_upgrade(monkeypatch)

    assert _unique_constraints(recorder.tables["entities"])["uq_entities_tenant_type_slug"] == (
        "tenant_id",
        "entity_type",
        "slug",
    )
    assert _unique_constraints(recorder.tables["person_identifier"])[
        "uq_person_identifier_provider_value"
    ] == ("tenant_id", "provider", "value")
    assert _unique_constraints(recorder.tables["fact_schema"])["uq_fact_schema_tenant_key"] == (
        "tenant_id",
        "fact_key",
    )

    assert recorder.indexes["idx_edges_from_to_type"] == (
        "edges",
        ("from_entity_id", "to_entity_id", "edge_type"),
        False,
    )
    assert recorder.indexes["uq_edges_source_edge"] == (
        "edges",
        ("tenant_id", "source", "source_id", "from_entity_id", "to_entity_id", "edge_type"),
        True,
    )
    assert recorder.indexes["idx_ingest_events_queue"] == (
        "ingest_events",
        ("tenant_id", "status", "next_attempt_at"),
        False,
    )
    assert recorder.indexes["idx_enrich_queue_status_tenant"] == (
        "enrich_queue",
        ("tenant_id", "status", "priority", "next_attempt_at"),
        False,
    )
    assert recorder.indexes["idx_ambiguous_reference_status"] == (
        "ambiguous_reference",
        ("tenant_id", "status", "created_at"),
        False,
    )
    assert recorder.indexes["idx_retrieval_audit_user_time"] == (
        "retrieval_audit_log",
        ("asker_user_id", "retrieved_at"),
        False,
    )
    assert recorder.indexes["idx_redactions_target"] == (
        "redactions",
        ("tenant_id", "target_type", "target_id"),
        False,
    )


def test_downgrade_drops_tables_in_reverse_dependency_order(monkeypatch) -> None:
    migration = _migration()
    recorder = _Recorder()
    monkeypatch.setattr(migration, "op", recorder)
    monkeypatch.setattr("neura.db.migrations.dialect_helpers.op", recorder)

    migration.downgrade()

    assert recorder.dropped_tables == [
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
    ]
