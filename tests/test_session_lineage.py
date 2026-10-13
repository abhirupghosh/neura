"""Pure rules of :mod:`neura.telemetry.session_lineage`.

The SQL is executed in ``tests/test_telemetry_repo.py``
(``TestSessionListRollUpAgainstPostgres``, ``TestLineageRootsAgainstPostgres``);
these pin the vocabulary and the bounds.
"""

from __future__ import annotations

import re

from neura.telemetry.chat_network import TEXT_PARENT_VIAS, codex_agent_source
from neura.telemetry.prompt_classifier import AUTOMATED_ORIGINATORS
from neura.telemetry.session_lineage import (
    _AGENT_SOURCE_STRING_RE,
    LAUNCHED_KINDS,
    LAUNCHING_ORIGINATORS,
    MAX_WALK_DEPTH,
    descendants_sql,
    fill_parent_via_sql,
    is_lineage_child,
    is_top_level_sql,
    launched_sql,
    lineage_parent_sql,
    orphan_reason,
    reclassify_codex_kinds_sql,
    reroot_sql,
)
from neura.telemetry.session_text import CHILD_KINDS

_SEED = "SELECT unnest(%s::text[])::uuid AS id"


def test_launched_kinds_are_the_family_walks_child_kinds() -> None:
    # One notion of "something launched this", shared by the list and the
    # search's family-root walk.
    assert set(LAUNCHED_KINDS) == set(CHILD_KINDS)


def test_launching_originators_are_the_classifier_s() -> None:
    # Headless Claude (``entrypoint`` sdk-*) is deliberately not one: a
    # ``claude -p --resume`` line can continue a person's session.
    assert LAUNCHING_ORIGINATORS == AUTOMATED_ORIGINATORS
    assert "claude_sdk" not in LAUNCHING_ORIGINATORS


def test_launched_sql_names_every_kind_and_launching_originator() -> None:
    sql = launched_sql("s")
    for kind in LAUNCHED_KINDS:
        assert f"'{kind}'" in sql
    for originator in LAUNCHING_ORIGINATORS:
        assert f"'{originator}'" in sql
    # NULL-safe: the list negates it, and ``NOT NULL`` drops the row.
    assert "COALESCE(s.kind IN" in sql
    assert "COALESCE(s.originator IN" in sql
    # A text or fork link is not a lineage parent.
    assert lineage_parent_sql("s") in sql


def test_lineage_parent_ignores_text_and_fork_links() -> None:
    sql = lineage_parent_sql("s")
    for via in TEXT_PARENT_VIAS:
        assert f"'{via}'" in sql
    assert "NULLIF(s.parent_external_id, s.external_session_id)" in sql


def test_top_level_reads_the_materialized_root_null_safely() -> None:
    sql = is_top_level_sql("s")
    assert sql.startswith(
        "(COALESCE(s.lineage_root_id = s.id, false) OR (s.lineage_root_id IS NULL"
    )


def test_generated_sql_carries_only_its_placeholders() -> None:
    # It composes with the ``%s``-placeholder driver: the seed's one array,
    # plus the descendant cap.
    assert "%" not in launched_sql("s") + is_top_level_sql("s")
    for build in (reroot_sql, fill_parent_via_sql, reclassify_codex_kinds_sql):
        assert build(_SEED).count("%") == 1, build.__name__
    assert descendants_sql(_SEED).count("%") == 2


def test_walks_are_bounded_and_cycle_aware() -> None:
    # Any uploader writes its own parent fields: a chain a thousand deep
    # once made one ingest refresh take 35 s.
    assert MAX_WALK_DEPTH <= 64
    up = reroot_sql(_SEED)
    assert f"u.depth < {MAX_WALK_DEPTH}" in up
    assert "u.cyc IS NULL" in up
    assert "min(x::text)::uuid" in up
    assert "IS DISTINCT FROM t.root" in up
    # Out of hops with a captured parent still above: the session itself.
    assert f"WHEN u.depth >= {MAX_WALK_DEPTH} AND u.hop IS NOT NULL" in up
    down = descendants_sql(_SEED)
    assert f"d.depth < {MAX_WALK_DEPTH}" in down
    assert down.rstrip().endswith("LIMIT %s")


def test_via_recovery_prefers_structural_evidence_over_a_text_edge() -> None:
    sql = fill_parent_via_sql(_SEED)
    spawn = sql.index("'threads.source.thread_spawn'")
    structural_edge = sql.index("NOT IN ('session_meta.forked_from_id', 'source_thread_id')")
    launched = sql.index("'kind.launched'")
    text_edge = sql.index("e.via IN ('session_meta.forked_from_id', 'source_thread_id')")
    assert spawn < structural_edge < launched < text_edge
    assert "s.parent_via IS NULL" in sql


def test_kind_reclassification_uses_ingest_s_rule() -> None:
    sql = reclassify_codex_kinds_sql(_SEED)
    assert "?| ARRAY['subagent', 'internal']" in sql
    assert "jsonb_typeof(e.payload->'payload'->'source') = 'object'" in sql
    # Only rows an older release stored: the current ingest classifies.
    assert "s2.lineage_root_id IS NULL" in sql
    assert "'subagent', 'guardian_review'" in sql


def test_the_string_source_pattern_agrees_with_codex_agent_source() -> None:
    pattern = re.compile(_AGENT_SOURCE_STRING_RE)
    cases = [
        '{"subagent":"review"}',
        '{"subagent": {"thread_spawn": {"parent_thread_id": "p"}}}',
        '{"internal":"memory_consolidation"}',
        '{"other":"x"}',
        "cli",
    ]
    for raw in cases:
        meta = {"type": "session_meta", "payload": {"source": raw}}
        assert bool(pattern.search(raw)) == codex_agent_source(meta), raw


def test_a_row_without_the_parent_probe_is_never_called_an_orphan() -> None:
    # A projection that predates ``parent_listed``: no badge beats a wrong one.
    assert orphan_reason({"parent_external_id": "p", "kind": "spawned_subagent"}) is None


def test_a_folded_row_is_never_an_orphan() -> None:
    row = {"parent_listed": True, "parent_external_id": "p", "originator": "codex_exec"}
    assert orphan_reason(row) is None


def test_a_missing_parent_outranks_automation() -> None:
    row = {"parent_listed": False, "parent_external_id": "gone", "originator": "codex_exec"}
    assert orphan_reason(row) == "parent_not_captured"


def test_a_launched_session_naming_no_launcher_is_automated() -> None:
    assert orphan_reason({"parent_listed": False, "kind": "spawned_subagent"}) == "automated"
    assert orphan_reason({"parent_listed": False, "originator": "codex_exec"}) == "automated"
    assert orphan_reason({"parent_listed": False, "originator": "claude_sdk"}) is None


def test_a_text_or_fork_parent_is_no_parent() -> None:
    for via in TEXT_PARENT_VIAS:
        row = {"parent_listed": False, "parent_external_id": "x", "parent_via": via}
        assert not is_lineage_child(row)
        assert orphan_reason(row) is None
    assert is_lineage_child({"parent_external_id": "x", "parent_via": None})
    assert is_lineage_child({"parent_external_id": "x", "parent_via": "kind.launched"})
    assert not is_lineage_child({"parent_external_id": "x", "external_session_id": "x"})
