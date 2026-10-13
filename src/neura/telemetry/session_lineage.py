"""Where a session sits in its spawn tree, for the transcript lists.

The transcripts pages list the sessions people started. Anything another
agent (or a program) launched belongs to the page of the session that
launched it, reached through ``GET /sessions/{id}/tree``:

* **Folded**: the session's *lineage parent* (below) is a captured session.
  It is never a row of a rolled-up list; its root's row stands for it, and a
  facet that matches it matches its root.
* **Orphan**: a session something launched whose launcher is not on record,
  so no parent page can host it: one naming a lineage parent that was never
  uploaded, a child kind (subagent, workflow agent, workflow run) or a Codex
  agent ``source`` naming no parent at all, or a session a program started
  (``codex exec``, Codex launched by Claude Code). Orphans are listed apart,
  each marked with :func:`orphan_reason`.
* **Root**: everything else, a session a person started.

**Lineage parent.** ``parent_external_id`` read from a vendor's own parent
field (Codex ``parent_thread_id`` / ``thread_spawn``, Claude ``isSidechain`` /
``parentAgentId``, a sidecar's ``parent_session_id``). A ``<source_thread_id>``
read from free text and a Codex user fork (``forked_from_id``) are stored but
are not lineage (``parent_via`` in
:data:`neura.telemetry.chat_network.TEXT_PARENT_VIAS`): a person who quotes a
thread id, or forks a conversation, is still a person. A ``NULL``
``parent_via`` (stored by an older release, not yet recovered by
:func:`fill_parent_via_sql`) reads as lineage.

**Materialized root.** ``telemetry_sessions.lineage_root_id`` (telemetry
migration 031) is the id of the row a rolled-up list shows for the session,
a function of the session's own chain of lineage parents, walked at most
:data:`MAX_WALK_DEPTH` hops: the top it reaches; for a cycle, the cycle's
least member id, so a cycle is one orphan rather than nothing; and when a
captured parent is still above after the last hop, the session itself (it
lists as an orphan rather than vanishing under a chain nobody can open).
Ingest refreshes it for every uploaded session, and for the descendants of
one whose root changed (:func:`reroot_sql`, :func:`descendants_sql`); the
hourly sweep (``neura.queue.jobs.lineage_roots``) walks the whole table by
id range and repairs the rest, including every row an older release stored.
A row with no root yet falls back to a live parent probe. Reads never walk.

The SQL builders here take *trusted* table aliases (module-internal column
references), never caller input, and emit no ``%`` other than the
placeholders they document, so they compose with the ``%s`` driver.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from neura.telemetry.chat_network import TEXT_PARENT_VIAS, is_lineage_via
from neura.telemetry.prompt_classifier import AUTOMATED_ORIGINATORS

#: Session kinds something always launches. Same set as
#: :data:`neura.telemetry.session_text.CHILD_KINDS` (a test pins the two).
LAUNCHED_KINDS: tuple[str, ...] = ("spawned_subagent", "workflow_agent", "workflow_run")

#: Originators of a session a program started (the prompt classifier's set).
LAUNCHING_ORIGINATORS: frozenset[str] = AUTOMATED_ORIGINATORS

#: Most hops a root walk takes, up, and down from a session whose root
#: changed. Real trees are two or three deep; any uploader writes its own
#: parent fields, so this bounds what one ingest request costs.
MAX_WALK_DEPTH = 32


OrphanReason = Literal["parent_not_captured", "automated"]

_MEMORY_PREFIX = "memory:"


def _sql_list(values: tuple[str, ...] | frozenset[str]) -> str:
    return ", ".join("'" + v.replace("'", "''") + "'" for v in sorted(values))


_LAUNCHED_KINDS_SQL = _sql_list(LAUNCHED_KINDS)
_LAUNCHING_ORIGINATORS_SQL = _sql_list(LAUNCHING_ORIGINATORS)
_TEXT_VIAS_SQL = _sql_list(TEXT_PARENT_VIAS)


def _lineage_parent_expr(parent: str, via: str, external: str) -> str:
    # ``NULL IN (...)`` is NULL, so an unknown ``via`` takes the ELSE branch:
    # a link stored before provenance was recorded counts as lineage.
    return (
        f"(CASE WHEN {via} IN ({_TEXT_VIAS_SQL}) THEN NULL ELSE NULLIF({parent}, {external}) END)"
    )


def lineage_parent_sql(alias: str) -> str:
    """The external id of ``alias``'s lineage parent, or NULL."""
    return _lineage_parent_expr(
        f"{alias}.parent_external_id", f"{alias}.parent_via", f"{alias}.external_session_id"
    )


def listed_parent_sql(alias: str) -> str:
    """``EXISTS``: ``alias``'s lineage parent was ingested (not a ``memory:`` row).

    Rides ``uq_telemetry_sessions_user_tool_external``. A family never
    crosses owners or tools, so the parent is looked up under the child's.
    """
    return (
        "EXISTS (SELECT 1 FROM telemetry_sessions lp "
        f"WHERE lp.user_id = {alias}.user_id AND lp.tool = {alias}.tool "
        f"AND lp.external_session_id = {lineage_parent_sql(alias)} "
        f"AND NOT starts_with(lp.external_session_id, '{_MEMORY_PREFIX}'))"
    )


def is_top_level_sql(alias: str) -> str:
    """``alias`` heads its family: the row a rolled-up list shows for it.

    Read off the materialized root; a row the refresh has not reached yet
    falls back to "no lineage parent, or one never captured".
    """
    return (
        f"(COALESCE({alias}.lineage_root_id = {alias}.id, false) "
        f"OR ({alias}.lineage_root_id IS NULL "
        f"AND ({lineage_parent_sql(alias)} IS NULL OR NOT {listed_parent_sql(alias)})))"
    )


def launched_sql(alias: str) -> str:
    """``alias`` was launched by an agent or a program (judged on its own row).

    Only meaningful for a top-level row: there it says the launcher is not on
    record, which is what makes the session an orphan.
    """
    # ``COALESCE`` because ``NULL IN (...)`` is NULL, and the list negates
    # this: ``NOT NULL`` would drop every human session with no ``kind``.
    return (
        f"({lineage_parent_sql(alias)} IS NOT NULL "
        f"OR COALESCE({alias}.kind IN ({_LAUNCHED_KINDS_SQL}), false) "
        f"OR COALESCE({alias}.originator IN ({_LAUNCHING_ORIGINATORS_SQL}), false))"
    )


def orphan_reason_sql(alias: str) -> str:
    """SQL twin of :func:`orphan_reason` for a top-level ``alias``; NULL for a root.

    Only meaningful where :func:`is_top_level_sql` holds (a folded row is
    never an orphan, it is reached from its parent's page).
    """
    return (
        f"(CASE WHEN {lineage_parent_sql(alias)} IS NOT NULL THEN 'parent_not_captured' "
        f"WHEN {launched_sql(alias)} THEN 'automated' END)"
    )


def lineage_child_of_sql(child: str, parent: str) -> str:
    """``child`` is a lineage child of ``parent`` (a boolean over two aliases).

    Rides ``ix_telemetry_sessions_parent`` (user_id, tool, parent_external_id).
    A fork, or a session quoting ``parent``'s id, is not a child.
    """
    return (
        f"{child}.user_id = {parent}.user_id AND {child}.tool = {parent}.tool "
        f"AND {child}.parent_external_id = {parent}.external_session_id "
        f"AND {lineage_parent_sql(child)} IS NOT NULL"
    )


def _up_walk_sql(seed_sql: str) -> str:
    """CTEs ``seed`` / ``up`` / ``tops``: each seeded session's root, walking up.

    ``seed_sql`` selects ``id``. Each hop is one unique-index probe, at most
    :data:`MAX_WALK_DEPTH` of them, and the path that detects a hop back onto
    it is at most that long, so one session costs a bounded amount whatever
    its uploader wrote. The root (see the module docstring): the top reached;
    for a cycle, its least member id; when the walk runs out of hops with a
    captured parent still above, the session itself.
    """
    hop = _lineage_parent_expr("p.parent_external_id", "p.parent_via", "p.external_session_id")
    return (
        f"seed AS ({seed_sql}), "
        "up(sid, cur, user_id, tool, hop, path, cyc, depth) AS ("
        f"SELECT s.id, s.id, s.user_id, s.tool, {lineage_parent_sql('s')}, ARRAY[s.id], "
        "NULL::uuid[], 0 "
        "FROM telemetry_sessions s JOIN seed ON seed.id = s.id "
        "UNION ALL "
        f"SELECT u.sid, p.id, u.user_id, u.tool, {hop}, u.path || p.id, "
        "CASE WHEN p.id = ANY(u.path) THEN u.path[array_position(u.path, p.id):] END, "
        "u.depth + 1 "
        "FROM up u CROSS JOIN LATERAL ("
        "SELECT p.id, p.external_session_id, p.parent_external_id, p.parent_via "
        "FROM telemetry_sessions p "
        "WHERE p.user_id = u.user_id AND p.tool = u.tool AND p.external_session_id = u.hop "
        f"AND NOT starts_with(p.external_session_id, '{_MEMORY_PREFIX}') LIMIT 1) p "
        f"WHERE u.hop IS NOT NULL AND u.cyc IS NULL AND u.depth < {MAX_WALK_DEPTH}"
        "), "
        "tops AS ("
        "SELECT DISTINCT ON (u.sid) u.sid, "
        "CASE WHEN u.cyc IS NOT NULL "
        "THEN (SELECT min(x::text)::uuid FROM unnest(u.cyc) x) "
        f"WHEN u.depth >= {MAX_WALK_DEPTH} AND u.hop IS NOT NULL AND EXISTS ("
        "SELECT 1 FROM telemetry_sessions q WHERE q.user_id = u.user_id AND q.tool = u.tool "
        "AND q.external_session_id = u.hop "
        f"AND NOT starts_with(q.external_session_id, '{_MEMORY_PREFIX}')) THEN u.sid "
        "ELSE u.cur END AS root "
        "FROM up u ORDER BY u.sid, u.depth DESC)"
    )


def reroot_sql(seed_sql: str) -> str:
    """``UPDATE`` the materialized root of the seeded sessions; ids that changed.

    Idempotent: a row already right is not written.
    """
    return (
        f"WITH RECURSIVE {_up_walk_sql(seed_sql)} "
        "UPDATE telemetry_sessions s SET lineage_root_id = t.root FROM tops t "
        "WHERE s.id = t.sid AND s.lineage_root_id IS DISTINCT FROM t.root "
        "RETURNING s.id::text AS id"
    )


def descendants_sql(seed_sql: str) -> str:
    """Ids of the seeded sessions' lineage descendants; one ``%s``: a row cap.

    At most :data:`MAX_WALK_DEPTH` levels down (a session has one parent, so
    a cycle adds at most one row per level) and at most the cap rows: a hub
    parent's subtree past either bound is left to the hourly sweep.
    """
    return (
        f"WITH RECURSIVE seed AS ({seed_sql}), "
        "down(id, depth) AS ("
        "SELECT s.id, 0 FROM telemetry_sessions s JOIN seed ON seed.id = s.id "
        "UNION ALL "
        "SELECT k.id, d.depth + 1 FROM down d "
        "JOIN telemetry_sessions p ON p.id = d.id "
        "JOIN telemetry_sessions k ON k.user_id = p.user_id AND k.tool = p.tool "
        "AND k.parent_external_id = p.external_session_id "
        f"WHERE {lineage_parent_sql('k')} IS NOT NULL "
        f"AND NOT starts_with(p.external_session_id, '{_MEMORY_PREFIX}') "
        f"AND d.depth < {MAX_WALK_DEPTH}"
        ") "
        "SELECT DISTINCT d.id::text AS id FROM down d "
        "WHERE d.depth > 0 AND NOT EXISTS (SELECT 1 FROM seed WHERE seed.id = d.id) "
        "LIMIT %s"
    )


def fill_parent_via_sql(seed_sql: str) -> str:
    """Recover a missing ``parent_via`` for the seeded sessions; ids it filled.

    For rows an older release stored without one (before telemetry
    migration 031, or during a rolling deploy). Evidence, strongest first:

    1. the child's own Codex ``session_meta`` naming the same parent as a
       ``thread_spawn`` (``threads.source.thread_spawn``);
    2. a structural edge for the pair;
    3. a launched kind (:data:`LAUNCHED_KINDS`, ``kind.launched``): an agent
       run's parent is its launcher, whatever the edge says. An older release
       let a later ``<codex_delegation>`` line overwrite a structural edge's
       ``via`` with ``source_thread_id``. A person's session is never a
       launched kind, so this cannot fold one;
    4. a text edge (``source_thread_id`` / ``forked_from_id``).

    A row with none of these keeps ``NULL`` (read as lineage) and is retried
    on its next batch or sweep.
    """
    pair = (
        "e.user_id = s.user_id AND e.tool = s.tool "
        "AND e.src_external_id = s.parent_external_id "
        "AND e.dst_external_id = s.external_session_id"
    )
    return (
        f"WITH seed AS ({seed_sql}), todo AS ("
        "SELECT s.id, COALESCE("
        "(SELECT 'threads.source.thread_spawn' FROM telemetry_events e "
        "WHERE s.tool = 'codex' AND e.session_id = s.id AND e.seq < 5 "
        "AND e.payload->>'type' = 'session_meta' "
        "AND e.payload->'payload'->'source'->'subagent'->'thread_spawn'->>'parent_thread_id' "
        "= s.parent_external_id LIMIT 1), "
        f"(SELECT e.via FROM telemetry_session_edges e WHERE {pair} "
        f"AND e.via IS NOT NULL AND e.via NOT IN ({_TEXT_VIAS_SQL}) "
        "ORDER BY e.occurred_at NULLS LAST, e.created_at LIMIT 1), "
        f"CASE WHEN s.kind IN ({_LAUNCHED_KINDS_SQL}) THEN 'kind.launched' END, "
        f"(SELECT e.via FROM telemetry_session_edges e WHERE {pair} "
        f"AND e.via IN ({_TEXT_VIAS_SQL}) "
        "ORDER BY e.occurred_at NULLS LAST, e.created_at LIMIT 1)"
        ") AS via FROM telemetry_sessions s JOIN seed ON seed.id = s.id "
        "WHERE s.parent_external_id IS NOT NULL AND s.parent_via IS NULL) "
        "UPDATE telemetry_sessions s SET parent_via = todo.via FROM todo "
        "WHERE s.id = todo.id AND todo.via IS NOT NULL AND s.parent_via IS NULL "
        "RETURNING s.id::text AS id"
    )


#: Audit reason for :func:`reclassify_codex_kinds_sql` (telemetry migration
#: 031's downgrade restores the kinds recorded under it).
CODEX_KIND_REASON = "codex_agent_source"

# A Codex ``session_meta.source`` that names an agent, as a JSON string
# (:func:`neura.telemetry.chat_network.codex_agent_source` parses those).
_AGENT_SOURCE_STRING_RE = r'^\s*\{.*"(subagent|internal)"\s*:'


def reclassify_codex_kinds_sql(seed_sql: str) -> str:
    """Codex agent runs an older release stored as ``human_root``; ids it changed.

    Only seeded rows with no materialized root yet, i.e. stored by an older
    release (the current ingest classifies them itself with
    :func:`neura.telemetry.chat_network.codex_agent_source`). Same rule: a
    first-lines ``session_meta`` whose ``source`` is an object with a
    ``subagent`` or ``internal`` key (or a JSON string of one), or whose
    ``thread_source`` is ``subagent`` / ``guardian_review``. Each change is
    recorded in ``telemetry_session_kind_corrections``.
    """
    src = "e.payload->'payload'->'source'"
    return (
        f"WITH seed AS ({seed_sql}), corrected AS ("
        "UPDATE telemetry_sessions s SET kind = 'spawned_subagent' "
        "FROM (SELECT s2.id, s2.kind AS previous_kind FROM telemetry_sessions s2 "
        "JOIN seed ON seed.id = s2.id "
        "WHERE s2.tool = 'codex' AND s2.lineage_root_id IS NULL "
        "AND (s2.kind = 'human_root' OR s2.kind IS NULL) "
        "AND EXISTS (SELECT 1 FROM telemetry_events e "
        "WHERE e.session_id = s2.id AND e.seq < 5 "
        "AND e.payload->>'type' = 'session_meta' AND ("
        f"(jsonb_typeof({src}) = 'object' AND {src} ?| ARRAY['subagent', 'internal']) "
        f"OR (jsonb_typeof({src}) = 'string' "
        f"AND ({src}#>>'{{}}') ~ '{_AGENT_SOURCE_STRING_RE}') "
        "OR e.payload->'payload'->>'thread_source' IN ('subagent', 'guardian_review')))"
        ") old WHERE s.id = old.id RETURNING s.id, old.previous_kind) "
        "INSERT INTO telemetry_session_kind_corrections "
        "(session_id, previous_kind, new_kind, reason) "
        f"SELECT id, previous_kind, 'spawned_subagent', '{CODEX_KIND_REASON}' FROM corrected "
        "ON CONFLICT (session_id, reason) DO NOTHING RETURNING session_id::text AS id"
    )


def is_lineage_child(row: Mapping[str, Any]) -> bool:
    """``row`` names a lineage parent (Python twin of :func:`lineage_parent_sql`)."""
    parent = row.get("parent_external_id")
    return (
        bool(parent)
        and parent != row.get("external_session_id")
        and is_lineage_via(row.get("parent_via"))
    )


def orphan_reason(row: Mapping[str, Any]) -> OrphanReason | None:
    """Why a session has no captured launcher, or ``None`` when it needs none.

    ``row`` carries ``parent_listed`` (true when the row is folded under a
    captured parent, i.e. not top-level), plus ``parent_external_id``,
    ``parent_via``, ``kind`` and ``originator``. A row without
    ``parent_listed`` (a projection that predates it) is never called an
    orphan: no badge is better than a wrong one.

    ``parent_not_captured``: it names a launcher that is not on record.
    ``automated``: something launched it (a child kind, a Codex agent
    source, a program) and it names no launcher at all.
    """
    if "parent_listed" not in row or row.get("parent_listed"):
        return None
    if is_lineage_child(row):
        return "parent_not_captured"
    if row.get("kind") in LAUNCHED_KINDS or row.get("originator") in LAUNCHING_ORIGINATORS:
        return "automated"
    return None
