"""Validate migration 049: nullable ``content_blocks`` on conversation_messages.

This is a metadata-level test (no live Postgres required). It asserts:

1. The migration module declares the correct ``revision`` / ``down_revision``
   pair so Alembic can chain it after 048.
2. ``upgrade()`` adds a single nullable ``content_blocks`` column and
   ``downgrade()`` drops it — captured via a tiny fake ``op`` so the test
   runs without a database connection.
"""

from __future__ import annotations

import importlib
from typing import Any

import sqlalchemy as sa


def _load_migration() -> Any:
    return importlib.import_module(
        "neura.db.migrations.versions.049_conversation_message_content_blocks"
    )


class _RecordingOp:
    def __init__(self) -> None:
        self.added: list[tuple[str, sa.Column]] = []
        self.dropped: list[tuple[str, str]] = []

    def add_column(self, table_name: str, column: sa.Column) -> None:
        self.added.append((table_name, column))

    def drop_column(self, table_name: str, column_name: str) -> None:
        self.dropped.append((table_name, column_name))


def test_revision_chain() -> None:
    mig = _load_migration()
    assert mig.revision == "049"
    assert mig.down_revision == "048"
    assert mig.branch_labels is None
    assert mig.depends_on is None
    assert callable(mig.upgrade)
    assert callable(mig.downgrade)


def test_upgrade_adds_nullable_content_blocks(monkeypatch) -> None:
    mig = _load_migration()
    recording = _RecordingOp()
    monkeypatch.setattr(mig, "op", recording)

    mig.upgrade()

    assert len(recording.added) == 1
    table_name, column = recording.added[0]
    assert table_name == "conversation_messages"
    assert column.name == "content_blocks"
    assert column.nullable is True


def test_downgrade_drops_content_blocks(monkeypatch) -> None:
    mig = _load_migration()
    recording = _RecordingOp()
    monkeypatch.setattr(mig, "op", recording)

    mig.downgrade()

    assert recording.dropped == [("conversation_messages", "content_blocks")]
