"""Repositories for Neura database saved views and annotation sidecars."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import asyncpg
import structlog

from neura.database_views.field_catalog import (
    FieldDefinition,
    FieldValidationError,
    annotation_field_slug,
    catalog_map,
    validate_view_config,
)
from neura.database_views.query_compiler import (
    CompiledClause,
    SortKey,
    compile_after_cursor,
    compile_filter_tree,
    compile_sort_keys,
    decode_cursor,
    encode_cursor,
    filter_references,
    order_by_for_keys,
    references_annotation,
    sort_key_columns,
)
from neura.db.repositories.base import BaseRepository, _validate_column_names
from neura.db.repositories.database_views_telemetry import (
    LINEAGE_ORPHANS,
    LINEAGE_ROOTS,
    LINEAGE_TOP_LEVEL,
    TELEMETRY_FAILURES,
    TELEMETRY_FAMILIES,
    DatabaseViewTelemetrySource,
    DatabaseViewTimeoutError,
    LineageMode,
    TelemetryBounds,
    TelemetryScope,
    valid_uuids,
)

if TYPE_CHECKING:
    from neura.db.connection import DatabasePool

logger = structlog.get_logger(__name__)

#: Filtering on either of these opts a view into orphans (the lineage facet
#: offers them); any other view lists roots only, like the transcripts list.
_LINEAGE_FILTER_SLUGS = frozenset({"lineage", "orphan_reason"})
#: Most project-linked telemetry sessions one project-scoped read admits. The
#: ids are resolved on the main DB and handed to the telemetry DB as one
#: ``uuid[]`` parameter; past this the view reads the most recently linked
#: ones and says so (``notices``). See ``_linked_telemetry_session_ids``.
PROJECT_LINKED_SESSION_CAP = 50_000
#: Window of telemetry event and fact rows a view reads when its filter sets
#: neither a date lower bound nor a session (see ``_telemetry_bounds``).
DEFAULT_TELEMETRY_WINDOW = timedelta(days=7)
_EVENT_STREAM_FAMILIES = frozenset({"telemetry_event", "telemetry_fact"})
_TIME_BOUND_SLUGS = frozenset(
    {"occurred_at", "bucket", "started_or_created_at", "finished_or_last_event_at"}
)
_TIME_LOWER_BOUND_OPS = frozenset({"after", "on_or_after", "gt", "gte"})
_TIME_UPPER_BOUND_OPS = frozenset({"before", "on_or_before", "lt", "lte"})
#: Wall-clock budget of one rows request, whatever it waits on (statements,
#: the telemetry gate, both databases); past it the API answers 503.
VIEW_REQUEST_TIMEOUT_S = 25.0

Execute = Callable[[str, tuple], Awaitable[list[dict[str, Any]]]]

# Value types that produce useful, low-cardinality facet buckets. Payload-heavy
# or free-form types (json, url, artifact_list) are intentionally excluded.
_FACETED_VALUE_TYPES = frozenset({"enum", "relation", "bool", "text"})
_FACET_VALUE_CAP = 40
#: Text fields with about one value per row; never facet buckets.
_UNFACETED_SLUGS = frozenset(
    {"name_or_id", "external_session_id", "base_commit", "payload_summary", "agent_session_id"}
)

_SAVED_VIEW_JSON_COLUMNS = frozenset(
    {"resource_families", "filter_json", "sort_json", "group_json", "display_json"}
)
_OVERRIDE_JSON_COLUMNS = frozenset({"filter_json", "sort_json", "group_json", "display_json"})
_ANNOTATION_JSON_COLUMNS = frozenset({"validation_json", "value_json"})
_SAVED_VIEW_UPDATE_COLUMNS = frozenset(
    {
        "name",
        "description",
        "resource_families",
        "filter_json",
        "sort_json",
        "group_json",
        "display_json",
        "layout",
        "updated_by_user_id",
    }
)


def _json_encode(value: Any) -> str:
    return json.dumps(value, default=_json_default)


def _json_default(value: Any) -> str:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


def _encode(column: str, value: Any) -> Any:
    if value is None:
        return None
    if column in _SAVED_VIEW_JSON_COLUMNS | _OVERRIDE_JSON_COLUMNS | _ANNOTATION_JSON_COLUMNS:
        return _json_encode(value)
    return value


def _decode_json_value(value: Any) -> Any:
    if isinstance(value, str):
        with contextlib.suppress(json.JSONDecodeError):
            return json.loads(value)
    return value


def _decode_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for column in _SAVED_VIEW_JSON_COLUMNS | _OVERRIDE_JSON_COLUMNS | _ANNOTATION_JSON_COLUMNS:
        if column in out:
            out[column] = _decode_json_value(out[column])
    return out


def _normalize_resource_families(resource_families: list[str] | tuple[str, ...]) -> list[str]:
    families = [str(family) for family in resource_families]
    validate_view_config(resource_families=families)
    return families


def _merge_override(saved_view: dict[str, Any], override: dict[str, Any] | None) -> dict[str, Any]:
    effective = dict(saved_view)
    if not override:
        effective["override"] = None
        return effective
    override = _decode_row(override)
    for column in ("filter_json", "sort_json", "group_json", "display_json", "layout"):
        if override.get(column) is not None:
            effective[column] = override[column]
    effective["override"] = override
    return effective


@dataclass(frozen=True)
class _Partition:
    """The families of one view that live in one database, as one CTE body."""

    name: str
    execute: Execute
    body: str
    params: list[Any]


@dataclass
class _PartitionResult:
    page: list[dict[str, Any]]
    total: int
    groups: list[dict[str, Any]]
    facet_rows: list[dict[str, Any]]


class DatabaseViewRepository(BaseRepository):
    """Saved views, personal overrides, annotation fields, and row reads.

    Two databases back one view. Saved views, overrides, annotations, project
    links and the harness families (code sessions, CLI sessions, browser runs)
    live in the main app DB (``db``). The telemetry families
    (:data:`~neura.db.repositories.database_views_telemetry.TELEMETRY_FAMILIES`)
    live in the Timescale telemetry DB and are read only through
    ``telemetry_db`` (:class:`DatabaseViewTelemetrySource`); this module never
    names a telemetry table. With no ``telemetry_db`` (``TELEMETRY_DATABASE_URL``
    unset) the telemetry families contribute no rows: the stale main-DB copies
    are never read.
    """

    SAVED_VIEWS_TABLE = "database_saved_views"
    OVERRIDES_TABLE = "database_saved_view_overrides"
    PROJECT_LINKS_TABLE = "database_resource_project_links"
    ANNOTATION_FIELDS_TABLE = "database_annotation_fields"
    ANNOTATION_VALUES_TABLE = "database_annotation_values"

    def __init__(self, db: DatabasePool, telemetry_db: DatabasePool | None = None) -> None:
        super().__init__(db)
        self._telemetry = (
            DatabaseViewTelemetrySource(telemetry_db) if telemetry_db is not None else None
        )

    @property
    def telemetry_source(self) -> DatabaseViewTelemetrySource | None:
        """The telemetry-DB reader (``None`` without a telemetry pool)."""
        return self._telemetry

    async def create_saved_view(
        self,
        *,
        scope: str,
        name: str,
        resource_families: list[str],
        created_by_user_id: str,
        owner_user_id: str | None = None,
        project_id: str | None = None,
        description: str = "",
        filter_json: dict[str, Any] | None = None,
        sort_json: list[dict[str, Any]] | None = None,
        group_json: dict[str, Any] | None = None,
        display_json: dict[str, Any] | None = None,
        layout: str = "table",
    ) -> dict[str, Any]:
        families = _normalize_resource_families(resource_families)
        filter_json = filter_json or {}
        sort_json = sort_json or []
        group_json = group_json or {}
        display_json = display_json or {}
        annotation_fields = await self._annotation_fields_for_saved_config(
            scope=scope,
            owner_user_id=owner_user_id,
            project_id=project_id,
            resource_families=families,
        )
        validate_view_config(
            resource_families=families,
            filters=filter_json,
            sorts=sort_json,
            grouping=group_json,
            display=display_json,
            annotation_fields=annotation_fields,
        )
        rows = await self._execute(
            f"INSERT INTO {self.SAVED_VIEWS_TABLE} "
            "(scope, project_id, owner_user_id, name, description, resource_families, "
            "filter_json, sort_json, group_json, display_json, layout, created_by_user_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "RETURNING *",
            (
                scope,
                project_id,
                owner_user_id,
                name,
                description,
                _encode("resource_families", families),
                _encode("filter_json", filter_json),
                _encode("sort_json", sort_json),
                _encode("group_json", group_json),
                _encode("display_json", display_json),
                layout,
                created_by_user_id,
            ),
        )
        return _decode_row(rows[0]) if rows else {}

    async def get_saved_view(self, saved_view_id: str) -> dict[str, Any] | None:
        rows = await self._execute(
            f"SELECT * FROM {self.SAVED_VIEWS_TABLE} WHERE id = %s",
            (saved_view_id,),
        )
        return _decode_row(rows[0]) if rows else None

    async def list_personal_saved_views(self, owner_user_id: str) -> list[dict[str, Any]]:
        rows = await self._execute(
            f"SELECT * FROM {self.SAVED_VIEWS_TABLE} "
            "WHERE scope = 'personal' AND owner_user_id = %s "
            "ORDER BY created_at DESC",
            (owner_user_id,),
        )
        return [_decode_row(row) for row in rows]

    async def list_project_saved_views(self, project_id: str) -> list[dict[str, Any]]:
        rows = await self._execute(
            f"SELECT * FROM {self.SAVED_VIEWS_TABLE} "
            "WHERE scope = 'project' AND project_id = %s "
            "ORDER BY created_at DESC",
            (project_id,),
        )
        return [_decode_row(row) for row in rows]

    async def update_saved_view(
        self,
        saved_view_id: str,
        *,
        updated_by_user_id: str,
        **fields: Any,
    ) -> dict[str, Any] | None:
        _validate_column_names(fields.keys())
        unknown = set(fields) - (_SAVED_VIEW_UPDATE_COLUMNS - {"updated_by_user_id"})
        if unknown:
            raise ValueError(f"Columns not allowed in saved-view update: {sorted(unknown)}")
        existing = await self.get_saved_view(saved_view_id)
        if existing is None:
            return None
        candidate = dict(existing)
        candidate.update(fields)
        annotation_fields = await self._annotation_fields_for_saved_config(
            scope=str(candidate.get("scope") or ""),
            owner_user_id=candidate.get("owner_user_id"),
            project_id=candidate.get("project_id"),
            resource_families=candidate["resource_families"],
        )
        validate_view_config(
            resource_families=candidate["resource_families"],
            filters=candidate.get("filter_json") or {},
            sorts=candidate.get("sort_json") or [],
            grouping=candidate.get("group_json") or {},
            display=candidate.get("display_json") or {},
            annotation_fields=annotation_fields,
        )
        set_parts: list[str] = []
        values: list[Any] = []
        for column, value in fields.items():
            set_parts.append(f"{column} = %s")
            values.append(_encode(column, value))
        set_parts.append("updated_by_user_id = %s")
        values.append(updated_by_user_id)
        values.append(saved_view_id)
        await self._execute(
            f"UPDATE {self.SAVED_VIEWS_TABLE} SET {', '.join(set_parts)} WHERE id = %s",
            tuple(values),
        )
        return await self.get_saved_view(saved_view_id)

    async def delete_saved_view(self, saved_view_id: str) -> None:
        await self._execute(
            f"DELETE FROM {self.SAVED_VIEWS_TABLE} WHERE id = %s",
            (saved_view_id,),
        )

    async def get_override(self, saved_view_id: str, user_id: str) -> dict[str, Any] | None:
        rows = await self._execute(
            f"SELECT * FROM {self.OVERRIDES_TABLE} WHERE saved_view_id = %s AND user_id = %s",
            (saved_view_id, user_id),
        )
        return _decode_row(rows[0]) if rows else None

    async def upsert_override(
        self,
        saved_view_id: str,
        user_id: str,
        *,
        filter_json: dict[str, Any] | None = None,
        sort_json: list[dict[str, Any]] | None = None,
        group_json: dict[str, Any] | None = None,
        display_json: dict[str, Any] | None = None,
        layout: str | None = None,
    ) -> dict[str, Any]:
        saved_view = await self.get_saved_view(saved_view_id)
        if saved_view is None:
            raise ValueError("Saved view not found")
        candidate = dict(saved_view)
        if filter_json is not None:
            candidate["filter_json"] = filter_json
        if sort_json is not None:
            candidate["sort_json"] = sort_json
        if group_json is not None:
            candidate["group_json"] = group_json
        if display_json is not None:
            candidate["display_json"] = display_json
        annotation_fields = await self.list_annotation_fields(
            owner_user_id=user_id,
            project_id=candidate.get("project_id") if candidate.get("scope") == "project" else None,
            resource_families=candidate["resource_families"],
        )
        validate_view_config(
            resource_families=candidate["resource_families"],
            filters=candidate.get("filter_json") or {},
            sorts=candidate.get("sort_json") or [],
            grouping=candidate.get("group_json") or {},
            display=candidate.get("display_json") or {},
            annotation_fields=annotation_fields,
        )
        rows = await self._execute(
            f"INSERT INTO {self.OVERRIDES_TABLE} "
            "(saved_view_id, user_id, filter_json, sort_json, group_json, display_json, layout) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (saved_view_id, user_id) DO UPDATE SET "
            "filter_json = EXCLUDED.filter_json, "
            "sort_json = EXCLUDED.sort_json, "
            "group_json = EXCLUDED.group_json, "
            "display_json = EXCLUDED.display_json, "
            "layout = EXCLUDED.layout "
            "RETURNING *",
            (
                saved_view_id,
                user_id,
                _encode("filter_json", filter_json),
                _encode("sort_json", sort_json),
                _encode("group_json", group_json),
                _encode("display_json", display_json),
                layout,
            ),
        )
        return _decode_row(rows[0]) if rows else {}

    async def delete_override(self, saved_view_id: str, user_id: str) -> None:
        await self._execute(
            f"DELETE FROM {self.OVERRIDES_TABLE} WHERE saved_view_id = %s AND user_id = %s",
            (saved_view_id, user_id),
        )

    async def effective_saved_view(self, saved_view_id: str, user_id: str) -> dict[str, Any] | None:
        saved_view = await self.get_saved_view(saved_view_id)
        if saved_view is None:
            return None
        return _merge_override(saved_view, await self.get_override(saved_view_id, user_id))

    async def _annotation_fields_for_saved_config(
        self,
        *,
        scope: str,
        owner_user_id: str | None,
        project_id: str | None,
        resource_families: list[str],
    ) -> list[dict[str, Any]]:
        if scope == "project":
            return await self.list_annotation_fields(
                project_id=project_id,
                resource_families=resource_families,
            )
        return await self.list_annotation_fields(
            owner_user_id=owner_user_id,
            resource_families=resource_families,
        )

    async def upsert_resource_project_link(
        self,
        *,
        resource_family: str,
        resource_id: str,
        project_id: str,
        resolution_source: str,
        repo_full_name: str | None = None,
    ) -> dict[str, Any]:
        rows = await self._execute(
            f"INSERT INTO {self.PROJECT_LINKS_TABLE} "
            "(resource_family, resource_id, project_id, resolution_source, repo_full_name) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (resource_family, resource_id, project_id) DO UPDATE SET "
            "resolution_source = EXCLUDED.resolution_source, "
            "repo_full_name = EXCLUDED.repo_full_name "
            "RETURNING *",
            (resource_family, resource_id, project_id, resolution_source, repo_full_name),
        )
        return _decode_row(rows[0]) if rows else {}

    async def materialize_telemetry_session_project_links(
        self,
        *,
        session_ids: list[str] | None = None,
        limit: int = 500,
        dry_run: bool = False,
    ) -> list[dict[str, Any]]:
        """Link telemetry sessions to projects through unambiguous GitHub repo bindings.

        The code-telemetry ingestion path owns telemetry repo attribution (the
        session's ``repo_owner`` / ``repo_name``). Project-shared database
        views need that attribution materialized server-side so row reads can
        start from ``project_id``, not client inference.

        Two databases: the candidate sessions and their repo attribution are
        read on the telemetry DB, then matched against ``project_integrations``
        and upserted into the links table on the main DB in one statement.
        Returns the link rows written (new or changed); with ``dry_run`` the
        rows that would be, and nothing is written.
        """
        if session_ids is not None and not session_ids:
            return []
        if self._telemetry is None:
            return []
        safe_limit = max(1, min(limit, 5000))
        candidates = await self._telemetry.link_candidates(
            session_ids=session_ids, limit=safe_limit
        )
        if not candidates:
            return []
        tail = _LINK_DRY_RUN_TAIL if dry_run else _LINK_UPSERT_TAIL
        rows = await self._execute(
            """
            WITH candidate_sessions AS (
              SELECT c.resource_id, c.repo_name, c.repo_full_name
              FROM unnest(%s::text[], %s::text[], %s::text[])
                AS c(resource_id, repo_name, repo_full_name)
            ),
            github_projects AS (
              SELECT
                project_id,
                lower(config->>'repo_full_name') AS repo_full_name,
                lower(split_part(config->>'repo_full_name', '/', 2)) AS repo_name,
                config->>'repo_full_name' AS display_repo_full_name
              FROM project_integrations
              WHERE integration_type = 'github'
                AND NULLIF(config->>'repo_full_name', '') IS NOT NULL
            ),
            full_name_counts AS (
              SELECT repo_full_name, COUNT(DISTINCT project_id) AS project_count
              FROM github_projects
              GROUP BY repo_full_name
            ),
            repo_name_counts AS (
              SELECT repo_name, COUNT(DISTINCT project_id) AS project_count
              FROM github_projects
              GROUP BY repo_name
            ),
            matched AS (
              SELECT DISTINCT ON (cs.resource_id, gp.project_id)
                cs.resource_id,
                gp.project_id,
                gp.display_repo_full_name
              FROM candidate_sessions cs
              JOIN github_projects gp
                ON (
                  cs.repo_full_name IS NOT NULL
                  AND cs.repo_full_name = gp.repo_full_name
                )
                OR (
                  cs.repo_full_name IS NULL
                  AND cs.repo_name = gp.repo_name
                )
              LEFT JOIN full_name_counts fnc ON fnc.repo_full_name = gp.repo_full_name
              LEFT JOIN repo_name_counts rnc ON rnc.repo_name = gp.repo_name
              WHERE (
                  cs.repo_full_name IS NOT NULL
                  AND fnc.project_count = 1
                )
                OR (
                  cs.repo_full_name IS NULL
                  AND rnc.project_count = 1
                )
              ORDER BY cs.resource_id, gp.project_id, gp.display_repo_full_name
            ),
            """
            + tail,
            (
                [str(row["resource_id"]) for row in candidates],
                [row.get("repo_name") for row in candidates],
                [row.get("repo_full_name") for row in candidates],
            ),
        )
        return [_decode_row(row) for row in rows]

    async def _linked_telemetry_session_ids(
        self,
        project_id: str,
    ) -> tuple[list[str], bool]:
        """Telemetry session ids linked to ``project_id`` (main DB), as UUIDs.

        The links table is the project boundary for telemetry rows: the
        telemetry DB is then asked only about these ids (and the families they
        fold into). At most
        :data:`PROJECT_LINKED_SESSION_CAP` ids, the most recently linked first;
        the second value says the project has more (the view then reads that
        recent slice and its response says so, rather than failing).
        """
        clauses = ["project_id = %s", "resource_family = 'telemetry_session'"]
        args: list[Any] = [project_id, PROJECT_LINKED_SESSION_CAP + 1]
        rows = await self._execute(
            f"SELECT resource_id FROM {self.PROJECT_LINKS_TABLE} "
            f"WHERE {' AND '.join(clauses)} ORDER BY created_at DESC, resource_id DESC LIMIT %s",
            tuple(args),
        )
        truncated = len(rows) > PROJECT_LINKED_SESSION_CAP
        if truncated:
            logger.warning(
                "database_views.project_link_cap_exceeded",
                project_id=project_id,
                cap=PROJECT_LINKED_SESSION_CAP,
            )
            rows = rows[:PROJECT_LINKED_SESSION_CAP]
        return valid_uuids([str(row["resource_id"]) for row in rows]), truncated

    async def _telemetry_scope(self, user_id: str, project_id: str | None) -> TelemetryScope:
        if project_id:
            ids, truncated = await self._linked_telemetry_session_ids(project_id)
            return TelemetryScope.project(project_id, ids, truncated=truncated)
        return TelemetryScope.personal(user_id)

    async def create_annotation_field(
        self,
        *,
        scope: str,
        resource_family: str,
        slug: str,
        label: str,
        value_type: str,
        created_by_user_id: str,
        project_id: str | None = None,
        owner_user_id: str | None = None,
        validation_json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rows = await self._execute(
            f"INSERT INTO {self.ANNOTATION_FIELDS_TABLE} "
            "(scope, project_id, owner_user_id, resource_family, slug, label, value_type, "
            "validation_json, created_by_user_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "RETURNING *",
            (
                scope,
                project_id,
                owner_user_id,
                resource_family,
                slug,
                label,
                value_type,
                _encode("validation_json", validation_json or {}),
                created_by_user_id,
            ),
        )
        return _decode_row(rows[0]) if rows else {}

    async def get_annotation_field(self, field_id: str) -> dict[str, Any] | None:
        rows = await self._execute(
            f"SELECT * FROM {self.ANNOTATION_FIELDS_TABLE} WHERE id = %s",
            (field_id,),
        )
        return _decode_row(rows[0]) if rows else None

    async def list_annotation_fields(
        self,
        *,
        owner_user_id: str | None = None,
        project_id: str | None = None,
        resource_families: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if owner_user_id is not None:
            clauses.append("(scope = 'personal' AND owner_user_id = %s)")
            args.append(owner_user_id)
        if project_id is not None:
            clauses.append("(scope = 'project' AND project_id = %s)")
            args.append(project_id)
        if not clauses:
            return []
        where = "(" + " OR ".join(clauses) + ")"
        if resource_families:
            placeholders = ", ".join(["%s"] * len(resource_families))
            where += f" AND resource_family IN ({placeholders})"
            args.extend(resource_families)
        rows = await self._execute(
            f"SELECT * FROM {self.ANNOTATION_FIELDS_TABLE} WHERE {where} ORDER BY created_at ASC",
            tuple(args),
        )
        return [_decode_row(row) for row in rows]

    async def upsert_annotation_value(
        self,
        *,
        field_id: str,
        resource_family: str,
        resource_id: str,
        value: Any,
        updated_by_user_id: str,
    ) -> dict[str, Any]:
        rows = await self._execute(
            f"INSERT INTO {self.ANNOTATION_VALUES_TABLE} "
            "(field_id, resource_family, resource_id, value_json, updated_by_user_id) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (field_id, resource_family, resource_id) DO UPDATE SET "
            "value_json = EXCLUDED.value_json, "
            "updated_by_user_id = EXCLUDED.updated_by_user_id "
            "RETURNING *",
            (
                field_id,
                resource_family,
                resource_id,
                _encode("value_json", value),
                updated_by_user_id,
            ),
        )
        return _decode_row(rows[0]) if rows else {}

    async def list_annotation_values(
        self,
        *,
        resource_family: str,
        resource_ids: list[str],
        field_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        if not resource_ids:
            return []
        resource_placeholders = ", ".join(["%s"] * len(resource_ids))
        args: list[Any] = [resource_family, *resource_ids]
        where = f"resource_family = %s AND resource_id IN ({resource_placeholders})"
        if field_ids:
            field_placeholders = ", ".join(["%s"] * len(field_ids))
            where += f" AND field_id IN ({field_placeholders})"
            args.extend(field_ids)
        rows = await self._execute(
            f"SELECT * FROM {self.ANNOTATION_VALUES_TABLE} WHERE {where}",
            tuple(args),
        )
        return [_decode_row(row) for row in rows]

    async def list_execution_rows(
        self,
        *,
        user_id: str,
        resource_families: list[str],
        filters: dict[str, Any] | None = None,
        sorts: list[dict[str, Any]] | None = None,
        grouping: dict[str, Any] | None = None,
        display: dict[str, Any] | None = None,
        project_id: str | None = None,
        limit: int = 100,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Rows of a view within :data:`VIEW_REQUEST_TIMEOUT_S` (see :meth:`_list_rows`)."""
        try:
            async with asyncio.timeout(VIEW_REQUEST_TIMEOUT_S):
                return await self._list_rows(
                    user_id=user_id,
                    resource_families=resource_families,
                    filters=filters,
                    sorts=sorts,
                    grouping=grouping,
                    display=display,
                    project_id=project_id,
                    limit=limit,
                    cursor=cursor,
                )
        except TimeoutError as exc:
            raise DatabaseViewTimeoutError("The view took too long") from exc

    async def _list_rows(
        self,
        *,
        user_id: str,
        resource_families: list[str],
        filters: dict[str, Any] | None,
        sorts: list[dict[str, Any]] | None,
        grouping: dict[str, Any] | None,
        display: dict[str, Any] | None,
        project_id: str | None,
        limit: int,
        cursor: str | None,
    ) -> dict[str, Any]:
        """Return normalized execution rows after auth-scoped SQL constraints.

        Each family's base fragment projects the uniform ``(resource_family,
        resource_id, project_id, row_values jsonb)`` shape and is already
        scoped by project membership data (``project_id`` direct columns or
        ``database_resource_project_links``) or personal ownership. The
        fragments of the families that live in one database are ``UNION
        ALL``-ed into a ``candidates`` CTE (a :class:`_Partition`): the main
        app DB carries the harness families, the telemetry DB the telemetry
        families. That CTE is the immutable security boundary; the filter/sort
        compiler only adds row-level predicates on top of it, never widening
        the scope.

        Two execution paths:

        - **SQL path** (default): every partition runs the same compiled
          WHERE / ORDER BY on its own database, each returning its first
          ``limit + 1`` rows after ``cursor`` plus its total, group counts and
          facet counts. The pages are merged in Python on the sort-key values
          Postgres ordered them by (``_sort_<n>``, text under the "C"
          collation), so the merged page is exactly the first ``limit`` rows of
          the combined order; totals, groups and facets are summed.
          ``next_cursor`` is the keyset position of the last row returned.
        - **Python path**: taken only when the view filters/sorts/groups by an
          annotation field. Annotation values live in a sidecar table and are
          attached per-row in Python, so we fetch the candidate superset and run
          the legacy `_matches_filter`/`_sort_rows`/`_group_rows` helpers. It
          does not page (``next_cursor`` is always ``None``).

        ``telemetry_session`` rows are the sessions a person started (the same
        top-level predicate as ``GET /api/telemetry/sessions``); a view that
        filters on ``lineage`` / ``orphan_reason`` sees orphans too, and on the
        SQL path the ``lineage`` facet always counts them so the filter is
        discoverable (the annotation path, filtering in Python, does not). A
        filter tests the root's **own** row: unlike the transcripts list,
        whose facets match a family when any member matches, an errored
        subagent does not surface its clean root here.

        Both paths return the same response shape:
        ``{rows, total, groups, annotation_fields, facets, next_cursor}``. A
        cursor page (``cursor`` set) carries ``total`` but empty ``groups`` and
        ``facets``: those describe the whole view and came with the first page.
        """
        families = _normalize_resource_families(resource_families)
        annotation_fields = await self.list_annotation_fields(
            owner_user_id=user_id,
            project_id=project_id,
            resource_families=families,
        )
        validate_view_config(
            resource_families=families,
            filters=filters or {},
            sorts=sorts or [],
            grouping=grouping or {},
            display=display or {},
            annotation_fields=annotation_fields,
        )
        catalog = catalog_map(families, annotation_fields=annotation_fields)
        lineage = _lineage_mode(filters)
        bounds, window_notice = _telemetry_bounds(filters, families, now=datetime.now(UTC))
        if references_annotation(filters, sorts, grouping, catalog):
            if cursor:
                raise FieldValidationError(
                    "Paging is not supported for views that use an annotation field"
                )
            return await self._list_execution_rows_python(
                families=families,
                user_id=user_id,
                project_id=project_id,
                filters=filters,
                sorts=sorts,
                grouping=grouping,
                annotation_fields=annotation_fields,
                catalog=catalog,
                lineage=lineage,
                bounds=bounds,
                window_notice=window_notice,
                limit=limit,
            )
        return await self._list_execution_rows_sql(
            families=families,
            user_id=user_id,
            project_id=project_id,
            filters=filters,
            sorts=sorts,
            grouping=grouping,
            annotation_fields=annotation_fields,
            catalog=catalog,
            lineage=lineage,
            bounds=bounds,
            window_notice=window_notice,
            limit=limit,
            cursor=cursor,
        )

    def _candidates_cte(
        self,
        families: list[str],
        user_id: str,
        project_id: str | None,
    ) -> tuple[str, list[Any]]:
        """Build the ``UNION ALL`` candidate body of the main-DB families.

        Returns the inner SQL (without the ``WITH candidates AS (...)`` wrapper)
        plus the params for every family fragment in order. Families with no
        accessible rows (e.g. CLI sessions in personal scope) contribute no
        fragment, preserving the existing empty-result behavior. Telemetry
        families are skipped here: they compose on the telemetry DB
        (:meth:`_partitions`).
        """
        fragments: list[str] = []
        params: list[Any] = []
        for family in families:
            base = self._family_base_sql(family=family, user_id=user_id, project_id=project_id)
            if base is None:
                continue
            sql, frag_params = base
            fragments.append(f"({sql})")
            params.extend(frag_params)
        body = "\nUNION ALL\n".join(fragments)
        return body, params

    def _telemetry_candidates(
        self,
        families: list[str],
        scope: TelemetryScope,
        lineage: LineageMode,
        bounds: TelemetryBounds,
    ) -> tuple[str, list[Any]]:
        """The telemetry DB's ``UNION ALL`` candidate body (same shape)."""
        assert self._telemetry is not None
        fragments: list[str] = []
        params: list[Any] = []
        for family in families:
            if family not in TELEMETRY_FAMILIES:
                continue
            base = self._telemetry.family_base_sql(
                family, scope=scope, lineage=lineage, bounds=bounds
            )
            if base is None:
                continue
            sql, frag_params = base
            fragments.append(_fenced(sql))
            params.extend(frag_params)
        return "\nUNION ALL\n".join(fragments), params

    async def _partitions(
        self,
        families: list[str],
        user_id: str,
        project_id: str | None,
        lineage: LineageMode,
        bounds: TelemetryBounds,
    ) -> tuple[list[_Partition], TelemetryScope | None]:
        """One :class:`_Partition` per database that has accessible rows."""
        partitions: list[_Partition] = []
        body, params = self._candidates_cte(families, user_id, project_id)
        if body:
            partitions.append(_Partition("main", self._execute, body, params))
        scope: TelemetryScope | None = None
        if any(family in TELEMETRY_FAMILIES for family in families):
            if self._telemetry is None:
                logger.warning(
                    "database_views.telemetry_pool_missing",
                    families=sorted(set(families) & TELEMETRY_FAMILIES),
                )
            else:
                scope = await self._telemetry_scope(user_id, project_id)
                body, params = self._telemetry_candidates(families, scope, lineage, bounds)
                if body:
                    # Gated and statement-timed: this pool is the ingest pool.
                    partitions.append(
                        _Partition("telemetry", self._telemetry.view_execute, body, params)
                    )
        return partitions, scope

    async def _list_execution_rows_sql(
        self,
        *,
        families: list[str],
        user_id: str,
        project_id: str | None,
        filters: dict[str, Any] | None,
        sorts: list[dict[str, Any]] | None,
        grouping: dict[str, Any] | None,
        annotation_fields: list[dict[str, Any]],
        catalog: dict[str, FieldDefinition],
        lineage: LineageMode,
        bounds: TelemetryBounds,
        window_notice: str | None,
        limit: int,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        where = compile_filter_tree(filters, catalog)
        keys = compile_sort_keys(sorts, catalog)
        after: CompiledClause | None = None
        if cursor:
            values, cursor_family, cursor_id = decode_cursor(cursor, keys)
            after = compile_after_cursor(keys, values, cursor_family, cursor_id)
        partitions, scope = await self._partitions(families, user_id, project_id, lineage, bounds)
        notices = _notices(window_notice=window_notice, scope=scope)
        if not partitions:
            return {
                "rows": [],
                "total": 0,
                "groups": [],
                "annotation_fields": annotation_fields,
                "facets": {},
                "next_cursor": None,
                "notices": notices,
                "partial": False,
            }
        # The databases answer concurrently; so does the orphan count, which a
        # roots-only view needs for its ``lineage`` facet.
        # Facets and groups describe the whole view and are the costliest
        # queries (they read every candidate); a cursor page only appends rows
        # to a first page that already carried them.
        summarize = after is None
        want_orphans = (
            summarize
            and lineage == LINEAGE_ROOTS
            and scope is not None
            and "telemetry_session" in families
            and "lineage" in catalog
        )
        facet_slugs = sorted(_faceted_slugs(catalog)) if summarize else []

        def run(partition: _Partition) -> Awaitable[Any]:
            coro = self._run_partition(
                partition,
                where=where,
                after=after,
                keys=keys,
                grouping=grouping if summarize else None,
                facet_slugs=facet_slugs,
                limit=limit,
            )
            return _tolerant(coro) if partition.name == "telemetry" else coro

        try:
            gathered = await _gather_or_cancel(
                *(run(partition) for partition in partitions),
                *(
                    [_tolerant(self._orphan_facet_rows(scope, where))]
                    if want_orphans and scope
                    else []
                ),
            )
        except asyncpg.exceptions.DataError as exc:
            # A filter or cursor value Postgres cannot cast for its field: the
            # request is wrong, not the server.
            raise FieldValidationError(
                "A filter or cursor value is not valid for its field"
            ) from exc
        partial = any(item is _UNAVAILABLE for item in gathered)
        results: list[_PartitionResult] = [
            item for item in gathered[: len(partitions)] if item is not _UNAVAILABLE
        ]
        orphan_tail = gathered[len(partitions) :]
        orphan_rows: list[dict[str, Any]] = (
            orphan_tail[0] if orphan_tail and orphan_tail[0] is not _UNAVAILABLE else []
        )
        merged = sorted(
            (row for result in results for row in result.page),
            key=functools.cmp_to_key(_row_order(keys)),
        )
        page_rows = merged[:limit]
        next_cursor = None
        # A partial page cannot be continued: the missing database's rows
        # would be skipped by a cursor taken from the other's.
        if len(merged) > limit and page_rows and not partial:
            last = page_rows[-1]
            next_cursor = encode_cursor(
                keys,
                [last.get(f"_sort_{index}") for index in range(len(keys))],
                str(last.get("resource_family")),
                str(last.get("resource_id")),
            )
            if next_cursor is None:
                logger.warning("database_views.cursor_too_long", sort_levels=len(keys))
        facet_rows = [row for result in results for row in result.facet_rows]
        facet_rows.extend(orphan_rows)

        rows = [_normalize_row(row) for row in page_rows]
        rows, attached = await self._attach_telemetry_page_fields(rows)
        partial = partial or not attached
        rows = await self._attach_annotation_values(rows, annotation_fields)
        if partial:
            notices = [*notices, _PARTIAL_NOTICE]
        return {
            "rows": rows,
            "total": sum(result.total for result in results),
            "groups": _merge_groups(
                (grouping or {}).get("field"), [result.groups for result in results]
            ),
            "annotation_fields": annotation_fields,
            "facets": _collect_facets(facet_rows, catalog),
            "next_cursor": next_cursor,
            "notices": notices,
            "partial": partial,
        }

    async def _run_partition(
        self,
        partition: _Partition,
        *,
        where: CompiledClause,
        after: CompiledClause | None,
        keys: list[SortKey],
        grouping: dict[str, Any] | None,
        facet_slugs: list[str],
        limit: int,
    ) -> _PartitionResult:
        """Page, total, groups and facets of one database's candidates."""
        cte = f"WITH candidates AS (\n{partition.body}\n)"
        page_where = where.sql if after is None else f"{where.sql} AND {after.sql}"
        page_params = [*where.params, *(after.params if after is not None else [])]
        page = await partition.execute(
            f"{cte} SELECT *{sort_key_columns(keys)} FROM candidates WHERE {page_where} "
            f"ORDER BY {order_by_for_keys(keys)} LIMIT %s",
            tuple([*partition.params, *page_params, limit + 1]),
        )
        count_rows = await partition.execute(
            f"{cte} SELECT count(*) AS total FROM candidates WHERE {where.sql}",
            tuple([*partition.params, *where.params]),
        )
        total = int(count_rows[0].get("total") or 0) if count_rows else 0
        groups = await self._sql_groups(partition, cte, where, grouping)
        facet_rows = await self._sql_facet_rows(partition, cte, where, facet_slugs)
        return _PartitionResult(page, total, groups, facet_rows)

    async def _orphan_facet_rows(
        self,
        scope: TelemetryScope,
        where: CompiledClause,
    ) -> list[dict[str, Any]]:
        """The ``lineage = orphan`` facet bucket of a roots-only view.

        A roots-only view admits no orphans, so its own facet query can never
        offer the value that opts into them. This counts the orphans the view
        would show under its other filters (what ``GET /telemetry/sessions/
        count?orphans=true`` reports beside the transcripts list's toggle).
        """
        assert self._telemetry is not None
        base = self._telemetry.family_base_sql(
            "telemetry_session", scope=scope, lineage=LINEAGE_ORPHANS
        )
        if base is None:
            return []
        sql, params = base
        rows = await self._telemetry.view_execute(
            f"WITH candidates AS (\n{_fenced(sql)}\n) "
            f"SELECT count(*) AS total FROM candidates WHERE {where.sql}",
            tuple([*params, *where.params]),
        )
        count = int(rows[0].get("total") or 0) if rows else 0
        return [{"key": "lineage", "value": "orphan", "count": count}] if count else []

    async def _sql_groups(
        self,
        partition: _Partition,
        cte: str,
        where: CompiledClause,
        grouping: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        field_slug = (grouping or {}).get("field")
        if not field_slug:
            return []
        # GROUP BY 1 references the SELECT ordinal so the grouped expression is
        # byte-identical to the projected one. Repeating ``row_values->>%s``
        # in the GROUP BY instead would bind a *second* $N placeholder, which
        # Postgres treats as a distinct expression -> "must appear in GROUP BY".
        rows = await partition.execute(
            f"{cte} "
            "SELECT row_values->>%s AS value, count(*) AS count "
            f"FROM candidates WHERE {where.sql} "
            "GROUP BY 1",
            tuple([*partition.params, str(field_slug), *where.params]),
        )
        return [
            {
                "field": field_slug,
                "value": "" if row.get("value") is None else str(row.get("value")),
                "count": int(row.get("count") or 0),
            }
            for row in rows
        ]

    async def _sql_facet_rows(
        self,
        partition: _Partition,
        cte: str,
        where: CompiledClause,
        facet_slugs: list[str],
    ) -> list[dict[str, Any]]:
        """Per-key value counts over one partition's filtered candidate set.

        Facets reflect the currently-filtered, project-scoped candidate set —
        i.e. "counts within the view", the desired Notion-like behavior — rather
        than the unfiltered universe. A single round-trip explodes the
        ``row_values`` pairs of the faceted fields (``facet_slugs``: filterable,
        low-cardinality value types; datetimes, numbers and payloads never
        become buckets, so they are not exploded); :func:`_collect_facets` then
        sums the partitions, sorts each bucket by count desc then label, and
        caps at ``_FACET_VALUE_CAP`` values.
        """
        if not facet_slugs:
            return []
        return await partition.execute(
            f"{cte} "
            "SELECT kv.key AS key, kv.value AS value, count(*) AS count "
            f"FROM candidates c, LATERAL jsonb_each_text(c.row_values) AS kv(key, value) "
            f"WHERE {where.sql} AND kv.key = ANY(%s::text[]) AND kv.value IS NOT NULL "
            "GROUP BY kv.key, kv.value",
            tuple([*partition.params, *where.params, facet_slugs]),
        )

    async def _list_execution_rows_python(
        self,
        *,
        families: list[str],
        user_id: str,
        project_id: str | None,
        filters: dict[str, Any] | None,
        sorts: list[dict[str, Any]] | None,
        grouping: dict[str, Any] | None,
        annotation_fields: list[dict[str, Any]],
        catalog: dict[str, FieldDefinition],
        lineage: LineageMode,
        bounds: TelemetryBounds,
        window_notice: str | None,
        limit: int,
    ) -> dict[str, Any]:
        """Annotation-aware path: fetch candidate superset, filter in Python.

        Used only when the view references an annotation field. Annotation values
        are stored in a sidecar table and attached per-row, so the JSONB SQL
        predicate cannot see them; the legacy Python helpers operate over the
        attached `row["values"]` instead. Facets are derived in Python over the
        same candidate rows so the response shape stays consistent.
        """
        candidate_rows: list[dict[str, Any]] = []
        scope: TelemetryScope | None = None
        telemetry_failed = False
        for family in families:
            if family in TELEMETRY_FAMILIES:
                if self._telemetry is None or telemetry_failed:
                    continue
                if scope is None:
                    scope = await self._telemetry_scope(user_id, project_id)
                fetched = await _tolerant(
                    self._telemetry.rows_for_family(
                        family,
                        scope=scope,
                        lineage=lineage,
                        bounds=bounds,
                        limit=max(limit * 5, limit),
                    )
                )
                if fetched is _UNAVAILABLE:
                    telemetry_failed = True
                    continue
                candidate_rows.extend(fetched)
                continue
            candidate_rows.extend(
                await self._rows_for_family(
                    family=family,
                    user_id=user_id,
                    project_id=project_id,
                    limit=max(limit * 5, limit),
                )
            )
        rows = [_normalize_row(row) for row in candidate_rows]
        rows = await self._attach_annotation_values(rows, annotation_fields)
        rows = [row for row in rows if _matches_filter(filters or {}, row["values"])]
        rows = _sort_rows(rows, sorts or [])
        grouped = _group_rows(rows, grouping or {})
        facets = _collect_facets_from_values(rows, catalog)
        page, attached = await self._attach_telemetry_page_fields(rows[:limit])
        attached = attached and not telemetry_failed
        notices = _notices(window_notice=window_notice, scope=scope)
        return {
            "rows": page,
            "total": len(rows),
            "groups": grouped,
            "annotation_fields": annotation_fields,
            "facets": facets,
            "next_cursor": None,
            "notices": notices if attached else [*notices, _PARTIAL_NOTICE],
            "partial": not attached,
        }

    async def _attach_telemetry_page_fields(
        self, rows: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], bool]:
        """Fill the page-only telemetry fields; ``False`` if the telemetry DB failed.

        * ``child_runs`` on ``telemetry_session`` rows: the agent runs a
          session launched are not rows of their own; this count (direct
          lineage children, as the transcripts list counts them) says they are
          one click away on its page.
        * ``payload_summary`` on ``telemetry_event`` rows, redacted
          (:mod:`neura.database_views.telemetry_redaction`).

        Computed after paging, so each costs one indexed probe per row.
        """
        sessions = [r["resource_id"] for r in rows if r["resource_family"] == "telemetry_session"]
        events = [r["resource_id"] for r in rows if r["resource_family"] == "telemetry_event"]
        if self._telemetry is None or not (sessions or events):
            return rows, True
        try:
            counts = await self._telemetry.child_run_counts(sessions) if sessions else {}
            summaries = await self._telemetry.event_payload_summaries(events) if events else {}
        except _TELEMETRY_FAILURES:
            logger.warning("database_views.telemetry_page_fields_failed", exc_info=True)
            return rows, False
        for row in rows:
            if row["resource_family"] == "telemetry_session":
                row["values"]["child_runs"] = counts.get(str(row["resource_id"]), 0)
            elif row["resource_family"] == "telemetry_event":
                row["values"]["payload_summary"] = summaries.get(str(row["resource_id"]))
        return rows, True

    async def _attach_annotation_values(
        self,
        rows: list[dict[str, Any]],
        annotation_fields: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        for row in rows:
            row["annotations"] = {}
        if not rows or not annotation_fields:
            return rows

        fields_by_family: dict[str, list[dict[str, Any]]] = {}
        for field in annotation_fields:
            family = str(field.get("resource_family") or "")
            fields_by_family.setdefault(family, []).append(field)

        value_index: dict[tuple[str, str, str], Any] = {}
        for family, fields in fields_by_family.items():
            resource_ids = [
                row["resource_id"] for row in rows if row.get("resource_family") == family
            ]
            if not resource_ids:
                continue
            field_ids = [str(field["id"]) for field in fields if field.get("id")]
            values = await self.list_annotation_values(
                resource_family=family,
                resource_ids=resource_ids,
                field_ids=field_ids,
            )
            for value_row in values:
                value_index[
                    (
                        str(value_row.get("field_id")),
                        str(value_row.get("resource_family")),
                        str(value_row.get("resource_id")),
                    )
                ] = value_row.get("value_json")

        for row in rows:
            family = str(row.get("resource_family") or "")
            for field in fields_by_family.get(family, []):
                field_id = str(field.get("id") or "")
                key = (field_id, family, str(row.get("resource_id")))
                if key not in value_index:
                    continue
                value = value_index[key]
                row["annotations"][field_id] = value
                row["values"][annotation_field_slug(field_id)] = value
        return rows

    async def get_execution_row_evidence(
        self,
        *,
        user_id: str,
        resource_family: str,
        resource_id: str,
        project_id: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any] | None:
        """Load payload-heavy evidence for one visible execution row."""
        if resource_family == "code_session":
            return await self._code_session_evidence(
                user_id=user_id,
                resource_id=resource_id,
                project_id=project_id,
                limit=limit,
            )
        if resource_family == "code_session_event":
            return await self._code_session_event_evidence(
                user_id=user_id,
                resource_id=resource_id,
                project_id=project_id,
            )
        if resource_family == "agent_session":
            return await self._agent_session_evidence(
                resource_id=resource_id,
                project_id=project_id,
                limit=limit,
            )
        if resource_family == "agent_action":
            return await self._agent_action_evidence(
                resource_id=resource_id,
                project_id=project_id,
            )
        if resource_family == "browser_run":
            return await self._browser_run_evidence(
                user_id=user_id,
                resource_id=resource_id,
                project_id=project_id,
            )
        if resource_family == "telemetry_session":
            return await self._telemetry_session_evidence(
                user_id=user_id,
                resource_id=resource_id,
                project_id=project_id,
                limit=limit,
            )
        if resource_family == "telemetry_event":
            return await self._telemetry_event_evidence(
                user_id=user_id,
                resource_id=resource_id,
                project_id=project_id,
            )
        return None

    async def _code_session_evidence(
        self,
        *,
        user_id: str,
        resource_id: str,
        project_id: str | None,
        limit: int,
    ) -> dict[str, Any] | None:
        if project_id:
            rows = await self._execute(
                f"""
                SELECT to_jsonb(cs) AS row
                FROM code_sessions cs
                JOIN {self.PROJECT_LINKS_TABLE} l
                  ON l.resource_family = 'code_session'
                 AND l.resource_id = cs.id::text
                 AND l.project_id = %s
                WHERE cs.id::text = %s
                """,
                (project_id, resource_id),
            )
        else:
            rows = await self._execute(
                """
                SELECT to_jsonb(cs) AS row
                FROM code_sessions cs
                WHERE cs.id::text = %s AND cs.actor_user_id = %s
                """,
                (resource_id, user_id),
            )
        if not rows:
            return None
        events = await self._execute(
            """
            SELECT to_jsonb(e) AS row
            FROM code_session_events e
            WHERE e.session_id::text = %s
            ORDER BY e.seq ASC
            LIMIT %s
            """,
            (resource_id, limit),
        )
        return {
            "resource_family": "code_session",
            "resource_id": resource_id,
            "row": _decode_json_value(rows[0].get("row")),
            "events": [_decode_json_value(row.get("row")) for row in events],
        }

    async def _code_session_event_evidence(
        self,
        *,
        user_id: str,
        resource_id: str,
        project_id: str | None,
    ) -> dict[str, Any] | None:
        if project_id:
            rows = await self._execute(
                f"""
                SELECT to_jsonb(e) AS row
                FROM code_session_events e
                JOIN code_sessions cs ON cs.id = e.session_id
                JOIN {self.PROJECT_LINKS_TABLE} l
                  ON l.resource_family = 'code_session'
                 AND l.resource_id = cs.id::text
                 AND l.project_id = %s
                WHERE e.id::text = %s
                """,
                (project_id, resource_id),
            )
        else:
            rows = await self._execute(
                """
                SELECT to_jsonb(e) AS row
                FROM code_session_events e
                JOIN code_sessions cs ON cs.id = e.session_id
                WHERE e.id::text = %s AND cs.actor_user_id = %s
                """,
                (resource_id, user_id),
            )
        if not rows:
            return None
        return {
            "resource_family": "code_session_event",
            "resource_id": resource_id,
            "row": _decode_json_value(rows[0].get("row")),
        }

    async def _agent_session_evidence(
        self,
        *,
        resource_id: str,
        project_id: str | None,
        limit: int,
    ) -> dict[str, Any] | None:
        if not project_id:
            return None
        rows = await self._execute(
            """
            SELECT to_jsonb(s) AS row
            FROM agent_sessions s
            WHERE s.id = %s AND s.project_id = %s
            """,
            (resource_id, project_id),
        )
        if not rows:
            return None
        actions = await self._execute(
            """
            SELECT to_jsonb(a) AS row
            FROM agent_actions a
            WHERE a.session_id = %s
            ORDER BY a.created_at ASC, a.id ASC
            LIMIT %s
            """,
            (resource_id, limit),
        )
        return {
            "resource_family": "agent_session",
            "resource_id": resource_id,
            "row": _decode_json_value(rows[0].get("row")),
            "actions": [_decode_json_value(row.get("row")) for row in actions],
        }

    async def _agent_action_evidence(
        self,
        *,
        resource_id: str,
        project_id: str | None,
    ) -> dict[str, Any] | None:
        if not project_id:
            return None
        rows = await self._execute(
            """
            SELECT to_jsonb(a) AS row
            FROM agent_actions a
            JOIN agent_sessions s ON s.id = a.session_id
            WHERE a.id::text = %s AND s.project_id = %s
            """,
            (resource_id, project_id),
        )
        if not rows:
            return None
        return {
            "resource_family": "agent_action",
            "resource_id": resource_id,
            "row": _decode_json_value(rows[0].get("row")),
        }

    async def _browser_run_evidence(
        self,
        *,
        user_id: str,
        resource_id: str,
        project_id: str | None,
    ) -> dict[str, Any] | None:
        if project_id:
            rows = await self._execute(
                """
                SELECT to_jsonb(r) AS row, to_jsonb(t) AS test
                FROM browser_test_runs r
                LEFT JOIN browser_tests t ON t.id = r.test_id
                WHERE r.id = %s AND r.project_id = %s
                """,
                (resource_id, project_id),
            )
        else:
            rows = await self._execute(
                """
                SELECT to_jsonb(r) AS row, to_jsonb(t) AS test
                FROM browser_test_runs r
                JOIN browser_tests t ON t.id = r.test_id
                WHERE r.id = %s AND t.created_by = %s
                """,
                (resource_id, user_id),
            )
        if not rows:
            return None
        return {
            "resource_family": "browser_run",
            "resource_id": resource_id,
            "row": _decode_json_value(rows[0].get("row")),
            "test": _decode_json_value(rows[0].get("test")),
        }

    async def _telemetry_evidence_scope(
        self,
        *,
        user_id: str,
        project_id: str | None,
    ) -> TelemetryScope | None:
        """The scope one telemetry evidence read runs under, or ``None`` (denied).

        The rows' scope exactly: personal reads are owner-scoped on the
        telemetry DB; project reads resolve the project's links on the main DB
        and admit what they fold into (a root reached through a linked
        descendant included). A project with no links is denied outright.
        """
        scope = await self._telemetry_scope(user_id, project_id)
        if scope.is_project and not scope.session_ids:
            return None
        return scope

    async def _telemetry_session_evidence(
        self,
        *,
        user_id: str,
        resource_id: str,
        project_id: str | None,
        limit: int,
    ) -> dict[str, Any] | None:
        if self._telemetry is None:
            return None
        scope = await self._telemetry_evidence_scope(user_id=user_id, project_id=project_id)
        if scope is None:
            return None
        evidence = await self._telemetry.session_evidence(resource_id, scope=scope, limit=limit)
        if evidence is None:
            return None
        return {
            "resource_family": "telemetry_session",
            "resource_id": evidence["resource_id"],
            "row": _decode_json_value(evidence["row"]),
            "events": [_decode_json_value(row) for row in evidence["events"]],
            "child_runs": evidence["child_runs"],
            "lineage": evidence["lineage"],
            "orphan_reason": evidence["orphan_reason"],
        }

    async def _telemetry_event_evidence(
        self,
        *,
        user_id: str,
        resource_id: str,
        project_id: str | None,
    ) -> dict[str, Any] | None:
        if self._telemetry is None:
            return None
        scope = await self._telemetry_evidence_scope(user_id=user_id, project_id=project_id)
        if scope is None:
            return None
        evidence = await self._telemetry.event_evidence(resource_id, scope=scope)
        if evidence is None:
            return None
        return {
            "resource_family": "telemetry_event",
            "resource_id": evidence["resource_id"],
            "row": _decode_json_value(evidence["row"]),
            "root_session_id": evidence["root_session_id"],
        }

    async def _rows_for_family(
        self,
        *,
        family: str,
        user_id: str,
        project_id: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        if family == "code_session":
            return await self._code_session_rows(
                user_id=user_id, project_id=project_id, limit=limit
            )
        if family == "code_session_event":
            return await self._code_session_event_rows(
                user_id=user_id,
                project_id=project_id,
                limit=limit,
            )
        if family == "agent_session":
            return await self._agent_session_rows(
                user_id=user_id, project_id=project_id, limit=limit
            )
        if family == "agent_action":
            return await self._agent_action_rows(
                user_id=user_id, project_id=project_id, limit=limit
            )
        if family == "browser_run":
            return await self._browser_run_rows(user_id=user_id, project_id=project_id, limit=limit)
        # Telemetry families are read on the telemetry DB
        # (DatabaseViewTelemetrySource.rows_for_family), never here.
        return []

    def _family_base_sql(
        self,
        *,
        family: str,
        user_id: str,
        project_id: str | None,
    ) -> tuple[str, list[Any]] | None:
        """Return the project/user-scoped base SELECT fragment for one family.

        The fragment projects ``(resource_family, resource_id, project_id,
        row_values)`` with NO inner ``ORDER BY``/``LIMIT`` so it can be composed
        into the ``candidates`` CTE. Scoping is identical to the per-family
        ``_<family>_rows`` methods — this is the security boundary. Returns
        ``None`` for families that have no accessible rows in the requested scope
        (e.g. CLI sessions/actions without a project), and for the telemetry
        families, which live on the telemetry DB
        (:class:`DatabaseViewTelemetrySource`).
        """
        builders = {
            "code_session": self._code_session_base_sql,
            "code_session_event": self._code_session_event_base_sql,
            "agent_session": self._agent_session_base_sql,
            "agent_action": self._agent_action_base_sql,
            "browser_run": self._browser_run_base_sql,
        }
        builder = builders.get(family)
        if builder is None:
            return None
        return builder(user_id=user_id, project_id=project_id)

    def _code_session_base_sql(
        self,
        *,
        user_id: str,
        project_id: str | None,
    ) -> tuple[str, list[Any]]:
        projection = """
              jsonb_build_object(
                'resource', 'Code Session',
                'name_or_id', cs.id::text,
                'project', {project_expr},
                'repo', cs.repo_full_name,
                'tool_or_runtime', cs.runtime,
                'status', cs.status,
                'started_or_created_at', COALESCE(cs.started_at, cs.created_at),
                'finished_or_last_event_at', cs.finished_at,
                'duration_ms',
                  CASE WHEN cs.started_at IS NOT NULL AND cs.finished_at IS NOT NULL
                  THEN EXTRACT(EPOCH FROM (cs.finished_at - cs.started_at)) * 1000
                  ELSE NULL END,
                'cost_usd', cs.cost_usd,
                'error', cs.error,
                'evidence_links', jsonb_build_array(cs.pr_url),
                'repo_full_name', cs.repo_full_name,
                'ticket_id', cs.ticket_id,
                'linear_issue_id', cs.ticket_id,
                'runtime', cs.runtime,
                'branch', cs.branch,
                'created_at', cs.created_at,
                'started_at', cs.started_at,
                'finished_at', cs.finished_at,
                'pr_url', cs.pr_url
              ) AS row_values
        """
        if project_id:
            sql = f"""
                SELECT
                  'code_session' AS resource_family,
                  cs.id::text AS resource_id,
                  l.project_id AS project_id,
                  {projection.format(project_expr="l.project_id")}
                FROM code_sessions cs
                JOIN {self.PROJECT_LINKS_TABLE} l
                  ON l.resource_family = 'code_session'
                 AND l.resource_id = cs.id::text
                 AND l.project_id = %s
            """
            return sql, [project_id]
        sql = f"""
            SELECT
              'code_session' AS resource_family,
              cs.id::text AS resource_id,
              NULL::text AS project_id,
              {projection.format(project_expr="NULL")}
            FROM code_sessions cs
            WHERE cs.actor_user_id = %s
        """
        return sql, [user_id]

    async def _code_session_rows(
        self,
        *,
        user_id: str,
        project_id: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        sql, params = self._code_session_base_sql(user_id=user_id, project_id=project_id)
        return await self._execute(
            f"{sql} ORDER BY cs.created_at DESC LIMIT %s",
            tuple([*params, limit]),
        )

    async def _code_session_event_rows(
        self,
        *,
        user_id: str,
        project_id: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        sql, params = self._code_session_event_base_sql(user_id=user_id, project_id=project_id)
        return await self._execute(
            f"{sql} ORDER BY e.ts DESC LIMIT %s",
            tuple([*params, limit]),
        )

    def _code_session_event_base_sql(
        self,
        *,
        user_id: str,
        project_id: str | None,
    ) -> tuple[str, list[Any]]:
        projection = """
              jsonb_build_object(
                'resource', 'Code Event',
                'name_or_id', e.id::text,
                'project', {project_expr},
                'repo', cs.repo_full_name,
                'tool_or_runtime', cs.runtime,
                'status', cs.status,
                'started_or_created_at', e.ts,
                'finished_or_last_event_at', e.ts,
                'seq', e.seq,
                'type', e.type,
                'ts', e.ts,
                'payload_summary', left(e.payload::text, 240),
                'session_id', e.session_id::text
              ) AS row_values
        """
        if project_id:
            sql = f"""
                SELECT
                  'code_session_event' AS resource_family,
                  e.id::text AS resource_id,
                  l.project_id AS project_id,
                  {projection.format(project_expr="l.project_id")}
                FROM code_session_events e
                JOIN code_sessions cs ON cs.id = e.session_id
                JOIN {self.PROJECT_LINKS_TABLE} l
                  ON l.resource_family = 'code_session'
                 AND l.resource_id = cs.id::text
                 AND l.project_id = %s
            """
            return sql, [project_id]
        sql = f"""
            SELECT
              'code_session_event' AS resource_family,
              e.id::text AS resource_id,
              NULL::text AS project_id,
              {projection.format(project_expr="NULL")}
            FROM code_session_events e
            JOIN code_sessions cs ON cs.id = e.session_id
            WHERE cs.actor_user_id = %s
        """
        return sql, [user_id]

    async def _agent_session_rows(
        self,
        *,
        user_id: str,
        project_id: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        base = self._agent_session_base_sql(user_id=user_id, project_id=project_id)
        if base is None:
            return []
        sql, params = base
        return await self._execute(
            f"{sql} ORDER BY s.created_at DESC LIMIT %s",
            tuple([*params, limit]),
        )

    def _agent_session_base_sql(
        self,
        *,
        user_id: str,  # noqa: ARG002 - no personal owner exists for legacy rows.
        project_id: str | None,
    ) -> tuple[str, list[Any]] | None:
        if not project_id:
            return None
        sql = """
            SELECT
              'agent_session' AS resource_family,
              s.id::text AS resource_id,
              s.project_id AS project_id,
              jsonb_build_object(
                'resource', 'CLI Session',
                'name_or_id', COALESCE(s.agent_session_id, s.id),
                'project', s.project_id,
                'repo',
                  CASE WHEN s.repo_owner IS NOT NULL AND s.repo_name IS NOT NULL
                  THEN s.repo_owner || '/' || s.repo_name ELSE NULL END,
                'tool_or_runtime', s.tool,
                'status', s.status,
                'started_or_created_at', s.created_at,
                'finished_or_last_event_at', s.updated_at,
                'duration_ms', s.duration_ms,
                'cost_usd', s.total_cost_usd,
                'error', NULL,
                'agent_session_id', s.agent_session_id,
                'tool', s.tool,
                'branch_name', s.branch_name,
                'base_commit', s.base_commit,
                'created_at', s.created_at,
                'total_cost_usd', s.total_cost_usd,
                'exit_code', s.exit_code
              ) AS row_values
            FROM agent_sessions s
            WHERE s.project_id = %s
        """
        return sql, [project_id]

    async def _agent_action_rows(
        self,
        *,
        user_id: str,
        project_id: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        base = self._agent_action_base_sql(user_id=user_id, project_id=project_id)
        if base is None:
            return []
        sql, params = base
        return await self._execute(
            f"{sql} ORDER BY a.created_at DESC LIMIT %s",
            tuple([*params, limit]),
        )

    def _agent_action_base_sql(
        self,
        *,
        user_id: str,  # noqa: ARG002 - no personal owner exists for legacy rows.
        project_id: str | None,
    ) -> tuple[str, list[Any]] | None:
        if not project_id:
            return None
        sql = """
            SELECT
              'agent_action' AS resource_family,
              a.id::text AS resource_id,
              s.project_id AS project_id,
              jsonb_build_object(
                'resource', 'CLI Action',
                'name_or_id', a.id::text,
                'project', s.project_id,
                'repo',
                  CASE WHEN s.repo_owner IS NOT NULL AND s.repo_name IS NOT NULL
                  THEN s.repo_owner || '/' || s.repo_name ELSE NULL END,
                'tool_or_runtime', COALESCE(a.tool_name, s.tool),
                'status', s.status,
                'started_or_created_at', a.created_at,
                'finished_or_last_event_at', a.created_at,
                'duration_ms', a.duration_ms,
                'tokens', COALESCE(a.tokens_in, 0) + COALESCE(a.tokens_out, 0),
                'error', a.error,
                'action_type', a.action_type,
                'tool_name', a.tool_name,
                'created_at', a.created_at,
                'tokens_in', a.tokens_in,
                'tokens_out', a.tokens_out
              ) AS row_values
            FROM agent_actions a
            JOIN agent_sessions s ON s.id = a.session_id
            WHERE s.project_id = %s
        """
        return sql, [project_id]

    async def _browser_run_rows(
        self,
        *,
        user_id: str,
        project_id: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        sql, params = self._browser_run_base_sql(user_id=user_id, project_id=project_id)
        return await self._execute(
            f"{sql} ORDER BY r.created_at DESC LIMIT %s",
            tuple([*params, limit]),
        )

    def _browser_run_base_sql(
        self,
        *,
        user_id: str,
        project_id: str | None,
    ) -> tuple[str, list[Any]]:
        projection = """
              jsonb_build_object(
                'resource', 'Browser Run',
                'name_or_id', r.id,
                'project', {project_expr},
                'repo', NULL,
                'tool_or_runtime', 'browser',
                'status', r.status,
                'started_or_created_at', COALESCE(r.started_at, r.created_at),
                'finished_or_last_event_at', r.completed_at,
                'duration_ms', r.duration_ms,
                'error', r.error_message,
                'evidence_links', jsonb_build_array(r.video_path),
                'test_id', r.test_id,
                'trigger', r.trigger,
                'trigger_source', r.trigger_source,
                'created_at', r.created_at,
                'started_at', r.started_at,
                'completed_at', r.completed_at,
                'error_message', r.error_message,
                'video_path', r.video_path,
                'screenshots', r.screenshots_json
              ) AS row_values
        """
        if project_id:
            sql = f"""
                SELECT
                  'browser_run' AS resource_family,
                  r.id::text AS resource_id,
                  r.project_id AS project_id,
                  {projection.format(project_expr="r.project_id")}
                FROM browser_test_runs r
                WHERE r.project_id = %s
            """
            return sql, [project_id]
        sql = f"""
            SELECT
              'browser_run' AS resource_family,
              r.id::text AS resource_id,
              NULL::text AS project_id,
              {projection.format(project_expr="NULL")}
            FROM browser_test_runs r
            JOIN browser_tests t ON t.id = r.test_id
            WHERE t.created_by = %s
        """
        return sql, [user_id]


def new_saved_view_id() -> str:
    """Return a UUID string for tests and clients that need optimistic ids."""
    return str(uuid.uuid4())


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    values = _decode_json_value(row.get("row_values")) or {}
    if not isinstance(values, dict):
        values = {}
    return {
        "id": f"{row.get('resource_family')}:{row.get('resource_id')}",
        "resource_family": row.get("resource_family"),
        "resource_id": str(row.get("resource_id")),
        "project_id": row.get("project_id"),
        "values": values,
    }


def _fenced(sql: str) -> str:
    """A telemetry fragment the view's own filter cannot be pushed into.

    The planner prices ``row_values->>'x'`` (a ``jsonb_build_object`` over the
    whole row) as cheap and would evaluate a pushed-down view filter before
    the fragment's scope and lineage column predicates, i.e. on every one of
    the owner's sessions. ``OFFSET 0`` keeps the column predicates first (the
    orphans view of a 810k-session owner: 3.8 s to under 0.4 s per query); it
    streams, unlike a ``MATERIALIZED`` CTE.
    """
    return f"(SELECT * FROM ({sql}) AS scoped_rows OFFSET 0)"


def _top_conjuncts(filters: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The leaves every row of the view must satisfy (root leaf or top-level AND)."""
    node = filters or {}
    if not node:
        return []
    if isinstance(node.get("and"), list):
        return [leaf for leaf in node["and"] if isinstance(leaf, dict) and "field" in leaf]
    if "or" in node:
        return []
    return [node] if "field" in node else []


def _pinned_text(leaf: dict[str, Any]) -> str | None:
    """The one text value an ``eq`` / single-value ``in`` leaf pins, else ``None``."""
    op, value = leaf.get("op"), leaf.get("value")
    if op == "eq" and isinstance(value, str):
        return value
    if op == "in" and isinstance(value, list) and len(value) == 1 and isinstance(value[0], str):
        return value[0]
    return None


#: The end of the link-materialization statement: upsert the matches (a row
#: already holding the same values is not rewritten) and return what changed.
_LINK_UPSERT_TAIL = """
            inserted AS (
              INSERT INTO database_resource_project_links AS links
                (resource_family, resource_id, project_id, resolution_source, repo_full_name)
              SELECT
                'telemetry_session',
                resource_id,
                project_id,
                'code_telemetry_repo_match',
                display_repo_full_name
              FROM matched
              ON CONFLICT (resource_family, resource_id, project_id) DO UPDATE SET
                resolution_source = EXCLUDED.resolution_source,
                repo_full_name = EXCLUDED.repo_full_name
              WHERE (links.resolution_source, links.repo_full_name)
                IS DISTINCT FROM (EXCLUDED.resolution_source, EXCLUDED.repo_full_name)
              RETURNING *
            )
            SELECT * FROM inserted
"""
#: Its dry-run twin: the rows the upsert would write, nothing written.
_LINK_DRY_RUN_TAIL = """
            would_write AS (
              SELECT
                'telemetry_session' AS resource_family,
                m.resource_id,
                m.project_id,
                'code_telemetry_repo_match' AS resolution_source,
                m.display_repo_full_name AS repo_full_name
              FROM matched m
              LEFT JOIN database_resource_project_links links
                ON links.resource_family = 'telemetry_session'
               AND links.resource_id = m.resource_id
               AND links.project_id = m.project_id
              WHERE links.resource_id IS NULL
                 OR (links.resolution_source, links.repo_full_name)
                    IS DISTINCT FROM ('code_telemetry_repo_match', m.display_repo_full_name)
            )
            SELECT * FROM would_write
"""


def _lineage_mode(filters: dict[str, Any] | None) -> LineageMode:
    """Which top-level sessions a view's ``telemetry_session`` fragment admits.

    Roots unless the filter names ``lineage`` / ``orphan_reason``. When a
    top-level conjunct pins the lineage (``lineage = orphan``, ``lineage in
    [orphan]``, any non-empty ``orphan_reason``), the fragment is narrowed to
    exactly the rows that conjunct can match, by column predicates the planner
    applies before building ``row_values``. That is a pure optimization: the
    view's own filter still runs on top and gives the same rows.
    """
    if not filter_references(filters, _LINEAGE_FILTER_SLUGS):
        return LINEAGE_ROOTS
    for leaf in _top_conjuncts(filters):
        field_slug, pinned = leaf.get("field"), _pinned_text(leaf)
        if field_slug == "lineage" and pinned in ("root", "orphan"):
            return LINEAGE_ROOTS if pinned == "root" else LINEAGE_ORPHANS
        if field_slug == "orphan_reason" and (leaf.get("op") == "is_not_empty" or pinned):
            return LINEAGE_ORPHANS
    return LINEAGE_TOP_LEVEL


def _filter_time(value: Any) -> tuple[datetime, datetime] | None:
    """A filter timestamp as ``(earliest, latest)`` Postgres could read it as.

    A zone-less value is read in the session time zone, so it spans the
    earliest to the latest zone; an explicit offset is exact. Values the
    field catalog would reject (``epoch``, ``today``) never get here.
    """
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        utc = parsed.replace(tzinfo=UTC)
        return utc - timedelta(hours=14), utc + timedelta(hours=14)
    return parsed, parsed


def _telemetry_bounds(
    filters: dict[str, Any] | None,
    families: list[str],
    *,
    now: datetime,
) -> tuple[TelemetryBounds, str | None]:
    """Bounds for the event and fact fragments, and the notice of a default window.

    Event and fact rows are unbounded streams, so a view of them is bounded
    on indexed columns before any ``row_values`` is built, from the filter's
    top-level conjuncts (each pushed down as a superset of what it admits):

    * a pinned session (``session_id`` eq / in) bounds it outright;
    * date conjuncts on Occurred, Bucket, Started or Created and Finished or
      Last Event: after / on or after set the lower bound, before / on or
      before the upper, equality both;
    * with no lower bound, the window is :data:`DEFAULT_TELEMETRY_WINDOW`
      ending at the upper bound (or now), and the notice names it.
    """
    if not _EVENT_STREAM_FAMILIES & set(families):
        return TelemetryBounds(), None
    root_ids: list[str] | None = None
    since: datetime | None = None
    until: datetime | None = None
    for leaf in _top_conjuncts(filters):
        field_slug, op, value = leaf.get("field"), leaf.get("op"), leaf.get("value")
        if field_slug == "session_id":
            pinned: list[str] | None = None
            if op == "eq" and isinstance(value, str):
                pinned = [value]
            elif op == "in" and isinstance(value, list):
                pinned = [item for item in value if isinstance(item, str)]
            if pinned is not None:
                ids = valid_uuids(pinned)
                root_ids = ids if root_ids is None else [i for i in root_ids if i in ids]
            continue
        if field_slug not in _TIME_BOUND_SLUGS:
            continue
        stamp = _filter_time(value)
        if stamp is None:
            continue
        earliest, latest = stamp
        if op in _TIME_LOWER_BOUND_OPS or op == "eq":
            since = earliest if since is None else max(since, earliest)
        if op in _TIME_UPPER_BOUND_OPS or op == "eq":
            until = latest if until is None else min(until, latest)
    if root_ids is not None:
        return TelemetryBounds(since=since, until=until, root_ids=root_ids), None
    if since is not None:
        return TelemetryBounds(since=since, until=until), None
    end = until or now
    days = DEFAULT_TELEMETRY_WINDOW.days
    ending = f"ending {end:%Y-%m-%d %H:%M} UTC" if until is not None else "up to now"
    notice = (
        f"Telemetry events and facts show the {days} days {ending} "
        f"(from {end - DEFAULT_TELEMETRY_WINDOW:%Y-%m-%d %H:%M} UTC); add an after date "
        "or a session to the filter to see others."
    )
    return TelemetryBounds(since=end - DEFAULT_TELEMETRY_WINDOW, until=until), notice


def _notices(*, window_notice: str | None, scope: TelemetryScope | None) -> list[str]:
    """What the response leaves out by design, for the surface to say."""
    notices: list[str] = []
    if window_notice:
        notices.append(window_notice)
    if scope is not None and scope.truncated:
        notices.append(
            f"This project links more than {PROJECT_LINKED_SESSION_CAP:,} telemetry sessions; "
            "the view reads the most recently linked ones."
        )
    return notices


_PARTIAL_NOTICE = "Telemetry rows are unavailable right now; showing the other rows only."
#: Marks a telemetry query that failed for a reason other than the request.
_UNAVAILABLE = object()
#: Telemetry failures that degrade a view to its other rows instead of failing
#: it: the telemetry DB down, unreachable or erroring. A request error (a bad
#: filter or cursor value) or a timeout is never swallowed.
_TELEMETRY_FAILURES = TELEMETRY_FAILURES


async def _tolerant(coro: Awaitable[Any]) -> Any:
    """``coro``'s result, or :data:`_UNAVAILABLE` when the telemetry DB failed."""
    try:
        return await coro
    except (FieldValidationError, DatabaseViewTimeoutError, asyncpg.exceptions.DataError):
        raise
    except _TELEMETRY_FAILURES:
        logger.warning("database_views.telemetry_partition_failed", exc_info=True)
        return _UNAVAILABLE


async def _gather_or_cancel(*aws: Awaitable[Any]) -> list[Any]:
    """``asyncio.gather`` that cancels the others when one fails.

    A failing query on one database must not leave its sibling running on the
    other (asyncpg cancels the server-side statement on task cancellation).
    """
    tasks = [asyncio.ensure_future(aw) for aw in aws]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


def _row_order(keys: list[SortKey]) -> Callable[[dict[str, Any], dict[str, Any]], int]:
    """Comparator twin of ``order_by_for_keys`` over the ``_sort_<n>`` columns.

    Each partition's page arrives in exactly this order, with the typed values
    Postgres sorted on (``datetime`` / ``Decimal`` / ``bool``, text under the
    "C" collation, which is ``str``'s code-point order), so the merge needs no
    re-parsing and agrees with every database on every tie: NULLS LAST at each
    level, then ``resource_family``, then ``resource_id``.
    """

    def compare(a: dict[str, Any], b: dict[str, Any]) -> int:
        for index, key in enumerate(keys):
            left, right = a.get(f"_sort_{index}"), b.get(f"_sort_{index}")
            if left is None and right is None:
                continue
            if left is None:
                return 1
            if right is None:
                return -1
            if left == right:
                continue
            result = -1 if left < right else 1
            return -result if key.direction == "desc" else result
        tie_a = (str(a.get("resource_family")), str(a.get("resource_id")))
        tie_b = (str(b.get("resource_family")), str(b.get("resource_id")))
        return (tie_a > tie_b) - (tie_a < tie_b)

    return compare


def _merge_groups(
    field_slug: Any,
    partition_groups: list[list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Sum per-partition group counts by value (first-seen order)."""
    if not field_slug:
        return []
    counts: dict[str, int] = {}
    for groups in partition_groups:
        for group in groups:
            value = str(group.get("value") or "")
            counts[value] = counts.get(value, 0) + int(group.get("count") or 0)
    return [
        {"field": field_slug, "value": value, "count": count} for value, count in counts.items()
    ]


def _matches_filter(filter_tree: dict[str, Any], values: dict[str, Any]) -> bool:
    if not filter_tree:
        return True
    if "and" in filter_tree:
        children = filter_tree.get("and") or []
        return all(_matches_filter(child, values) for child in children if isinstance(child, dict))
    if "or" in filter_tree:
        children = filter_tree.get("or") or []
        return any(_matches_filter(child, values) for child in children if isinstance(child, dict))
    field = str(filter_tree.get("field", ""))
    op = str(filter_tree.get("op", ""))
    expected = filter_tree.get("value")
    actual = values.get(field)
    return _compare(actual, op, expected)


def _compare(actual: Any, op: str, expected: Any) -> bool:
    if op == "is_empty":
        return actual in (None, "", [], {})
    if op == "is_not_empty":
        return actual not in (None, "", [], {})
    if op == "eq":
        return actual == expected
    if op == "neq":
        return actual != expected
    if op == "contains":
        if actual is None:
            return False
        return str(expected).lower() in str(actual).lower()
    if op == "in":
        return isinstance(expected, list) and actual in expected
    if op == "not_in":
        return isinstance(expected, list) and actual not in expected
    if op in {"gt", "gte", "lt", "lte", "before", "after", "on_or_before", "on_or_after"}:
        return _ordered_compare(actual, op, expected)
    return False


def _ordered_compare(actual: Any, op: str, expected: Any) -> bool:
    if actual is None or expected is None:
        return False
    left = _coerce_order_value(actual)
    right = _coerce_order_value(expected)
    if left is None or right is None:
        return False
    if op in {"gt", "after"}:
        return left > right
    if op in {"gte", "on_or_after"}:
        return left >= right
    if op in {"lt", "before"}:
        return left < right
    if op in {"lte", "on_or_before"}:
        return left <= right
    return False


def _coerce_order_value(value: Any) -> Any:
    if isinstance(value, datetime | date | int | float | Decimal):
        return value
    if isinstance(value, str):
        with contextlib.suppress(ValueError):
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        with contextlib.suppress(ValueError):
            return float(value)
        return value.lower()
    return None


def _sort_rows(rows: list[dict[str, Any]], sorts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sorted_rows = list(rows)
    for sort in reversed(sorts):
        field = str(sort.get("field", ""))
        reverse = sort.get("direction", "asc") == "desc"
        sorted_rows.sort(
            key=lambda row: _sort_key(row.get("values", {}).get(field)),
            reverse=reverse,
        )
    return sorted_rows


def _sort_key(value: Any) -> tuple[int, Any]:
    coerced = _coerce_order_value(value)
    if coerced is None:
        return (1, "")
    return (0, coerced)


def _group_rows(rows: list[dict[str, Any]], grouping: dict[str, Any]) -> list[dict[str, Any]]:
    field = grouping.get("field")
    if not field:
        return []
    counts: dict[str, int] = {}
    for row in rows:
        value = row.get("values", {}).get(str(field))
        key = "" if value is None else str(value)
        counts[key] = counts.get(key, 0) + 1
    return [{"field": field, "value": value, "count": count} for value, count in counts.items()]


def _faceted_slugs(catalog: dict[str, FieldDefinition]) -> set[str]:
    """Slugs eligible for facets: filterable + low-cardinality value type.

    Payload-heavy or free-form fields are excluded: ``error`` (json),
    ``evidence_links`` / ``screenshots`` (artifact_list), URLs, and computed
    durations/numbers. Those still support ``contains`` / ``is_empty`` filtering
    via the query compiler — they are simply never enumerated as facet buckets.
    So are the text fields whose values are (nearly) unique per row
    (:data:`_UNFACETED_SLUGS`): a bucket per row costs a sort of every
    candidate and offers nothing to pick from.
    """
    return {
        slug
        for slug, field_def in catalog.items()
        if field_def.filter_ops
        and field_def.value_type in _FACETED_VALUE_TYPES
        and slug not in _UNFACETED_SLUGS
    }


def _facet_from_counts(
    counts: dict[str, dict[str, int]],
) -> dict[str, list[dict[str, Any]]]:
    """Sort each facet's buckets by count desc then label, cap per field."""
    facets: dict[str, list[dict[str, Any]]] = {}
    for slug, value_counts in counts.items():
        buckets = [
            {"value": value, "label": value, "count": count}
            for value, count in value_counts.items()
        ]
        buckets.sort(key=lambda bucket: (-bucket["count"], bucket["label"]))
        facets[slug] = buckets[:_FACET_VALUE_CAP]
    return facets


def _collect_facets(
    rows: list[dict[str, Any]],
    catalog: dict[str, FieldDefinition],
) -> dict[str, list[dict[str, Any]]]:
    """Build facets from exploded ``(key, value, count)`` rows (SQL path).

    Only faceted catalog slugs are kept. The shape returned is
    ``{slug: [{value, label, count}]}`` reflecting the currently-filtered set.
    """
    allowed = _faceted_slugs(catalog)
    counts: dict[str, dict[str, int]] = {}
    for row in rows:
        slug = str(row.get("key") or "")
        if slug not in allowed:
            continue
        value = row.get("value")
        if value is None:
            continue
        label = str(value)
        counts.setdefault(slug, {})
        counts[slug][label] = counts[slug].get(label, 0) + int(row.get("count") or 0)
    return _facet_from_counts(counts)


def _collect_facets_from_values(
    rows: list[dict[str, Any]],
    catalog: dict[str, FieldDefinition],
) -> dict[str, list[dict[str, Any]]]:
    """Build facets by tallying normalized row values in Python (annotation path).

    Mirrors :func:`_collect_facets` so the SQL and Python paths return an
    identical ``{slug: [{value, label, count}]}`` shape.
    """
    allowed = _faceted_slugs(catalog)
    counts: dict[str, dict[str, int]] = {}
    for row in rows:
        values = row.get("values", {})
        for slug in allowed:
            value = values.get(slug)
            if value is None or value == "":
                continue
            label = str(value)
            counts.setdefault(slug, {})
            counts[slug][label] = counts[slug].get(label, 0) + 1
    return _facet_from_counts(counts)


def reject_source_field_write(field_slug: str) -> None:
    """Shared guard for source-owned fields until writeback adapters exist."""
    raise FieldValidationError(f"Source-owned field {field_slug!r} is read-only in v1")
