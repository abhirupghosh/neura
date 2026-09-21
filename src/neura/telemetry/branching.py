"""Rewind / abandoned-branch classification over a raw event stream (Project 031).

A Claude Code JSONL transcript is not a list — it is a **DAG threaded by
``parentUuid``**. When a user rewinds (Esc-Esc) or edits an earlier
message, Claude forks: the abandoned branch stays in the file and the
telemetry daemon ships every line of it. The reader renders
``telemetry_events`` in ``seq ASC`` order, so without this module the
rewound work reads as if it actually happened — *phantom work*.

This module is the classifier. Contract, mirroring
:mod:`neura.telemetry.session_shape`:

* **Pure.** No DB I/O, no network. Rows in → classification out. Same
  input, same output. The only side effect is one ``logger.warning`` on
  the honesty guard below.
* **Sync.** Called from the read path while it builds an event page.
  Cost is O(n) in rows with small constants.
* **Total.** Never raises on malformed input. Garbage in → ``status =
  "unavailable"`` and an empty classification (everything active). The
  caller still wraps it per ADR-0023 Decision 3, but a classifier bug
  must not be able to 5xx an event list.

Two traps this implementation exists to avoid — both observed against
25 real local transcripts, not theorised:

1. **"The active branch is the ancestor chain of the last line" is
   WRONG.** Compaction resets ``parentUuid`` to null mid-file, so a
   transcript is a *forest*, not a tree. That rule prunes 50-98% of
   genuine work in most real files.
2. **A node with more than one child is NOT a fork.** Claude interleaves
   parallel tool calls: an ``assistant`` tool_use and a ``user``
   tool_result can share a parent and their subtrees then *interleave*
   in file order. A real rewind looks different — the abandoned branch
   closes out completely *before* the surviving branch begins.

Rule (e) in :func:`classify_branches` is the first half of the
discrimination: a sibling is abandoned only when
``subtree_max_seq(sibling) < subtree_min_seq(survivor)``, i.e. the two
subtrees do not overlap in file order at all.

Disjointness alone is **not sufficient**, which is trap 3:

3. **Most disjoint siblings are side-lines, not rewinds.** A
   ``PreToolUse`` ``hook_event``, an ``api_error`` ``system_message``,
   an ``interruption``, a ``tool_result`` parented on the assistant
   instead of chained off its predecessor, and a whole Task-tool
   ``isSidechain`` subagent transcript all hang off the same parent as
   the line that continues the conversation and all close out before it
   begins. Rule (e) fires on every one of them. Rules (e2)/(e3)/(e4)
   below are the positive rewind signal that tells them apart: a real
   rewind is *substantive* (more than one node), *conversational* (it
   takes user/assistant turns with it) and *not a sidechain*.

That asymmetry is deliberate. Showing a little phantom work is a much
cheaper failure than hiding real work behind "these events were undone
by a rewind" — and the :data:`MAX_ABANDONED_FRACTION` honesty guard
cannot catch the latter, because scattered one-event false forks are a
tiny fraction of any session.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import structlog

logger = structlog.get_logger(__name__)

# Honesty guard. If the classifier wants to call more than this fraction
# of a session dead, we are almost certainly mis-reading the lineage
# (unknown tool variant, truncated upload, a threading scheme we have
# not seen). Showing a user half their session as "abandoned" is a far
# worse failure than showing them a little phantom work, so we discard
# the result and say so via ``status="degraded"``.
MAX_ABANDONED_FRACTION = 0.5

# Below this many uuid-carrying rows there is no lineage to speak of.
# Codex and Grok sessions carry no ``uuid`` at all — they must come back
# fully active, never "we found no forks" dressed up as a real answer.
MIN_LINEAGE_ROWS = 2

# (e2) A genuine rewind drops at least the turn the user replaced and
# the response to it, so an abandoned subtree of ONE node is a
# side-line, not a rewind. This is the cheap half of trap 3: it needs
# no payload projection and it alone clears the single-leaf false
# positives (hook_event, api_error, interruption, a tool_result
# parented on the assistant).
MIN_ABANDONED_SUBTREE = 2

# (e3) ...and content is the expensive half: a rewind always takes
# conversation with it. A subtree of nothing but hooks and tool
# plumbing is a side-line however many nodes it runs to. Applied only
# when the rows actually carry ``type``; lineage without it falls back
# to size alone rather than silently classifying nothing.
CONVERSATIONAL_TYPES = frozenset({"user_message", "assistant_message"})


@dataclass(frozen=True)
class Fork:
    """One abandoned subtree — a branch the session walked away from.

    ``start_seq`` / ``end_seq`` bound the abandoned subtree in file
    order and ``event_count`` is its node count, so the reader can label
    a fork it has not fully paged in. ``rejoin_seq`` is the seq of the
    sibling that superseded this branch — where the surviving
    conversation picks back up.
    """

    fork_id: str
    start_seq: int
    end_seq: int
    event_count: int
    rejoin_seq: int


@dataclass
class BranchClassification:
    """Result of :func:`classify_branches`.

    ``branch_by_seq`` and ``fork_id_by_seq`` are **sparse**: they carry
    entries only for abandoned seqs. Callers read them with
    ``branch_by_seq.get(seq, "active")`` — active is the default and the
    safe answer, so a seq missing from the map is never mislabelled.
    Sparse also keeps the maps small on 20k-event sessions.

    ``status`` is one of:

    * ``"computed"`` — lineage was present and the walk succeeded.
    * ``"unavailable"`` — no usable lineage (no ``uuid`` on the rows, or
      malformed input). Everything is active.
    * ``"degraded"`` — the walk ran but tripped the honesty guard. The
      result was discarded; everything is active.
    """

    branch_by_seq: dict[int, str] = field(default_factory=dict)
    fork_id_by_seq: dict[int, str] = field(default_factory=dict)
    forks: list[Fork] = field(default_factory=list)
    status: str = "unavailable"


def _empty(status: str) -> BranchClassification:
    return BranchClassification(status=status)


def _text(value: Any) -> str | None:
    """Non-empty stripped string, or ``None``. Tolerates non-str input."""
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _flag(value: Any) -> bool:
    """Truthiness of a boolean that may have come back as JSON text.

    ``payload->>'isSidechain'`` projects to the *string* ``"true"``, so a
    bare ``bool()`` would read every non-sidechain row (``"false"``) as
    sidechain. Anything unrecognised is ``False`` — the permissive
    answer, which leaves the subtree eligible for the remaining guards
    rather than silently exempting it.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return False


def classify_branches(rows: Sequence[Mapping[str, Any]]) -> BranchClassification:
    """Classify a session's events into active / abandoned branches.

    ``rows`` are ``{seq, uuid, parent_uuid, type, is_sidechain}``
    mappings in ``seq ASC`` order (what
    ``TelemetryEventRepository.list_lineage_for_session`` returns).
    ``type`` and ``is_sidechain`` are OPTIONAL: they sharpen rules
    (e3)/(e4) and their absence only relaxes those guards, so a caller
    projecting the older three-column shape still gets a usable — just
    less discriminating — answer. Returns a :class:`BranchClassification`;
    see its docstring for the sparse-map and status contract.
    """
    # Defensive: the read path may hand us a mock, ``None``, or a
    # cursor object. Anything that is not a concrete sequence of
    # mappings is "no lineage", not an exception.
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        return _empty("unavailable")

    # (a) Collect (seq, uuid, parent_uuid) triples, skipping unusable
    # rows. ``type`` / ``is_sidechain`` ride along in side maps because
    # they are optional and only rules (e3)/(e4) read them.
    parsed: list[tuple[int, str | None, str | None]] = []
    type_by_seq: dict[int, str] = {}
    sidechain_seqs: set[int] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        try:
            seq = int(row["seq"])
        except (KeyError, TypeError, ValueError):
            continue
        parsed.append((seq, _text(row.get("uuid")), _text(row.get("parent_uuid"))))
        if (event_type := _text(row.get("type"))) is not None:
            type_by_seq[seq] = event_type
        if _flag(row.get("is_sidechain")):
            sidechain_seqs.add(seq)

    if sum(1 for _seq, uid, _p in parsed if uid) < MIN_LINEAGE_ROWS:
        return _empty("unavailable")

    # (b) uuid → seq, FIRST occurrence wins. A resumed session re-appends
    # lines it already shipped, so the same uuid can appear twice; the
    # earliest copy is the one the rest of the file threads off.
    by_uuid: dict[str, int] = {}
    for seq, uid, _parent in parsed:
        if uid is not None and uid not in by_uuid:
            by_uuid[uid] = seq

    # (c) children keyed by the PARENT'S seq. A parent_uuid we cannot
    # resolve (compaction boundary, an ancestor from before a resume)
    # makes the row a root — never abandoned. Self-parents are dropped
    # for the same reason.
    all_seqs = sorted({seq for seq, _u, _p in parsed})
    children: dict[int, list[int]] = {}
    for seq, _uid, parent_uuid in parsed:
        if parent_uuid is None:
            continue
        parent_seq = by_uuid.get(parent_uuid)
        if parent_seq is None or parent_seq == seq:
            continue
        children.setdefault(parent_seq, []).append(seq)
    for kids in children.values():
        kids.sort()

    # Everything below works off the SPANNING FOREST the DFS descended,
    # not the raw child map: duplicate uuids can make the graph cyclic,
    # and folding a back-edge would double-count a subtree or drag an
    # unrelated ancestor into an "abandoned" set.
    sub_min, sub_max, sub_size, children = _subtree_stats(all_seqs, children)

    # (e) Fork detection. Walk branch points in ascending seq so the
    # OUTERMOST fork wins (f): once a subtree is abandoned we skip every
    # branch point inside it, so nested rewinds do not get their own
    # Fork entry or overwrite the outer fork_id.
    # Rule (e3) only discriminates when the caller actually projected
    # ``type``. On the older three-column lineage shape every subtree
    # would fail "contains a conversational node" and the classifier
    # would report zero forks on a session full of real rewinds — a
    # silent false negative is worse than a relaxed guard.
    types_known = bool(type_by_seq)
    branch_by_seq: dict[int, str] = {}
    fork_id_by_seq: dict[int, str] = {}
    forks: list[Fork] = []

    for parent_seq in sorted(children):
        kids = children[parent_seq]
        if len(kids) < 2:
            continue
        if parent_seq in branch_by_seq:
            # Inside an already-abandoned subtree — (f).
            continue
        last = kids[-1]
        survivor_start = sub_min[last]
        for child in kids[:-1]:
            # (e) Necessary condition: this branch closed out entirely
            # before the surviving branch began. Interleaved parallel
            # tool calls overlap here and are correctly left active.
            if sub_max[child] >= survivor_start:
                continue
            # (e2) ...but not sufficient. A one-node sibling is a
            # side-line (hook, api_error, interruption, a tool_result
            # parented on the assistant), never a rewind.
            if sub_size[child] < MIN_ABANDONED_SUBTREE:
                continue
            # (e4) A Task-tool subagent transcript is threaded as an
            # ``isSidechain`` subtree that completes BEFORE the
            # tool_result which resumes the main thread, so it satisfies
            # (e), (e2) and (e3). It is the single largest block of real
            # work this classifier could wrongly bury.
            if child in sidechain_seqs:
                continue
            members = _descendants(child, children)
            # (e3) A rewind takes conversation with it. Pure plumbing
            # subtrees are side-lines at any size.
            if types_known and not any(
                type_by_seq.get(member) in CONVERSATIONAL_TYPES for member in members
            ):
                continue
            fork_id = f"fork-{child}"
            for member in members:
                branch_by_seq[member] = "abandoned"
                fork_id_by_seq[member] = fork_id
            forks.append(
                Fork(
                    fork_id=fork_id,
                    start_seq=sub_min[child],
                    end_seq=sub_max[child],
                    event_count=sub_size[child],
                    rejoin_seq=last,
                )
            )

    # No separate "the last line of the file is live work" guard: rule
    # (e) already implies it. ``sub_max[child] < survivor_start =
    # sub_min[last] <= last <= all_seqs[-1]``, so the final seq can
    # never land inside an abandoned subtree. The guard that used to sit
    # here was unreachable; ``TestGenuineRewind.test_last_seq_never_
    # abandoned_across_shapes`` pins the invariant instead of the
    # dead branch.

    # (h) Honesty guard.
    if branch_by_seq and len(branch_by_seq) > MAX_ABANDONED_FRACTION * len(all_seqs):
        logger.warning(
            "telemetry.branching.degraded",
            rows=len(all_seqs),
            abandoned=len(branch_by_seq),
            forks=len(forks),
        )
        return _empty("degraded")

    forks.sort(key=lambda f: f.start_seq)
    return BranchClassification(
        branch_by_seq=branch_by_seq,
        fork_id_by_seq=fork_id_by_seq,
        forks=forks,
        status="computed",
    )


def _subtree_stats(
    all_seqs: list[int],
    children: dict[int, list[int]],
) -> tuple[dict[int, int], dict[int, int], dict[int, int], dict[int, list[int]]]:
    """``(min_seq, max_seq, size)`` per node plus the spanning forest.

    Computed ITERATIVELY.

    Real chains run thousands of nodes deep and duplicate uuids can
    introduce self-references or cycles, so this is an explicit-stack
    DFS with a global ``visited`` set rather than recursion. Any node
    not reachable from a root (i.e. stuck in a cycle) is picked up as
    its own root on a later pass, and ``visited`` makes the walk
    terminate.
    """
    sub_min: dict[int, int] = {}
    sub_max: dict[int, int] = {}
    sub_size: dict[int, int] = {}
    visited: set[int] = set()
    # The edges the DFS actually descended. Duplicate uuids can make the
    # graph cyclic, so we aggregate over this spanning forest rather than
    # over ``children`` — a back-edge folded in would either KeyError or
    # double-count.
    tree_children: dict[int, list[int]] = {}

    for root in all_seqs:
        if root in visited:
            continue
        # Preorder DFS: a parent is always appended before its children,
        # so the reverse of this list is a valid post-order.
        order: list[int] = []
        stack = [root]
        visited.add(root)
        while stack:
            node = stack.pop()
            order.append(node)
            for child in children.get(node, ()):
                if child not in visited:
                    visited.add(child)
                    tree_children.setdefault(node, []).append(child)
                    stack.append(child)
        for node in reversed(order):
            lo = hi = node
            size = 1
            for child in tree_children.get(node, ()):
                lo = min(lo, sub_min[child])
                hi = max(hi, sub_max[child])
                size += sub_size[child]
            sub_min[node], sub_max[node], sub_size[node] = lo, hi, size

    for kids in tree_children.values():
        kids.sort()
    return sub_min, sub_max, sub_size, tree_children


def _descendants(root: int, children: dict[int, list[int]]) -> set[int]:
    """Every node in ``root``'s subtree, including ``root``. Iterative."""
    out: set[int] = {root}
    stack = [root]
    while stack:
        node = stack.pop()
        for child in children.get(node, ()):
            if child not in out:
                out.add(child)
                stack.append(child)
    return out
