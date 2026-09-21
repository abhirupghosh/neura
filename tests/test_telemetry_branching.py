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

from datetime import UTC, datetime, timedelta
from time import time
from typing import Any

from neura.telemetry.branching import Fork, classify_branches


def _row(
    seq: int,
    uuid: str | None,
    parent: str | None,
    event_type: str | None = None,
    *,
    sidechain: Any = None,
    at: Any = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {"seq": seq, "uuid": uuid, "parent_uuid": parent}
    # ``type`` / ``is_sidechain`` / ``occurred_at`` are optional on the
    # wire, so the rows that do not care about rules (e3)/(e4)/(e5)
    # leave them off entirely — that is also the shape an older caller
    # would send.
    if event_type is not None:
        row["type"] = event_type
    if sidechain is not None:
        row["is_sidechain"] = sidechain
    if at is not None:
        row["occurred_at"] = _at(at)
    return row


def _at(minute: Any) -> Any:
    """Minute offset → a tz-aware ``datetime``, the shape asyncpg returns."""
    if not isinstance(minute, (int, float)):
        return minute
    return datetime(2026, 9, 21, 12, 0, tzinfo=UTC) + timedelta(minutes=minute)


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


class TestSurvivorIsVettedToo:
    """The *surviving* sibling has to look like a rewind target as well.

    Picking it by position alone — ``kids[-1]`` — let any late-appended
    sibling stand in as "the conversation that replaced this branch",
    which inverts the classification and buries real work behind "these
    events were undone by a rewind". Measured over 87 real local Claude
    transcripts, that was 37 of the 38 forks of >=20 events and 4,915
    events hidden; the 50% honesty guard never fired, because each
    individual case sits far under it.
    """

    def test_late_hook_chain_does_not_bury_the_conversation(self) -> None:
        # A completed conversational subtree off ``u2`` (seqs 3..102),
        # then a deferred hook chain parented on the SAME node and
        # flushed to the tail of the file (seqs 103..110).
        rows = [
            _row(0, "u0", None, "user_message"),
            _row(1, "u1", "u0", "assistant_message"),
            _row(2, "u2", "u1", "user_message"),
        ]
        for seq in range(3, 103):
            rows.append(
                _row(
                    seq,
                    f"c{seq}",
                    "u2" if seq == 3 else f"c{seq - 1}",
                    "tool_call" if seq % 2 else "assistant_message",
                )
            )
        for seq in range(103, 111):
            rows.append(_row(seq, f"h{seq}", "u2" if seq == 103 else f"h{seq - 1}", "hook_event"))
        # A second root, as a post-compaction segment, so the run is not
        # rescued by the honesty guard.
        for seq in range(111, 261):
            rows.append(
                _row(seq, f"p{seq}", None if seq == 111 else f"p{seq - 1}", "assistant_message")
            )

        result = classify_branches(rows)
        assert result.status == "computed"
        assert result.forks == []
        assert result.branch_by_seq == {}

    def test_late_tool_result_sibling_does_not_bury_the_conversation(self) -> None:
        # Parallel tool_use blocks leave late ``tool_result`` siblings on
        # the same assistant node. Two of them chain, so (e2) alone does
        # not clear the pair.
        rows = [
            _row(0, "u0", None, "user_message"),
            _row(1, "a0", "u0", "assistant_message"),
        ]
        for seq in range(2, 22):
            rows.append(
                _row(
                    seq,
                    f"c{seq}",
                    "a0" if seq == 2 else f"c{seq - 1}",
                    "user_message" if seq % 5 == 0 else "tool_call",
                )
            )
        rows += [
            _row(22, "t0", "a0", "tool_result"),
            _row(23, "t1", "t0", "tool_result"),
        ]
        # A second root keeps the run under the 50% honesty guard, so the
        # assertion below pins the survivor rule rather than the guard —
        # without it this test passes even on the broken classifier.
        for seq in range(24, 64):
            rows.append(
                _row(seq, f"p{seq}", None if seq == 24 else f"p{seq - 1}", "assistant_message")
            )
        result = classify_branches(rows)
        assert result.status == "computed"
        assert result.forks == []

    def test_branch_point_with_no_rewind_shaped_child_is_skipped(self) -> None:
        # Every child is plumbing: there is no surviving conversation to
        # have rewound *to*, so this is not a branch point at all.
        rows = [
            _row(0, "u0", None, "user_message"),
            _row(1, "a0", "u0", "assistant_message"),
            _row(2, "h0", "a0", "hook_event"),
            _row(3, "h1", "h0", "hook_event"),
            _row(4, "k0", "a0", "hook_event"),
            _row(5, "k1", "k0", "hook_event"),
        ]
        assert classify_branches(rows).forks == []


class TestTemporalDisjointness:
    """Rule (e5): a rewind is sequential in wall time, not just in file order.

    Claude flushes ``stop_hook_summary`` lines in a deferred chain at the
    tail of the JSONL, still parented on the mid-session message where
    the Stop hook ran — and the next real user turn threads off the end
    of that chain. So the chain's subtree is disjoint in file order from
    the conversation it shares a parent with, AND substantive, AND
    conversational: it clears (e)/(e2)/(e3)/(e4). What gives it away is
    that the two subtrees run *concurrently* in wall time, which a real
    rewind never does.
    """

    def _deferred_hook_shape(self, *, timestamps: bool) -> list[dict[str, Any]]:
        def at(minute: int) -> Any:
            return minute if timestamps else None

        # Branch point: seq 3, a user_message at t+3.
        rows = [
            _row(0, "u0", None, "user_message", at=at(0)),
            _row(1, "a0", "u0", "assistant_message", at=at(1)),
            _row(2, "u1", "a0", "user_message", at=at(2)),
            _row(3, "a1", "u1", "assistant_message", at=at(3)),
        ]
        # The live conversation: seqs 4..40, running t+6 onwards.
        for seq in range(4, 41):
            rows.append(
                _row(
                    seq,
                    f"c{seq}",
                    "a1" if seq == 4 else f"c{seq - 1}",
                    "assistant_message" if seq % 3 else "tool_call",
                    at=at(6 + seq),
                )
            )
        # The deferred hook chain: seqs 41..48, parented back on seq 3,
        # its FIRST stamp older than the conversation's first stamp and
        # the rest interleaving with it.
        for index, seq in enumerate(range(41, 49)):
            rows.append(
                _row(
                    seq,
                    f"h{seq}",
                    "a1" if seq == 41 else f"h{seq - 1}",
                    "hook_event",
                    at=at(3 if index == 0 else 10 + index * 5),
                )
            )
        # ...and the next real user turn threads off the end of it, which
        # is what makes the hook subtree "conversational".
        rows.append(_row(49, "u2", "h48", "user_message", at=at(60)))
        for seq in range(50, 81):
            rows.append(
                _row(
                    seq,
                    f"d{seq}",
                    "u2" if seq == 50 else f"d{seq - 1}",
                    "assistant_message",
                    at=at(60 + seq),
                )
            )
        return rows

    def test_concurrent_subtrees_are_not_a_rewind(self) -> None:
        result = classify_branches(self._deferred_hook_shape(timestamps=True))
        assert result.status == "computed"
        assert result.forks == []
        assert result.branch_by_seq == {}

    def test_survivor_is_chosen_by_wall_clock_not_file_position(self) -> None:
        # The hook chain is last in FILE order but started first. The
        # conversation must win the survivor slot, which then makes the
        # hook chain fail rule (e) as a candidate.
        rows = self._deferred_hook_shape(timestamps=True)
        result = classify_branches(rows)
        assert [f.fork_id for f in result.forks] == []

    def test_genuine_rewind_with_timestamps_is_still_caught(self) -> None:
        # Same shape as ``TestGenuineRewind``, with honest timestamps:
        # branch A runs t+10..t+45 and branch B only begins at t+50.
        rows = [
            _row(0, "u0", None, "user_message", at=0),
            _row(1, "a0", "u0", "assistant_message", at=1),
            _row(2, "u1", "a0", "user_message", at=2),
        ]
        for index, seq in enumerate(range(3, 23)):
            rows.append(
                _row(
                    seq,
                    f"a{seq}",
                    "u1" if seq == 3 else f"a{seq - 1}",
                    "user_message" if index == 0 else "assistant_message",
                    at=10 + index,
                )
            )
        for index, seq in enumerate(range(23, 73)):
            rows.append(
                _row(
                    seq,
                    f"b{seq}",
                    "u1" if seq == 23 else f"b{seq - 1}",
                    "user_message" if index == 0 else "assistant_message",
                    at=50 + index,
                )
            )
        result = classify_branches(rows)
        assert [f.fork_id for f in result.forks] == ["fork-3"]
        assert set(result.branch_by_seq) == set(range(3, 23))
        assert result.forks[0].rejoin_seq == 23

    def test_unparseable_timestamps_relax_the_rule(self) -> None:
        # Garbage in ``occurred_at`` must not crash or silently suppress
        # every fork — (e5) simply stops discriminating.
        rows = [
            _row(0, "u0", None, "user_message", at="not-a-timestamp"),
            _row(1, "a0", "u0", "assistant_message", at="not-a-timestamp"),
            _row(2, "u1", "a0", "user_message", at="not-a-timestamp"),
        ]
        for index, seq in enumerate(range(3, 13)):
            rows.append(
                _row(
                    seq,
                    f"a{seq}",
                    "u1" if seq == 3 else f"a{seq - 1}",
                    "user_message" if index == 0 else "assistant_message",
                    at="not-a-timestamp",
                )
            )
        for index, seq in enumerate(range(13, 43)):
            rows.append(
                _row(
                    seq,
                    f"b{seq}",
                    "u1" if seq == 13 else f"b{seq - 1}",
                    "user_message" if index == 0 else "assistant_message",
                    at="not-a-timestamp",
                )
            )
        result = classify_branches(rows)
        assert result.status == "computed"
        assert [f.fork_id for f in result.forks] == ["fork-3"]

    def test_naive_and_aware_timestamps_do_not_raise(self) -> None:
        # Totality contract: a session that mixes tz-aware and naive
        # stamps must classify, not raise.
        rows = [
            _row(0, "u0", None, "user_message", at=datetime(2026, 9, 21, 12, 0, tzinfo=UTC)),
            _row(1, "a0", "u0", "assistant_message", at=datetime(2026, 9, 21, 12, 1)),
            _row(2, "u1", "a0", "user_message", at="2026-09-21T12:02:00+00:00"),
            _row(3, "a1", "u1", "assistant_message", at=1_790_000_000),
        ]
        assert classify_branches(rows).status == "computed"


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
    def test_duplicate_uuid_resolves_to_nearest_preceding_copy(self) -> None:
        rows = [
            _row(0, "root", None),
            _row(1, "dup", "root"),
            _row(2, "dup", "root"),
            _row(3, "leaf", "dup"),
        ]
        result = classify_branches(rows)
        # ``dup`` resolves to seq 2 — the copy seq 3 was written after —
        # not to seq 1. Resolving to the FIRST copy re-parents the row
        # onto an ancestor it never threaded off, which manufactures a
        # branch point with two file-order-disjoint subtrees: exactly the
        # precondition rule (e) tests for.
        assert result.status == "computed"
        assert 3 not in result.branch_by_seq

    def test_reappended_block_does_not_manufacture_a_branch_point(self) -> None:
        # A resumed session re-appends lines it already shipped. Seen on
        # 6 of 87 real local transcripts; one carried 1,691 duplicated
        # uuids and buried 1,512 events behind the false branch point
        # this produces.
        rows = [
            _row(0, "u0", None, "user_message"),
            # ``dup`` is the uuid that gets re-appended further down.
            _row(1, "dup", "u0", "assistant_message"),
        ]
        # Block P: seqs 2..21, threaded off the FIRST copy of ``dup``.
        for index, seq in enumerate(range(2, 22)):
            rows.append(
                _row(
                    seq,
                    f"p{seq}",
                    "dup" if seq == 2 else f"p{seq - 1}",
                    "user_message" if index == 0 else "assistant_message",
                )
            )
        # The resume re-appends ``dup``...
        rows.append(_row(22, "dup", "p21", "assistant_message"))
        # ...and block Q threads off THAT copy, not the seq-1 one.
        for index, seq in enumerate(range(23, 53)):
            rows.append(
                _row(
                    seq,
                    f"q{seq}",
                    "dup" if seq == 23 else f"q{seq - 1}",
                    "user_message" if index == 0 else "assistant_message",
                )
            )
        result = classify_branches(rows)
        # Resolving ``dup`` to the first copy would put P and Q under one
        # parent (seq 1) with subtrees disjoint in file order — a branch
        # point that does not exist in the file — and bury all of P.
        assert result.status == "computed"
        assert result.forks == []
        assert result.branch_by_seq == {}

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


class TestClassificationVersion:
    """``version`` is the reader's staleness signal (Project 031, item A1).

    The reader accumulates event pages client-side, so a rewind landing
    on a live session mid-read leaves earlier pages stamped from the
    pre-rewind classification. ``version`` is what lets it notice: it
    must be stable when the answer is unchanged and move when it is not.
    """

    def _rewind_rows(self) -> list[dict[str, Any]]:
        rows = _chain(5)  # seqs 0..4, uuids u0..u4
        rows += _chain(36, start_seq=5, prefix="a", root_parent="u4")
        rows += _chain(60, start_seq=41, prefix="b", root_parent="u4")
        return rows

    def test_is_sixteen_lowercase_hex_chars(self) -> None:
        for rows in ([], _chain(10), self._rewind_rows()):
            version = classify_branches(rows).version
            assert len(version) == 16
            assert set(version) <= set("0123456789abcdef")

    def test_stable_across_two_calls_on_the_same_rows(self) -> None:
        rows = self._rewind_rows()
        assert classify_branches(rows).version == classify_branches(rows).version
        # ...and on an equal-but-distinct row list, so the digest is a
        # function of the classification and not of object identity.
        assert classify_branches(rows).version == classify_branches(self._rewind_rows()).version

    def test_changes_when_a_rewind_is_appended(self) -> None:
        # The straight chain, then the same chain with a rewind grafted
        # onto it — what a live session looks like before and after the
        # user hits Esc-Esc.
        before = _chain(41)
        assert classify_branches(before).status == "computed"
        assert classify_branches(before).branch_by_seq == {}

        after = self._rewind_rows()
        assert classify_branches(after).branch_by_seq != {}
        assert classify_branches(after).version != classify_branches(before).version

    def test_differs_between_computed_unavailable_and_degraded(self) -> None:
        computed = classify_branches(_chain(10))
        unavailable = classify_branches([])
        # >50% abandoned trips the honesty guard.
        degraded_rows = [_row(0, "root", None)]
        degraded_rows += _chain(70, start_seq=1, prefix="a", root_parent="root")
        degraded_rows += _chain(10, start_seq=71, prefix="b", root_parent="root")
        degraded = classify_branches(degraded_rows)

        assert (computed.status, unavailable.status, degraded.status) == (
            "computed",
            "unavailable",
            "degraded",
        )
        # All three carry an empty classification, so only ``status``
        # separates them — the digest must fold it in.
        assert computed.branch_by_seq == unavailable.branch_by_seq == degraded.branch_by_seq == {}
        assert len({computed.version, unavailable.version, degraded.version}) == 3


class TestClassifiedAt:
    """``classified_at`` orders two classifications; ``version`` cannot.

    The reader holds a per-page classification and a whole-session one at
    the same time, and either can be the stale one — the map's poll can
    see a rewind before a frozen events page does, and two processes
    with independent 30s caches can serve the two routes different
    answers. A digest says only that they differ, so without a wall-clock
    stamp the reader cannot tell "newer" from "superseded", and puts the
    older shape back over the newer stamps.
    """

    def test_every_status_carries_a_wall_clock_stamp(self) -> None:
        before = time()
        results = [
            classify_branches(_chain(10)),  # computed
            classify_branches([]),  # unavailable
        ]
        after = time()
        for result in results:
            assert before <= result.classified_at <= after

    def test_degraded_carries_one_too(self) -> None:
        # The degrade path returns an EMPTY classification, so it is both
        # the one most easily built without a stamp and the one a reader
        # most needs to order — it is what a failed walk would otherwise
        # overwrite good stamps with.
        rows = [_row(0, "root", None)]
        rows += _chain(70, start_seq=1, prefix="a", root_parent="root")
        rows += _chain(10, start_seq=71, prefix="b", root_parent="root")
        result = classify_branches(rows)
        assert result.status == "degraded"
        assert result.classified_at > 0

    def test_is_not_folded_into_the_version_digest(self) -> None:
        # Two walks over the same rows a moment apart are the SAME
        # answer. If the clock leaked into the digest every re-walk would
        # look like a reclassification, and the reader would re-stamp —
        # and drop its keyboard cursor — on every poll tick.
        rows = _chain(41)
        first = classify_branches(rows)
        second = classify_branches(rows)
        assert first.version == second.version
        assert second.classified_at >= first.classified_at
