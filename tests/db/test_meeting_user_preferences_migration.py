"""Static checks for the Phase 3 meeting preferences migration."""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from typing import Any

import sqlalchemy as sa


class _Recorder:
    def __init__(self) -> None:
        self.tables: dict[str, tuple[Any, ...]] = {}
        self.indexes: dict[str, tuple[str, tuple[str, ...]]] = {}
        self.foreign_keys: dict[
            str,
            tuple[str, str, tuple[str, ...], tuple[str, ...], str | None],
        ] = {}
        self.sql: list[str] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    def create_table(self, name: str, *items: Any, **kwargs: Any) -> None:
        self.tables[name] = items

    def create_index(self, name: str, table_name: str, columns: list[str], **kwargs: Any) -> None:
        self.indexes[name] = (table_name, tuple(columns))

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
            kwargs.get("ondelete"),
        )

    def drop_index(self, *args: Any, **kwargs: Any) -> None:
        pass

    def drop_table(self, *args: Any, **kwargs: Any) -> None:
        pass

    def drop_constraint(self, *args: Any, **kwargs: Any) -> None:
        pass

    def execute(self, statement: str) -> None:
        self.sql.append(statement)


def _migration():
    return importlib.import_module("neura.db.migrations.versions.030_meeting_user_preferences")


def _columns(items: tuple[Any, ...]) -> dict[str, sa.Column]:
    return {item.name: item for item in items if isinstance(item, sa.Column)}


def test_meeting_preference_tables_allow_fixture_user_ids(monkeypatch) -> None:
    migration = _migration()
    recorder = _Recorder()
    monkeypatch.setattr(migration, "op", recorder)
    monkeypatch.setattr("neura.db.migrations.dialect_helpers.op", recorder)

    migration.upgrade()

    preference_items = recorder.tables["meeting_user_preferences"]
    delivery_items = recorder.tables["meeting_brief_deliveries"]
    preference_columns = _columns(preference_items)
    delivery_columns = _columns(delivery_items)

    assert str(preference_columns["user_id"].type) == "VARCHAR(36)"
    assert str(delivery_columns["user_id"].type) == "VARCHAR(36)"
    assert not recorder.foreign_keys
    assert not [item for item in delivery_items if isinstance(item, sa.ForeignKeyConstraint)]
