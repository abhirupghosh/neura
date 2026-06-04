"""Focused tests for the database-view repository row contract.

The repository now compiles filter/sort/group/facets into SQL over the uniform
``row_values`` JSONB projection (the SQL path) and only falls back to the legacy
Python path when a view references an annotation field. These tests exercise
both paths with a query-type-aware in-memory fake that emulates the candidate
CTE round-trips (page / count / groups / facets) plus the legacy per-family
fragment fetches.
"""

from __future__ import annotations

from typing import Any

import pytest

from neura.db.repositories.database_views import DatabaseViewRepository


def _execution_row(
    resource_family: str,
    resource_id: str,
    project_id: str | None,
    **extra: Any,
) -> dict[str, Any]:
    values = {
        "resource": resource_family,
        "name_or_id": resource_id,
        "project": project_id,
        "status": "running",
        **extra,
    }
    return {
        "resource_family": resource_family,
        "resource_id": resource_id,
        "project_id": project_id,
        "row_values": values,
    }


class SqlPathDatabase:
    """In-memory fake that emulates the SQL-path candidate CTE round-trips.

    The fake does not interpret the compiled WHERE; instead each test seeds the
    page rows it expects the candidate set to yield, and the fake derives
    ``count`` / ``groups`` / ``facets`` from those same rows so the repository's
    wiring (normalize page rows, total from count, group/facet shaping) is what
    is under test.
    """

    dialect = "postgres"

    def __init__(self, page_rows: list[dict[str, Any]] | None = None) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self._page_rows = page_rows or []

    async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        if "FROM database_annotation_fields" in query:
            return []
        if "count(*) AS total" in query:
            return [{"total": len(self._page_rows)}]
        if "jsonb_each_text" in query:
            # Explode every row_values key/value into (key, value, count).
            counts: dict[tuple[str, str], int] = {}
            for row in self._page_rows:
                for key, value in row["row_values"].items():
                    if value is None:
                        continue
                    counts[(key, str(value))] = counts.get((key, str(value)), 0) + 1
            return [
                {"key": key, "value": value, "count": count}
                for (key, value), count in counts.items()
            ]
        if "SELECT row_values->>%s AS value" in query and "GROUP BY 1" in query:
            # The group-field slug is the SELECT's %s -- the first arg after the
            # single candidate-fragment param these tests seed.
            group_field = args[1] if len(args) >= 2 else None
            counts: dict[Any, int] = {}
            for row in self._page_rows:
                value = row["row_values"].get(str(group_field))
                counts[value] = counts.get(value, 0) + 1
            return [{"value": value, "count": count} for value, count in counts.items()]
        if "WITH candidates AS" in query and "SELECT * FROM candidates" in query:
            return list(self._page_rows)
        raise AssertionError(f"Unexpected query: {query}")


class PythonPathDatabase:
    """Fake for the annotation (Python) path: legacy per-family fragment fetches.

    Returns canned candidate superset rows keyed by which family fragment the
    query targets, plus annotation field/value lookups so annotation filtering
    and faceting can be exercised end to end.
    """

    dialect = "postgres"

    def __init__(self, annotation_value: str = "needs review") -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self._annotation_value = annotation_value

    async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        if "FROM database_annotation_fields" in query:
            return [
                {
                    "id": "f1",
                    "scope": "personal",
                    "owner_user_id": "u1",
                    "project_id": None,
                    "resource_family": "code_session",
                    "slug": "review_note",
                    "label": "Review Note",
                    "value_type": "text",
                    "validation_json": {},
                }
            ]
        if "FROM database_annotation_values" in query:
            return [
                {
                    "field_id": "f1",
                    "resource_family": "code_session",
                    "resource_id": "cs1",
                    "value_json": self._annotation_value,
                },
                {
                    "field_id": "f1",
                    "resource_family": "code_session",
                    "resource_id": "cs2",
                    "value_json": "looks good",
                },
            ]
        if "FROM code_sessions cs" in query:
            return [
                _execution_row("code_session", "cs1", None),
                _execution_row("code_session", "cs2", None),
            ]
        raise AssertionError(f"Unexpected query: {query}")


@pytest.mark.asyncio
async def test_sql_path_normalizes_rows_total_groups_and_facets() -> None:
    page_rows = [
        _execution_row("code_session", "cs1", "p1", runtime="codex"),
        _execution_row("code_session", "cs2", "p1", runtime="claude"),
    ]
    db = SqlPathDatabase(page_rows)
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        project_id="p1",
        resource_families=["code_session"],
        filters={"field": "status", "op": "eq", "value": "running"},
        sorts=[{"field": "name_or_id", "direction": "asc"}],
        grouping={"field": "status"},
        limit=10,
    )

    assert sorted(result.keys()) == [
        "annotation_fields",
        "facets",
        "groups",
        "rows",
        "total",
    ]
    assert result["total"] == 2
    assert [row["resource_family"] for row in result["rows"]] == [
        "code_session",
        "code_session",
    ]
    assert result["rows"][0]["values"]["status"] == "running"
    assert result["groups"] == [{"field": "status", "value": "running", "count": 2}]
    # status (enum) is faceted; runtime is a code_session enum -> faceted too.
    assert result["facets"]["status"] == [{"value": "running", "label": "running", "count": 2}]
    assert {bucket["value"] for bucket in result["facets"]["runtime"]} == {
        "codex",
        "claude",
    }


@pytest.mark.asyncio
async def test_sql_path_issues_candidate_cte_with_project_scope_first() -> None:
    db = SqlPathDatabase([_execution_row("code_session", "cs1", "p1")])
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    await repo.list_execution_rows(
        user_id="u1",
        project_id="p1",
        resource_families=["code_session"],
        limit=5,
    )

    page_query, page_args = next((q, a) for q, a in db.calls if "SELECT * FROM candidates" in q)
    assert "WITH candidates AS" in page_query
    assert "'code_session' AS resource_family" in page_query
    assert "JOIN database_resource_project_links" in page_query
    assert "l.resource_id = cs.id::text" in page_query
    assert "l.project_id = %s" in page_query
    # The candidate (project-scope) param leads, then the LIMIT.
    assert page_args[0] == "p1"
    assert page_args[-1] == 5


@pytest.mark.parametrize(
    ("resource_family", "expected_fragments"),
    [
        (
            "code_session",
            ("'code_session' AS resource_family", "l.resource_id = cs.id::text"),
        ),
        (
            "agent_session",
            ("'agent_session' AS resource_family", "WHERE s.project_id = %s"),
        ),
        (
            "browser_run",
            ("'browser_run' AS resource_family", "WHERE r.project_id = %s"),
        ),
        (
            "telemetry_session",
            (
                "'telemetry_session' AS resource_family",
                "l.resource_family = 'telemetry_session'",
            ),
        ),
    ],
)
@pytest.mark.asyncio
async def test_sql_path_family_fragments_are_scoped(
    resource_family: str,
    expected_fragments: tuple[str, ...],
) -> None:
    db = SqlPathDatabase([_execution_row(resource_family, "x1", "p1")])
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

    page_query, _ = next((q, a) for q, a in db.calls if "SELECT * FROM candidates" in q)
    for fragment in expected_fragments:
        assert fragment in page_query


@pytest.mark.asyncio
async def test_sql_path_no_filter_baseline_matches_candidate_rows() -> None:
    page_rows = [
        _execution_row("telemetry_session", "ts1", None),
        _execution_row("browser_run", "br1", None),
    ]
    db = SqlPathDatabase(page_rows)
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_session", "browser_run"],
        limit=10,
    )

    assert result["total"] == 2
    assert {row["resource_family"] for row in result["rows"]} == {
        "telemetry_session",
        "browser_run",
    }
    # An empty filter compiles to WHERE TRUE in the page + count queries.
    page_query, _ = next((q, a) for q, a in db.calls if "SELECT * FROM candidates" in q)
    assert "WHERE TRUE" in page_query


@pytest.mark.asyncio
async def test_sql_path_personal_scope_uses_owner_fragments() -> None:
    db = SqlPathDatabase([_execution_row("telemetry_session", "ts1", None)])
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_session"],
        limit=4,
    )

    page_query, page_args = next((q, a) for q, a in db.calls if "SELECT * FROM candidates" in q)
    assert "WHERE s.user_id = %s" in page_query
    assert "database_resource_project_links" not in page_query
    assert page_args[0] == "u1"


@pytest.mark.asyncio
async def test_annotation_referencing_view_uses_python_path() -> None:
    db = PythonPathDatabase()
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["code_session"],
        filters={"field": "annotation:f1", "op": "eq", "value": "needs review"},
        limit=10,
    )

    # The annotation filter selects only cs1; the Python path attached values.
    assert result["total"] == 1
    assert result["rows"][0]["resource_id"] == "cs1"
    assert result["rows"][0]["annotations"] == {"f1": "needs review"}
    assert result["rows"][0]["values"]["annotation:f1"] == "needs review"
    assert "facets" in result
    # The Python path issues a per-family fragment fetch with its own LIMIT,
    # never the candidates CTE.
    assert all("WITH candidates AS" not in q for q, _ in db.calls)
    assert any(
        "FROM code_sessions cs" in q and "ORDER BY cs.created_at DESC" in q for q, _ in db.calls
    )


@pytest.mark.asyncio
async def test_annotation_path_facets_exclude_non_faceted_fields() -> None:
    db = PythonPathDatabase()
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["code_session"],
        sorts=[{"field": "annotation:f1", "direction": "asc"}],
        limit=10,
    )

    # Both rows present (no filter); status is faceted, annotation text faceted.
    assert result["total"] == 2
    assert result["facets"]["status"] == [{"value": "running", "label": "running", "count": 2}]


@pytest.mark.asyncio
async def test_telemetry_project_links_materialize_only_unambiguous_repo_matches() -> None:
    class LinkDatabase:
        dialect = "postgres"

        def __init__(self) -> None:
            self.calls: list[tuple[str, tuple[Any, ...]]] = []

        async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
            self.calls.append((query, args))
            return [
                {
                    "resource_family": "telemetry_session",
                    "resource_id": "ts1",
                    "project_id": "p1",
                    "resolution_source": "code_telemetry_repo_match",
                    "repo_full_name": "abhirupghosh/neura",
                }
            ]

    db = LinkDatabase()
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
    class LinkDatabase:
        dialect = "postgres"

        def __init__(self) -> None:
            self.calls: list[tuple[str, tuple[Any, ...]]] = []

        async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
            self.calls.append((query, args))
            return []

    db = LinkDatabase()
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    rows = await repo.materialize_telemetry_session_project_links(session_ids=[])

    assert rows == []
    assert db.calls == []
