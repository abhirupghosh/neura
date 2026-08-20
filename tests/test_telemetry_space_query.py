"""Unit tests for twin-city ``list_space_touches`` fallbacks.

The 3D reconstruction reads fact tables first. Production sessions were
ingested before 009/011, so those tables are empty (or missing) while
``telemetry_events`` still holds the Read/Edit payloads. These tests
drive the repository with a fake pool — no live Postgres required.
"""

from __future__ import annotations

from datetime import UTC, datetime

from neura.db.repositories.telemetry_repo import TelemetrySessionRepository

_T0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)

_CLAUDE_READ = {
    "type": "assistant",
    "cwd": "/home/abhirup/data/code/neura",
    "message": {
        "content": [
            {
                "type": "tool_use",
                "name": "Read",
                "input": {
                    "file_path": ("/home/abhirup/data/code/neura/src/neura/config.py")
                },
            }
        ]
    },
}


class UndefinedTableError(Exception):
    sqlstate = "42P01"


class _FakePool:
    dialect = "postgres"

    def __init__(self, by_table: dict[str, list | BaseException]) -> None:
        self.by_table = by_table
        self.queries: list[str] = []

    async def execute(self, query: str, args: tuple = ()) -> list:  # noqa: ARG002
        self.queries.append(query)
        if "telemetry_fact_knowledge_touch" in query:
            key = "knowledge_touch"
        elif "telemetry_fact_file_access" in query:
            key = "file_access"
        elif "telemetry_events" in query:
            key = "events"
        else:
            raise AssertionError(f"unexpected query: {query}")
        result = self.by_table[key]
        if isinstance(result, BaseException):
            raise result
        return result


def _sessions(pool: _FakePool) -> TelemetrySessionRepository:
    return TelemetrySessionRepository(pool)  # type: ignore[arg-type]


async def test_space_falls_back_to_raw_events_when_facts_empty() -> None:
    pool = _FakePool(
        {
            "knowledge_touch": [],
            "file_access": [],
            "events": [
                {
                    "payload": _CLAUDE_READ,
                    "occurred_at": _T0,
                    "session_id": "s1",
                    "seq": 0,
                    "provider": "claude",
                    "repo_name": "neura",
                    "cwd": "/home/abhirup/data/code/neura",
                }
            ],
        }
    )
    rows = await _sessions(pool).list_space_touches(user_id="u1", session_id="s1")
    assert len(rows) == 1
    assert rows[0]["locator"] == "src/neura/config.py"
    assert rows[0]["kind"] == "file"
    assert rows[0]["action"] == "read"
    events_sql = next(q for q in pool.queries if "telemetry_events" in q)
    assert "pg_column_size" in events_sql
    assert "e.type IN" in events_sql


async def test_space_skips_event_scan_when_knowledge_touch_has_rows() -> None:
    pool = _FakePool(
        {
            "knowledge_touch": [
                {
                    "locator": "src/main.py",
                    "kind": "file",
                    "action": "edit",
                    "occurred_at": _T0,
                    "session_id": "s1",
                }
            ],
            "file_access": [],
            "events": [],
        }
    )
    rows = await _sessions(pool).list_space_touches(user_id="u1", session_id="s1")
    assert rows[0]["locator"] == "src/main.py"
    assert not any("telemetry_events" in q for q in pool.queries)
    assert not any("telemetry_fact_file_access" in q for q in pool.queries)


async def test_space_falls_back_to_events_when_fact_tables_missing() -> None:
    pool = _FakePool(
        {
            "knowledge_touch": UndefinedTableError("missing"),
            "file_access": UndefinedTableError("missing"),
            "events": [
                {
                    "payload": _CLAUDE_READ,
                    "occurred_at": _T0,
                    "session_id": "s1",
                    "seq": 0,
                    "provider": "claude",
                    "repo_name": "neura",
                    "cwd": "/home/abhirup/data/code/neura",
                }
            ],
        }
    )
    rows = await _sessions(pool).list_space_touches(user_id="u1", session_id="s1")
    assert rows[0]["locator"] == "src/neura/config.py"


async def test_session_memory_null_keys_cast_text_params() -> None:
    pool = _FakePool({"knowledge_touch": [], "file_access": [], "events": []})
    rows = await _sessions(pool).list_session_memory(
        session_id="s1",
        user_id="u1",
        provider="claude",
        cwd=None,
        repo_name=None,
    )
    assert rows == []
    sql = next(q for q in pool.queries if "kind = 'memory'" in q)
    assert "%s::text IS NOT NULL" in sql
    assert pool.queries  # typed nulls, not a 500
