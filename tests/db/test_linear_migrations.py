"""Tests for Linear-related Alembic migrations."""

from __future__ import annotations

import importlib

import sqlalchemy as sa


def _noop(*args, **kwargs) -> None:  # noqa: ANN002, ANN003
    return None


class TestLinearUserTokensMigration:
    """Regression tests for migration 007_user_linear_tokens."""

    def test_refresh_token_has_no_server_default(self, monkeypatch) -> None:
        migration = importlib.import_module("neura.db.migrations.versions.007_user_linear_tokens")
        captured: dict[str, sa.Column] = {}

        def fake_create_table(
            name: str,
            *columns: sa.Column,
            **kwargs,
        ) -> None:
            assert name == "user_linear_tokens"
            captured.update({column.name: column for column in columns})

        monkeypatch.setattr(migration.op, "create_table", fake_create_table)
        monkeypatch.setattr(migration.op, "create_index", _noop)
        monkeypatch.setattr(migration.op, "create_foreign_key", _noop)

        migration.upgrade()

        refresh_token = captured["refresh_token"]
        assert refresh_token.server_default is None
        assert refresh_token.nullable is False
