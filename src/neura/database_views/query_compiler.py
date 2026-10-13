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

import base64
import binascii
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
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
        placeholder, param = _scalar_param(value, value_type)
        return CompiledClause(f"({cast_expr} IS NOT DISTINCT FROM {placeholder})", [param])
    if op == "neq":
        placeholder, param = _scalar_param(value, value_type)
        return CompiledClause(f"({cast_expr} IS DISTINCT FROM {placeholder})", [param])

    if op == "contains":
        # Mirrors ``str(expected).lower() in str(actual).lower()`` — a *literal*
        # case-insensitive substring match. LIKE metacharacters (``%``, ``_``,
        # ``\``) in the user value must be escaped so they match literally
        # instead of acting as wildcards; otherwise the SQL path diverges from
        # the Python path (e.g. ``"100%"`` or ``"test_data"``). The ``ESCAPE``
        # clause designates backslash as the escape char (Postgres LIKE default,
        # but stated explicitly to match the user_repo reference pattern).
        # A NULL text projection yields NULL → no match, matching ``actual is
        # None`` → False on the Python side. Python stringifies the *expected*
        # value via ``str(...)`` first, so ``None`` becomes the literal
        # ``"none"`` (``str(None).lower()``) — mirror that, never bind NULL.
        needle = "none" if value is None else str(value)
        pattern = f"%{_escape_like(needle)}%"
        return CompiledClause(f"({text_expr} ILIKE %s ESCAPE '\\')", [pattern])

    if op in {"in", "not_in"}:
        if not isinstance(value, list):
            # Both ``in`` and ``not_in`` short-circuit to False in Python when
            # the expected value is not a list (the guard runs first), so the
            # predicate compiles to a constant FALSE either way.
            return CompiledClause("FALSE")
        elements, param = _array_param(value, value_type)
        if op == "in":
            return CompiledClause(f"({cast_expr} = ANY({elements}))", [param])
        # ``not_in`` mirrors ``actual not in expected``; NULL stays out of view
        # the same way Python ``None not in [...]`` is True when None absent.
        return CompiledClause(f"({cast_expr} IS NULL OR {cast_expr} <> ALL({elements}))", [param])

    if op in _ORDERED_OPS:
        sql_op = _ORDERED_OPS[op]
        placeholder, param = _scalar_param(value, value_type)
        # Ordered comparisons return False when either side is NULL, matching
        # ``_ordered_compare`` which bails on None.
        return CompiledClause(
            f"({cast_expr} IS NOT NULL AND {cast_expr} {sql_op} {placeholder})",
            [param],
        )

    raise FieldValidationError(f"Unsupported filter op {op!r} for field {slug!r}")


def _scalar_param(value: Any, value_type: str) -> tuple[str, Any]:
    """Return the (placeholder_sql, bound_param) for a typed scalar comparison.

    Typed casts bind the value as **text on the wire** (``%s::text`` then cast
    to the target type) and stringify the param. This is required because
    asyncpg infers the placeholder's type from the immediate ``::type`` cast and
    then rejects a Python value of the wrong type — e.g. an ISO-8601 *string*
    against ``$1::timestamptz`` raises ``DataError``. Casting through text
    instead lets asyncpg bind a ``str`` and Postgres do the text→type coercion,
    which also matches the ``row_values->>'slug'`` text projection on the other
    side of the comparison.
    """
    if value_type in _DATETIME_TYPES:
        return "(%s::text)::timestamptz", _as_text(value)
    if value_type in _NUMERIC_TYPES:
        return "(%s::text)::numeric", _as_text(value)
    if value_type in _BOOL_TYPES:
        return "(%s::text)::boolean", _as_text(value)
    return "%s", value


def _array_param(values: list[Any], value_type: str) -> tuple[str, list[Any]]:
    """Return the (placeholder_sql, bound_list) for an ANY/ALL array comparison.

    Same text-on-the-wire strategy as :func:`_scalar_param`: bind a
    ``text[]`` of stringified elements and cast the array to the target element
    type in SQL, so asyncpg never has to infer (and reject) typed array elements.
    """
    if value_type in _DATETIME_TYPES:
        return "%s::text[]::timestamptz[]", [_as_text(v) for v in values]
    if value_type in _NUMERIC_TYPES:
        return "%s::text[]::numeric[]", [_as_text(v) for v in values]
    if value_type in _BOOL_TYPES:
        return "%s::text[]::boolean[]", [_as_text(v) for v in values]
    return "%s::text[]", [_as_text(v) for v in values]


def _as_text(value: Any) -> Any:
    """Stringify a scalar for text-on-the-wire binding; pass None through."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _escape_like(value: str) -> str:
    """Escape LIKE/ILIKE metacharacters so a value matches literally.

    Backslash first (it is the escape char), then ``%`` and ``_``. Mirrors the
    reference pattern in ``neura.db.repositories.user_repo.search_active`` and
    keeps ``contains`` a literal substring match, parity with the Python
    ``_compare`` path.
    """
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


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


#: Text sorts compare under the "C" collation (code-point order). Rows of one
#: view can come from two databases (the main app DB and the telemetry DB,
#: whose default collations need not agree), and the repository merges their
#: ordered pages in Python, where ``str`` compares by code point: "C" is the
#: one order all three agree on, byte for byte.
_SORT_COLLATION = ' COLLATE "C"'
_TIEBREAKERS = (
    f"resource_family{_SORT_COLLATION} ASC",
    f"resource_id{_SORT_COLLATION} ASC",
)


@dataclass(frozen=True)
class SortKey:
    """One level of a compiled sort stack.

    ``expr`` is the typed (and, for text, "C"-collated) SQL expression over the
    JSON column; a page query selects it as ``_sort_<n>`` so rows from two
    databases can be merged on the very values Postgres ordered them by.
    """

    slug: str
    expr: str
    direction: str
    value_type: str


def compile_sort_keys(
    sorts: list[dict[str, Any]] | None,
    catalog: dict[str, FieldDefinition],
    *,
    json_column: str = "row_values",
) -> list[SortKey]:
    """Validate a sort stack and compile each level to a :class:`SortKey`."""
    keys: list[SortKey] = []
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
        if field_def.value_type not in _NUMERIC_TYPES | _DATETIME_TYPES | _BOOL_TYPES:
            expr = f"{expr}{_SORT_COLLATION}"
        keys.append(SortKey(slug, expr, direction, field_def.value_type))
    return keys


def order_by_for_keys(keys: list[SortKey]) -> str:
    """ORDER BY body for compiled keys plus the stable family/id tiebreaker."""
    parts = [f"{key.expr} {key.direction.upper()} NULLS LAST" for key in keys]
    parts.extend(_TIEBREAKERS)
    return ", ".join(parts)


def compile_order_by(
    sorts: list[dict[str, Any]] | None,
    catalog: dict[str, FieldDefinition],
    *,
    json_column: str = "row_values",
) -> str:
    """Compile a multi-level sort stack into an ORDER BY clause body.

    Each level casts the field per its value type, sorts NULLS LAST, and honors
    asc/desc; text levels compare under the "C" collation (see
    ``_SORT_COLLATION``). A deterministic ``resource_family, resource_id``
    tiebreaker is appended so paging is stable even when the sort keys collide.

    Returns the ORDER BY body (without the ``ORDER BY`` keyword).
    """
    return order_by_for_keys(compile_sort_keys(sorts, catalog, json_column=json_column))


def sort_key_columns(keys: list[SortKey]) -> str:
    """``, <expr> AS _sort_0, ...``: the keys as extra page-query columns."""
    return "".join(f", {key.expr} AS _sort_{index}" for index, key in enumerate(keys))


def compile_after_cursor(
    keys: list[SortKey],
    values: list[Any],
    resource_family: str,
    resource_id: str,
) -> CompiledClause:
    """Rows strictly after a cursor position in :func:`order_by_for_keys` order.

    ``values`` are the cursor row's sort-key values (``None`` for SQL NULL),
    bound as text and cast exactly like a filter value, so a cursor can never
    inject SQL. Every level sorts NULLS LAST, so after a non-NULL value come
    the greater (``asc``) or lesser (``desc``) values and then the NULLs; after
    a NULL nothing at that level. The family/id tiebreaker closes the order.
    """
    if len(values) != len(keys):
        raise FieldValidationError("Cursor does not match the view's sort")
    branches: list[str] = []
    params: list[Any] = []
    prefix: list[str] = []
    prefix_params: list[Any] = []
    for key, value in zip(keys, values, strict=True):
        placeholder, param = _cursor_param(value, key.value_type)
        if value is not None:
            op = ">" if key.direction == "asc" else "<"
            branches.append(
                "("
                + " AND ".join([*prefix, f"({key.expr} {op} {placeholder} OR {key.expr} IS NULL)"])
                + ")"
            )
            params.extend([*prefix_params, param])
            prefix.append(f"{key.expr} = {placeholder}")
            prefix_params.append(param)
        else:
            prefix.append(f"{key.expr} IS NULL")
    tie = (
        f"(resource_family{_SORT_COLLATION} > %s "
        f"OR (resource_family = %s AND resource_id{_SORT_COLLATION} > %s))"
    )
    branches.append("(" + " AND ".join([*prefix, tie]) + ")")
    params.extend([*prefix_params, resource_family, resource_family, resource_id])
    return CompiledClause("(" + " OR ".join(branches) + ")", params)


_CURSOR_VERSION = 2
#: Longest cursor the API accepts (``cursor`` query/body parameter).
CURSOR_MAX_LENGTH = 4096
# What ``_cursor_text`` emits for a timestamptz (``datetime.isoformat`` of an
# aware value) and for a numeric (``str(Decimal)``). A cursor value is checked
# against exactly these shapes, so nothing Postgres would refuse to cast (a
# 500) reaches SQL; anything else is a 422.
_CURSOR_DATETIME_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{6})?[+-]\d{2}:\d{2}(:\d{2}(\.\d{6})?)?"
)
_CURSOR_NUMERIC_RE = re.compile(r"-?\d{1,1000}(\.\d{1,1000})?(E[+-]\d{1,6})?")


def _sort_signature(keys: list[SortKey]) -> str:
    """Short digest of the sort stack a cursor was taken under."""
    stack = json.dumps([[key.slug, key.direction] for key in keys], separators=(",", ":"))
    return hashlib.sha256(stack.encode()).hexdigest()[:16]


def encode_cursor(
    keys: list[SortKey],
    values: list[Any],
    resource_family: str,
    resource_id: str,
) -> str | None:
    """Opaque keyset cursor for the position of one row in the view's order.

    Carries the row's sort-key values (as text), its family/id tiebreaker, and
    a digest of the sort stack it was taken under, so a cursor replayed against
    a different sort is refused rather than silently skipping or repeating
    rows. It is a position, not a credential: the scope always comes from the
    request. ``None`` when it would exceed :data:`CURSOR_MAX_LENGTH` (a very
    long text sort value); the view then ends at this page.
    """
    payload = {
        "v": _CURSOR_VERSION,
        "s": _sort_signature(keys),
        "k": [_cursor_text(value) for value in values],
        "f": resource_family,
        "i": resource_id,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    token = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return token if len(token) <= CURSOR_MAX_LENGTH else None


def decode_cursor(token: str, keys: list[SortKey]) -> tuple[list[Any], str, str]:
    """Validate a cursor against the view's compiled sort; ``(values, family, id)``."""
    if not token or len(token) > CURSOR_MAX_LENGTH:
        raise FieldValidationError("Invalid cursor")
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        payload = json.loads(raw)
    except (ValueError, binascii.Error) as exc:
        raise FieldValidationError("Invalid cursor") from exc
    if not isinstance(payload, dict) or payload.get("v") != _CURSOR_VERSION:
        raise FieldValidationError("Invalid cursor")
    if payload.get("s") != _sort_signature(keys):
        raise FieldValidationError("Cursor does not match the view's sort; reload the first page")
    values = payload.get("k")
    family = payload.get("f")
    resource_id = payload.get("i")
    if (
        not isinstance(values, list)
        or len(values) != len(keys)
        or not isinstance(family, str)
        or not isinstance(resource_id, str)
    ):
        raise FieldValidationError("Invalid cursor")
    return (
        [_check_cursor_value(v, key) for v, key in zip(values, keys, strict=True)],
        family,
        resource_id,
    )


def _cursor_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _check_cursor_value(value: Any, key: SortKey) -> str | None:
    """Accept exactly what :func:`_cursor_text` emits for the key's type."""
    if value is None:
        return None
    if not isinstance(value, str) or "\x00" in value:
        raise FieldValidationError("Invalid cursor")
    if key.value_type in _DATETIME_TYPES:
        ok = _CURSOR_DATETIME_RE.fullmatch(value) is not None
        if ok:
            try:
                datetime.fromisoformat(value)
            except ValueError:
                ok = False
    elif key.value_type in _NUMERIC_TYPES:
        ok = _CURSOR_NUMERIC_RE.fullmatch(value) is not None
    elif key.value_type in _BOOL_TYPES:
        ok = value in {"true", "false"}
    else:
        ok = True
    if not ok:
        raise FieldValidationError("Invalid cursor")
    return value


def _cursor_param(value: Any, value_type: str) -> tuple[str, Any]:
    if value_type in _DATETIME_TYPES | _NUMERIC_TYPES | _BOOL_TYPES:
        return _scalar_param(value, value_type)
    return "%s::text", None if value is None else str(value)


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


def filter_references(filters: dict[str, Any] | None, slugs: frozenset[str]) -> bool:
    """True when any leaf of the filter tree names one of ``slugs``."""
    return bool(_referenced_slugs(filters, None, None) & slugs)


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
