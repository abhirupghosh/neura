"""Static checks for migration ``075_github_pr_details`` lock behaviour.

Same ``_Recorder``-over-``op`` pattern as
``tests/db/test_website_inquiry_migration.py``: CI has no Postgres for the
Alembic tree, so the migration's *shape* is locked here. What matters is
lock scope on the hot ``github_prs`` / ``github_pr_comments`` tables: no
plain ``CREATE INDEX`` on them inside the migration transaction, and the
``ADD COLUMN`` s run under a ``lock_timeout``.
"""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest

HOT_TABLES = {"github_prs", "github_pr_comments"}


class _Recorder:
    """Records ``op`` calls in order, tagging each with in/out of a transaction."""

    def __init__(self) -> None:
        self.events: list[tuple[str, bool, Any]] = []
        self._autocommit = False

    # -- context -----------------------------------------------------
    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    def get_context(self) -> _Recorder:
        return self

    @contextmanager
    def autocommit_block(self) -> Iterator[None]:
        self._autocommit = True
        try:
            yield
        finally:
            self._autocommit = False

    def _record(self, kind: str, payload: Any) -> None:
        self.events.append((kind, self._autocommit, payload))

    # -- ops ---------------------------------------------------------
    def execute(self, statement: Any) -> None:
        self._record("sql", str(statement))

    def add_column(self, table: str, column: Any) -> None:
        self._record("add_column", table)

    def drop_column(self, table: str, name: str) -> None:
        self._record("drop_column", table)

    def create_table(self, name: str, *items: Any, **kwargs: Any) -> None:
        self._record("create_table", name)

    def drop_table(self, name: str) -> None:
        self._record("drop_table", name)

    def create_index(self, name: str, table: str, columns: list[Any], **kwargs: Any) -> None:
        self._record("create_index", (name, table))

    def drop_index(self, name: str, table_name: str | None = None, **kwargs: Any) -> None:
        self._record("drop_index", (name, table_name))


def _run(direction: str, monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    module = importlib.import_module("neura.db.migrations.versions.075_github_pr_details")
    recorder = _Recorder()
    monkeypatch.setattr(module, "op", recorder)
    getattr(module, direction)()
    return recorder


def test_no_in_transaction_index_on_hot_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _run("upgrade", monkeypatch)
    in_tx_indexes = [p for k, auto, p in rec.events if k == "create_index" and not auto]
    assert all(table not in HOT_TABLES for _name, table in in_tx_indexes)
    in_tx_sql = [p for k, auto, p in rec.events if k == "sql" and not auto]
    assert not any("CREATE INDEX" in sql for sql in in_tx_sql)


def test_hot_table_indexes_are_concurrent_and_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run("upgrade", monkeypatch)
    concurrent = [p for k, auto, p in rec.events if k == "sql" and auto and "CREATE" in p]
    assert len(concurrent) == 2
    for sql in concurrent:
        assert "CREATE INDEX CONCURRENTLY IF NOT EXISTS" in sql
    by_name = {sql.split()[6]: sql for sql in concurrent}
    assert "ON github_prs (merge_commit_sha)" in by_name["idx_github_prs_merge_commit_sha"]
    reply = by_name["idx_github_pr_comments_reply_to"]
    assert "ON github_pr_comments (in_reply_to_id)" in reply
    assert "kind = 'review_comment'" in reply
    # The concurrent block runs last, after the columns it indexes exist.
    last_tx = max(i for i, (_k, auto, _p) in enumerate(rec.events) if not auto)
    first_auto = min(i for i, (_k, auto, _p) in enumerate(rec.events) if auto)
    assert first_auto > last_tx


def test_column_adds_run_under_lock_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _run("upgrade", monkeypatch)
    kinds = [(k, p) for k, _auto, p in rec.events]
    timeout_at = next(i for i, (k, p) in enumerate(kinds) if k == "sql" and "lock_timeout" in p)
    first_add = next(i for i, (k, _p) in enumerate(kinds) if k == "add_column")
    assert timeout_at < first_add


def test_downgrade_drops_concurrent_indexes_outside_the_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _run("downgrade", monkeypatch)
    dropped = [p for k, auto, p in rec.events if k == "sql" and auto]
    assert dropped == [
        "DROP INDEX CONCURRENTLY IF EXISTS idx_github_pr_comments_reply_to",
        "DROP INDEX CONCURRENTLY IF EXISTS idx_github_prs_merge_commit_sha",
    ]
    in_tx_drops = [p for k, auto, p in rec.events if k == "drop_index" and not auto]
    assert all(table not in HOT_TABLES for _name, table in in_tx_drops)
    assert sum(1 for k, _a, _p in rec.events if k == "drop_column") == 6
