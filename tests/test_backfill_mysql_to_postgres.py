"""Unit tests for scripts/backfill_mysql_to_postgres.py.

These exercise the backfill orchestrator against in-memory adapters that
emulate MySQL (source) and Postgres (target) semantics — JSON-as-TEXT on the
source, JSONB-as-dict on the target, AUTO_INCREMENT vs BIGSERIAL.  They do
NOT spin up real databases; the live aiomysql/asyncpg adapters are exercised
end-to-end by the runbook against staging.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

# Load scripts/backfill_mysql_to_postgres.py without requiring scripts/ to be
# a Python package.
_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_mysql_to_postgres.py"
_SPEC = importlib.util.spec_from_file_location("backfill_mysql_to_postgres", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
backfill = importlib.util.module_from_spec(_SPEC)
sys.modules["backfill_mysql_to_postgres"] = backfill
_SPEC.loader.exec_module(backfill)


# ---------------------------------------------------------------------------
# In-memory adapters.
# ---------------------------------------------------------------------------


@dataclass
class _FakeTable:
    columns: list[str]
    column_types: dict[str, str]
    rows: list[dict[str, Any]] = field(default_factory=list)
    pk: str = "id"


class FakeMysqlSource:
    def __init__(self, tables: dict[str, _FakeTable]) -> None:
        self._tables = tables
        self.crash_after_rows: int | None = None
        self._rows_streamed = 0

    async def table_exists(self, table: str) -> bool:
        return table in self._tables

    async def column_types(self, table: str) -> dict[str, str]:
        return dict(self._tables[table].column_types)

    async def fetch_batch(
        self, table: str, columns: Sequence[str], after_id: int | None, limit: int
    ) -> list[dict[str, Any]]:
        t = self._tables[table]
        rows = sorted(t.rows, key=lambda r: r[t.pk])
        if after_id is not None:
            rows = [r for r in rows if isinstance(r[t.pk], int) and r[t.pk] > after_id]
        batch = rows[:limit]
        # Optional crash injection for resume tests: once the threshold is
        # crossed, raise on every subsequent call. The orchestrator must
        # have *some* batches succeed first (so a checkpoint is written),
        # so we only raise once at least one batch has streamed.
        if self.crash_after_rows is not None and self._rows_streamed >= self.crash_after_rows:
            raise RuntimeError("injected crash")
        self._rows_streamed += len(batch)
        return [dict(r) for r in batch]

    async def count(self, table: str) -> int:
        return len(self._tables[table].rows)

    async def sample(self, table: str, pk: str, n: int) -> list[dict[str, Any]]:
        return [dict(r) for r in self._tables[table].rows[:n]]


class FakePostgresTarget:
    """Emulates ON CONFLICT DO NOTHING + a per-table BIGSERIAL counter."""

    def __init__(self, tables: dict[str, _FakeTable]) -> None:
        self._tables = tables
        self.sequence_resets: dict[str, int] = {}

    async def table_exists(self, table: str) -> bool:
        return table in self._tables

    async def insert_batch(
        self,
        table: str,
        columns: Sequence[str],
        rows: Sequence[dict[str, Any]],
        json_columns: set[str],
        pk: str,
    ) -> None:
        t = self._tables[table]
        existing = {r[pk] for r in t.rows}
        for row in rows:
            pk_value = row.get(pk)
            if pk_value in existing:
                continue  # ON CONFLICT DO NOTHING.
            decoded = {}
            for col, value in row.items():
                if col in json_columns and isinstance(value, str):
                    try:
                        decoded[col] = json.loads(value)
                    except (ValueError, TypeError):
                        decoded[col] = value
                else:
                    decoded[col] = value
            t.rows.append(decoded)
            existing.add(pk_value)

    async def reset_sequence(self, table: str, pk: str) -> None:
        rows = self._tables[table].rows
        if not rows:
            return
        max_id = max((r[pk] for r in rows if isinstance(r[pk], int)), default=0)
        self.sequence_resets[table] = max_id

    async def count(self, table: str) -> int:
        return len(self._tables[table].rows)

    async def fetch_by_pk(self, table: str, pk: str, value: Any) -> dict[str, Any] | None:
        for row in self._tables[table].rows:
            if row.get(pk) == value:
                return dict(row)
        return None

    def insert_local(self, table: str, row: dict[str, Any]) -> int:
        """Stand-in for an INSERT that uses the bigserial — assigns max_id+1."""
        t = self._tables[table]
        next_id = self.sequence_resets.get(table, 0) + 1
        row = {**row, t.pk: next_id}
        t.rows.append(row)
        self.sequence_resets[table] = next_id
        return next_id


# ---------------------------------------------------------------------------
# Fixtures.
# ---------------------------------------------------------------------------


def _agent_sessions_table(rows: list[Mapping[str, Any]] | None = None) -> _FakeTable:
    return _FakeTable(
        columns=["id", "agent_name", "metadata_json", "is_active"],
        column_types={
            "id": "bigint",
            "agent_name": "varchar(100)",
            "metadata_json": "json",
            "is_active": "tinyint(1)",
        },
        rows=[dict(r) for r in (rows or [])],
    )


def _make_pair(rows_per_side: int = 10) -> tuple[FakeMysqlSource, FakePostgresTarget]:
    src_rows = [
        {
            "id": i,
            "agent_name": f"agent-{i}",
            "metadata_json": {"k": i},
            "is_active": 1 if i % 2 == 0 else 0,
        }
        for i in range(1, rows_per_side + 1)
    ]
    src = FakeMysqlSource({"agent_sessions": _agent_sessions_table(src_rows)})
    tgt = FakePostgresTarget({"agent_sessions": _agent_sessions_table()})
    return src, tgt


# ---------------------------------------------------------------------------
# Tests.
# ---------------------------------------------------------------------------


def test_table_order_is_fk_safe() -> None:
    """Parents must come before children for every known FK edge."""
    order = list(backfill.TABLE_ORDER)
    edges = [
        ("users", "projects"),
        ("projects", "project_members"),
        ("projects", "project_integrations"),
        ("projects", "project_scope_fks"),
        ("projects", "conversations"),
        ("conversations", "conversation_messages"),
        ("users", "user_linear_tokens"),
        ("users", "api_tokens"),
        ("repositories", "browser_tests"),
        ("browser_tests", "browser_test_runs"),
        ("github_app_config", "github_app_installations"),
        ("linear_teams", "linear_workflow_states"),
    ]
    for parent, child in edges:
        assert order.index(parent) < order.index(child), (parent, child)


def test_filter_table_order_handles_subset_and_resume() -> None:
    order = backfill.filter_table_order(
        backfill.TABLE_ORDER, only=["projects", "users"], resume=None
    )
    assert order == ["users", "projects"]  # respects canonical order, not arg order

    order = backfill.filter_table_order(backfill.TABLE_ORDER, only=None, resume=("projects", 100))
    assert order[0] == "projects"
    assert "users" not in order
    assert "conversation_messages" in order  # downstream tables still included


def test_parse_resume_validates_format() -> None:
    assert backfill.parse_resume(None) is None
    assert backfill.parse_resume("agent_sessions:42") == ("agent_sessions", 42)
    with pytest.raises(SystemExit):
        backfill.parse_resume("bad-no-colon")
    with pytest.raises(SystemExit):
        backfill.parse_resume("agent_sessions:not-an-int")


def test_coerce_row_serializes_json_and_casts_bool() -> None:
    out = backfill.coerce_row(
        {"id": 1, "metadata_json": {"k": "v"}, "is_active": 1},
        json_columns={"metadata_json"},
        bool_columns={"is_active"},
    )
    assert out["metadata_json"] == '{"k": "v"}'
    assert out["is_active"] is True
    assert out["id"] == 1


def test_detect_json_and_bool_columns_are_case_insensitive() -> None:
    types = {"a": "JSON", "b": "tinyint(1)", "c": "varchar(50)"}
    assert backfill.detect_json_columns(types) == {"a"}
    assert backfill.detect_bool_columns(types) == {"b"}


@pytest.mark.asyncio
async def test_backfill_is_idempotent(tmp_path: Path) -> None:
    src, tgt = _make_pair(rows_per_side=10)
    options = backfill.BackfillOptions(batch_size=3)
    checkpoint = tmp_path / "progress.json"

    await backfill.run_backfill(src, tgt, ["agent_sessions"], options, checkpoint_path=checkpoint)
    assert await tgt.count("agent_sessions") == 10

    # Second pass — every row should already exist; ON CONFLICT DO NOTHING.
    await backfill.run_backfill(src, tgt, ["agent_sessions"], options, checkpoint_path=checkpoint)
    assert await tgt.count("agent_sessions") == 10


@pytest.mark.asyncio
async def test_sequence_reset_lets_new_inserts_use_max_plus_one(tmp_path: Path) -> None:
    src, tgt = _make_pair(rows_per_side=10)
    options = backfill.BackfillOptions(batch_size=100)
    await backfill.run_backfill(src, tgt, ["agent_sessions"], options, checkpoint_path=None)
    assert tgt.sequence_resets["agent_sessions"] == 10
    # A subsequent INSERT without id should assign max_id+1 (== 11).
    new_id = tgt.insert_local(
        "agent_sessions",
        {"agent_name": "new", "metadata_json": {}, "is_active": True},
    )
    assert new_id == 11


@pytest.mark.asyncio
async def test_json_round_trips_to_jsonb() -> None:
    src, tgt = _make_pair(rows_per_side=3)
    await backfill.run_backfill(
        src, tgt, ["agent_sessions"], backfill.BackfillOptions(batch_size=10), None
    )
    for row in tgt._tables["agent_sessions"].rows:  # type: ignore[attr-defined]
        # FakePostgresTarget decodes the JSON-text emitted by coerce_row so
        # the value lands as a dict, the same way asyncpg's ::jsonb cast +
        # SELECT round trip would surface it.
        assert isinstance(row["metadata_json"], dict)
        assert row["metadata_json"] == {"k": row["id"]}
        assert isinstance(row["is_active"], bool)


@pytest.mark.asyncio
async def test_resume_after_crash_lands_all_rows(tmp_path: Path) -> None:
    src, tgt = _make_pair(rows_per_side=10)
    src.crash_after_rows = 5
    options = backfill.BackfillOptions(batch_size=3)
    checkpoint = tmp_path / "progress.json"

    with pytest.raises(RuntimeError, match="injected crash"):
        await backfill.run_backfill(
            src, tgt, ["agent_sessions"], options, checkpoint_path=checkpoint
        )

    # Checkpoint should record progress so we can resume.
    progress = json.loads(checkpoint.read_text())
    last_id = progress["tables"]["agent_sessions"]["last_id"]
    assert last_id is not None and 0 < last_id < 10

    # Fresh source (uncrash), resume from the checkpoint.
    src2 = FakeMysqlSource(
        {
            "agent_sessions": _agent_sessions_table(
                [
                    {
                        "id": i,
                        "agent_name": f"agent-{i}",
                        "metadata_json": {"k": i},
                        "is_active": 1 if i % 2 == 0 else 0,
                    }
                    for i in range(1, 11)
                ]
            )
        }
    )
    await backfill.run_backfill(
        src2,
        tgt,
        ["agent_sessions"],
        options,
        checkpoint_path=checkpoint,
        resume=("agent_sessions", last_id),
    )
    assert await tgt.count("agent_sessions") == 10


@pytest.mark.asyncio
async def test_verify_detects_count_mismatch() -> None:
    src, tgt = _make_pair(rows_per_side=10)
    # Drop the last row from the target before verifying — count mismatch
    # must surface as an error.
    tgt._tables["agent_sessions"].rows = tgt._tables[  # type: ignore[attr-defined]
        "agent_sessions"
    ].rows[:0]
    errs = await backfill.verify_table("agent_sessions", src, tgt, sample_size=5, pk_column="id")
    assert errs and "mysql=10" in errs[0]


@pytest.mark.asyncio
async def test_verify_passes_after_full_backfill(tmp_path: Path) -> None:
    src, tgt = _make_pair(rows_per_side=10)
    await backfill.run_backfill(
        src, tgt, ["agent_sessions"], backfill.BackfillOptions(batch_size=4), None
    )
    errs = await backfill.verify_table("agent_sessions", src, tgt, sample_size=5, pk_column="id")
    assert errs == []


@pytest.mark.asyncio
async def test_dry_run_does_not_write() -> None:
    src, tgt = _make_pair(rows_per_side=5)
    await backfill.run_backfill(
        src,
        tgt,
        ["agent_sessions"],
        backfill.BackfillOptions(batch_size=10, dry_run=True),
        None,
    )
    assert await tgt.count("agent_sessions") == 0


def test_list_tables_cli(capsys: pytest.CaptureFixture[str]) -> None:
    rc = backfill.main(["--list-tables"])
    assert rc == 0
    out = capsys.readouterr().out.splitlines()
    assert out == list(backfill.TABLE_ORDER)


def test_cli_requires_urls_unless_listing(capsys: pytest.CaptureFixture[str]) -> None:
    rc = backfill.main([])
    assert rc == 2
    err = capsys.readouterr().err
    assert "MYSQL_URL" in err and "POSTGRES_URL" in err
