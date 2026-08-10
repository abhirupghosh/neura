"""Static checks for migration ``068_website_inquiries`` (project 030).

Same ``_Recorder``-over-``op`` pattern as
``tests/db/test_org_brain_migration.py``: CI has no Postgres for the
Alembic tree, so the migration's *shape* is locked here instead.

The column names are load-bearing beyond this table — the repository
binds them positionally in raw SQL, and the ingest contract is pinned
across two repos — so a rename should break a test, not a deploy.
"""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from typing import Any

import sqlalchemy as sa


class _Recorder:
    """Records what the migration asked ``op`` to do."""

    def __init__(self, dialect: str = "postgresql") -> None:
        self._dialect = dialect
        self.tables: dict[str, tuple[Any, ...]] = {}
        self.indexes: dict[str, tuple[str, tuple[str, ...], bool]] = {}
        self.dropped_tables: list[str] = []
        self.dropped_indexes: list[str] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect))

    def create_table(self, name: str, *items: Any, **kwargs: Any) -> None:
        self.tables[name] = items

    def create_index(
        self,
        name: str,
        table_name: str,
        columns: list[Any],
        unique: bool = False,
        **kwargs: Any,
    ) -> None:
        self.indexes[name] = (table_name, tuple(str(col) for col in columns), unique)

    def drop_table(self, name: str) -> None:
        self.dropped_tables.append(name)

    def drop_index(self, name: str, table_name: str | None = None, **kwargs: Any) -> None:
        self.dropped_indexes.append(name)

    def execute(self, statement: Any) -> None:
        raise AssertionError(f"unexpected raw SQL in migration 068: {statement}")


def _migration():
    return importlib.import_module("neura.db.migrations.versions.068_website_inquiries")


def _migration_069():
    return importlib.import_module("neura.db.migrations.versions.069_website_inquiries_received_at")


def _run(monkeypatch, *, dialect: str = "postgresql", direction: str = "upgrade") -> _Recorder:
    migration = _migration()
    recorder = _Recorder(dialect)
    monkeypatch.setattr(migration, "op", recorder)
    getattr(migration, direction)()
    return recorder


def _run_069(monkeypatch, *, dialect: str = "postgresql", direction: str = "upgrade") -> _Recorder:
    migration = _migration_069()
    recorder = _Recorder(dialect)
    monkeypatch.setattr(migration, "op", recorder)
    getattr(migration, direction)()
    return recorder


def _columns(items: tuple[Any, ...]) -> dict[str, sa.Column]:
    return {item.name: item for item in items if isinstance(item, sa.Column)}


def _checks(items: tuple[Any, ...]) -> dict[str, str]:
    return {
        item.name: str(item.sqltext)
        for item in items
        if isinstance(item, sa.CheckConstraint) and item.name
    }


def _uniques(items: tuple[Any, ...]) -> dict[str, tuple[str, ...]]:
    return {
        item.name: tuple(str(col) for col in getattr(item, "_pending_colargs", ()))
        for item in items
        if isinstance(item, sa.UniqueConstraint)
    }


def test_revision_chains_from_067(monkeypatch) -> None:
    migration = _migration()
    assert migration.revision == "068_website_inquiries"
    assert migration.down_revision == "067_ticket_id_github"


def test_creates_only_the_website_inquiries_table(monkeypatch) -> None:
    recorder = _run(monkeypatch)
    assert set(recorder.tables) == {"website_inquiries"}


def test_column_set_matches_the_row_mirror(monkeypatch) -> None:
    recorder = _run(monkeypatch)
    columns = _columns(recorder.tables["website_inquiries"])
    assert set(columns) == {
        "id",
        "request_id",
        "form_type",
        "name",
        "work_email",
        "company",
        "systems",
        "topic",
        "message",
        "context",
        "submitted_at",
        "received_at",
        "posthog_snapshot",
        "posthog_snapshot_at",
        "processing_status",
        "created_at",
    }

    for required in ("request_id", "form_type", "name", "work_email", "company"):
        assert columns[required].nullable is False, required
    for optional in ("systems", "topic", "message", "submitted_at", "posthog_snapshot"):
        assert columns[optional].nullable is True, optional

    # submitted_at is sender-stamped and advisory; received_at is ours.
    assert columns["received_at"].nullable is False
    assert "now()" in str(columns["received_at"].server_default.arg)


def test_request_id_is_unique(monkeypatch) -> None:
    """The whole idempotency story rests on this constraint."""
    recorder = _run(monkeypatch)
    uniques = _uniques(recorder.tables["website_inquiries"])
    assert uniques == {"uq_website_inquiries_request_id": ("request_id",)}


def test_check_constraints_pin_the_enums(monkeypatch) -> None:
    recorder = _run(monkeypatch)
    checks = _checks(recorder.tables["website_inquiries"])
    assert checks["ck_website_inquiries_form_type"] == "form_type IN ('demo', 'contact')"
    assert checks["ck_website_inquiries_processing_status"] == (
        "processing_status IN ('pending', 'snapshot_done', 'snapshot_skipped', 'snapshot_failed')"
    )


def test_indexes(monkeypatch) -> None:
    recorder = _run(monkeypatch)
    assert recorder.indexes == {
        "ix_website_inquiries_created_at": (
            "website_inquiries",
            ("created_at DESC",),
            False,
        ),
        "ix_website_inquiries_processing_status": (
            "website_inquiries",
            ("processing_status",),
            False,
        ),
    }


def test_downgrade_drops_indexes_then_table(monkeypatch) -> None:
    recorder = _run(monkeypatch, direction="downgrade")
    assert recorder.dropped_tables == ["website_inquiries"]
    assert recorder.dropped_indexes == [
        "ix_website_inquiries_processing_status",
        "ix_website_inquiries_created_at",
    ]


def test_non_postgres_dialect_is_a_no_op(monkeypatch) -> None:
    """The ``_is_postgres()`` guard the sibling migrations all carry."""
    up = _run(monkeypatch, dialect="mysql")
    assert up.tables == {}
    down = _run(monkeypatch, dialect="mysql", direction="downgrade")
    assert down.dropped_tables == []


# ---------------------------------------------------------------------------
# 069 — the index the list endpoint actually reads through
# ---------------------------------------------------------------------------


def test_069_chains_from_068(monkeypatch) -> None:
    migration = _migration_069()
    assert migration.revision == "069_inquiries_received_at"
    # alembic_version.version_num is varchar(32) — a longer id fails the
    # stamp UPDATE after the DDL has already run.
    assert len(migration.revision) <= 32
    assert migration.down_revision == "068_website_inquiries"


def test_069_indexes_the_list_ordering_exactly(monkeypatch) -> None:
    """068 indexed created_at, which nothing sorts by. The list endpoint
    orders `received_at DESC, id DESC`, so the index has to name that
    key pair or every page is a seq scan plus a sort."""
    recorder = _run_069(monkeypatch)
    assert recorder.indexes == {
        "ix_website_inquiries_received_at": (
            "website_inquiries",
            ("received_at DESC", "id DESC"),
            False,
        ),
    }


def test_069_creates_no_tables(monkeypatch) -> None:
    recorder = _run_069(monkeypatch)
    assert recorder.tables == {}


def test_069_downgrade_drops_only_its_own_index(monkeypatch) -> None:
    recorder = _run_069(monkeypatch, direction="downgrade")
    assert recorder.dropped_indexes == ["ix_website_inquiries_received_at"]
    assert recorder.dropped_tables == []


def test_069_non_postgres_dialect_is_a_no_op(monkeypatch) -> None:
    up = _run_069(monkeypatch, dialect="mysql")
    assert up.indexes == {}
    down = _run_069(monkeypatch, dialect="mysql", direction="downgrade")
    assert down.dropped_indexes == []
