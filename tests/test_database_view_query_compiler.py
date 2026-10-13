"""Pure unit tests for the database-view SQL query compiler."""

from __future__ import annotations

import pytest

from neura.database_views.field_catalog import (
    FieldValidationError,
    annotation_field_slug,
    catalog_map,
)
from neura.database_views.query_compiler import (
    CompiledClause,
    compile_after_cursor,
    compile_filter_tree,
    compile_order_by,
    compile_sort_keys,
    decode_cursor,
    encode_cursor,
    filter_references,
    references_annotation,
    sort_key_columns,
)

# A catalog spanning code sessions + telemetry sessions covers every value
# type exercised below: text, enum, datetime, currency, duration, number,
# json, url, relation, artifact_list.
_CATALOG = catalog_map(["code_session", "telemetry_session", "agent_action"])

_ANNOTATION_FIELDS = [
    {
        "id": "f1",
        "resource_family": "code_session",
        "slug": "review_note",
        "label": "Review Note",
        "value_type": "text",
    }
]
_ANNOTATION_CATALOG = catalog_map(["code_session"], annotation_fields=_ANNOTATION_FIELDS)


def _compile(tree: dict, *, json_column: str = "row_values") -> CompiledClause:
    return compile_filter_tree(tree, _CATALOG, json_column=json_column)


def test_empty_tree_compiles_to_true() -> None:
    clause = compile_filter_tree({}, _CATALOG)
    assert clause.sql == "TRUE"
    assert clause.params == []


def test_none_tree_compiles_to_true() -> None:
    clause = compile_filter_tree(None, _CATALOG)
    assert clause.sql == "TRUE"
    assert clause.params == []


def test_eq_is_null_safe_text() -> None:
    clause = _compile({"field": "status", "op": "eq", "value": "failed"})
    assert clause.sql == "((row_values->>'status') IS NOT DISTINCT FROM %s)"
    assert clause.params == ["failed"]


def test_neq_uses_is_distinct_from() -> None:
    clause = _compile({"field": "status", "op": "neq", "value": "done"})
    assert clause.sql == "((row_values->>'status') IS DISTINCT FROM %s)"
    assert clause.params == ["done"]


def test_eq_numeric_casts_both_sides() -> None:
    # Typed casts bind the param as text-on-the-wire (`%s::text`) and stringify
    # the value, so asyncpg never infers (and rejects) a typed placeholder.
    clause = _compile({"field": "cost_usd", "op": "eq", "value": 1.5})
    assert clause.sql == (
        "((row_values->>'cost_usd')::numeric IS NOT DISTINCT FROM (%s::text)::numeric)"
    )
    assert clause.params == ["1.5"]


def test_datetime_ordered_after_casts_to_timestamptz() -> None:
    clause = _compile({"field": "started_at", "op": "after", "value": "2026-01-01T00:00:00Z"})
    assert clause.sql == (
        "((row_values->>'started_at')::timestamptz IS NOT NULL "
        "AND (row_values->>'started_at')::timestamptz > (%s::text)::timestamptz)"
    )
    assert clause.params == ["2026-01-01T00:00:00Z"]


def test_numeric_gte_uses_numeric_cast() -> None:
    clause = _compile({"field": "cost_usd", "op": "gte", "value": 10})
    assert clause.sql == (
        "((row_values->>'cost_usd')::numeric IS NOT NULL "
        "AND (row_values->>'cost_usd')::numeric >= (%s::text)::numeric)"
    )
    assert clause.params == ["10"]


def test_contains_uses_ilike_wildcards() -> None:
    clause = _compile({"field": "branch", "op": "contains", "value": "main"})
    assert clause.sql == "((row_values->>'branch') ILIKE %s ESCAPE '\\')"
    assert clause.params == ["%main%"]


def test_contains_escapes_like_metacharacters() -> None:
    # ``%``, ``_`` and ``\`` in the value must match literally (parity with the
    # Python ``str(expected).lower() in str(actual).lower()`` substring match),
    # not act as wildcards.
    clause = _compile({"field": "branch", "op": "contains", "value": "100%_x\\y"})
    assert clause.sql == "((row_values->>'branch') ILIKE %s ESCAPE '\\')"
    assert clause.params == ["%100\\%\\_x\\\\y%"]


def test_contains_none_value_matches_literal_none() -> None:
    # Python stringifies expected via ``str(None)`` -> ``"none"``; mirror that
    # instead of binding NULL.
    clause = _compile({"field": "branch", "op": "contains", "value": None})
    assert clause.params == ["%none%"]


def test_in_uses_any_text_array() -> None:
    clause = _compile({"field": "status", "op": "in", "value": ["a", "b"]})
    assert clause.sql == "((row_values->>'status') = ANY(%s::text[]))"
    assert clause.params == [["a", "b"]]


def test_not_in_is_null_safe() -> None:
    clause = _compile({"field": "status", "op": "not_in", "value": ["x"]})
    assert clause.sql == (
        "((row_values->>'status') IS NULL OR (row_values->>'status') <> ALL(%s::text[]))"
    )
    assert clause.params == [["x"]]


def test_in_non_list_compiles_to_false() -> None:
    clause = _compile({"field": "status", "op": "in", "value": "oops"})
    assert clause.sql == "FALSE"
    assert clause.params == []


def test_is_empty_covers_null_array_object_and_blank() -> None:
    clause = _compile({"field": "error", "op": "is_empty"})
    assert clause.sql == (
        "((row_values->'error') IS NULL "
        "OR (row_values->'error') = 'null'::jsonb "
        "OR (row_values->'error') = '[]'::jsonb "
        "OR (row_values->'error') = '{}'::jsonb "
        "OR (row_values->>'error') = '')"
    )
    assert clause.params == []


def test_is_not_empty_negates_empty_clause() -> None:
    clause = _compile({"field": "error", "op": "is_not_empty"})
    assert clause.sql.startswith("(NOT (")
    assert "(row_values->'error') IS NULL" in clause.sql
    assert clause.params == []


def test_artifact_list_contains_uses_text_projection() -> None:
    clause = _compile({"field": "evidence_links", "op": "contains", "value": "pr"})
    assert clause.sql == "((row_values->>'evidence_links') ILIKE %s ESCAPE '\\')"
    assert clause.params == ["%pr%"]


def test_nested_and_or_combines_with_correct_param_order() -> None:
    tree = {
        "and": [
            {"field": "status", "op": "eq", "value": "failed"},
            {
                "or": [
                    {"field": "branch", "op": "contains", "value": "main"},
                    {"field": "cost_usd", "op": "gt", "value": 5},
                ]
            },
        ]
    }
    clause = compile_filter_tree(tree, _CATALOG)
    assert clause.sql == (
        "(((row_values->>'status') IS NOT DISTINCT FROM %s) AND "
        "(((row_values->>'branch') ILIKE %s ESCAPE '\\') OR "
        "((row_values->>'cost_usd')::numeric IS NOT NULL "
        "AND (row_values->>'cost_usd')::numeric > (%s::text)::numeric)))"
    )
    assert clause.params == ["failed", "%main%", "5"]


def test_empty_and_is_true_empty_or_is_false() -> None:
    assert compile_filter_tree({"and": []}, _CATALOG).sql == "TRUE"
    assert compile_filter_tree({"or": []}, _CATALOG).sql == "FALSE"


def test_custom_json_column_threads_through() -> None:
    clause = _compile({"field": "status", "op": "eq", "value": "x"}, json_column="c.row_values")
    assert clause.sql == "((c.row_values->>'status') IS NOT DISTINCT FROM %s)"


def test_unknown_field_raises() -> None:
    with pytest.raises(FieldValidationError, match="not allowed"):
        _compile({"field": "nope", "op": "eq", "value": "x"})


def test_disallowed_op_raises() -> None:
    # ``error`` is json: gt is not in its filter_ops.
    with pytest.raises(FieldValidationError, match="not allowed"):
        _compile({"field": "error", "op": "gt", "value": 1})


def test_bad_param_style_raises() -> None:
    with pytest.raises(FieldValidationError, match="param style"):
        compile_filter_tree({}, _CATALOG, param_style="$1")


# --- compile_order_by ---------------------------------------------------


def test_order_by_appends_stable_tiebreaker() -> None:
    order = compile_order_by([], _CATALOG)
    assert order == 'resource_family COLLATE "C" ASC, resource_id COLLATE "C" ASC'


def test_order_by_multi_level_with_casts_and_nulls_last() -> None:
    order = compile_order_by(
        [
            {"field": "cost_usd", "direction": "desc"},
            {"field": "started_at", "direction": "asc"},
            {"field": "status", "direction": "asc"},
        ],
        _CATALOG,
    )
    assert order == (
        "(row_values->>'cost_usd')::numeric DESC NULLS LAST, "
        "(row_values->>'started_at')::timestamptz ASC NULLS LAST, "
        "(row_values->>'status') COLLATE \"C\" ASC NULLS LAST, "
        'resource_family COLLATE "C" ASC, resource_id COLLATE "C" ASC'
    )


def test_order_by_rejects_unsortable_field() -> None:
    with pytest.raises(FieldValidationError, match="not sortable"):
        compile_order_by([{"field": "error", "direction": "asc"}], _CATALOG)


def test_order_by_rejects_bad_direction() -> None:
    with pytest.raises(FieldValidationError, match="direction"):
        compile_order_by([{"field": "status", "direction": "sideways"}], _CATALOG)


# --- references_annotation ----------------------------------------------


def test_references_annotation_detects_prefixed_filter_slug() -> None:
    slug = annotation_field_slug("f1")
    tree = {"field": slug, "op": "eq", "value": "x"}
    assert references_annotation(tree, None, None, _ANNOTATION_CATALOG) is True


def test_references_annotation_detects_edit_policy() -> None:
    # f1 has edit_policy == "annotation" in the dynamic catalog; reference it
    # through a sort instead of a filter to exercise the sort path.
    slug = annotation_field_slug("f1")
    assert references_annotation(None, [{"field": slug}], None, _ANNOTATION_CATALOG) is True


def test_references_annotation_via_grouping() -> None:
    slug = annotation_field_slug("f1")
    assert references_annotation(None, None, {"field": slug}, _ANNOTATION_CATALOG) is True


def test_references_annotation_false_for_source_fields() -> None:
    tree = {
        "and": [
            {"field": "status", "op": "eq", "value": "failed"},
            {"field": "cost_usd", "op": "gt", "value": 1},
        ]
    }
    assert (
        references_annotation(
            tree,
            [{"field": "started_at"}],
            {"field": "status"},
            _CATALOG,
        )
        is False
    )


# --- sort keys, cursors ---------------------------------------------------


def test_sort_keys_select_the_ordered_expressions() -> None:
    keys = compile_sort_keys(
        [
            {"field": "started_or_created_at", "direction": "desc"},
            {"field": "repo", "direction": "asc"},
        ],
        _CATALOG,
    )
    assert sort_key_columns(keys) == (
        ", (row_values->>'started_or_created_at')::timestamptz AS _sort_0"
        ", (row_values->>'repo') COLLATE \"C\" AS _sort_1"
    )


def test_after_cursor_is_the_lexicographic_successor_with_nulls_last() -> None:
    keys = compile_sort_keys(
        [
            {"field": "started_or_created_at", "direction": "desc"},
            {"field": "repo", "direction": "asc"},
        ],
        _CATALOG,
    )
    clause = compile_after_cursor(keys, ["2026-05-01T00:00:00+00:00", "a/b"], "code_session", "x")
    ts = "(row_values->>'started_or_created_at')::timestamptz"
    repo = "(row_values->>'repo') COLLATE \"C\""
    assert clause.sql == (
        f"((({ts} < (%s::text)::timestamptz OR {ts} IS NULL))"
        f" OR ({ts} = (%s::text)::timestamptz AND ({repo} > %s::text OR {repo} IS NULL))"
        f" OR ({ts} = (%s::text)::timestamptz AND {repo} = %s::text"
        ' AND (resource_family COLLATE "C" > %s'
        ' OR (resource_family = %s AND resource_id COLLATE "C" > %s))))'
    )
    assert clause.params == [
        "2026-05-01T00:00:00+00:00",
        "2026-05-01T00:00:00+00:00",
        "a/b",
        "2026-05-01T00:00:00+00:00",
        "a/b",
        "code_session",
        "code_session",
        "x",
    ]


def test_after_a_null_key_only_ties_continue() -> None:
    keys = compile_sort_keys([{"field": "cost_usd", "direction": "asc"}], _CATALOG)
    clause = compile_after_cursor(keys, [None], "code_session", "x")
    # Nothing sorts after NULL at that level (NULLS LAST); only same-NULL rows
    # with a greater family/id follow.
    assert clause.sql == (
        "(((row_values->>'cost_usd')::numeric IS NULL"
        ' AND (resource_family COLLATE "C" > %s'
        ' OR (resource_family = %s AND resource_id COLLATE "C" > %s))))'
    )
    assert clause.params == ["code_session", "code_session", "x"]


def test_cursor_round_trips_and_binds_typed_values() -> None:
    from datetime import UTC, datetime
    from decimal import Decimal

    keys = compile_sort_keys(
        [
            {"field": "started_or_created_at", "direction": "desc"},
            {"field": "cost_usd", "direction": "asc"},
        ],
        _CATALOG,
    )
    token = encode_cursor(
        keys,
        [datetime(2026, 5, 1, 9, 30, 0, 123456, tzinfo=UTC), Decimal("1.50")],
        "telemetry_session",
        "id-1",
    )
    values, family, resource_id = decode_cursor(token, keys)
    assert values == ["2026-05-01T09:30:00.123456+00:00", "1.50"]
    assert (family, resource_id) == ("telemetry_session", "id-1")


@pytest.mark.parametrize(
    "token",
    [
        "",
        "not base64 !!",
        "eyJ2IjoxfQ",  # {"v":1}, an older cursor format
        "x" * 5000,
    ],
)
def test_malformed_cursor_is_refused(token: str) -> None:
    keys = compile_sort_keys([{"field": "started_or_created_at", "direction": "desc"}], _CATALOG)
    with pytest.raises(FieldValidationError, match="cursor"):
        decode_cursor(token, keys)


def _forged(keys, values) -> str:
    import base64
    import json

    from neura.database_views.query_compiler import _sort_signature

    payload = {"v": 2, "s": _sort_signature(keys), "k": values, "f": "code_session", "i": "x"}
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("started_or_created_at", "'); DROP TABLE x; --"),
        # Parses in Python, but is not what the encoder emits (and Postgres
        # reads some of these differently or not at all).
        ("started_or_created_at", "2026-05-01"),
        ("started_or_created_at", "2026-05-01T10:00:00"),
        ("started_or_created_at", "20260501T100000+0000"),
        ("started_or_created_at", "2026-02-30T10:00:00+00:00"),
        ("cost_usd", "1e5"),
        ("cost_usd", "Infinity"),
        ("cost_usd", " 1"),
        ("repo", "a\x00b"),
    ],
)
def test_cursor_values_must_be_what_the_encoder_emits(field: str, value: str) -> None:
    keys = compile_sort_keys([{"field": field, "direction": "desc"}], _CATALOG)
    with pytest.raises(FieldValidationError, match="Invalid cursor"):
        decode_cursor(_forged(keys, [value]), keys)


def test_encoder_output_round_trips_through_the_strict_check() -> None:
    from datetime import UTC, datetime, timedelta, timezone
    from decimal import Decimal

    keys = compile_sort_keys(
        [
            {"field": "started_or_created_at", "direction": "desc"},
            {"field": "cost_usd", "direction": "asc"},
        ],
        _CATALOG,
    )
    for stamp, amount in (
        (datetime(2026, 5, 1, tzinfo=UTC), Decimal("0")),
        (
            datetime(2026, 5, 1, 1, 2, 3, 4, tzinfo=timezone(timedelta(hours=5, minutes=30))),
            Decimal("-1.5E+3"),
        ),
    ):
        token = encode_cursor(keys, [stamp, amount], "code_session", "x")
        assert token is not None
        values, _, _ = decode_cursor(token, keys)
        assert values == [stamp.isoformat(), str(amount)]


def test_a_cursor_past_the_length_limit_is_not_emitted() -> None:
    keys = compile_sort_keys([{"field": "repo", "direction": "asc"}], _CATALOG)
    assert encode_cursor(keys, ["r" * 5000], "code_session", "x") is None
    assert encode_cursor(keys, ["r" * 100], "code_session", "x") is not None


def test_cursor_from_another_sort_is_refused() -> None:
    asc = compile_sort_keys([{"field": "repo", "direction": "asc"}], _CATALOG)
    desc = compile_sort_keys([{"field": "repo", "direction": "desc"}], _CATALOG)
    token = encode_cursor(asc, ["a"], "code_session", "x")
    with pytest.raises(FieldValidationError, match="sort"):
        decode_cursor(token, desc)


def test_filter_references_reads_nested_leaves_only() -> None:
    tree = {"and": [{"field": "status", "op": "eq", "value": "x"}, {"or": [{"field": "lineage"}]}]}
    assert filter_references(tree, frozenset({"lineage"})) is True
    assert filter_references({"field": "status"}, frozenset({"lineage"})) is False
    assert filter_references(None, frozenset({"lineage"})) is False
