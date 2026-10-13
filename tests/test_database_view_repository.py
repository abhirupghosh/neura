"""Focused tests for the database-view repository row contract.

The repository compiles filter/sort/group/facets into SQL over the uniform
``row_values`` JSONB projection (the SQL path) and only falls back to the legacy
Python path when a view references an annotation field. One view spans two
databases: the harness families run on the main app DB, the telemetry families
on the telemetry DB, and the repository merges their ordered pages.

These tests drive both paths with query-type-aware in-memory fakes, one per
database, that emulate the candidate CTE round-trips (page / count / groups /
facets) plus the per-family fetches. They pin the wiring: which database each
query goes to, how pages merge and cursors chain, and the scope each database
is asked under. ``tests/test_database_views_cross_db_integration.py`` runs the
same code against real Postgres + Timescale.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from neura.database_views.field_catalog import FieldValidationError
from neura.db.repositories.database_views import (
    PROJECT_LINKED_SESSION_CAP,
    DatabaseViewRepository,
)
from neura.telemetry.session_lineage import is_top_level_sql, launched_sql

_TELEMETRY_TABLE_RE = re.compile(r"(?:^|[^a-z_])telemetry_(?:events|sessions|devices)\b")
_UUID_A = "00000000-0000-4000-8000-00000000000a"
_UUID_B = "00000000-0000-4000-8000-00000000000b"


def _execution_row(
    resource_family: str,
    resource_id: str,
    project_id: str | None,
    *,
    sort: tuple[Any, ...] = (),
    **extra: Any,
) -> dict[str, Any]:
    values = {
        "resource": resource_family,
        "name_or_id": resource_id,
        "project": project_id,
        "status": "running",
        **extra,
    }
    row = {
        "resource_family": resource_family,
        "resource_id": resource_id,
        "project_id": project_id,
        "row_values": values,
    }
    for index, value in enumerate(sort):
        row[f"_sort_{index}"] = value
    return row


class FakeDatabase:
    """In-memory fake that emulates the SQL-path candidate CTE round-trips.

    The fake does not interpret the compiled WHERE; instead each test seeds the
    page rows it expects the candidate set to yield, and the fake derives
    ``count`` / ``groups`` / ``facets`` from those same rows so the
    repository's wiring (merge, totals, group/facet shaping) is what is under
    test. ``links`` answers the project-link lookup (main DB only),
    ``orphans`` the orphan facet count (telemetry DB only).
    """

    dialect = "postgres"

    def __init__(
        self,
        page_rows: list[dict[str, Any]] | None = None,
        *,
        links: list[str] | None = None,
        orphans: int = 0,
        child_runs: dict[str, int] | None = None,
        evidence: dict[str, Any] | None = None,
        payloads: dict[str, Any] | None = None,
    ) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self._page_rows = page_rows or []
        self._links = links or []
        self._orphans = orphans
        self._child_runs = child_runs or {}
        self._evidence = evidence
        self._payloads = payloads or {}

    def queries(self, marker: str) -> list[tuple[str, tuple[Any, ...]]]:
        return [(q, a) for q, a in self.calls if marker in q]

    async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        if "FROM database_annotation_fields" in query:
            return []
        if "SELECT resource_id FROM database_resource_project_links" in query:
            return [{"resource_id": rid} for rid in self._links]
        if "AS child_runs" in query and "AS launched" not in query:
            return [{"id": key, "child_runs": value} for key, value in self._child_runs.items()]
        if "AS launched" in query and "AS row" in query:
            return [self._evidence] if self._evidence else []
        if "pg_column_size(e.payload)" in query:
            return [
                {"id": key, "payload": value, "head": None} for key, value in self._payloads.items()
            ]
        if "FROM telemetry_events e" in query and "ORDER BY e.seq ASC" in query:
            return []
        if "count(*) AS total" in query:
            if "'orphan' ELSE 'root'" in query and f"AND {launched_sql('s')}" in query:
                return [{"total": self._orphans}]
            return [{"total": len(self._page_rows)}]
        if "jsonb_each_text" in query:
            allowed = set(args[-1])
            counts: dict[tuple[str, str], int] = {}
            for row in self._page_rows:
                for key, value in row["row_values"].items():
                    if value is None or key not in allowed:
                        continue
                    counts[(key, str(value))] = counts.get((key, str(value)), 0) + 1
            return [
                {"key": key, "value": value, "count": count}
                for (key, value), count in counts.items()
            ]
        if "SELECT row_values->>%s AS value" in query and "GROUP BY 1" in query:
            group_field = next(a for a in args if isinstance(a, str) and a in _GROUPABLE)
            group_counts: dict[Any, int] = {}
            for row in self._page_rows:
                value = row["row_values"].get(str(group_field))
                group_counts[value] = group_counts.get(value, 0) + 1
            return [{"value": value, "count": count} for value, count in group_counts.items()]
        if "WITH candidates AS" in query and "LIMIT %s" in query:
            return list(self._page_rows)[: int(args[-1])]
        raise AssertionError(f"Unexpected query: {query}")


_GROUPABLE = {"status", "resource", "metric", "lineage"}


def _main_never_names_telemetry_tables(db: FakeDatabase) -> None:
    for query, _ in db.calls:
        assert not _TELEMETRY_TABLE_RE.search(query), query


# --------------------------------------------------------------------------
# Main-DB families (unchanged contract)
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sql_path_normalizes_rows_total_groups_and_facets() -> None:
    page_rows = [
        _execution_row("code_session", "cs1", "p1", sort=("cs1",), runtime="codex"),
        _execution_row("code_session", "cs2", "p1", sort=("cs2",), runtime="claude"),
    ]
    db = FakeDatabase(page_rows)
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
        "next_cursor",
        "notices",
        "partial",
        "rows",
        "total",
    ]
    assert result["total"] == 2
    assert result["next_cursor"] is None
    assert [row["resource_id"] for row in result["rows"]] == ["cs1", "cs2"]
    assert result["rows"][0]["values"]["status"] == "running"
    # The typed sort-key columns never leak into a row's values.
    assert "_sort_0" not in result["rows"][0]["values"]
    assert result["groups"] == [{"field": "status", "value": "running", "count": 2}]
    assert result["facets"]["status"] == [{"value": "running", "label": "running", "count": 2}]
    assert {bucket["value"] for bucket in result["facets"]["runtime"]} == {"codex", "claude"}


@pytest.mark.asyncio
async def test_sql_path_issues_candidate_cte_with_project_scope_first() -> None:
    db = FakeDatabase([_execution_row("code_session", "cs1", "p1")])
    repo = DatabaseViewRepository(db)  # type: ignore[arg-type]

    await repo.list_execution_rows(
        user_id="u1",
        project_id="p1",
        resource_families=["code_session"],
        limit=5,
    )

    page_query, page_args = db.queries("LIMIT %s")[0]
    assert "WITH candidates AS" in page_query
    assert "'code_session' AS resource_family" in page_query
    assert "JOIN database_resource_project_links" in page_query
    assert "l.resource_id = cs.id::text" in page_query
    assert "l.project_id = %s" in page_query
    # The candidate (project-scope) param leads, then the LIMIT (one past the
    # page, to know whether another page exists).
    assert page_args[0] == "p1"
    assert page_args[-1] == 6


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
    ],
)
@pytest.mark.asyncio
async def test_sql_path_family_fragments_are_scoped(
    resource_family: str,
    expected_fragments: tuple[str, ...],
) -> None:
    db = FakeDatabase([_execution_row(resource_family, "x1", "p1")])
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

    page_query, _ = db.queries("LIMIT %s")[0]
    for fragment in expected_fragments:
        assert fragment in page_query


# --------------------------------------------------------------------------
# Two databases: routing, merge, cursor, totals, groups, facets
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_telemetry_families_run_on_the_telemetry_db_only() -> None:
    main = FakeDatabase([_execution_row("browser_run", "br1", None)])
    telemetry = FakeDatabase([_execution_row("telemetry_session", _UUID_A, None)])
    repo = DatabaseViewRepository(main, telemetry_db=telemetry)  # type: ignore[arg-type]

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
    _main_never_names_telemetry_tables(main)
    main_page, _ = main.queries("LIMIT %s")[0]
    assert "'browser_run' AS resource_family" in main_page
    assert "telemetry_session" not in main_page
    tel_page, tel_args = telemetry.queries("LIMIT %s")[0]
    assert "FROM telemetry_sessions s" in tel_page
    assert "WHERE s.user_id = %s" in tel_page
    assert "browser_run" not in tel_page
    assert tel_args[0] == "u1"
    # An empty filter compiles to WHERE TRUE in each database's page query.
    assert "WHERE TRUE" in main_page and "WHERE TRUE" in tel_page


@pytest.mark.asyncio
async def test_telemetry_rows_are_roots_by_default_with_the_list_predicate() -> None:
    telemetry = FakeDatabase([_execution_row("telemetry_session", _UUID_A, None)])
    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=telemetry)  # type: ignore[arg-type]

    await repo.list_execution_rows(user_id="u1", resource_families=["telemetry_session"], limit=5)

    page, _ = telemetry.queries("LIMIT %s")[0]
    # Exactly GET /telemetry/sessions' roll-up: top level, not launched, no
    # memory: rows. A child whose launcher was captured is never a row.
    assert is_top_level_sql("s") in page
    assert f"NOT {launched_sql('s')}" in page
    assert "NOT starts_with(s.external_session_id, 'memory:')" in page


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filters", "admits"),
    [
        # Pinned to orphans: the fragment narrows to them by column predicates.
        ({"field": "lineage", "op": "eq", "value": "orphan"}, "orphans"),
        (
            {
                "and": [
                    {"field": "status", "op": "eq", "value": "active"},
                    {"field": "lineage", "op": "in", "value": ["orphan"]},
                ]
            },
            "orphans",
        ),
        ({"field": "orphan_reason", "op": "eq", "value": "automated"}, "orphans"),
        ({"field": "orphan_reason", "op": "is_not_empty"}, "orphans"),
        ({"field": "lineage", "op": "eq", "value": "root"}, "roots"),
        # Not pinned: roots and orphans, and the view's own filter decides.
        ({"field": "lineage", "op": "neq", "value": "root"}, "top_level"),
        ({"field": "lineage", "op": "in", "value": ["root", "orphan"]}, "top_level"),
        (
            {
                "or": [
                    {"field": "lineage", "op": "eq", "value": "orphan"},
                    {"field": "status", "op": "eq", "value": "active"},
                ]
            },
            "top_level",
        ),
        ({"field": "orphan_reason", "op": "is_empty"}, "top_level"),
    ],
)
@pytest.mark.asyncio
async def test_a_lineage_filter_opts_into_orphans(filters: dict, admits: str) -> None:
    telemetry = FakeDatabase([_execution_row("telemetry_session", _UUID_A, None)])
    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=telemetry)  # type: ignore[arg-type]

    await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_session"],
        filters=filters,
        limit=5,
    )

    page, _ = telemetry.queries("LIMIT %s")[0]
    assert is_top_level_sql("s") in page
    narrowed_to_roots = f"AND NOT {launched_sql('s')}" in page
    narrowed_to_orphans = f"AND {launched_sql('s')}" in page
    assert (narrowed_to_roots, narrowed_to_orphans) == {
        "roots": (True, False),
        "orphans": (False, True),
        "top_level": (False, False),
    }[admits]
    # Only an unpinned-roots view needs the orphan side-count for its facet;
    # here the view's own filter decides what is counted.
    if admits != "roots":
        assert len([q for q, _ in telemetry.calls if "count(*) AS total" in q]) == 1


@pytest.mark.asyncio
async def test_roots_only_view_still_offers_the_orphan_facet_bucket() -> None:
    root = _execution_row("telemetry_session", _UUID_A, None, lineage="root")
    telemetry = FakeDatabase([root], orphans=7)
    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=telemetry)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_session"],
        filters={"field": "status", "op": "eq", "value": "running"},
        limit=5,
    )

    assert result["total"] == 1  # orphans are not rows of a roots-only view
    assert {b["value"]: b["count"] for b in result["facets"]["lineage"]} == {
        "root": 1,
        "orphan": 7,
    }
    # The orphan count runs under the view's other filters.
    orphan_query, orphan_args = next(
        (q, a) for q, a in telemetry.calls if f"AND {launched_sql('s')}" in q
    )
    assert "count(*) AS total" in orphan_query
    assert "IS NOT DISTINCT FROM %s" in orphan_query
    assert orphan_args[-1] == "running"


@pytest.mark.asyncio
async def test_pages_merge_across_databases_in_sort_order_and_chain_by_cursor() -> None:
    t = [datetime(2026, 5, d, tzinfo=UTC) for d in range(1, 7)]
    main = FakeDatabase(
        [
            _execution_row("browser_run", "br-5", None, sort=(t[4],)),
            _execution_row("browser_run", "br-3", None, sort=(t[2],)),
            _execution_row("browser_run", "br-null", None, sort=(None,)),
        ]
    )
    telemetry = FakeDatabase(
        [
            _execution_row("telemetry_session", _UUID_A, None, sort=(t[5],)),
            _execution_row("telemetry_session", _UUID_B, None, sort=(t[2],)),
        ]
    )
    repo = DatabaseViewRepository(main, telemetry_db=telemetry)  # type: ignore[arg-type]
    sorts = [{"field": "started_or_created_at", "direction": "desc"}]

    first = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_session", "browser_run"],
        sorts=sorts,
        limit=3,
    )

    # Newest first across both databases; the t[2] tie breaks on family, then
    # id ("browser_run" < "telemetry_session" in code-point order).
    assert [row["resource_id"] for row in first["rows"]] == [_UUID_A, "br-5", "br-3"]
    assert first["total"] == 5
    assert first["next_cursor"]

    second = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_session", "browser_run"],
        sorts=sorts,
        limit=3,
        cursor=first["next_cursor"],
    )
    # Both databases are asked for rows strictly after (t[2], browser_run, br-3).
    for db in (main, telemetry):
        query, args = db.queries("LIMIT %s")[-1]
        assert 'resource_family COLLATE "C" > %s' in query
        assert "(%s::text)::timestamptz" in query
        assert args[-4:] == ("browser_run", "browser_run", "br-3", 4)
        assert t[2].isoformat() in args
    # A cursor page appends rows: no facets or groups recomputed.
    assert second["facets"] == {} and second["groups"] == []
    assert not main.queries("jsonb_each_text")[1:]


@pytest.mark.asyncio
async def test_totals_groups_and_facets_sum_across_databases() -> None:
    main = FakeDatabase(
        [
            _execution_row("browser_run", "br1", None, status="failed"),
            _execution_row("browser_run", "br2", None, status="passed"),
        ]
    )
    telemetry = FakeDatabase(
        [
            _execution_row("telemetry_session", _UUID_A, None, status="active"),
            _execution_row("telemetry_session", _UUID_B, None, status="failed"),
        ]
    )
    repo = DatabaseViewRepository(main, telemetry_db=telemetry)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_session", "browser_run"],
        grouping={"field": "status"},
        limit=10,
    )

    assert result["total"] == 4
    assert {g["value"]: g["count"] for g in result["groups"]} == {
        "failed": 2,
        "passed": 1,
        "active": 1,
    }
    assert result["facets"]["status"][0] == {"value": "failed", "label": "failed", "count": 2}


@pytest.mark.asyncio
async def test_child_runs_are_attached_to_the_page_only() -> None:
    telemetry = FakeDatabase(
        [_execution_row("telemetry_session", _UUID_A, None)],
        child_runs={_UUID_A: 3},
    )
    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=telemetry)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1", resource_families=["telemetry_session"], limit=5
    )

    assert result["rows"][0]["values"]["child_runs"] == 3
    query, args = telemetry.queries("AS child_runs")[0]
    assert "ix_telemetry" not in query  # a plain probe per page row
    assert args == ([_UUID_A],)


@pytest.mark.asyncio
async def test_without_a_telemetry_pool_telemetry_families_list_nothing() -> None:
    main = FakeDatabase([_execution_row("browser_run", "br1", None)])
    repo = DatabaseViewRepository(main)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_session", "telemetry_event", "telemetry_fact"],
        limit=5,
    )

    assert result["rows"] == [] and result["total"] == 0
    # Never a fallback onto the stale main-DB copies.
    _main_never_names_telemetry_tables(main)


@pytest.mark.asyncio
async def test_project_scope_resolves_links_on_main_then_queries_telemetry_by_id() -> None:
    main = FakeDatabase(links=[_UUID_A, "not-a-uuid", _UUID_B])
    telemetry = FakeDatabase([_execution_row("telemetry_session", _UUID_A, "p1")])
    repo = DatabaseViewRepository(main, telemetry_db=telemetry)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        project_id="p1",
        resource_families=["telemetry_session"],
        limit=5,
    )

    assert result["rows"][0]["project_id"] == "p1"
    link_query, link_args = main.queries("FROM database_resource_project_links")[0]
    assert "resource_family = 'telemetry_session'" in link_query
    assert link_args == ("p1", PROJECT_LINKED_SESSION_CAP + 1)
    assert "ORDER BY created_at DESC, resource_id DESC" in link_query
    assert result["notices"] == []
    page, page_args = telemetry.queries("LIMIT %s")[0]
    # A project admits the family root of every linked session.
    assert (
        "s.id IN (SELECT COALESCE(l.lineage_root_id, l.id) FROM telemetry_sessions l "
        "WHERE l.id = ANY(%s::uuid[]))"
    ) in page
    assert "WHERE s.user_id = %s" not in page  # project reads are not owner-scoped
    # Malformed link ids are dropped before the uuid[] cast.
    assert [_UUID_A, _UUID_B] in list(page_args)
    _main_never_names_telemetry_tables(main)


@pytest.mark.asyncio
async def test_project_with_no_linked_sessions_never_asks_the_telemetry_db() -> None:
    telemetry = FakeDatabase()
    repo = DatabaseViewRepository(FakeDatabase(links=[]), telemetry_db=telemetry)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        project_id="p1",
        resource_families=["telemetry_session", "telemetry_event", "telemetry_fact"],
        limit=5,
    )

    assert result["rows"] == [] and result["total"] == 0
    assert telemetry.calls == []


@pytest.mark.asyncio
async def test_project_past_the_link_cap_reads_the_most_recent_links(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import neura.db.repositories.database_views as module

    monkeypatch.setattr(module, "PROJECT_LINKED_SESSION_CAP", 2)
    telemetry = FakeDatabase([_execution_row("telemetry_session", _UUID_A, "p1")])
    main = FakeDatabase(links=[_UUID_A, _UUID_B, "00000000-0000-4000-8000-00000000000c"])
    repo = DatabaseViewRepository(main, telemetry_db=telemetry)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1", project_id="p1", resource_families=["telemetry_session"], limit=5
    )

    # Degrades to the newest links and says so; never a permanent refusal.
    assert result["total"] == 1
    assert any("most recently linked" in notice for notice in result["notices"])
    _, page_args = telemetry.queries("LIMIT %s")[0]
    assert [_UUID_A, _UUID_B] in list(page_args)


@pytest.mark.asyncio
async def test_cursor_from_another_sort_is_refused() -> None:
    main = FakeDatabase(
        [
            _execution_row("browser_run", "br1", None, sort=("a",)),
            _execution_row("browser_run", "br2", None, sort=("b",)),
        ]
    )
    repo = DatabaseViewRepository(main)  # type: ignore[arg-type]
    first = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["browser_run"],
        sorts=[{"field": "status", "direction": "asc"}],
        limit=1,
    )

    with pytest.raises(FieldValidationError, match="sort"):
        await repo.list_execution_rows(
            user_id="u1",
            resource_families=["browser_run"],
            sorts=[{"field": "status", "direction": "desc"}],
            limit=1,
            cursor=first["next_cursor"],
        )
    with pytest.raises(FieldValidationError, match="Invalid cursor"):
        await repo.list_execution_rows(
            user_id="u1", resource_families=["browser_run"], limit=1, cursor="!!garbage!!"
        )


# --------------------------------------------------------------------------
# Python (annotation) path
# --------------------------------------------------------------------------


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
    assert result["next_cursor"] is None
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
async def test_annotation_path_reads_telemetry_families_on_the_telemetry_db() -> None:
    main = PythonPathDatabase()
    telemetry = FakeDatabase()

    async def telemetry_rows(query: str, args: tuple = ()) -> list[dict[str, Any]]:
        telemetry.calls.append((query, args))
        if "AS child_runs" in query:
            return []
        assert "FROM telemetry_sessions s" in query
        assert "ORDER BY COALESCE(s.last_event_at, s.created_at) DESC LIMIT %s" in query
        return [_execution_row("telemetry_session", _UUID_A, None)]

    telemetry.execute = telemetry_rows  # type: ignore[method-assign]
    repo = DatabaseViewRepository(main, telemetry_db=telemetry)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_session", "code_session"],
        sorts=[{"field": "annotation:f1", "direction": "asc"}],
        limit=10,
    )

    assert {row["resource_family"] for row in result["rows"]} == {
        "telemetry_session",
        "code_session",
    }
    assert all(not _TELEMETRY_TABLE_RE.search(q) for q, _ in main.calls)
    with pytest.raises(FieldValidationError, match="Paging"):
        await repo.list_execution_rows(
            user_id="u1",
            resource_families=["code_session"],
            sorts=[{"field": "annotation:f1", "direction": "asc"}],
            limit=10,
            cursor="anything",
        )


# --------------------------------------------------------------------------
# Evidence
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_personal_session_evidence_is_owner_scoped_on_telemetry() -> None:
    telemetry = FakeDatabase(
        evidence={
            "row": {"id": _UUID_A},
            "launched": False,
            "top_level": True,
            "orphan_reason": None,
            "child_runs": 2,
        }
    )
    main = FakeDatabase()
    repo = DatabaseViewRepository(main, telemetry_db=telemetry)  # type: ignore[arg-type]

    evidence = await repo.get_execution_row_evidence(
        user_id="u1", resource_family="telemetry_session", resource_id=_UUID_A
    )

    assert evidence is not None
    assert evidence["child_runs"] == 2 and evidence["lineage"] == "root"
    query, args = telemetry.queries("AS launched")[0]
    assert "s.id = %s::uuid AND s.user_id = %s" in query
    # Named columns only: no first-prompt preview in a team-readable payload.
    assert "to_jsonb(s)" not in query and "first_prompt_preview" not in query
    assert args == (_UUID_A, "u1")
    assert main.calls == []


@pytest.mark.asyncio
async def test_project_session_evidence_requires_a_main_db_link() -> None:
    telemetry = FakeDatabase(evidence={"row": {"id": _UUID_A}, "top_level": True})
    repo = DatabaseViewRepository(FakeDatabase(links=[]), telemetry_db=telemetry)  # type: ignore[arg-type]

    evidence = await repo.get_execution_row_evidence(
        user_id="u1",
        resource_family="telemetry_session",
        resource_id=_UUID_A,
        project_id="p1",
    )

    assert evidence is None
    assert telemetry.calls == []  # denied before the telemetry DB is asked


@pytest.mark.asyncio
async def test_project_session_evidence_uses_the_rows_scope() -> None:
    telemetry = FakeDatabase(evidence={"row": {"id": _UUID_A}, "top_level": True})
    main = FakeDatabase(links=[_UUID_B])
    repo = DatabaseViewRepository(main, telemetry_db=telemetry)  # type: ignore[arg-type]

    evidence = await repo.get_execution_row_evidence(
        user_id="u1",
        resource_family="telemetry_session",
        resource_id=_UUID_A,
        project_id="p1",
    )

    # _UUID_A is not linked itself; it is visible when a linked session (here
    # _UUID_B) folds into it, which the telemetry DB decides.
    assert evidence is not None
    query, args = telemetry.queries("AS launched")[0]
    assert "s.id IN (SELECT COALESCE(l.lineage_root_id, l.id)" in query
    assert args == (_UUID_A, [_UUID_B])


@pytest.mark.asyncio
async def test_malformed_telemetry_ids_are_not_found_without_a_query() -> None:
    telemetry = FakeDatabase()
    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=telemetry)  # type: ignore[arg-type]

    for family in ("telemetry_session", "telemetry_event"):
        assert (
            await repo.get_execution_row_evidence(
                user_id="u1", resource_family=family, resource_id="x' OR 1=1 --"
            )
            is None
        )
    assert telemetry.calls == []


# --------------------------------------------------------------------------
# Project-link materialization (telemetry read, main write)
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_telemetry_project_links_materialize_only_unambiguous_repo_matches() -> None:
    class TelemetryCandidates:
        dialect = "postgres"

        def __init__(self) -> None:
            self.calls: list[tuple[str, tuple[Any, ...]]] = []

        async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
            self.calls.append((query, args))
            return [
                {
                    "resource_id": _UUID_A,
                    "repo_name": "neura",
                    "repo_full_name": "abhirupghosh/neura",
                }
            ]

    class LinkDatabase:
        dialect = "postgres"

        def __init__(self) -> None:
            self.calls: list[tuple[str, tuple[Any, ...]]] = []

        async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
            self.calls.append((query, args))
            return [
                {
                    "resource_family": "telemetry_session",
                    "resource_id": _UUID_A,
                    "project_id": "p1",
                    "resolution_source": "code_telemetry_repo_match",
                    "repo_full_name": "abhirupghosh/neura",
                }
            ]

    telemetry = TelemetryCandidates()
    main = LinkDatabase()
    repo = DatabaseViewRepository(main, telemetry_db=telemetry)  # type: ignore[arg-type]

    rows = await repo.materialize_telemetry_session_project_links(
        session_ids=[_UUID_A, _UUID_B, "junk"],
        limit=100,
    )

    assert rows[0]["resource_id"] == _UUID_A
    tel_query, tel_args = telemetry.calls[0]
    assert "FROM telemetry_sessions s" in tel_query
    assert "s.id = ANY(%s::uuid[])" in tel_query
    assert tel_args == ([_UUID_A, _UUID_B], 100)
    query, args = main.calls[-1]
    expected_fragments = (
        "WITH candidate_sessions AS",
        "unnest(%s::text[], %s::text[], %s::text[])",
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
    assert not _TELEMETRY_TABLE_RE.search(query)
    assert args == ([_UUID_A], ["neura"], ["abhirupghosh/neura"])


@pytest.mark.asyncio
async def test_telemetry_project_link_materialization_skips_empty_session_list() -> None:
    main = FakeDatabase()
    telemetry = FakeDatabase()
    repo = DatabaseViewRepository(main, telemetry_db=telemetry)  # type: ignore[arg-type]

    assert await repo.materialize_telemetry_session_project_links(session_ids=[]) == []
    assert main.calls == [] and telemetry.calls == []
    # No telemetry pool: nothing to read, nothing written.
    assert await DatabaseViewRepository(main).materialize_telemetry_session_project_links() == []  # type: ignore[arg-type]
    assert main.calls == []


# --------------------------------------------------------------------------
# Review fixes: bounds, redaction, partial results, timeouts, validation
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_event_views_get_a_default_window_unless_the_filter_bounds_them() -> None:
    telemetry = FakeDatabase([_execution_row("telemetry_event", _UUID_A, None)])
    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=telemetry)  # type: ignore[arg-type]

    unbounded = await repo.list_execution_rows(
        user_id="u1", resource_families=["telemetry_event", "telemetry_fact"], limit=5
    )
    page, args = telemetry.queries("LIMIT %s")[-1]
    assert "e.occurred_at >= %s" in page
    assert "fe.occurred_at >= date_trunc('hour', %s::timestamptz) - interval '1 hour'" in page
    since = next(a for a in args if isinstance(a, datetime))
    assert timedelta(days=6) < datetime.now(UTC) - since < timedelta(days=8)
    assert any("7 days up to now" in notice for notice in unbounded["notices"])

    bounded = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_event", "telemetry_fact"],
        filters={"field": "occurred_at", "op": "after", "value": "2026-01-01T00:00:00Z"},
        limit=5,
    )
    _, args = telemetry.queries("LIMIT %s")[-1]
    assert datetime(2026, 1, 1, tzinfo=UTC) in args
    assert bounded["notices"] == []

    pinned = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_event", "telemetry_fact"],
        filters={"field": "session_id", "op": "eq", "value": _UUID_A},
        limit=5,
    )
    page, args = telemetry.queries("LIMIT %s")[-1]
    assert "COALESCE(s.lineage_root_id, s.id) = ANY(%s::uuid[])" in page
    assert "e.occurred_at >= %s" not in page
    # Fact rows carry no session, so a pinned session matches none of them.
    assert "telemetry_fact_events" not in page
    assert [_UUID_A] in list(args)
    assert pinned["notices"] == []


@pytest.mark.asyncio
async def test_event_payload_summaries_are_redacted_and_never_queried_raw() -> None:
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    telemetry = FakeDatabase(
        [_execution_row("telemetry_event", _UUID_A, None)],
        payloads={_UUID_A: {"command": f"export GITHUB_TOKEN={token}"}},
    )
    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=telemetry)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1",
        resource_families=["telemetry_event"],
        filters={"field": "occurred_at", "op": "after", "value": "2026-01-01T00:00:00Z"},
        limit=5,
    )

    summary = result["rows"][0]["values"]["payload_summary"]
    assert token not in summary and "REDACTED" in summary
    page, _ = telemetry.queries("LIMIT %s")[0]
    assert "payload" not in page.replace("payload_mode", "")
    with pytest.raises(FieldValidationError):
        await repo.list_execution_rows(
            user_id="u1",
            resource_families=["telemetry_event"],
            filters={"field": "payload_summary", "op": "contains", "value": "ghp_"},
            limit=5,
        )


@pytest.mark.asyncio
async def test_session_evidence_events_are_redacted_and_capped() -> None:
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"

    class EvidenceDb(FakeDatabase):
        async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
            if "FROM telemetry_events e" in query and "e.session_id = %s::uuid" in query:
                self.calls.append((query, args))
                return [{"row": {"id": "e1", "payload": {"text": f"use {token} now"}}}]
            return await super().execute(query, args)

    telemetry = EvidenceDb(evidence={"row": {"id": _UUID_A}, "top_level": True})
    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=telemetry)  # type: ignore[arg-type]

    evidence = await repo.get_execution_row_evidence(
        user_id="u1", resource_family="telemetry_session", resource_id=_UUID_A, limit=200
    )

    assert evidence is not None
    assert token not in str(evidence["events"])
    _, args = telemetry.queries("e.session_id = %s::uuid")[0]
    assert args[-1] == 20


@pytest.mark.asyncio
async def test_a_failing_telemetry_db_degrades_to_the_other_rows() -> None:
    class DownDb(FakeDatabase):
        async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
            raise ConnectionRefusedError("telemetry down")

    main = FakeDatabase(
        [_execution_row("browser_run", "br1", None), _execution_row("browser_run", "br2", None)]
    )
    repo = DatabaseViewRepository(main, telemetry_db=DownDb())  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1", resource_families=["telemetry_session", "browser_run"], limit=1
    )

    assert result["partial"] is True
    assert [row["resource_id"] for row in result["rows"]] == ["br1"]
    assert result["next_cursor"] is None  # a partial page cannot be continued
    assert any("unavailable" in notice for notice in result["notices"])


@pytest.mark.asyncio
async def test_timeouts_and_bad_values_are_not_swallowed() -> None:
    import asyncpg

    from neura.db.repositories.database_views_telemetry import DatabaseViewTimeoutError

    class SlowDb(FakeDatabase):
        async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
            raise DatabaseViewTimeoutError("slow")

    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=SlowDb())  # type: ignore[arg-type]
    with pytest.raises(DatabaseViewTimeoutError):
        await repo.list_execution_rows(
            user_id="u1", resource_families=["telemetry_session"], limit=1
        )

    class BadValueDb(FakeDatabase):
        async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
            if "LIMIT %s" in query:
                raise asyncpg.exceptions.InvalidDatetimeFormatError("bad")
            return await super().execute(query, args)

    repo = DatabaseViewRepository(BadValueDb())  # type: ignore[arg-type]
    with pytest.raises(FieldValidationError, match="not valid"):
        await repo.list_execution_rows(user_id="u1", resource_families=["browser_run"], limit=1)


@pytest.mark.asyncio
async def test_a_failing_database_cancels_its_sibling_query() -> None:
    import asyncio

    cancelled = asyncio.Event()

    class HangingDb(FakeDatabase):
        async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
            if "LIMIT %s" in query:
                try:
                    await asyncio.sleep(3600)
                except asyncio.CancelledError:
                    cancelled.set()
                    raise
            return await super().execute(query, args)

    class FailingMain(FakeDatabase):
        async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
            if "LIMIT %s" in query:
                await asyncio.sleep(0.01)
                raise RuntimeError("main failed")
            return await super().execute(query, args)

    repo = DatabaseViewRepository(FailingMain(), telemetry_db=HangingDb())  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="main failed"):
        await asyncio.wait_for(
            repo.list_execution_rows(
                user_id="u1", resource_families=["telemetry_session", "browser_run"], limit=1
            ),
            timeout=5,
        )
    assert cancelled.is_set()


@pytest.mark.parametrize(
    "filters",
    [
        {"field": "lineage", "op": "eq", "value": ["orphan"]},
        {"field": "status", "op": "eq", "value": {"x": 1}},
        {"field": "status", "op": "in", "value": [["a"]]},
    ],
)
@pytest.mark.asyncio
async def test_non_scalar_filter_values_are_rejected(filters: dict) -> None:
    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=FakeDatabase())  # type: ignore[arg-type]
    with pytest.raises(FieldValidationError, match="scalar"):
        await repo.list_execution_rows(
            user_id="u1", resource_families=["telemetry_session"], filters=filters, limit=1
        )


@pytest.mark.asyncio
async def test_more_than_five_sort_levels_are_rejected() -> None:
    repo = DatabaseViewRepository(FakeDatabase())  # type: ignore[arg-type]
    sorts = [{"field": "status", "direction": "asc"}] * 6
    with pytest.raises(FieldValidationError, match="sort levels"):
        await repo.list_execution_rows(
            user_id="u1", resource_families=["browser_run"], sorts=sorts, limit=1
        )


@pytest.mark.asyncio
async def test_unique_valued_text_fields_are_not_faceted() -> None:
    main = FakeDatabase([_execution_row("browser_run", "br1", None, status="failed")])
    repo = DatabaseViewRepository(main)  # type: ignore[arg-type]

    result = await repo.list_execution_rows(
        user_id="u1", resource_families=["browser_run"], limit=5
    )

    assert "name_or_id" not in result["facets"]
    _, args = main.queries("jsonb_each_text")[0]
    assert "name_or_id" not in args[-1] and "status" in args[-1]


@pytest.mark.parametrize(
    ("filters", "since", "until", "notice"),
    [
        # An upper bound alone: the default window ends there, and says so.
        (
            {"field": "occurred_at", "op": "before", "value": "2026-05-01T00:00:00Z"},
            datetime(2026, 4, 24, tzinfo=UTC),
            datetime(2026, 5, 1, tzinfo=UTC),
            "7 days ending 2026-05-01 00:00 UTC",
        ),
        # Equality bounds both ways; no default window.
        (
            {"field": "occurred_at", "op": "eq", "value": "2026-05-01T10:00:00+00:00"},
            datetime(2026, 5, 1, 10, tzinfo=UTC),
            datetime(2026, 5, 1, 10, tzinfo=UTC),
            None,
        ),
        # A range: both bounds, no notice.
        (
            {
                "and": [
                    {"field": "occurred_at", "op": "on_or_after", "value": "2026-01-01T00:00:00Z"},
                    {"field": "occurred_at", "op": "on_or_before", "value": "2026-02-01T00:00:00Z"},
                ]
            },
            datetime(2026, 1, 1, tzinfo=UTC),
            datetime(2026, 2, 1, tzinfo=UTC),
            None,
        ),
        # A zone-less value spans every zone Postgres could read it in.
        (
            {"field": "occurred_at", "op": "after", "value": "2026-05-01T00:00:00"},
            datetime(2026, 4, 30, 10, tzinfo=UTC),
            None,
            None,
        ),
    ],
)
def test_event_bounds_follow_the_filter(filters, since, until, notice) -> None:
    from neura.db.repositories.database_views import _telemetry_bounds

    now = datetime(2026, 10, 13, tzinfo=UTC)
    bounds, window_notice = _telemetry_bounds(filters, ["telemetry_event"], now=now)

    assert (bounds.since, bounds.until) == (since, until)
    if notice is None:
        assert window_notice is None
    else:
        assert notice in window_notice
        assert "from 2026-04-24 00:00 UTC" in window_notice


def test_a_date_inside_or_does_not_bound_but_names_the_default_window() -> None:
    from neura.db.repositories.database_views import _telemetry_bounds

    now = datetime(2026, 10, 13, 12, tzinfo=UTC)
    bounds, notice = _telemetry_bounds(
        {
            "or": [
                {"field": "occurred_at", "op": "after", "value": "2020-01-01T00:00:00Z"},
                {"field": "type", "op": "eq", "value": "tool_call"},
            ]
        },
        ["telemetry_event"],
        now=now,
    )
    assert bounds.since == now - timedelta(days=7) and bounds.until is None
    assert notice is not None and "up to now" in notice and "2026-10-06 12:00" in notice


@pytest.mark.parametrize("value", ["epoch", "today", "now", "infinity", "not a date"])
@pytest.mark.asyncio
async def test_unparseable_datetime_filter_values_are_rejected(value: str) -> None:
    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=FakeDatabase())  # type: ignore[arg-type]
    with pytest.raises(FieldValidationError, match="ISO"):
        await repo.list_execution_rows(
            user_id="u1",
            resource_families=["telemetry_event"],
            filters={"field": "occurred_at", "op": "before", "value": value},
            limit=1,
        )


@pytest.mark.asyncio
async def test_the_whole_request_and_the_gate_wait_are_bounded(monkeypatch) -> None:
    import asyncio

    import neura.db.repositories.database_views as module
    import neura.db.repositories.database_views_telemetry as telemetry_module
    from neura.db.repositories.database_views_telemetry import DatabaseViewTimeoutError

    class SlowDb(FakeDatabase):
        async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
            if "LIMIT %s" in query:
                await asyncio.sleep(5)
            return await super().execute(query, args)

    monkeypatch.setattr(module, "VIEW_REQUEST_TIMEOUT_S", 0.05)
    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=SlowDb())  # type: ignore[arg-type]
    with pytest.raises(DatabaseViewTimeoutError):
        await repo.list_execution_rows(
            user_id="u1", resource_families=["telemetry_session"], limit=1
        )

    monkeypatch.setattr(module, "VIEW_REQUEST_TIMEOUT_S", 30)
    monkeypatch.setattr(telemetry_module, "VIEW_GATE_WAIT_S", 0.05)
    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=FakeDatabase())  # type: ignore[arg-type]
    gate = repo.telemetry_source._gate  # type: ignore[union-attr]
    for _ in range(telemetry_module.VIEW_READ_CONCURRENCY):
        await gate.acquire()
    with pytest.raises(DatabaseViewTimeoutError):
        await repo.list_execution_rows(
            user_id="u1", resource_families=["telemetry_session"], limit=1
        )


@pytest.mark.asyncio
async def test_evidence_on_an_unreachable_telemetry_db_is_unavailable_not_500() -> None:
    from neura.db.repositories.database_views_telemetry import DatabaseViewUnavailableError

    class DownDb(FakeDatabase):
        async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
            raise ConnectionRefusedError("down")

    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=DownDb())  # type: ignore[arg-type]
    for family in ("telemetry_session", "telemetry_event"):
        with pytest.raises(DatabaseViewUnavailableError):
            await repo.get_execution_row_evidence(
                user_id="u1", resource_family=family, resource_id=_UUID_A
            )


@pytest.mark.asyncio
async def test_event_evidence_carries_the_transcripts_event_columns_only() -> None:
    telemetry = FakeDatabase()
    calls: list[str] = []

    async def execute(query: str, args: tuple = ()) -> list[dict[str, Any]]:
        calls.append(query)
        return [{"row": {"id": _UUID_A, "payload": {}}, "root": _UUID_B}]

    telemetry.execute = execute  # type: ignore[method-assign]
    repo = DatabaseViewRepository(FakeDatabase(), telemetry_db=telemetry)  # type: ignore[arg-type]

    evidence = await repo.get_execution_row_evidence(
        user_id="u1", resource_family="telemetry_event", resource_id=_UUID_A
    )

    assert evidence is not None and evidence["root_session_id"] == _UUID_B
    assert "idempotency_key" not in calls[0] and "to_jsonb(e)" not in calls[0]


@pytest.mark.asyncio
async def test_link_materialization_dry_run_reports_without_writing() -> None:
    class Telemetry:
        dialect = "postgres"

        async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
            assert "CROSS JOIN LATERAL (VALUES (c.id::text)" in query
            return [{"resource_id": _UUID_A, "repo_name": "neura", "repo_full_name": None}]

    main = FakeDatabase()
    seen: list[str] = []

    async def execute(query: str, args: tuple = ()) -> list[dict[str, Any]]:
        seen.append(query)
        return [{"resource_id": _UUID_A, "project_id": "p1"}]

    main.execute = execute  # type: ignore[method-assign]
    repo = DatabaseViewRepository(main, telemetry_db=Telemetry())  # type: ignore[arg-type]

    rows = await repo.materialize_telemetry_session_project_links(
        session_ids=[_UUID_A], dry_run=True
    )

    assert rows == [{"resource_id": _UUID_A, "project_id": "p1"}]
    assert "INSERT INTO" not in seen[0] and "would_write AS" in seen[0]
    assert "ORDER BY cs.resource_id, gp.project_id, gp.display_repo_full_name" in seen[0]
