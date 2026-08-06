"""Repositories for Neura database saved views and annotation sidecars."""

from __future__ import annotations

import contextlib
import json
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from neura.database_views.field_catalog import (
    FieldDefinition,
    FieldValidationError,
    annotation_field_slug,
    catalog_map,
    validate_view_config,
)
from neura.database_views.query_compiler import (
    CompiledClause,
    compile_filter_tree,
    compile_order_by,
    references_annotation,
)
from neura.db.repositories.base import BaseRepository, _validate_column_names

# Value types that produce useful, low-cardinality facet buckets. Payload-heavy
# or free-form types (json, url, artifact_list) are intentionally excluded.
_FACETED_VALUE_TYPES = frozenset({"enum", "relation", "bool", "text"})
_FACET_VALUE_CAP = 40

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


class DatabaseViewRepository(BaseRepository):
    """Saved views, personal overrides, annotation fields, and row reads."""

    SAVED_VIEWS_TABLE = "database_saved_views"
    OVERRIDES_TABLE = "database_saved_view_overrides"
    PROJECT_LINKS_TABLE = "database_resource_project_links"
    ANNOTATION_FIELDS_TABLE = "database_annotation_fields"
    ANNOTATION_VALUES_TABLE = "database_annotation_values"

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
    ) -> list[dict[str, Any]]:
        """Link telemetry sessions to projects through unambiguous GitHub repo bindings.

        The code-telemetry ingestion path owns telemetry repo attribution
        (`telemetry_sessions.repo_owner` / `repo_name`). Project-shared
        database views need that attribution materialized server-side so
        row reads can start from `project_id`, not client inference.
        """
        if session_ids is not None and not session_ids:
            return []
        safe_limit = max(1, min(limit, 5000))
        clauses = ["NULLIF(s.repo_name, '') IS NOT NULL"]
        args: list[Any] = []
        if session_ids is not None:
            clauses.append("s.id::text = ANY(%s)")
            args.append([str(session_id) for session_id in session_ids])
        args.append(safe_limit)
        rows = await self._execute(
            f"""
            WITH candidate_sessions AS (
              SELECT
                s.id::text AS resource_id,
                lower(NULLIF(s.repo_name, '')) AS repo_name,
                CASE
                  WHEN NULLIF(s.repo_owner, '') IS NOT NULL
                   AND NULLIF(s.repo_name, '') IS NOT NULL
                  THEN lower(s.repo_owner || '/' || s.repo_name)
                  ELSE NULL
                END AS repo_full_name
              FROM telemetry_sessions s
              WHERE {" AND ".join(clauses)}
              ORDER BY COALESCE(s.last_event_at, s.created_at) DESC
              LIMIT %s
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
              SELECT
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
            ),
            inserted AS (
              INSERT INTO {self.PROJECT_LINKS_TABLE}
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
              RETURNING *
            )
            SELECT * FROM inserted
            """,
            tuple(args),
        )
        return [_decode_row(row) for row in rows]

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
    ) -> dict[str, Any]:
        """Return normalized execution rows after auth-scoped SQL constraints.

        Each ``_<family>_base_sql`` fragment projects the uniform
        ``(resource_family, resource_id, project_id, row_values jsonb)`` shape
        and is already scoped by project membership data (`project_id` direct
        columns or `database_resource_project_links`) or personal ownership.
        Those fragments are ``UNION ALL``-ed into a `candidates` CTE that is the
        immutable security boundary; the filter/sort/group compiler only adds
        row-level predicates on top of it, never widening the scope.

        Two execution paths:

        - **SQL path** (default): the filter tree compiles to a parameterized
          WHERE over ``row_values``, ORDER BY + LIMIT page the result, and an
          accurate ``total``/``groups``/``facets`` are computed over the full
          filtered candidate set in additional round-trips.
        - **Python path**: taken only when the view filters/sorts/groups by an
          annotation field. Annotation values live in a sidecar table and are
          attached per-row in Python, so we fetch the candidate superset and run
          the legacy `_matches_filter`/`_sort_rows`/`_group_rows` helpers.

        Both paths return the same response shape:
        ``{rows, total, groups, annotation_fields, facets}``.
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
        if references_annotation(filters, sorts, grouping, catalog):
            return await self._list_execution_rows_python(
                families=families,
                user_id=user_id,
                project_id=project_id,
                filters=filters,
                sorts=sorts,
                grouping=grouping,
                annotation_fields=annotation_fields,
                catalog=catalog,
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
            limit=limit,
        )

    def _candidates_cte(
        self,
        families: list[str],
        user_id: str,
        project_id: str | None,
    ) -> tuple[str, list[Any]]:
        """Build the ``UNION ALL`` candidate body and its ordered params.

        Returns the inner SQL (without the ``WITH candidates AS (...)`` wrapper)
        plus the params for every family fragment in order. Families with no
        accessible rows (e.g. CLI sessions in personal scope) contribute no
        fragment, preserving the existing empty-result behavior.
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
        limit: int,
    ) -> dict[str, Any]:
        body, candidate_params = self._candidates_cte(families, user_id, project_id)
        if not body:
            return {
                "rows": [],
                "total": 0,
                "groups": [],
                "annotation_fields": annotation_fields,
                "facets": {},
            }
        where = compile_filter_tree(filters, catalog)
        order_by = compile_order_by(sorts, catalog)
        cte = f"WITH candidates AS (\n{body}\n)"

        page_rows = await self._execute(
            f"{cte} SELECT * FROM candidates WHERE {where.sql} ORDER BY {order_by} LIMIT %s",
            tuple([*candidate_params, *where.params, limit]),
        )
        count_rows = await self._execute(
            f"{cte} SELECT count(*) AS total FROM candidates WHERE {where.sql}",
            tuple([*candidate_params, *where.params]),
        )
        total = int(count_rows[0].get("total")) if count_rows else 0

        rows = [_normalize_row(row) for row in page_rows]
        rows = await self._attach_annotation_values(rows, annotation_fields)

        groups = await self._sql_groups(cte, candidate_params, where, grouping)
        facets = await self._sql_facets(cte, candidate_params, where, catalog)
        return {
            "rows": rows,
            "total": total,
            "groups": groups,
            "annotation_fields": annotation_fields,
            "facets": facets,
        }

    async def _sql_groups(
        self,
        cte: str,
        candidate_params: list[Any],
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
        rows = await self._execute(
            f"{cte} "
            "SELECT row_values->>%s AS value, count(*) AS count "
            f"FROM candidates WHERE {where.sql} "
            "GROUP BY 1",
            tuple([*candidate_params, str(field_slug), *where.params]),
        )
        return [
            {
                "field": field_slug,
                "value": "" if row.get("value") is None else str(row.get("value")),
                "count": int(row.get("count") or 0),
            }
            for row in rows
        ]

    async def _sql_facets(
        self,
        cte: str,
        candidate_params: list[Any],
        where: CompiledClause,
        catalog: dict[str, FieldDefinition],
    ) -> dict[str, list[dict[str, Any]]]:
        """Compute per-field value counts over the filtered candidate set.

        Facets reflect the currently-filtered, project-scoped candidate set —
        i.e. "counts within the view", the desired Notion-like behavior — rather
        than the unfiltered universe. A single round-trip explodes every
        ``row_values`` key/value pair; Python then keeps only catalog fields that
        are filterable and of a low-cardinality, faceted value type, sorts each
        bucket by count desc then label, and caps at ``_FACET_VALUE_CAP`` values.
        """
        rows = await self._execute(
            f"{cte} "
            "SELECT kv.key AS key, kv.value AS value, count(*) AS count "
            f"FROM candidates c, LATERAL jsonb_each_text(c.row_values) AS kv(key, value) "
            f"WHERE {where.sql} "
            "GROUP BY kv.key, kv.value",
            tuple([*candidate_params, *where.params]),
        )
        return _collect_facets(rows, catalog)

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
        for family in families:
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
        return {
            "rows": rows[:limit],
            "total": len(rows),
            "groups": grouped,
            "annotation_fields": annotation_fields,
            "facets": facets,
        }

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

    async def _telemetry_session_evidence(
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
                SELECT to_jsonb(s) AS row
                FROM telemetry_sessions s
                JOIN {self.PROJECT_LINKS_TABLE} l
                  ON l.resource_family = 'telemetry_session'
                 AND l.resource_id = s.id::text
                 AND l.project_id = %s
                WHERE s.id::text = %s
                """,
                (project_id, resource_id),
            )
        else:
            rows = await self._execute(
                """
                SELECT to_jsonb(s) AS row
                FROM telemetry_sessions s
                WHERE s.id::text = %s AND s.user_id = %s
                """,
                (resource_id, user_id),
            )
        if not rows:
            return None
        events = await self._execute(
            """
            SELECT to_jsonb(e) AS row
            FROM telemetry_events e
            WHERE e.session_id::text = %s
            ORDER BY e.seq ASC
            LIMIT %s
            """,
            (resource_id, limit),
        )
        return {
            "resource_family": "telemetry_session",
            "resource_id": resource_id,
            "row": _decode_json_value(rows[0].get("row")),
            "events": [_decode_json_value(row.get("row")) for row in events],
        }

    async def _telemetry_event_evidence(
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
                FROM telemetry_events e
                JOIN telemetry_sessions s ON s.id = e.session_id
                JOIN {self.PROJECT_LINKS_TABLE} l
                  ON l.resource_family = 'telemetry_session'
                 AND l.resource_id = s.id::text
                 AND l.project_id = %s
                WHERE e.id::text = %s
                """,
                (project_id, resource_id),
            )
        else:
            rows = await self._execute(
                """
                SELECT to_jsonb(e) AS row
                FROM telemetry_events e
                JOIN telemetry_sessions s ON s.id = e.session_id
                WHERE e.id::text = %s AND s.user_id = %s
                """,
                (resource_id, user_id),
            )
        if not rows:
            return None
        return {
            "resource_family": "telemetry_event",
            "resource_id": resource_id,
            "row": _decode_json_value(rows[0].get("row")),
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
        if family == "telemetry_session":
            return await self._telemetry_session_rows(
                user_id=user_id,
                project_id=project_id,
                limit=limit,
            )
        if family == "telemetry_event":
            return await self._telemetry_event_rows(
                user_id=user_id, project_id=project_id, limit=limit
            )
        if family == "telemetry_fact":
            return await self._telemetry_fact_rows(
                user_id=user_id,
                project_id=project_id,
                limit=limit,
            )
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
        (e.g. CLI sessions/actions without a project).
        """
        builders = {
            "code_session": self._code_session_base_sql,
            "code_session_event": self._code_session_event_base_sql,
            "agent_session": self._agent_session_base_sql,
            "agent_action": self._agent_action_base_sql,
            "browser_run": self._browser_run_base_sql,
            "telemetry_session": self._telemetry_session_base_sql,
            "telemetry_event": self._telemetry_event_base_sql,
            "telemetry_fact": self._telemetry_fact_base_sql,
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

    async def _telemetry_session_rows(
        self,
        *,
        user_id: str,
        project_id: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        sql, params = self._telemetry_session_base_sql(user_id=user_id, project_id=project_id)
        return await self._execute(
            f"{sql} ORDER BY COALESCE(s.last_event_at, s.created_at) DESC LIMIT %s",
            tuple([*params, limit]),
        )

    def _telemetry_session_base_sql(
        self,
        *,
        user_id: str,
        project_id: str | None,
    ) -> tuple[str, list[Any]]:
        projection = """
              jsonb_build_object(
                'resource', 'Telemetry Session',
                'name_or_id', s.external_session_id,
                'project', {project_expr},
                'repo',
                  CASE WHEN s.repo_owner IS NOT NULL AND s.repo_name IS NOT NULL
                  THEN s.repo_owner || '/' || s.repo_name ELSE s.repo_name END,
                'tool_or_runtime', s.tool,
                'status', CASE WHEN s.last_event_at IS NULL THEN 'unknown' ELSE 'active' END,
                'started_or_created_at', COALESCE(s.started_at, s.created_at),
                'finished_or_last_event_at', s.last_event_at,
                'duration_ms',
                  CASE WHEN s.started_at IS NOT NULL AND s.last_event_at IS NOT NULL
                  THEN EXTRACT(EPOCH FROM (s.last_event_at - s.started_at)) * 1000
                  ELSE NULL END,
                'tool', s.tool,
                'external_session_id', s.external_session_id,
                'cwd', s.cwd,
                'repo_owner', s.repo_owner,
                'repo_name', s.repo_name,
                'branch', s.branch,
                'base_commit', s.base_commit,
                'started_at', s.started_at,
                'last_event_at', s.last_event_at
              ) AS row_values
        """
        if project_id:
            sql = f"""
                SELECT
                  'telemetry_session' AS resource_family,
                  s.id::text AS resource_id,
                  l.project_id AS project_id,
                  {projection.format(project_expr="l.project_id")}
                FROM telemetry_sessions s
                JOIN {self.PROJECT_LINKS_TABLE} l
                  ON l.resource_family = 'telemetry_session'
                 AND l.resource_id = s.id::text
                 AND l.project_id = %s
            """
            return sql, [project_id]
        sql = f"""
            SELECT
              'telemetry_session' AS resource_family,
              s.id::text AS resource_id,
              NULL::text AS project_id,
              {projection.format(project_expr="NULL")}
            FROM telemetry_sessions s
            WHERE s.user_id = %s
        """
        return sql, [user_id]

    async def _telemetry_event_rows(
        self,
        *,
        user_id: str,
        project_id: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        sql, params = self._telemetry_event_base_sql(user_id=user_id, project_id=project_id)
        return await self._execute(
            f"{sql} ORDER BY e.occurred_at DESC LIMIT %s",
            tuple([*params, limit]),
        )

    def _telemetry_event_base_sql(
        self,
        *,
        user_id: str,
        project_id: str | None,
    ) -> tuple[str, list[Any]]:
        projection = """
              jsonb_build_object(
                'resource', 'Telemetry Event',
                'name_or_id', e.id::text,
                'project', {project_expr},
                'repo',
                  CASE WHEN s.repo_owner IS NOT NULL AND s.repo_name IS NOT NULL
                  THEN s.repo_owner || '/' || s.repo_name ELSE s.repo_name END,
                'tool_or_runtime', s.tool,
                'status', e.type,
                'started_or_created_at', e.occurred_at,
                'finished_or_last_event_at', e.occurred_at,
                'seq', e.seq,
                'type', e.type,
                'occurred_at', e.occurred_at,
                'session_id', e.session_id::text,
                'payload_summary', left(e.payload::text, 240),
                'payload_mode', 'summary'
              ) AS row_values
        """
        if project_id:
            sql = f"""
                SELECT
                  'telemetry_event' AS resource_family,
                  e.id::text AS resource_id,
                  l.project_id AS project_id,
                  {projection.format(project_expr="l.project_id")}
                FROM telemetry_events e
                JOIN telemetry_sessions s ON s.id = e.session_id
                JOIN {self.PROJECT_LINKS_TABLE} l
                  ON l.resource_family = 'telemetry_session'
                 AND l.resource_id = s.id::text
                 AND l.project_id = %s
            """
            return sql, [project_id]
        sql = f"""
            SELECT
              'telemetry_event' AS resource_family,
              e.id::text AS resource_id,
              NULL::text AS project_id,
              {projection.format(project_expr="NULL")}
            FROM telemetry_events e
            JOIN telemetry_sessions s ON s.id = e.session_id
            WHERE s.user_id = %s
        """
        return sql, [user_id]

    async def _telemetry_fact_rows(
        self,
        *,
        user_id: str,
        project_id: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Return compact hourly fact rows derived from telemetry_fact_events.

        Saved database views treat telemetry facts as analytical backing rows,
        not source-owned evidence rows. Each returned row is one non-zero metric
        bucketed by hour and repo. Project reads are intentionally recomputed
        through project-linked telemetry sessions so unresolved telemetry never
        leaks into project-shared saved views.
        """
        sql, params = self._telemetry_fact_base_sql(user_id=user_id, project_id=project_id)
        return await self._execute(
            f"{sql} ORDER BY bucket DESC, metric ASC LIMIT %s",
            tuple([*params, limit]),
        )

    def _telemetry_fact_base_sql(
        self,
        *,
        user_id: str,
        project_id: str | None,
    ) -> tuple[str, list[Any]]:
        if project_id:
            sql = f"""
                WITH scoped AS (
                  SELECT
                    date_trunc('hour', fe.occurred_at) AS bucket,
                    fe.repo_name,
                    l.project_id,
                    m.metric,
                    m.value
                  FROM telemetry_fact_events fe
                  JOIN telemetry_sessions s ON s.id = fe.session_id
                  JOIN {self.PROJECT_LINKS_TABLE} l
                    ON l.resource_family = 'telemetry_session'
                   AND l.resource_id = s.id::text
                   AND l.project_id = %s
                  CROSS JOIN LATERAL (
                    VALUES
                      ('events', 1::numeric),
                      ('input_tokens', COALESCE(fe.input_tokens, 0)::numeric),
                      ('output_tokens', COALESCE(fe.output_tokens, 0)::numeric),
                      ('cache_read_tokens', COALESCE(fe.cache_read_tokens, 0)::numeric),
                      ('cache_create_tokens', COALESCE(fe.cache_create_tokens, 0)::numeric),
                      ('tool_calls',
                        CASE WHEN fe.tool_name_canonical IS NULL THEN 0 ELSE 1 END::numeric),
                      ('tool_errors',
                        CASE WHEN fe.error_type = 'tool_error' THEN 1 ELSE 0 END::numeric),
                      ('errors',
                        CASE WHEN fe.error_type IS NULL THEN 0 ELSE 1 END::numeric),
                      ('skill_invocations',
                        CASE WHEN fe.skill_name IS NULL THEN 0 ELSE 1 END::numeric)
                  ) AS m(metric, value)
                  WHERE m.value <> 0
                )
                SELECT
                  'telemetry_fact' AS resource_family,
                  concat(
                    'hour:', bucket::text, ':', metric, ':',
                    COALESCE(repo_name, '__none__'), ':', project_id
                  ) AS resource_id,
                  project_id AS project_id,
                  jsonb_build_object(
                    'resource', 'Telemetry Fact',
                    'name_or_id', metric || ' ' || bucket::text,
                    'project', project_id,
                    'repo', repo_name,
                    'tool_or_runtime', 'telemetry',
                    'status', 'aggregate',
                    'started_or_created_at', bucket,
                    'finished_or_last_event_at', bucket + interval '1 hour',
                    'bucket', bucket,
                    'metric', metric,
                    'value', SUM(value)
                  ) AS row_values
                FROM scoped
                GROUP BY project_id, bucket, repo_name, metric
            """
            return sql, [project_id]
        sql = """
            WITH scoped AS (
              SELECT
                date_trunc('hour', fe.occurred_at) AS bucket,
                fe.repo_name,
                m.metric,
                m.value
              FROM telemetry_fact_events fe
              CROSS JOIN LATERAL (
                VALUES
                  ('events', 1::numeric),
                  ('input_tokens', COALESCE(fe.input_tokens, 0)::numeric),
                  ('output_tokens', COALESCE(fe.output_tokens, 0)::numeric),
                  ('cache_read_tokens', COALESCE(fe.cache_read_tokens, 0)::numeric),
                  ('cache_create_tokens', COALESCE(fe.cache_create_tokens, 0)::numeric),
                  ('tool_calls',
                    CASE WHEN fe.tool_name_canonical IS NULL THEN 0 ELSE 1 END::numeric),
                  ('tool_errors',
                    CASE WHEN fe.error_type = 'tool_error' THEN 1 ELSE 0 END::numeric),
                  ('errors',
                    CASE WHEN fe.error_type IS NULL THEN 0 ELSE 1 END::numeric),
                  ('skill_invocations',
                    CASE WHEN fe.skill_name IS NULL THEN 0 ELSE 1 END::numeric)
              ) AS m(metric, value)
              WHERE fe.user_id = %s AND m.value <> 0
            )
            SELECT
              'telemetry_fact' AS resource_family,
              concat(
                'hour:', bucket::text, ':', metric, ':',
                COALESCE(repo_name, '__none__')
              ) AS resource_id,
              NULL::text AS project_id,
              jsonb_build_object(
                'resource', 'Telemetry Fact',
                'name_or_id', metric || ' ' || bucket::text,
                'project', NULL,
                'repo', repo_name,
                'tool_or_runtime', 'telemetry',
                'status', 'aggregate',
                'started_or_created_at', bucket,
                'finished_or_last_event_at', bucket + interval '1 hour',
                'bucket', bucket,
                'metric', metric,
                'value', SUM(value)
              ) AS row_values
            FROM scoped
            GROUP BY bucket, repo_name, metric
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
    """
    return {
        slug
        for slug, field_def in catalog.items()
        if field_def.filter_ops and field_def.value_type in _FACETED_VALUE_TYPES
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
