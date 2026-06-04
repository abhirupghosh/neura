"""Focused tests for the database-view repository row contract."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from neura.db.repositories.database_views import DatabaseViewRepository


class RecordingDatabase:
    dialect = "postgres"

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        if (
            "WITH candidate_sessions AS" in query
            and "INSERT INTO database_resource_project_links" in query
        ):
            return [
                {
                    "resource_family": "telemetry_session",
                    "resource_id": "ts1",
                    "project_id": "p1",
                    "resolution_source": "code_telemetry_repo_match",
                    "repo_full_name": "abhirupghosh/neura",
                }
            ]
        if "FROM database_annotation_fields" in query:
            return []
        if "FROM code_sessions cs" in query:
            return [self._execution_row("code_session", "cs1", self._project_id_from_args(args))]
        if "FROM code_session_events e" in query:
            return [
                self._execution_row("code_session_event", "cse1", self._project_id_from_args(args))
            ]
        if "FROM agent_actions a" in query:
            return [self._execution_row("agent_action", "aa1", self._project_id_from_args(args))]
        if "FROM agent_sessions s" in query:
            return [self._execution_row("agent_session", "as1", self._project_id_from_args(args))]
        if "FROM browser_test_runs r" in query:
            return [self._execution_row("browser_run", "br1", self._project_id_from_args(args))]
        if "FROM telemetry_events e" in query:
            return [self._execution_row("telemetry_event", "te1", self._project_id_from_args(args))]
        if "FROM telemetry_sessions s" in query:
            return [
                self._execution_row("telemetry_session", "ts1", self._project_id_from_args(args))
            ]
        if "FROM telemetry_fact_events fe" in query:
            project_id = args[0] if args and args[0] == "p1" else None
            return [
                {
                    "resource_family": "telemetry_fact",
                    "resource_id": "hour:2026-06-04 10:00:00+00:00:input_tokens:repo",
                    "project_id": project_id,
                    "row_values": {
                        "resource": "Telemetry Fact",
                        "name_or_id": "input_tokens 2026-06-04 10:00:00+00:00",
                        "project": project_id,
                        "repo": "neura",
                        "tool_or_runtime": "telemetry",
                        "status": "aggregate",
                        "started_or_created_at": datetime(2026, 6, 4, 10, tzinfo=UTC),
                        "finished_or_last_event_at": datetime(2026, 6, 4, 11, tzinfo=UTC),
                        "bucket": datetime(2026, 6, 4, 10, tzinfo=UTC),
                        "metric": "input_tokens",
                        "value": 42,
                    },
                },
                {
                    "resource_family": "telemetry_fact",
                    "resource_id": "hour:2026-06-04 10:00:00+00:00:events:repo",
                    "project_id": project_id,
                    "row_values": {
                        "resource": "Telemetry Fact",
                        "name_or_id": "events 2026-06-04 10:00:00+00:00",
                        "project": project_id,
                        "repo": "neura",
                        "tool_or_runtime": "telemetry",
                        "status": "aggregate",
                        "bucket": datetime(2026, 6, 4, 10, tzinfo=UTC),
                        "metric": "events",
                        "value": 7,
                    },
                },
            ]
        raise AssertionError(f"Unexpected query: {query}")

    @staticmethod
    def _project_id_from_args(args: tuple[Any, ...]) -> str | None:
        return args[0] if args and args[0] == "p1" else None

    @staticmethod
    def _execution_row(
        resource_family: str,
        resource_id: str,
        project_id: str | None,
    ) -> dict[str, Any]:
        return {
            "resource_family": resource_family,
            "resource_id": resource_id,
            "project_id": project_id,
            "row_values": {
                "resource": resource_family,
                "name_or_id": resource_id,
                "project": project_id,
                "status": "running",
            },
        }


@pytest.mark.asyncio
async def test_telemetry_fact_rows_are_user_scoped_and_filterable() -> None:
    db = RecordingDatabase()
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_fact"],
        filters={"field": "metric", "op": "eq", "value": "input_tokens"},
        sorts=[{"field": "value", "direction": "desc"}],
        limit=10,
    )

    assert result["total"] == 1
    row = result["rows"][0]
    assert row["id"].startswith("telemetry_fact:")
    assert row["resource_family"] == "telemetry_fact"
    assert row["project_id"] is None
    assert row["values"]["metric"] == "input_tokens"
    assert row["values"]["value"] == 42

    query, args = db.calls[-1]
    assert "WHERE fe.user_id = %s" in query
    assert "database_resource_project_links" not in query
    assert args == ("u1", 50)


@pytest.mark.asyncio
async def test_personal_telemetry_and_browser_runs_share_one_row_contract() -> None:
    db = RecordingDatabase()
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_session", "browser_run"],
        sorts=[{"field": "resource", "direction": "asc"}],
        limit=4,
    )

    assert result["total"] == 2
    assert [row["resource_family"] for row in result["rows"]] == [
        "browser_run",
        "telemetry_session",
    ]
    assert {row["project_id"] for row in result["rows"]} == {None}

    execution_calls = [
        (query, args)
        for query, args in db.calls
        if "FROM telemetry_sessions s" in query or "FROM browser_test_runs r" in query
    ]
    assert len(execution_calls) == 2
    telemetry_query, telemetry_args = execution_calls[0]
    browser_query, browser_args = execution_calls[1]
    assert "WHERE s.user_id = %s" in telemetry_query
    assert telemetry_args == ("u1", 20)
    assert "JOIN browser_tests t ON t.id = r.test_id" in browser_query
    assert "t.created_by = %s" in browser_query
    assert browser_args == ("u1", 20)


@pytest.mark.asyncio
async def test_project_telemetry_fact_rows_are_scoped_through_project_links() -> None:
    db = RecordingDatabase()
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        project_id="p1",
        resource_families=["telemetry_fact"],
        grouping={"field": "metric"},
        limit=5,
    )

    assert result["total"] == 2
    assert {row["project_id"] for row in result["rows"]} == {"p1"}
    assert result["groups"] == [
        {"field": "metric", "value": "input_tokens", "count": 1},
        {"field": "metric", "value": "events", "count": 1},
    ]

    query, args = db.calls[-1]
    assert "JOIN database_resource_project_links" in query
    assert "l.resource_family = 'telemetry_session'" in query
    assert "l.project_id = %s" in query
    assert args == ("p1", 25)


@pytest.mark.parametrize(
    ("resource_family", "expected_fragments"),
    [
        (
            "code_session",
            (
                "FROM code_sessions cs",
                "JOIN database_resource_project_links",
                "l.resource_family = 'code_session'",
                "l.resource_id = cs.id::text",
                "l.project_id = %s",
            ),
        ),
        (
            "code_session_event",
            (
                "FROM code_session_events e",
                "JOIN database_resource_project_links",
                "l.resource_family = 'code_session'",
                "l.resource_id = cs.id::text",
                "l.project_id = %s",
            ),
        ),
        (
            "agent_session",
            (
                "FROM agent_sessions s",
                "WHERE s.project_id = %s",
            ),
        ),
        (
            "agent_action",
            (
                "FROM agent_actions a",
                "JOIN agent_sessions s ON s.id = a.session_id",
                "WHERE s.project_id = %s",
            ),
        ),
        (
            "browser_run",
            (
                "FROM browser_test_runs r",
                "WHERE r.project_id = %s",
            ),
        ),
        (
            "telemetry_session",
            (
                "FROM telemetry_sessions s",
                "JOIN database_resource_project_links",
                "l.resource_family = 'telemetry_session'",
                "l.resource_id = s.id::text",
                "l.project_id = %s",
            ),
        ),
        (
            "telemetry_event",
            (
                "FROM telemetry_events e",
                "JOIN database_resource_project_links",
                "l.resource_family = 'telemetry_session'",
                "l.resource_id = s.id::text",
                "l.project_id = %s",
            ),
        ),
    ],
)
@pytest.mark.asyncio
async def test_project_rows_are_constrained_before_normalization(
    resource_family: str,
    expected_fragments: tuple[str, ...],
) -> None:
    db = RecordingDatabase()
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        project_id="p1",
        resource_families=[resource_family],
        limit=2,
    )

    assert result["total"] == 1
    assert result["rows"][0]["resource_family"] == resource_family
    assert result["rows"][0]["project_id"] == "p1"

    query, args = db.calls[-1]
    for fragment in expected_fragments:
        assert fragment in query
    assert args == ("p1", 10)


@pytest.mark.asyncio
async def test_telemetry_project_links_materialize_only_unambiguous_repo_matches() -> None:
    db = RecordingDatabase()
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    rows = await repo.materialize_telemetry_session_project_links(
        session_ids=["ts1", "ts2"],
        limit=100,
    )

    assert rows == [
        {
            "resource_family": "telemetry_session",
            "resource_id": "ts1",
            "project_id": "p1",
            "resolution_source": "code_telemetry_repo_match",
            "repo_full_name": "abhirupghosh/neura",
        }
    ]
    query, args = db.calls[-1]
    expected_fragments = (
        "WITH candidate_sessions AS",
        "FROM telemetry_sessions s",
        "s.id::text = ANY(%s)",
        "FROM project_integrations",
        "integration_type = 'github'",
        "config->>'repo_full_name'",
        "full_name_counts AS",
        "repo_name_counts AS",
        "fnc.project_count = 1",
        "rnc.project_count = 1",
        "INSERT INTO database_resource_project_links",
        "'code_telemetry_repo_match'",
    )
    for fragment in expected_fragments:
        assert fragment in query
    assert args == (["ts1", "ts2"], 100)


@pytest.mark.asyncio
async def test_telemetry_project_link_materialization_skips_empty_session_list() -> None:
    db = RecordingDatabase()
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    rows = await repo.materialize_telemetry_session_project_links(session_ids=[])

    assert rows == []
    assert db.calls == []
