"""Unit tests for the dialect-portable SQL helpers in :mod:`neura.db.sql_dialect`."""

from __future__ import annotations

import pytest

from neura.db.sql_dialect import placeholder, placeholders, quote_ident, upsert_sql


class TestPlaceholder:
    def test_mysql_returns_percent_s(self) -> None:
        assert placeholder(1, "mysql") == "%s"
        assert placeholder(7, "mysql") == "%s"

    def test_postgres_uses_position(self) -> None:
        assert placeholder(1, "postgres") == "$1"
        assert placeholder(42, "postgres") == "$42"

    def test_postgres_position_zero_rejected(self) -> None:
        with pytest.raises(ValueError, match="must be >= 1"):
            placeholder(0, "postgres")

    def test_invalid_dialect_rejected(self) -> None:
        with pytest.raises(ValueError, match="dialect must be one of"):
            placeholder(1, "sqlite")


class TestPlaceholders:
    def test_mysql_run(self) -> None:
        assert placeholders(3, "mysql") == "%s, %s, %s"

    def test_postgres_run_starts_at_one(self) -> None:
        assert placeholders(3, "postgres") == "$1, $2, $3"

    def test_postgres_run_with_offset(self) -> None:
        assert placeholders(2, "postgres", start=4) == "$4, $5"

    def test_zero_count_returns_empty_string(self) -> None:
        assert placeholders(0, "mysql") == ""
        assert placeholders(0, "postgres") == ""

    def test_negative_count_rejected(self) -> None:
        with pytest.raises(ValueError, match="count must be >= 0"):
            placeholders(-1, "mysql")


class TestQuoteIdent:
    def test_mysql_uses_backticks(self) -> None:
        assert quote_ident("key", "mysql") == "`key`"
        assert quote_ident("order", "mysql") == "`order`"

    def test_postgres_uses_double_quotes(self) -> None:
        assert quote_ident("key", "postgres") == '"key"'
        assert quote_ident("order", "postgres") == '"order"'

    def test_mysql_escapes_inner_backticks(self) -> None:
        assert quote_ident("a`b", "mysql") == "`a``b`"

    def test_postgres_escapes_inner_double_quotes(self) -> None:
        assert quote_ident('a"b', "postgres") == '"a""b"'


class TestUpsertSqlMysql:
    def test_basic_upsert(self) -> None:
        sql = upsert_sql(
            table="users",
            insert_columns=["id", "email"],
            conflict_columns=["id"],
            update_columns=["email"],
            dialect="mysql",
        )
        assert sql == (
            "INSERT INTO users (id, email) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE email=VALUES(email)"
        )

    def test_quoted_column_uses_backticks(self) -> None:
        sql = upsert_sql(
            table="linear_teams",
            insert_columns=["id", "name", "key"],
            conflict_columns=["id"],
            update_columns=["name", "key"],
            dialect="mysql",
            quoted_columns={"key"},
        )
        assert "`key`" in sql
        assert sql.endswith("ON DUPLICATE KEY UPDATE name=VALUES(name), `key`=VALUES(`key`)")

    def test_no_update_columns_emits_insert_ignore(self) -> None:
        sql = upsert_sql(
            table="t",
            insert_columns=["id", "v"],
            conflict_columns=["id"],
            update_columns=[],
            dialect="mysql",
        )
        assert sql == "INSERT IGNORE INTO t (id, v) VALUES (%s, %s)"


class TestUpsertSqlPostgres:
    def test_basic_upsert(self) -> None:
        sql = upsert_sql(
            table="users",
            insert_columns=["id", "email"],
            conflict_columns=["id"],
            update_columns=["email"],
            dialect="postgres",
        )
        assert sql == (
            "INSERT INTO users (id, email) VALUES ($1, $2) "
            "ON CONFLICT (id) DO UPDATE SET email = EXCLUDED.email"
        )

    def test_multi_column_conflict_target(self) -> None:
        sql = upsert_sql(
            table="user_github_installations",
            insert_columns=["id", "user_id", "installation_id", "is_primary"],
            conflict_columns=["user_id", "installation_id"],
            update_columns=["is_primary"],
            dialect="postgres",
        )
        assert "ON CONFLICT (user_id, installation_id)" in sql
        assert "DO UPDATE SET is_primary = EXCLUDED.is_primary" in sql

    def test_quoted_column_uses_double_quotes(self) -> None:
        sql = upsert_sql(
            table="linear_teams",
            insert_columns=["id", "name", "key"],
            conflict_columns=["id"],
            update_columns=["name", "key"],
            dialect="postgres",
            quoted_columns={"key"},
        )
        assert '"key"' in sql
        assert "`key`" not in sql
        assert sql.endswith(
            'ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, "key" = EXCLUDED."key"'
        )

    def test_no_update_columns_emits_do_nothing(self) -> None:
        sql = upsert_sql(
            table="t",
            insert_columns=["id", "v"],
            conflict_columns=["id"],
            update_columns=[],
            dialect="postgres",
        )
        assert sql == "INSERT INTO t (id, v) VALUES ($1, $2) ON CONFLICT (id) DO NOTHING"

    def test_start_position_offsets_placeholders(self) -> None:
        sql = upsert_sql(
            table="t",
            insert_columns=["a", "b"],
            conflict_columns=["a"],
            update_columns=["b"],
            dialect="postgres",
            start_position=3,
        )
        assert "VALUES ($3, $4)" in sql


class TestUpsertSqlValidation:
    def test_empty_insert_columns_rejected(self) -> None:
        with pytest.raises(ValueError, match="at least one insert column"):
            upsert_sql(
                table="t",
                insert_columns=[],
                conflict_columns=["id"],
                update_columns=["x"],
                dialect="mysql",
            )

    def test_empty_conflict_columns_rejected(self) -> None:
        with pytest.raises(ValueError, match="at least one conflict column"):
            upsert_sql(
                table="t",
                insert_columns=["a"],
                conflict_columns=[],
                update_columns=["a"],
                dialect="postgres",
            )
