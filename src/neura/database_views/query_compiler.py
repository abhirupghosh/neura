"""Pure SQL compiler for Neura database-view query execution.

Every ``_<family>_rows`` projection in the repository emits a uniform
``(resource_family, resource_id, project_id, row_values jsonb)`` shape where
``row_values`` carries every field-catalog slug for that family as a JSON key.
That lets us compile filter/sort/group predicates generically over the
``row_values`` JSONB column instead of rewriting per-family column logic.

This module is intentionally pure and DB-free: it takes a filter tree, sort
stack, grouping config, and a field catalog map, and returns parameterized
SQL fragments using ``%s`` placeholders (the raw-SQL convention). User values
never enter the SQL string itself; they always flow through the params list.

The operator semantics mirror the Python ``_compare`` / ``_ordered_compare``
helpers in ``neura.db.repositories.database_views`` exactly so the SQL path and
the Python (annotation) path stay behaviorally identical.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from neura.database_views.field_catalog import (
    ANNOTATION_FIELD_PREFIX,
    FieldDefinition,
    FieldValidationError,
)

# Value types whose ``row_values->>'slug'`` text projection is cast before
# comparison. Everything else compares as text.
_NUMERIC_TYPES = frozenset({"number", "currency", "duration"})
_DATETIME_TYPES = frozenset({"datetime"})
_BOOL_TYPES = frozenset({"bool"})

# Ordered operators map to a SQL comparison operator. The datetime-flavored
# aliases (before/after/...) share the numeric comparison set.
_ORDERED_OPS = {
    "gt": ">",
    "gte": ">=",
    "lt": "<",
    "lte": "<=",
    "after": ">",
    "on_or_after": ">=",
    "before": "<",
    "on_or_before": "<=",
}


@dataclass(frozen=True)
class CompiledClause:
    """A parameterized boolean SQL expression plus its ordered params."""

    sql: str
    params: list[Any] = field(default_factory=list)


def _text_expr(json_column: str, slug: str) -> str:
    """Return ``(<json_column>->>'<slug>')`` for the text projection.

    The slug is validated against the catalog before this is called, so it is
    a known-safe identifier (no user free-text reaches the SQL string).
    """
    return f"({json_column}->>'{slug}')"


def _json_expr(json_column: str, slug: str) -> str:
    """Return ``(<json_column>->'<slug>')`` for the raw JSON projection."""
    return f"({json_column}->'{slug}')"


def _cast_expr(json_column: str, slug: str, value_type: str) -> str:
    """Return the typed comparison expression for a field's text projection."""
    text = _text_expr(json_column, slug)
    if value_type in _DATETIME_TYPES:
        return f"{text}::timestamptz"
    if value_type in _NUMERIC_TYPES:
        return f"{text}::numeric"
    if value_type in _BOOL_TYPES:
        return f"{text}::boolean"
    return text


def _resolve_field(slug: str, catalog: dict[str, FieldDefinition]) -> FieldDefinition:
    field_def = catalog.get(slug)
    if field_def is None:
        raise FieldValidationError(f"Filter field is not allowed: {slug!r}")
    return field_def


def _empty_clause(json_expr: str, text_expr: str, *, negate: bool) -> str:
    """NULL-or-empty check mirroring Python ``actual in (None, '', [], {})``.

    Works over the raw JSON accessor so empty arrays/objects and JSON null are
    recognized in addition to SQL NULL and the empty string.
    """
    empty = (
        f"({json_expr} IS NULL "
        f"OR {json_expr} = 'null'::jsonb "
        f"OR {json_expr} = '[]'::jsonb "
        f"OR {json_expr} = '{{}}'::jsonb "
        f"OR {text_expr} = '')"
    )
    return f"(NOT {empty})" if negate else empty


def _leaf_clause(
    node: dict[str, Any],
    catalog: dict[str, FieldDefinition],
    json_column: str,
) -> CompiledClause:
    slug = str(node.get("field", ""))
    op = str(node.get("op", ""))
    field_def = _resolve_field(slug, catalog)
    if op not in field_def.filter_ops:
        raise FieldValidationError(f"Filter op {op!r} is not allowed for field {slug!r}")

    value = node.get("value")
    value_type = field_def.value_type
    text_expr = _text_expr(json_column, slug)
    json_expr = _json_expr(json_column, slug)
    cast_expr = _cast_expr(json_column, slug, value_type)

    if op == "is_empty":
        return CompiledClause(_empty_clause(json_expr, text_expr, negate=False))
    if op == "is_not_empty":
        return CompiledClause(_empty_clause(json_expr, text_expr, negate=True))

    if op == "eq":
        # Null-safe to mirror Python ``actual == expected`` (None == None True).
        return CompiledClause(
            f"({cast_expr} IS NOT DISTINCT FROM {_param_cast(value_type)})", [value]
        )
    if op == "neq":
        return CompiledClause(f"({cast_expr} IS DISTINCT FROM {_param_cast(value_type)})", [value])

    if op == "contains":
        # Mirrors ``str(expected).lower() in str(actual).lower()``; NULL → no match.
        return CompiledClause(f"({text_expr} ILIKE %s)", [f"%{value}%"])

    if op in {"in", "not_in"}:
        if not isinstance(value, list):
            # Both ``in`` and ``not_in`` short-circuit to False in Python when
            # the expected value is not a list (the guard runs first), so the
            # predicate compiles to a constant FALSE either way.
            return CompiledClause("FALSE")
        elements = _array_param(value_type)
        if op == "in":
            return CompiledClause(f"({cast_expr} = ANY({elements}))", [value])
        # ``not_in`` mirrors ``actual not in expected``; NULL stays out of view
        # the same way Python ``None not in [...]`` is True when None absent.
        return CompiledClause(f"({cast_expr} IS NULL OR {cast_expr} <> ALL({elements}))", [value])

    if op in _ORDERED_OPS:
        sql_op = _ORDERED_OPS[op]
        # Ordered comparisons return False when either side is NULL, matching
        # ``_ordered_compare`` which bails on None.
        return CompiledClause(
            f"({cast_expr} IS NOT NULL AND {cast_expr} {sql_op} {_param_cast(value_type)})",
            [value],
        )

    raise FieldValidationError(f"Unsupported filter op {op!r} for field {slug!r}")


def _param_cast(value_type: str) -> str:
    """Return a ``%s`` placeholder with the comparison cast applied."""
    if value_type in _DATETIME_TYPES:
        return "(%s)::timestamptz"
    if value_type in _NUMERIC_TYPES:
        return "(%s)::numeric"
    if value_type in _BOOL_TYPES:
        return "(%s)::boolean"
    return "%s"


def _array_param(value_type: str) -> str:
    """Return a ``%s`` placeholder cast to the right typed array for ANY/ALL."""
    if value_type in _DATETIME_TYPES:
        return "%s::timestamptz[]"
    if value_type in _NUMERIC_TYPES:
        return "%s::numeric[]"
    if value_type in _BOOL_TYPES:
        return "%s::boolean[]"
    return "%s::text[]"


def compile_filter_tree(
    filter_tree: dict[str, Any] | None,
    catalog: dict[str, FieldDefinition],
    *,
    json_column: str = "row_values",
    param_style: str = "%s",
) -> CompiledClause:
    """Compile a nested AND/OR filter tree into a parameterized SQL clause.

    Returns a :class:`CompiledClause` whose ``sql`` is a boolean expression over
    ``(<json_column>->>'slug')`` projections (typed-cast per the catalog) and
    whose ``params`` are the ordered placeholder values. An empty tree compiles
    to ``TRUE``.

    Only ``%s`` placeholders are emitted; ``param_style`` is accepted for
    forward-compatibility but must currently be ``%s``.
    """
    if param_style != "%s":
        raise FieldValidationError(f"Unsupported param style: {param_style!r}")
    if not filter_tree:
        return CompiledClause("TRUE")
    return _compile_node(filter_tree, catalog, json_column)


def _compile_node(
    node: dict[str, Any],
    catalog: dict[str, FieldDefinition],
    json_column: str,
) -> CompiledClause:
    if "and" in node or "or" in node:
        joiner = "AND" if "and" in node else "OR"
        key = "and" if "and" in node else "or"
        children = node.get(key) or []
        if not isinstance(children, list):
            raise FieldValidationError(f"Filter group {key!r} must be a list")
        compiled: list[CompiledClause] = []
        for child in children:
            if not isinstance(child, dict):
                raise FieldValidationError("Filter child must be an object")
            compiled.append(_compile_node(child, catalog, json_column))
        if not compiled:
            # Empty AND → TRUE, empty OR → FALSE, mirroring all()/any().
            return CompiledClause("TRUE" if joiner == "AND" else "FALSE")
        sql = f" {joiner} ".join(clause.sql for clause in compiled)
        params: list[Any] = []
        for clause in compiled:
            params.extend(clause.params)
        return CompiledClause(f"({sql})", params)
    return _leaf_clause(node, catalog, json_column)


def compile_order_by(
    sorts: list[dict[str, Any]] | None,
    catalog: dict[str, FieldDefinition],
    *,
    json_column: str = "row_values",
) -> str:
    """Compile a multi-level sort stack into an ORDER BY clause body.

    Each level casts the field per its value type, sorts NULLS LAST, and honors
    asc/desc. A deterministic ``resource_family, resource_id`` tiebreaker is
    appended so paging is stable even when the sort keys collide.

    Returns the ORDER BY body (without the ``ORDER BY`` keyword).
    """
    parts: list[str] = []
    for item in sorts or []:
        if not isinstance(item, dict):
            raise FieldValidationError("Sort item must be an object")
        slug = str(item.get("field", ""))
        field_def = _resolve_field(slug, catalog)
        if not field_def.sort_allowed:
            raise FieldValidationError(f"Field is not sortable: {slug!r}")
        direction = item.get("direction", "asc")
        if direction not in {"asc", "desc"}:
            raise FieldValidationError("Sort direction must be 'asc' or 'desc'")
        expr = _cast_expr(json_column, slug, field_def.value_type)
        parts.append(f"{expr} {direction.upper()} NULLS LAST")
    parts.append("resource_family ASC")
    parts.append("resource_id ASC")
    return ", ".join(parts)


def _referenced_slugs(
    filters: dict[str, Any] | None,
    sorts: list[dict[str, Any]] | None,
    grouping: dict[str, Any] | None,
) -> set[str]:
    slugs: set[str] = set()

    def _walk_filters(node: dict[str, Any] | None) -> None:
        if not node:
            return
        if "and" in node or "or" in node:
            for key in ("and", "or"):
                for child in node.get(key) or []:
                    if isinstance(child, dict):
                        _walk_filters(child)
            return
        slug = node.get("field")
        if slug:
            slugs.add(str(slug))

    _walk_filters(filters)
    for item in sorts or []:
        if isinstance(item, dict) and item.get("field"):
            slugs.add(str(item["field"]))
    for key in ("field", "subfield"):
        slug = (grouping or {}).get(key)
        if slug:
            slugs.add(str(slug))
    return slugs


def references_annotation(
    filters: dict[str, Any] | None,
    sorts: list[dict[str, Any]] | None,
    grouping: dict[str, Any] | None,
    catalog: dict[str, FieldDefinition],
) -> bool:
    """Return True if any referenced slug is a Neura annotation field.

    A slug is an annotation reference when it carries the ``annotation:`` prefix
    or its catalog field has ``edit_policy == "annotation"``. The repository
    routes annotation-referencing views through the Python path (where values are
    attached per-row) instead of the JSONB SQL path.
    """
    for slug in _referenced_slugs(filters, sorts, grouping):
        if slug.startswith(ANNOTATION_FIELD_PREFIX):
            return True
        field_def = catalog.get(slug)
        if field_def is not None and field_def.edit_policy == "annotation":
            return True
    return False
