"""Tests for :mod:`neura.telemetry.branching` (Project 031, Phase 1B).

The two cases that matter most are the discrimination pair:

* ``TestInterleavedParallelTools`` — a branch point produced by Claude's
  interleaved parallel tool calls must stay fully active. Getting this
  wrong hides real work.
* ``TestGenuineRewind`` — a branch that closed out before its sibling
  began is a rewind and must come back abandoned. Getting this wrong
  shows phantom work.

Everything else is robustness: forests, duplicate uuids, cycles,
missing lineage, the honesty guard and a 20k-node chain proving the
subtree walk is iterative.
"""

from __future__ import annotations

from typing import Any

from neura.telemetry.branching import Fork, classify_branches


def _row(
    seq: int,
    uuid: str | None,
    parent: str | None,
    event_type: str | None = None,
    *,
    sidechain: Any = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {"seq": seq, "uuid": uuid, "parent_uuid": parent}
    # ``type`` / ``is_sidechain`` are optional on the wire, so the rows
    # that do not care about rules (e3)/(e4) leave them off entirely —
    # that is also the shape an older caller would send.
    if event_type is not None:
        row["type"] = event_type
    if sidechain is not None:
        row["is_sidechain"] = sidechain
    return row


def _chain(n: int, *, start_seq: int = 0, prefix: str = "u", root_parent: str | None = None):
    """A straight parent→child chain of ``n`` rows."""
    rows = []
    for i in range(n):
        seq = start_seq + i
        parent = root_parent if i == 0 else f"{prefix}{seq - 1}"
        rows.append(_row(seq, f"{prefix}{seq}", parent))
    return rows


class TestLinearChain:
    def test_all_active_no_forks(self) -> None:
        result = classify_branches(_chain(10))
        assert result.status == "computed"
        assert result.forks == []
        assert result.branch_by_seq == {}
        assert result.fork_id_by_seq == {}


class TestInterleavedParallelTools:
    def test_overlapping_sibling_subtrees_are_not_a_fork(self) -> None:
        # seq 0 is the shared parent. Two children (1 and 2) whose
        # subtrees INTERLEAVE in file order — exactly what Claude's
        # parallel tool_use / tool_result pairs look like.
        rows = [
            _row(0, "root", None),
            _row(1, "a0", "root"),
            _row(2, "b0", "root"),
            _row(3, "a1", "a0"),
            _row(4, "b1", "b0"),
            _row(5, "a2", "a1"),
            _row(6, "b2", "b1"),
        ]
        result = classify_branches(rows)
        assert result.status == "computed"
        assert result.forks == []
        assert result.branch_by_seq == {}

    def test_three_way_interleave_stays_active(self) -> None:
        rows = [_row(0, "root", None)]
        for i, tag in enumerate(("a", "b", "c")):
            rows.append(_row(1 + i, f"{tag}0", "root"))
        # Leaves interleave after all three heads.
        for i, tag in enumerate(("a", "b", "c")):
            rows.append(_row(4 + i, f"{tag}1", f"{tag}0"))
        result = classify_branches(rows)
        assert result.forks == []
        assert result.branch_by_seq == {}


class TestSideLinesAreNotRewinds:
    """Disjoint siblings that are NOT rewinds — rules (e2)/(e3)/(e4).

    Every case here satisfies rule (e) (the loser's subtree closes out
    entirely before the survivor's begins) and every one is real work.
    Marking any of them abandoned hides it behind the reader's dashed
    "these events were undone by a rewind" group, which is a false
    statement of fact — and one the 50% honesty guard cannot catch,
    because a scattered 1-event false fork is a rounding error in a
    session's row count.
    """

    def test_single_hook_leaf_is_not_a_fork(self) -> None:
        # A PreToolUse hook_event parented on the assistant while the
        # conversation continues from the tool_result.
        rows = [
            _row(1, "u1", None, "user_message"),
            _row(2, "a1", "u1", "assistant_message"),
            _row(3, "h1", "a1", "hook_event"),
            _row(4, "r1", "a1", "tool_result"),
            _row(5, "a2", "r1", "assistant_message"),
            _row(6, "u2", "a2", "user_message"),
        ]
        result = classify_branches(rows)
        assert result.status == "computed"
        assert result.forks == []
        assert result.branch_by_seq == {}

    def test_parallel_tool_results_on_one_assistant_are_not_forks(self) -> None:
        # Three tool_results parented on the same assistant turn, with
        # the next assistant chained off the last of them. Under the old
        # rule the first two became two separate 1-event forks.
        rows = [
            _row(1, "u1", None, "user_message"),
            _row(2, "a1", "u1", "assistant_message"),
            _row(3, "r1", "a1", "tool_result"),
            _row(4, "r2", "a1", "tool_result"),
            _row(5, "r3", "a1", "tool_result"),
            _row(6, "a2", "r3", "assistant_message"),
            _row(7, "u2", "a2", "user_message"),
        ]
        result = classify_branches(rows)
        assert result.forks == []
        assert result.branch_by_seq == {}

    def test_multi_node_plumbing_only_subtree_is_not_a_fork(self) -> None:
        # Big enough to clear rule (e2) but carrying no conversation, so
        # rule (e3) keeps it active.
        rows = [
            _row(1, "u1", None, "user_message"),
            _row(2, "a1", "u1", "assistant_message"),
            _row(3, "h1", "a1", "hook_event"),
            _row(4, "h2", "h1", "hook_event"),
            _row(5, "r1", "a1", "tool_result"),
            _row(6, "a2", "r1", "assistant_message"),
            _row(7, "u2", "a2", "user_message"),
            _row(8, "a3", "u2", "assistant_message"),
        ]
        result = classify_branches(rows)
        assert result.forks == []
        assert result.branch_by_seq == {}

    def test_sidechain_subagent_transcript_is_not_a_fork(self) -> None:
        # A Task-tool subagent transcript: conversational and multi-node,
        # so only rule (e4) saves it. This is the largest block of real
        # work the classifier could wrongly bury.
        rows = [
            _row(1, "u1", None, "user_message"),
            _row(2, "a1", "u1", "assistant_message"),
            _row(3, "s1", "a1", "user_message", sidechain=True),
            _row(4, "s2", "s1", "assistant_message", sidechain=True),
            _row(5, "s3", "s2", "assistant_message", sidechain=True),
            _row(6, "r1", "a1", "tool_result"),
            _row(7, "a2", "r1", "assistant_message"),
            _row(8, "u2", "a2", "user_message"),
        ]
        result = classify_branches(rows)
        assert result.forks == []
        assert result.branch_by_seq == {}

    def test_sidechain_flag_arrives_as_json_text(self) -> None:
        # ``payload->>'isSidechain'`` projects to the STRING "true" /
        # "false". Reading those with a bare bool() would exempt every
        # row (and so re-open the real-rewind case below).
        def rows(flag: Any) -> list[dict[str, Any]]:
            return [
                _row(1, "u1", None, "user_message", sidechain="false"),
                _row(2, "a1", "u1", "assistant_message", sidechain="false"),
                _row(3, "s1", "a1", "user_message", sidechain=flag),
                _row(4, "s2", "s1", "assistant_message", sidechain=flag),
                _row(5, "r1", "a1", "user_message", sidechain="false"),
                _row(6, "a2", "r1", "assistant_message", sidechain="false"),
                _row(7, "u2", "a2", "user_message", sidechain="false"),
            ]

        assert classify_branches(rows("true")).forks == []
        # "false" must NOT exempt the subtree: this is a genuine rewind.
        assert [f.fork_id for f in classify_branches(rows("false")).forks] == ["fork-3"]


class TestGenuineRewind:
    def _rewind_rows(self) -> list[dict[str, Any]]:
        # Shared parent at seq 4. Abandoned branch A owns seqs 5-40
        # (36 nodes); the surviving branch B starts at 41. B is made
        # long enough that the run stays under the 50% honesty guard —
        # a 36/61 split would (correctly) degrade instead.
        rows = _chain(5)  # seqs 0..4, uuids u0..u4
        rows += _chain(36, start_seq=5, prefix="a", root_parent="u4")
        rows += _chain(60, start_seq=41, prefix="b", root_parent="u4")
        return rows

    def test_abandoned_subtree_and_fork_summary(self) -> None:
        result = classify_branches(self._rewind_rows())
        assert result.status == "computed"
        assert result.forks == [
            Fork(
                fork_id="fork-5",
                start_seq=5,
                end_seq=40,
                event_count=36,
                rejoin_seq=41,
            )
        ]
        assert set(result.branch_by_seq) == set(range(5, 41))
        assert set(result.branch_by_seq.values()) == {"abandoned"}
        assert set(result.fork_id_by_seq.values()) == {"fork-5"}
        # Everything outside the rewind stays active (sparse map).
        for seq in list(range(0, 5)) + list(range(41, 101)):
            assert result.branch_by_seq.get(seq, "active") == "active"

    def test_nested_fork_keeps_outermost_fork_id(self) -> None:
        # A rewind inside an already-abandoned branch must not get its
        # own Fork entry, and its events keep the OUTER fork_id.
        rows = _chain(3)  # 0..2
        # Abandoned outer branch: seqs 3..12 off u2.
        rows += _chain(4, start_seq=3, prefix="a", root_parent="u2")  # a3..a6
        # Nested branch point under a6: dead sub-branch 7-8, survivor 9-12.
        rows += _chain(2, start_seq=7, prefix="x", root_parent="a6")
        rows += _chain(4, start_seq=9, prefix="y", root_parent="a6")
        # Surviving outer branch begins at 13 — long enough to stay
        # under the honesty guard.
        rows += _chain(20, start_seq=13, prefix="b", root_parent="u2")

        result = classify_branches(rows)
        assert [f.fork_id for f in result.forks] == ["fork-3"]
        assert set(result.branch_by_seq) == set(range(3, 13))
        assert set(result.fork_id_by_seq.values()) == {"fork-3"}

    def test_typed_rewind_is_still_caught(self) -> None:
        # The mirror of TestSideLinesAreNotRewinds: same small scale,
        # same projected columns, but the abandoned subtree is real
        # conversation. Tightening rules (e2)/(e3)/(e4) must not cost us
        # the detection this module exists for.
        rows = [
            _row(1, "u1", None, "user_message"),
            _row(2, "a1", "u1", "assistant_message"),
            _row(3, "x1", "a1", "user_message"),
            _row(4, "x2", "x1", "assistant_message"),
            _row(5, "x3", "x2", "user_message"),
            _row(6, "b1", "a1", "user_message"),
            _row(7, "b2", "b1", "assistant_message"),
            _row(8, "b3", "b2", "user_message"),
            _row(9, "b4", "b3", "assistant_message"),
            _row(10, "b5", "b4", "user_message"),
            _row(11, "b6", "b5", "assistant_message"),
        ]
        result = classify_branches(rows)
        assert result.status == "computed"
        assert [f.fork_id for f in result.forks] == ["fork-3"]
        assert set(result.branch_by_seq) == {3, 4, 5}

    def test_untyped_lineage_falls_back_to_size_alone(self) -> None:
        # Rule (e3) is opt-in on ``type`` being projected. A caller still
        # sending the old three-column shape must keep getting rewind
        # detection, not a silent "no forks found" on every session.
        rows = _chain(3)
        rows += _chain(4, start_seq=3, prefix="a", root_parent="u2")
        rows += _chain(20, start_seq=7, prefix="b", root_parent="u2")
        result = classify_branches(rows)
        assert [f.fork_id for f in result.forks] == ["fork-3"]
        assert set(result.branch_by_seq) == set(range(3, 7))

    def test_last_seq_never_abandoned_across_shapes(self) -> None:
        # "The last line of the file is live work" used to be a standalone
        # guard that rule (e) had already made unreachable: it compares
        # ``sub_max[child] < sub_min[survivor] <= max_seq``, so the final
        # seq cannot land in an abandoned subtree. The guard is gone; this
        # pins the INVARIANT over every shape in this module instead, so a
        # future weakening of rule (e) fails here rather than silently
        # losing the protection with a green suite.
        shapes: list[list[dict[str, Any]]] = [
            self._rewind_rows(),
            _chain(10),
            [_row(0, "root", None), _row(1, "a", "root"), _row(2, "b", "root")],
            _chain(3)
            + _chain(4, start_seq=3, prefix="a", root_parent="u2")
            + _chain(20, start_seq=7, prefix="b", root_parent="u2"),
        ]
        for rows in shapes:
            result = classify_branches(rows)
            max_seq = max(int(r["seq"]) for r in rows)
            assert max_seq not in result.branch_by_seq
            for fork in result.forks:
                assert fork.end_seq < max_seq


class TestForest:
    def test_unresolvable_parent_is_a_root_not_abandoned(self) -> None:
        # A compaction boundary: seq 5's parent uuid is not in the file.
        rows = _chain(5)
        rows += _chain(5, start_seq=5, prefix="c", root_parent="compacted-away")
        result = classify_branches(rows)
        assert result.status == "computed"
        assert result.forks == []
        assert result.branch_by_seq == {}

    def test_null_parent_mid_file_is_a_root(self) -> None:
        rows = _chain(4) + _chain(4, start_seq=4, prefix="c", root_parent=None)
        result = classify_branches(rows)
        assert result.branch_by_seq == {}


class TestMalformedLineage:
    def test_duplicate_uuid_first_occurrence_wins(self) -> None:
        rows = [
            _row(0, "root", None),
            _row(1, "dup", "root"),
            _row(2, "dup", "root"),
            _row(3, "leaf", "dup"),
        ]
        result = classify_branches(rows)
        # ``dup`` resolves to seq 1, so seq 3 hangs off seq 1, not seq 2.
        assert result.status == "computed"
        assert 3 not in result.branch_by_seq

    def test_cycle_terminates_and_stays_active(self) -> None:
        rows = [
            _row(0, "a", "b"),
            _row(1, "b", "a"),
        ]
        result = classify_branches(rows)
        assert result.status == "computed"
        assert result.branch_by_seq == {}

    def test_self_parent_is_a_root(self) -> None:
        rows = [_row(0, "a", "a"), _row(1, "b", "a")]
        result = classify_branches(rows)
        assert result.status == "computed"
        assert result.branch_by_seq == {}

    def test_rows_missing_seq_are_skipped(self) -> None:
        rows = [{"uuid": "a", "parent_uuid": None}, _row(1, "b", "a"), _row(2, "c", "b")]
        result = classify_branches(rows)  # type: ignore[arg-type]
        assert result.status == "computed"
        assert result.branch_by_seq == {}


class TestUnavailable:
    def test_no_uuid_rows_are_unavailable(self) -> None:
        # Codex / Grok sessions: no ``uuid`` anywhere.
        rows = [_row(i, None, None) for i in range(20)]
        result = classify_branches(rows)
        assert result.status == "unavailable"
        assert result.forks == []
        assert result.branch_by_seq == {}

    def test_blank_uuid_counts_as_missing(self) -> None:
        rows = [_row(0, "  ", None), _row(1, "", None)]
        assert classify_branches(rows).status == "unavailable"

    def test_single_uuid_row_is_unavailable(self) -> None:
        assert classify_branches([_row(0, "a", None)]).status == "unavailable"

    def test_empty_input_is_unavailable(self) -> None:
        assert classify_branches([]).status == "unavailable"

    def test_non_sequence_input_is_unavailable(self) -> None:
        assert classify_branches(object()).status == "unavailable"  # type: ignore[arg-type]
        assert classify_branches(None).status == "unavailable"  # type: ignore[arg-type]


class TestHonestyGuard:
    def test_more_than_half_abandoned_degrades(self) -> None:
        # Parent at seq 0; dead branch owns seqs 1-70, survivor 71-80.
        rows = [_row(0, "root", None)]
        rows += _chain(70, start_seq=1, prefix="a", root_parent="root")
        rows += _chain(10, start_seq=71, prefix="b", root_parent="root")
        result = classify_branches(rows)
        assert result.status == "degraded"
        assert result.forks == []
        assert result.branch_by_seq == {}
        assert result.fork_id_by_seq == {}

    def test_just_under_half_still_computes(self) -> None:
        # 40 abandoned out of 101 rows — under the 50% guard.
        rows = [_row(0, "root", None)]
        rows += _chain(40, start_seq=1, prefix="a", root_parent="root")
        rows += _chain(60, start_seq=41, prefix="b", root_parent="root")
        result = classify_branches(rows)
        assert result.status == "computed"
        assert len(result.branch_by_seq) == 40


class TestScale:
    def test_20k_chain_does_not_recurse(self) -> None:
        # A recursive post-order walk would blow the stack here.
        result = classify_branches(_chain(20_000))
        assert result.status == "computed"
        assert result.branch_by_seq == {}
        assert result.forks == []
