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

4. **The side-line can be the LAST sibling, not just an earlier one.**
   Claude flushes ``stop_hook_summary`` hook lines in a deferred chain
   at the tail of the file, still parented on the mid-session message
   where the Stop hook ran, and parallel ``tool_use`` blocks leave late
   ``tool_result`` siblings. So the highest-seq child of a branch point
   is very often plumbing, and taking it as "the survivor" on position
   alone inverts the classification: the real conversation becomes the
   abandoned branch. Rules (e2)/(e3)/(e4) are therefore applied
   **symmetrically** — the survivor has to clear the same bar as the
   abandoned candidates (:func:`is_rewind_shaped`), and a branch point
   with no rewind-shaped child is not a rewind at all.

That asymmetry is deliberate. Showing a little phantom work is a much
cheaper failure than hiding real work behind "these events were undone
by a rewind" — and the :data:`MAX_ABANDONED_FRACTION` honesty guard
cannot catch the latter, because scattered one-event false forks are a
tiny fraction of any session.
"""

from __future__ import annotations

import hashlib
from bisect import bisect_left
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from time import time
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

    ``version`` is a 16-hex-char digest over ``status`` plus the whole
    classification. The reader accumulates event pages client-side and
    stamps each page with the classification live at the time it was
    fetched, so a rewind landing on a *live* session mid-read leaves the
    already-fetched pages carrying pre-rewind stamps. ``version`` is how
    the reader notices: it changes iff the answer changed, so a page
    whose ``branch_version`` no longer matches the current one can be
    re-stamped from ``GET /sessions/{id}/branches`` instead of forcing a
    full reload. It is emitted for EVERY status, so a session flipping
    ``unavailable`` → ``computed`` also changes version.

    ``classified_at`` is the wall-clock epoch second this walk ran, and
    it is what ORDERS two classifications a reader is holding at once.
    ``version`` says only *whether* they differ, never which is newer —
    and both directions of mismatch occur. The reader's whole-session
    map can be ahead of a frozen events page (its poll saw the rewind
    first), and it can be behind one (the two requests were served by
    processes whose 30s classification caches disagree). Told apart by
    version alone, that second case lets the map put a superseded shape
    back over stamps the page had right. Wall clock rather than
    ``monotonic`` precisely because the two values being compared can
    come from different processes.
    """

    branch_by_seq: dict[int, str] = field(default_factory=dict)
    fork_id_by_seq: dict[int, str] = field(default_factory=dict)
    forks: list[Fork] = field(default_factory=list)
    status: str = "unavailable"
    version: str = ""
    classified_at: float = 0.0


def _version(
    status: str,
    branch_by_seq: Mapping[int, str],
    fork_id_by_seq: Mapping[int, str],
    forks: Iterable[Fork],
) -> str:
    """Deterministic 16-hex digest of a classification.

    Canonical by construction — both halves are sorted — so two runs
    over the same rows hash identically regardless of dict insertion
    order. Total, like everything else in this module: it only touches
    ints and strs this module built itself, so it cannot raise and turn
    a classifier result into a 5xx.
    """
    seqs = sorted(set(branch_by_seq) | set(fork_id_by_seq))
    per_seq = ";".join(
        f"{seq}:{branch_by_seq.get(seq, 'active')}:{fork_id_by_seq.get(seq, '')}" for seq in seqs
    )
    per_fork = ";".join(
        f"{f.fork_id}:{f.start_seq}:{f.end_seq}:{f.event_count}:{f.rejoin_seq}"
        for f in sorted(forks, key=lambda f: (f.start_seq, f.fork_id))
    )
    return hashlib.sha256(f"{status}|{per_seq}|{per_fork}".encode()).hexdigest()[:16]


def _empty(status: str) -> BranchClassification:
    return BranchClassification(
        status=status,
        version=_version(status, {}, {}, ()),
        classified_at=time(),
    )


def _text(value: Any) -> str | None:
    """Non-empty stripped string, or ``None``. Tolerates non-str input."""
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _moment(value: Any) -> float | None:
    """``occurred_at`` as a comparable epoch float, or ``None``.

    Returned as a float rather than a ``datetime`` so rule (e5) can
    never raise on a session that mixes tz-aware and naive rows — the
    classifier's totality contract outranks the fidelity we would gain
    from keeping the original objects.
    """
    if isinstance(value, datetime):
        try:
            return value.timestamp()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.strip()).timestamp()
        except (TypeError, ValueError, OverflowError, OSError):
            return None
    return None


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
    time_by_seq: dict[int, float] = {}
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
        if (moment := _moment(row.get("occurred_at"))) is not None:
            time_by_seq[seq] = moment

    if sum(1 for _seq, uid, _p in parsed if uid) < MIN_LINEAGE_ROWS:
        return _empty("unavailable")

    # (b) uuid → EVERY seq that carries it, ascending. A resumed session
    # re-appends lines it already shipped, so the same uuid legitimately
    # appears more than once — observed on 6 of 87 real local transcripts,
    # one of them with 1,691 duplicated uuids.
    #
    # Resolving such a parent_uuid to the FIRST copy (what this used to do)
    # re-parents every row threaded off the *re-appended* copy onto the
    # original thousands of seqs earlier. That manufactures a branch point
    # that does not exist in the file, and hands it two subtrees that are
    # disjoint in file order — precisely the precondition rule (e) tests
    # for. So resolve to the nearest PRECEDING occurrence instead: the copy
    # the child was actually written after.
    seqs_by_uuid: dict[str, list[int]] = {}
    for seq, uid, _parent in parsed:
        if uid is not None:
            seqs_by_uuid.setdefault(uid, []).append(seq)
    for occurrences in seqs_by_uuid.values():
        occurrences.sort()

    def _resolve_parent(parent_uuid: str, child_seq: int) -> int | None:
        """Nearest occurrence of ``parent_uuid`` strictly before ``child_seq``."""
        occurrences = seqs_by_uuid.get(parent_uuid)
        if not occurrences:
            return None
        index = bisect_left(occurrences, child_seq)
        if index == 0:
            # Every copy of this uuid sits at or after the child. A parent
            # written after its own child is not lineage we can trust, so
            # the row becomes a root — the same conservative answer an
            # unresolvable parent_uuid already gets.
            return None
        return occurrences[index - 1]

    # (c) children keyed by the PARENT'S seq. A parent_uuid we cannot
    # resolve (compaction boundary, an ancestor from before a resume)
    # makes the row a root — never abandoned. Self-parents are dropped
    # for the same reason.
    all_seqs = sorted({seq for seq, _u, _p in parsed})
    children: dict[int, list[int]] = {}
    for seq, _uid, parent_uuid in parsed:
        if parent_uuid is None:
            continue
        parent_seq = _resolve_parent(parent_uuid, seq)
        if parent_seq is None or parent_seq == seq:
            continue
        children.setdefault(parent_seq, []).append(seq)
    for kids in children.values():
        kids.sort()

    # Everything below works off the SPANNING FOREST the DFS descended,
    # not the raw child map: duplicate uuids can make the graph cyclic,
    # and folding a back-edge would double-count a subtree or drag an
    # unrelated ancestor into an "abandoned" set.
    stats = _subtree_stats(all_seqs, children, type_by_seq, time_by_seq)
    sub_min, sub_max, sub_size, children = (
        stats.min_seq,
        stats.max_seq,
        stats.size,
        stats.tree_children,
    )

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

    members_cache: dict[int, set[int]] = {}

    def members_of(node: int) -> set[int]:
        cached = members_cache.get(node)
        if cached is None:
            cached = _descendants(node, children)
            members_cache[node] = cached
        return cached

    def is_rewind_shaped(node: int) -> bool:
        """Does ``node``'s subtree look like a real conversational branch?

        This is rules (e2) + (e3) + (e4) as one predicate, and it is
        applied SYMMETRICALLY — to the survivor as well as to the
        abandoned candidates. That symmetry is the whole point:

        * (e2) a one-node subtree is a side-line, not a branch;
        * (e4) an ``isSidechain`` subtree is a Task-tool subagent
          transcript, not the main thread;
        * (e3) a subtree of nothing but hooks and tool plumbing is a
          side-line at any size.

        Applying these to the abandoned candidate only (what this used
        to do) let a single late-appended, non-conversational sibling
        stand in as "the surviving conversation". Claude Code emits
        exactly that, routinely: ``stop_hook_summary`` hook lines are
        flushed in a deferred chain at the tail of the JSONL while still
        carrying a ``parentUuid`` pointing back at a mid-session message,
        and parallel ``tool_use`` blocks leave late ``tool_result``
        siblings on the same assistant node. Measured over 87 real local
        transcripts, 37 of the 38 forks of >=20 events had a
        ``hook_event`` or ``tool_result`` "survivor" — i.e. essentially
        every large fork found was this artifact rather than a rewind,
        burying 4,915 events of genuine work behind "these events were
        undone by a rewind". The honesty guard never fired, because each
        individual case sits well under 50%.
        """
        if sub_size[node] < MIN_ABANDONED_SUBTREE:
            return False
        if node in sidechain_seqs:
            return False
        return not (types_known and not stats.has_conv.get(node, False))

    def temporally_disjoint(abandoned: int, survivor: int) -> bool:
        """Did ``abandoned`` finish before ``survivor`` started, in wall time?

        Rule (e5), and the sharpest signal in this module. Rule (e)
        already demands the two subtrees be disjoint in FILE order, but
        Claude's deferred hook chain satisfies that trivially: the whole
        chain is flushed to the tail of the JSONL, so it starts at a
        higher seq than everything it "replaces" while its timestamps
        run *concurrently* with them — and the conversation resumes off
        the end of the chain, so the chain's subtree is substantive and
        conversational and clears (e2)/(e3)/(e4) as well.

        Wall time is what tells them apart. A genuine rewind is
        sequential by construction: the user watched branch A finish,
        hit Esc-Esc, and only then did branch B begin. An artifact of
        write-ordering interleaves. Measured over 87 real local
        transcripts, 192 of the 200 detected forks had a survivor that
        *started before the branch it supposedly replaced* — impossible
        for a rewind, and exactly the set this rule removes.

        Unknown timestamps relax the rule rather than blocking
        classification, mirroring (e3): a caller projecting the older
        lineage shape gets the pre-(e5) answer, not silence.
        """
        finished = stats.tmax.get(abandoned)
        started = stats.tmin.get(survivor)
        if finished is None or started is None:
            return True
        return started >= finished

    for parent_seq in sorted(children):
        kids = children[parent_seq]
        if len(kids) < 2:
            continue
        if parent_seq in branch_by_seq:
            # Inside an already-abandoned subtree — (f).
            continue
        # The survivor is the rewind-shaped child the session went to
        # LAST — not simply the last child in file order. Two changes
        # from position-alone:
        #
        # * it has to be rewind-shaped at all, so a hook/tool_result
        #   side-line can no longer stand in as "the surviving
        #   conversation" and invert the classification; and
        # * "last" is measured in wall time (latest subtree start),
        #   falling back to file order when timestamps are absent. A
        #   deferred hook chain sorts to the *tail of the file* while
        #   having begun *early*, so seq order picks it and time order
        #   does not — and a genuine rewind that happens to share its
        #   branch point with such a chain is still classified.
        #
        # A branch point whose every child is a side-line has no
        # surviving conversation to rewind *to*: not a rewind, skipped.
        survivor: int | None = None
        survivor_key: tuple[float, int] | None = None
        for candidate in kids:
            if not is_rewind_shaped(candidate):
                continue
            key = (stats.tmin.get(candidate, float("-inf")), candidate)
            if survivor_key is None or key > survivor_key:
                survivor, survivor_key = candidate, key
        if survivor is None:
            continue
        survivor_start = sub_min[survivor]
        for child in kids:
            if child == survivor:
                continue
            # (e) Necessary condition: this branch closed out entirely
            # before the surviving branch began. Interleaved parallel
            # tool calls overlap here and are correctly left active.
            # Siblings *after* the survivor fail this automatically:
            # ``sub_max[child] >= child > survivor >= survivor_start``.
            if sub_max[child] >= survivor_start:
                continue
            # (e2)/(e3)/(e4) — not sufficient on their own, and now the
            # same bar the survivor above had to clear.
            if not is_rewind_shaped(child):
                continue
            # (e5) Disjoint in wall time too, not just in file order.
            if not temporally_disjoint(child, survivor):
                continue
            members = members_of(child)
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
                    rejoin_seq=survivor,
                )
            )

    # No separate "the last line of the file is live work" guard: rule
    # (e) already implies it. ``sub_max[child] < survivor_start =
    # sub_min[survivor] <= survivor <= all_seqs[-1]``, so the final seq can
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
        version=_version("computed", branch_by_seq, fork_id_by_seq, forks),
        classified_at=time(),
    )


@dataclass
class _Stats:
    """Per-node subtree aggregates plus the spanning forest they came from.

    Every field is keyed by node seq. ``tmin``/``tmax`` are absent for a
    subtree whose rows carried no usable ``occurred_at``, and ``has_conv``
    is a subtree-contains-a-conversational-turn flag. Both are folded
    into the single post-order pass below rather than recomputed per
    branch point: the old shape re-walked a subtree with
    ``_descendants`` for every candidate, which is O(nodes x branch
    points) on a 25k-row session.
    """

    min_seq: dict[int, int]
    max_seq: dict[int, int]
    size: dict[int, int]
    tmin: dict[int, float]
    tmax: dict[int, float]
    has_conv: dict[int, bool]
    tree_children: dict[int, list[int]]


def _subtree_stats(
    all_seqs: list[int],
    children: dict[int, list[int]],
    type_by_seq: dict[int, str],
    time_by_seq: dict[int, float],
) -> _Stats:
    """Subtree aggregates per node plus the spanning forest.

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
    sub_tmin: dict[int, float] = {}
    sub_tmax: dict[int, float] = {}
    sub_conv: dict[int, bool] = {}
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
            conv = type_by_seq.get(node) in CONVERSATIONAL_TYPES
            own = time_by_seq.get(node)
            tlo = thi = own
            for child in tree_children.get(node, ()):
                lo = min(lo, sub_min[child])
                hi = max(hi, sub_max[child])
                size += sub_size[child]
                conv = conv or sub_conv[child]
                if (child_lo := sub_tmin.get(child)) is not None:
                    tlo = child_lo if tlo is None else min(tlo, child_lo)
                if (child_hi := sub_tmax.get(child)) is not None:
                    thi = child_hi if thi is None else max(thi, child_hi)
            sub_min[node], sub_max[node], sub_size[node] = lo, hi, size
            sub_conv[node] = conv
            if tlo is not None:
                sub_tmin[node] = tlo
            if thi is not None:
                sub_tmax[node] = thi

    for kids in tree_children.values():
        kids.sort()
    return _Stats(
        min_seq=sub_min,
        max_seq=sub_max,
        size=sub_size,
        tmin=sub_tmin,
        tmax=sub_tmax,
        has_conv=sub_conv,
        tree_children=tree_children,
    )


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
