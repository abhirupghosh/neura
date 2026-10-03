"""Repository for the ``telemetry_devices`` / ``telemetry_sessions`` /
``telemetry_events`` tables (NEURA-644).

Mirrors the raw-SQL / ``BaseRepository._execute`` pattern used by
:mod:`neura.db.repositories.code_session_repo` and
:mod:`neura.db.repositories.automation_repo`, including the JSON
encode/decode helpers and ``_validate_column_names`` guard on partial
updates.

Three repository classes (one file because they share helpers and are
always called together from :mod:`neura.server.api_telemetry`):

* :class:`TelemetryDeviceRepository` — UPSERT device on
  ``(user_id, hostname)``; bumps ``last_seen_at`` on every call so the
  daemon's idempotent register-on-startup acts as a heartbeat too.
* :class:`TelemetrySessionRepository` — UPSERT session on
  ``(user_id, tool, external_session_id)``; daemon retries / fresh-install
  replays from byte-0 don't create duplicates. List view paginated by
  ``(last_event_at, id)`` cursor for stable order.
* :class:`TelemetryEventRepository` — batch insert with
  ``ON CONFLICT DO NOTHING`` (no column target, so one clause absorbs
  both the ``(session_id, idempotency_key)`` and ``(session_id, seq)``
  unique constraints — ``docs/telemetry-analytics.md`` §5 scar #3).
  Dedupe is scoped to the session and therefore to the session's owning
  user: the daemon's key carries no user id, so a *global* key let one
  user's replay silently suppress another's events (migration 014).
  ``seq`` is monotonically assigned inside one transaction per session,
  holding a session row lock so concurrent batch uploads for the same
  session can't collide on ``seq``. Returns ``{accepted, deduped}`` per
  batch.
"""

from __future__ import annotations

import contextlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog

from neura.db.repositories.base import BaseRepository
from neura.telemetry.chat_network import (
    classify_speaker,
    extract_cwd_git,
)
from neura.telemetry.derivation import FactEvent, TaxonomyEntry, derive
from neura.telemetry.file_access import (
    extract_knowledge_touches,
    repo_from_payloads,
    space_rows_from_event_payloads,
)
from neura.telemetry.git_context import (
    GitContextAttribution,
    GitContextRoot,
    attribute_from_contexts,
)
from neura.telemetry.repo_derivation import (
    REPO_SOURCE_CWD,
    REPO_SOURCE_FILE_PATHS,
    REPO_SOURCE_GIT_CONTEXT,
    derive_repo_from_cwd,
    repo_source_rank,
    repo_source_rank_sql,
)
from neura.telemetry.session_shape import compute_shape_increment, stuck_loop_check

logger = structlog.get_logger(__name__)


def _repo_rank_sql(source_col: str, name_col: str) -> str:
    """Rank the repo attribution already stored on a session row.

    Wraps :func:`repo_source_rank_sql` with two carve-outs, both keyed on
    the *name* rather than the source — because the source alone is not
    an attribution:

    1. **No name ⇒ rank 0**, whatever the source says. A row can carry
       ``repo_source='cwd_heuristic'`` with ``repo_name IS NULL``: the
       cwd was present but derived nothing (``/home/dev/code`` is a clone
       root, not a repo). Ranking that at 2 made it out-rank the
       ``file_paths`` fallback, so the fallback could never fire for the
       very sessions it exists to rescue — reproduced against Postgres,
       see ``docs/reviews/2026-09-24-fix-telemetry-repo-attribution-adversarial.md``.
       Nothing is stored, so nothing is worth protecting.
    2. A row with a ``repo_name`` but no ``repo_source`` predates
       migration 009 and nothing about it is known to be wrong. Ranking
       it at ``cwd_heuristic`` keeps the old ``COALESCE``
       first-write-wins behaviour for those rows instead of letting
       every later batch rewrite them.
    """
    return (
        f"(CASE WHEN {name_col} IS NULL THEN 0 "
        f"WHEN {source_col} IS NULL "
        f"THEN {repo_source_rank(REPO_SOURCE_CWD)} "
        f"ELSE {repo_source_rank_sql(source_col)} END)"
    )


# Unqualified (an ``UPDATE telemetry_sessions``) and qualified (the
# ``ON CONFLICT DO UPDATE`` clause, where the bare names would be ambiguous).
def sync_primary_session_repo_sql(placeholder: str) -> tuple[str, str]:
    """``(delete_sql, upsert_sql)`` that re-point a session's ``primary`` fan-out row.

    *placeholder* is the driver's bind marker for the session id (``%s``
    for the repository cursor, ``$1`` for the asyncpg backfill script), so
    ingest and ``scripts/backfill_telemetry_repo_attribution.py`` run the
    identical statements. Both statements take the session id once.
    """
    delete_sql = (
        "DELETE FROM telemetry_session_repos r "
        "USING telemetry_sessions s "
        f"WHERE s.id = {placeholder}::uuid AND r.session_id = s.id "
        "  AND r.role = 'primary' "
        "  AND r.repo_name IS DISTINCT FROM s.repo_name"
    )
    upsert_sql = (
        "INSERT INTO telemetry_session_repos "
        "(session_id, repo_owner, repo_name, role, source, first_seen) "
        "SELECT id, COALESCE(repo_owner, ''), repo_name, 'primary', repo_source, "
        "       COALESCE(started_at, CURRENT_TIMESTAMP) "
        f"FROM telemetry_sessions WHERE id = {placeholder}::uuid AND repo_name IS NOT NULL "
        "ON CONFLICT (session_id, repo_name) DO UPDATE SET "
        "  role = 'primary', "
        "  repo_owner = EXCLUDED.repo_owner, "
        "  source = EXCLUDED.source"
    )
    return delete_sql, upsert_sql


async def _sync_primary_session_repo_on_cursor(cur: Any, session_id: str) -> None:
    """:meth:`TelemetrySessionRepository.sync_primary_session_repo` on *cur*.

    Runs inside the caller's ingest transaction, under a savepoint so a
    missing 011 table cannot abort the batch.
    """
    delete_sql, upsert_sql = sync_primary_session_repo_sql("%s")
    await cur.execute("SAVEPOINT sync_primary_session_repo")
    try:
        await cur.execute(delete_sql, (session_id,))
        await cur.execute(upsert_sql, (session_id,))
    except Exception as exc:
        await cur.execute("ROLLBACK TO SAVEPOINT sync_primary_session_repo")
        if not _is_undefined_table(exc):
            raise
    else:
        await cur.execute("RELEASE SAVEPOINT sync_primary_session_repo")


# Upper bound on the roots one host contributes to a match. A laptop holds
# tens of checkouts, not thousands; the cap only exists so a pathological
# client cannot turn every ingest batch into an unbounded read. Longest
# roots are kept first because they are the ones that win a match.
MAX_GIT_CONTEXT_ROOTS_PER_HOST = 5000

# Roots for the host a session's device is bound to. Joined through
# ``telemetry_devices`` so the hostname is the one the session was
# ingested under, never a client claim made at match time.
_GIT_CONTEXT_ROOTS_FOR_DEVICE_SQL = (
    "SELECT g.root_path, g.repo_owner, g.repo_name, g.branch "
    "FROM telemetry_git_contexts g "
    "JOIN telemetry_devices d ON d.user_id = g.user_id AND d.hostname = g.hostname "
    "WHERE d.id = %s::uuid AND d.user_id = %s "
    "ORDER BY length(g.root_path) DESC "
    "LIMIT %s"
)


def _session_rank(repo_source: str | None, repo_name: str | None) -> int:
    """Python twin of :func:`_repo_rank_sql` for a row already read."""
    if not repo_name:
        return 0
    if repo_source is None:
        return repo_source_rank(REPO_SOURCE_CWD)
    return repo_source_rank(repo_source)


async def _git_context_roots_on_cursor(
    cur: Any, *, device_id: str | None, user_id: str
) -> list[GitContextRoot]:
    """The git-context roots of the host *device_id* is bound to.

    No device ⇒ no host ⇒ no roots (the contract skips matching). Runs
    under a savepoint so a database without migration 017 degrades to
    "no roots" instead of aborting the ingest transaction.
    """
    if not device_id:
        return []
    await cur.execute("SAVEPOINT git_context_roots")
    try:
        await cur.execute(
            _GIT_CONTEXT_ROOTS_FOR_DEVICE_SQL,
            (str(device_id), user_id, MAX_GIT_CONTEXT_ROOTS_PER_HOST),
        )
        rows = await cur.fetchall()
    except Exception as exc:
        await cur.execute("ROLLBACK TO SAVEPOINT git_context_roots")
        if not _is_undefined_table(exc):
            raise
        return []
    await cur.execute("RELEASE SAVEPOINT git_context_roots")
    return [
        GitContextRoot(
            root_path=row["root_path"],
            repo_owner=row.get("repo_owner"),
            repo_name=row.get("repo_name"),
            branch=row.get("branch"),
        )
        for row in rows
    ]


async def _restamp_prior_facts_on_cursor(cur: Any, *, session_id: str, repo_name: str) -> None:
    """Re-stamp a session's already-derived facts after ingest re-attributes it.

    ``telemetry_fact_events.repo_name`` is a de-normalised copy of the
    session's repo. When ingest itself moves a session onto a git-context
    answer (the cwd root, a corrected nested root, or a git-verified
    touched path), the facts of *earlier* batches still carry the old
    name — and the background sweep will not repair them, because it only
    visits sessions whose stored answer is still wrong. Best-effort under a
    savepoint: a failure leaves the facts stale (the backfill script
    re-stamps them) but never fails the ingest batch.
    """
    await cur.execute("SAVEPOINT restamp_prior_facts")
    try:
        await cur.execute(
            "UPDATE telemetry_fact_events SET repo_name = %s::text "
            "WHERE session_id = %s::uuid AND repo_name IS DISTINCT FROM %s::text",
            (repo_name, str(session_id), repo_name),
        )
    except Exception as exc:
        await cur.execute("ROLLBACK TO SAVEPOINT restamp_prior_facts")
        if not _is_undefined_table(exc):
            logger.warning(
                "telemetry.git_context.restamp_prior_facts_failed",
                session_id=str(session_id),
                exc_info=True,
            )
        return
    await cur.execute("RELEASE SAVEPOINT restamp_prior_facts")


_REPO_SOURCE_RANK_SQL = _repo_rank_sql("repo_source", "repo_name")
_REPO_SOURCE_RANK_SQL_QUALIFIED = _repo_rank_sql(
    "telemetry_sessions.repo_source", "telemetry_sessions.repo_name"
)

_TOOL_NAME_SQL = (
    "LOWER(COALESCE("
    "payload->>'name', "
    "payload->>'tool', "
    "payload->>'tool_name', "
    "payload#>>'{payload,name}', "
    "payload#>>'{payload,tool}', "
    "payload#>>'{payload,tool_name}', "
    "payload#>>'{message,content,0,name}', "
    "payload#>>'{tool_calls,0,name}'"
    "))"
)

_MESSAGE_EVENT_TYPES = ("user_message", "assistant_message")

# Preview ILIKE is all-time. Body scan used to be 14 days and still timed
# out on JSONB extraction from ``telemetry_events``. Session-first join
# plus a statement timeout lets us cover ~90 days without hanging MCP.
MESSAGE_SEARCH_BODY_DAYS = 90
MESSAGE_SEARCH_BODY_TIMEOUT_MS = 8_000
MESSAGE_SEARCH_BODY_DAYS_MAX = 365

# In-session search scans one session, and ``(session_id, seq)`` leads
# the events index, so it gets a tighter budget than the cross-session
# body scan above.
SESSION_SEARCH_TIMEOUT_MS = 5_000

# Rewind lineage (Project 031). The read is keyset-friendly on
# ``(session_id, seq)`` but every row detoasts its JSONB payload to
# project ``uuid`` / ``parentUuid``, so it is budgeted like a scan
# rather than like a point read. 25k rows is ~2x the largest session
# observed locally; past that the reader degrades to "no branching"
# instead of hanging.
LINEAGE_TIMEOUT_MS = 4_000
LINEAGE_MAX_ROWS = 25_000

# Pulls only the spoken/written message body — never tool names, paths, or
# raw JSON keys — so cross-session search stays "messages only".
_MESSAGE_TEXT_LATERAL = """
LEFT JOIN LATERAL (
  SELECT COALESCE(
    NULLIF(e.payload->>'text', ''),
    CASE
      WHEN jsonb_typeof(e.payload->'message'->'content') = 'string'
      THEN NULLIF(e.payload#>>'{message,content}', '')
    END,
    NULLIF(e.payload#>>'{payload,text}', ''),
    NULLIF(e.payload#>>'{payload,message}', ''),
    NULLIF(e.payload#>>'{payload,content}', ''),
    CASE
      WHEN jsonb_typeof(e.payload->'content') = 'string'
      THEN NULLIF(e.payload->>'content', '')
    END,
    (
      SELECT string_agg(block->>'text', ' ')
      FROM jsonb_array_elements(
        CASE
          WHEN jsonb_typeof(e.payload->'message'->'content') = 'array'
            THEN e.payload->'message'->'content'
          WHEN jsonb_typeof(e.payload->'content') = 'array'
            THEN e.payload->'content'
          ELSE '[]'::jsonb
        END
      ) AS block
      WHERE COALESCE(block->>'text', '') <> ''
        AND COALESCE(block->>'type', 'text') = 'text'
    )
  ) AS message_text
) msg ON TRUE
"""


def _is_query_canceled(exc: BaseException) -> bool:
    """True when Postgres canceled the statement (statement_timeout)."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        name = type(cur).__name__
        if name in {"QueryCanceledError", "QueryCanceled"}:
            return True
        msg = str(cur).lower()
        if "statement timeout" in msg or "canceling statement" in msg:
            return True
        cur = cur.__cause__ or cur.__context__
    return False


@dataclass
class MessageSearchResult:
    """Rows plus whether the event-body scan finished."""

    rows: list[dict]
    body_scan: str  # "complete" | "timed_out" | "skipped"


@dataclass
class SessionSearchResult:
    """In-session search hits plus whether the scan finished."""

    rows: list[dict]
    scan: str  # "complete" | "timed_out" | "skipped"


def unpack_message_search(found: MessageSearchResult | list[dict]) -> MessageSearchResult:
    """Accept the dataclass or a bare list (tests still mock a list)."""
    if isinstance(found, MessageSearchResult):
        return found
    return MessageSearchResult(rows=found, body_scan="complete")


def _ilike_contains_pattern(query: str) -> str:
    """Turn a user query into an ESCAPE-'\\\\' ILIKE '%query%' pattern."""
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def message_snippet(text: str, query: str, *, radius: int = 80) -> str:
    """Collapse whitespace and clip a window around the first case-insensitive hit."""
    collapsed = " ".join(text.split())
    if not collapsed:
        return ""
    needle = " ".join(query.split())
    idx = collapsed.lower().find(needle.lower())
    if idx < 0:
        return collapsed[: radius * 2] + ("…" if len(collapsed) > radius * 2 else "")
    start = max(0, idx - radius)
    end = min(len(collapsed), idx + len(needle) + radius)
    snippet = collapsed[start:end]
    if start > 0:
        snippet = "…" + snippet
    if end < len(collapsed):
        snippet = snippet + "…"
    return snippet


# In-session snippet window, applied in SQL via ``substring`` so the
# untruncated payload never crosses the wire: ``_LEAD`` characters of
# context before the match, ``_WIDTH`` characters total.
_SESSION_SNIPPET_LEAD = 120
_SESSION_SNIPPET_WIDTH = 320


def _utf16_len(text: str) -> int:
    """Length of ``text`` in UTF-16 code units.

    The offset contract with the reader is defined in UTF-16 code units,
    NOT Python code points, because the only consumer is JavaScript
    ``String.prototype.slice`` — and JS strings are indexed in UTF-16.
    The two agree for the BMP and diverge by one unit per astral
    character (emoji, which Claude transcripts carry routinely). A
    Python code-point offset of 14 into ``"🎉🎉🎉🎉🎉 result: foobar"``
    lands the client's slice five units early, mid-word.
    """
    return len(text.encode("utf-16-le")) // 2


def _session_snippet(raw: str, query: str, *, match_pos: int) -> tuple[str, int, int]:
    """Collapse a SQL-clipped payload window and locate the needle in it.

    Returns ``(snippet, offset, match_length)``. Unlike
    :func:`message_snippet` this does not re-search the full text —
    Postgres already clipped around the first match, so all we do is
    normalise whitespace, mark the clip with ellipses, and report where
    the needle landed. ``offset`` is ``-1`` when the clip lost the match
    (it straddled the window edge).

    Both ``offset`` and ``match_length`` are in UTF-16 code units (see
    :func:`_utf16_len`), and ``match_length`` measures the WHITESPACE-
    COLLAPSED needle rather than the raw query: the snippet is collapsed
    before the search, so a query of ``"foo  bar"`` matches the 7-char
    run ``"foo bar"``. Returning the raw query's length would make the
    client's highlight over-run the match by one character per collapsed
    whitespace run.
    """
    collapsed = " ".join(raw.split())
    needle = " ".join(query.split())
    if not collapsed:
        return "", -1, _utf16_len(needle)
    # ``substring(... from greatest(1, match_pos - LEAD) ...)``: the
    # left edge moved only when ``match_pos - LEAD`` exceeded 1. A
    # full-width window most likely has more text after it.
    snippet = collapsed
    if match_pos > _SESSION_SNIPPET_LEAD + 1:
        snippet = "…" + snippet
    if len(raw) >= _SESSION_SNIPPET_WIDTH:
        snippet = snippet + "…"
    # Case-insensitive search via ``re`` rather than ``snippet.lower()``:
    # ``str.lower`` is not length-preserving for every character (U+0130
    # lowercases to two code points), which would shift the offset it is
    # supposed to be reporting.
    found = re.search(re.escape(needle), snippet, re.IGNORECASE) if needle else None
    if found is None:
        return snippet, -1, _utf16_len(needle)
    return snippet, _utf16_len(snippet[: found.start()]), _utf16_len(needle)


_TOOL_CLASS_NAMES: dict[str, tuple[str, ...]] = {
    "shell": (
        "bash",
        "exec_command",
        "exec",
        "run_terminal_command",
        "write_stdin",
        "send_input",
    ),
    "file_read": ("read", "read_file", "view_image"),
    "file_edit": (
        "edit",
        "multiedit",
        "apply_patch",
        "str_replace",
        "search_replace",
        "insert",
    ),
    "file_write": ("write", "create_file"),
    "search": ("grep", "glob", "tool_search", "search_query", "image_query"),
    "subagent": ("task", "taskcreate", "wait_agent", "close_agent"),
    "plan": ("todowrite", "enterplanmode", "exitplanmode", "update_plan"),
    "network": ("webfetch", "websearch", "web", "weather", "finance", "sports"),
}

# Event types that carry their class in ``type`` rather than in a tool
# name, and the class each one claims. These win over *every* name rule —
# the same precedence the frontend's ``classifyEventToolClassKey`` applies
# — so an ``mcp_call`` whose payload happens to carry the tool name
# ``read`` is an MCP call on both sides rather than an MCP call in the chip
# count and a file read in the filtered list.
_TYPE_CLASSES: dict[str, str] = {
    "subagent_spawn": "subagent",
    "plan_update": "plan",
    "mcp_call": "mcp",
}

# "This event is not classified by its ``type``" — the guard every name
# predicate carries so the classes genuinely partition the event stream.
# Spelled ``NOT (type = … OR …)`` rather than ``type NOT IN (…)`` to keep
# the grammar down to the three operators the parity test's clause
# evaluator understands (``tests/test_telemetry_helpers.py``).
_NOT_TYPE_CLASSIFIED = "NOT (" + " OR ".join(f"type = '{t}'" for t in _TYPE_CLASSES) + ")"

# Patterns the ``mcp`` / ``browser`` classes claim. They outrank the bare
# ``%agent%`` substring rule, so ``mcp__exa__agent_run`` is an MCP call and
# not a subagent spawn. Precedence is pinned by
# ``tests/fixtures/tool_class_taxonomy.json``, which the frontend
# classifier asserts against too.
#
# ``\_`` is a **literal** underscore. A bare ``_`` is LIKE's
# single-character wildcard, so the old ``'%mcp_%'`` also matched
# ``neura-mcp-ping`` / ``mcp-registry`` — names the frontend's literal
# ``includes("mcp_")`` calls ``other``. Same story for ``'browser_%'`` vs
# ``browserXagent_step``. These patterns are bound as parameters, never
# inlined, so ``standard_conforming_strings`` cannot change how the
# backslash is read; LIKE's default escape character is a backslash.
_MCP_PATTERNS: tuple[str, ...] = (r"mcp\_\_%", r"%mcp\_%")
_BROWSER_PATTERNS: tuple[str, ...] = (r"browser\_%", "%playwright%")
# ``browser`` has to negate the mcp half too:
# ``mcp__playwright__browser_click`` matches both families, and the
# frontend checks mcp first, so without the guard the same event is
# counted under "mcp" client-side but returned by *both* server-side
# filters.
_MCP_BROWSER_PATTERNS: tuple[str, ...] = (*_MCP_PATTERNS, *_BROWSER_PATTERNS)
_AGENT_PATTERN = "%agent%"


def _tool_class_clause(tool_class: str) -> tuple[str, list[Any]]:
    """Return a SQL predicate for the transcript UI's coarse tool classes.

    The predicate mirrors the frontend classifier exactly (see the module
    docstring of ``frontend/src/app/(dashboard)/transcripts/[id]/tool-class.ts``):
    event type first, then exact names, then mcp, then browser, then the
    bare ``agent`` substring, then ``other``. Both sides are pinned to
    ``tests/fixtures/tool_class_taxonomy.json``.
    """

    def name_clause(names: tuple[str, ...]) -> tuple[str, list[Any]]:
        placeholders = ", ".join(["%s"] * len(names))
        return f"{_TOOL_NAME_SQL} IN ({placeholders})", list(names)

    def any_like(patterns: tuple[str, ...]) -> tuple[str, list[Any]]:
        sql = " OR ".join(f"{_TOOL_NAME_SQL} LIKE %s" for _ in patterns)
        return f"({sql})", list(patterns)

    def not_like(patterns: tuple[str, ...]) -> tuple[str, list[Any]]:
        sql = " AND ".join(f"{_TOOL_NAME_SQL} NOT LIKE %s" for _ in patterns)
        return f"({sql})", list(patterns)

    def mcp_clause() -> tuple[str, list[Any]]:
        sql, args = any_like(_MCP_PATTERNS)
        return sql, args

    def browser_clause() -> tuple[str, list[Any]]:
        """Browser names, minus the ones ``mcp`` claims first."""
        hit_sql, hit_args = any_like(_BROWSER_PATTERNS)
        guard_sql, guard_args = not_like(_MCP_PATTERNS)
        return f"({hit_sql} AND {guard_sql})", [*hit_args, *guard_args]

    def agent_clause() -> tuple[str, list[Any]]:
        """``%agent%`` names, minus the ones mcp/browser claim first."""
        guard_sql, guard_args = not_like(_MCP_BROWSER_PATTERNS)
        return (
            f"({_TOOL_NAME_SQL} LIKE %s AND {guard_sql})",
            [_AGENT_PATTERN, *guard_args],
        )

    def every_name_clause() -> tuple[str, list[Any]]:
        """Every name rule OR'd together — what ``other`` has to negate.

        The mcp/browser/agent de-overlapping guards are irrelevant inside a
        union, so the raw pattern families are enough here.
        """
        clauses: list[str] = []
        args: list[Any] = []
        for names in _TOOL_CLASS_NAMES.values():
            clause, clause_args = name_clause(names)
            clauses.append(clause)
            args.extend(clause_args)
        for patterns in (_MCP_PATTERNS, _BROWSER_PATTERNS):
            clause, clause_args = any_like(patterns)
            clauses.append(clause)
            args.extend(clause_args)
        clauses.append(f"{_TOOL_NAME_SQL} LIKE %s")
        args.append(_AGENT_PATTERN)
        return "(" + " OR ".join(clauses) + ")", args

    def by_name(sql: str, args: list[Any]) -> tuple[str, list[Any]]:
        """Guard a name predicate so a type-classified event never matches."""
        return f"({_NOT_TYPE_CLASSIFIED} AND {sql})", args

    def owned_types(target: str) -> list[str]:
        return [t for t, cls in _TYPE_CLASSES.items() if cls == target]

    def with_types(target: str, sql: str, args: list[Any]) -> tuple[str, list[Any]]:
        branches = [f"type = '{t}'" for t in owned_types(target)]
        guarded_sql, guarded_args = by_name(sql, args)
        branches.append(guarded_sql)
        return "(" + " OR ".join(branches) + ")", guarded_args

    if tool_class == "other":
        every_sql, every_args = every_name_clause()
        return f"({_NOT_TYPE_CLASSIFIED} AND NOT {every_sql})", every_args

    if tool_class in _TOOL_CLASS_NAMES:
        clause, args = name_clause(_TOOL_CLASS_NAMES[tool_class])
        if tool_class == "subagent":
            agent_sql, agent_args = agent_clause()
            return with_types(tool_class, f"({clause} OR {agent_sql})", [*args, *agent_args])
        return with_types(tool_class, clause, args)

    if tool_class == "mcp":
        sql, args = mcp_clause()
        return with_types(tool_class, sql, args)
    if tool_class == "browser":
        sql, args = browser_clause()
        return with_types(tool_class, sql, args)
    raise ValueError(f"Unsupported tool_class: {tool_class!r}")


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_UNDEFINED_TABLE_SQLSTATE = "42P01"
# Scan this many raw events when fact tables are empty. Touches are
# capped separately at the caller ``limit`` (default 8000). Keep this
# small: a 12k JSONB scan stalled the API and the frontend proxy
# returned ``Backend unavailable`` (ECONNRESET) for sibling requests.
_SPACE_EVENT_SCAN_CAP = 1500
_SPACE_EVENT_PAYLOAD_BYTES = 128 * 1024
_SPACE_EVENT_TYPES = (
    "assistant_message",
    "tool_call",
    "event_msg",
    "response_item",
    "patch_apply",
    "exec_command_begin",
    "attachment",
    "session_meta",
    "turn_context",
)


def _is_undefined_table(exc: BaseException) -> bool:
    """True for Postgres 'relation does not exist' (migration 009 absent)."""
    if getattr(exc, "sqlstate", None) == _UNDEFINED_TABLE_SQLSTATE:
        return True
    return type(exc).__name__ == "UndefinedTableError"


# --- session-list SQL fragments (shared by list_for_user + its fallback) ---
#
# The list query aliases ``telemetry_sessions`` as ``s`` so it can join the
# per-session rollup and a subagent child count without ambiguity. Every
# predicate the callers append must therefore be ``s.``-qualified.
_SESSION_SUMMARY_COLUMNS = (
    "s.id, s.tool, s.external_session_id, s.started_at, s.last_event_at, "
    "s.cwd, s.repo_owner, s.repo_name, s.branch, s.kind, s.nick, "
    "s.parent_external_id, s.first_prompt_preview, s.first_speaker, s.github_issue"
)
# ``session_outcome`` and ``distinct_tools_used`` are intentionally NOT
# selected: the former has no writer (nothing ever UPSERTs it) and the
# latter is summed per ingest batch, so it overshoots the true distinct
# count. The route derives an outcome from the columns below instead.
_SESSION_FACT_COLUMNS = (
    "f.duration_sec, f.user_turn_count, f.tool_calls, f.hook_block_count, "
    "f.tool_denial_count, f.interruption_count, f.stuck_loop_detected"
)
_FACT_SESSIONS_JOIN = " LEFT JOIN telemetry_fact_sessions f ON f.session_id = s.id"
# Rides ix_telemetry_sessions_parent (user_id, tool, parent_external_id).
_CHILD_COUNT_LATERAL = (
    " LEFT JOIN LATERAL ("
    "SELECT COUNT(*)::int AS child_count FROM telemetry_sessions k "
    "WHERE k.user_id = s.user_id AND k.tool = s.tool "
    "AND k.parent_external_id = s.external_session_id"
    ") c ON TRUE"
)
_HAS_ERRORS_CLAUSE = (
    "(COALESCE(f.hook_block_count, 0) + COALESCE(f.tool_denial_count, 0) > 0 "
    "OR COALESCE(f.stuck_loop_detected, false))"
)


def _roll_up_children_clause(
    *,
    repo_name: str | None = None,
    repo_name_is_null: bool = False,
    repo_key_sql: str | None = None,
    with_extras: bool = True,
    since: datetime | None = None,
    has_errors: bool = False,
    has_issue_ref: bool = False,
    with_facts: bool = True,
) -> tuple[str, list[Any]]:
    """Keep only rows the list should show at top level, plus their args.

    "Top level" is not simply "has no parent". A child must stay in the
    list whenever its parent would *not* itself be listed — otherwise the
    row is in neither the top level nor any disclosure and the session is
    gone from the product.

    Two ways a parent fails to be listed, and the probe has to model both:

    * It was never ingested (the orphan case the original clause already
      handled via ``NOT EXISTS``), or it is a ``memory:`` row, which the
      outer query excludes unconditionally.
    * It exists but fails one of the *other* facets the caller asked for.
      A spawned subagent with three hook blocks under a clean human parent
      is the canonical shape: under "Has errors" the child was dropped
      because its parent existed, and the parent was dropped because it has
      no errors, so "Nothing matches these filters" was a lie.

    So every predicate applied to ``s`` in the outer WHERE is mirrored onto
    ``p`` here. ``tool`` needs no mirror — ``p.tool = s.tool`` already ties
    the parent to the same tool the outer clause filtered on — and neither
    does the keyset cursor, which is pagination rather than a filter: a
    parent on an earlier page is still in the list.

    ``has_errors`` is mirrored through a correlated ``EXISTS`` against
    ``telemetry_fact_sessions`` rather than the outer query's ``f.`` JOIN,
    because the JOIN is bound to ``s``. It is dropped when
    ``with_facts=False``, matching the outer clause's own contract.

    ``repo_key_sql`` is the same repo mirror expressed as a *correlated
    SQL expression* instead of a bound literal, for callers that evaluate
    this predicate once per repo rather than once per request — today
    only :meth:`TelemetrySessionRepository.list_repos_for_user`, whose
    ``root_session_count`` must be produced by the predicate the list
    will apply when that repo is clicked. A NULL expression means the
    ``__none__`` bucket, so the mirror is a ``CASE`` rather than a plain
    ``=``. It is a trusted module-internal column reference
    (``s.repo_name`` / ``r.repo_name``) interpolated into SQL, never
    caller input — pass a literal through ``repo_name`` instead, which
    binds. Mutually exclusive with ``repo_name`` / ``repo_name_is_null``.
    """
    if repo_key_sql is not None and (repo_name is not None or repo_name_is_null):
        raise ValueError("repo_key_sql is mutually exclusive with repo_name/repo_name_is_null")
    parts = [
        "p.user_id = s.user_id",
        "p.tool = s.tool",
        "p.external_session_id = s.parent_external_id",
        "p.external_session_id NOT LIKE %s",
    ]
    args: list[Any] = ["memory:%"]
    if repo_key_sql is not None:
        # Same two shapes the bound branch below emits, chosen per row by
        # whether the counted key is the ``__none__`` bucket.
        in_repo = (
            "(p.repo_name = {key} OR p.id IN ("
            "SELECT session_id FROM telemetry_session_repos WHERE repo_name = {key}))"
            if with_extras
            else "p.repo_name = {key}"
        ).format(key=repo_key_sql)
        parts.append(
            f"(CASE WHEN {repo_key_sql} IS NULL THEN p.repo_name IS NULL ELSE {in_repo} END)"
        )
    elif repo_name_is_null:
        parts.append("p.repo_name IS NULL")
    elif repo_name is not None:
        if with_extras:
            parts.append(
                "(p.repo_name = %s OR p.id IN ("
                "SELECT session_id FROM telemetry_session_repos WHERE repo_name = %s"
                "))"
            )
            args.extend([repo_name, repo_name])
        else:
            parts.append("p.repo_name = %s")
            args.append(repo_name)
    if since is not None:
        parts.append("p.last_event_at >= %s")
        args.append(since)
    if has_errors and with_facts:
        parts.append(
            "EXISTS (SELECT 1 FROM telemetry_fact_sessions pf "
            "WHERE pf.session_id = p.id AND "
            "(COALESCE(pf.hook_block_count, 0) + COALESCE(pf.tool_denial_count, 0) > 0 "
            "OR COALESCE(pf.stuck_loop_detected, false)))"
        )
    if has_issue_ref:
        parts.append("p.github_issue IS NOT NULL")
    clause = (
        "(s.parent_external_id IS NULL OR NOT EXISTS ("
        "SELECT 1 FROM telemetry_sessions p WHERE " + " AND ".join(parts) + "))"
    )
    return clause, args


def _decode_session_row(row: dict[str, Any]) -> dict[str, Any]:
    """Pass-through; sessions have no JSONB columns. Kept for symmetry."""
    return dict(row)


def _decode_event_row(row: dict[str, Any]) -> dict[str, Any]:
    """Decode the ``payload`` JSONB column on a ``telemetry_events`` row.

    asyncpg returns JSONB as Python dicts already, but some fake-pool
    test doubles return raw strings. Normalize either shape.
    """
    out = dict(row)
    if isinstance(out.get("payload"), str):
        with contextlib.suppress(json.JSONDecodeError):
            out["payload"] = json.loads(out["payload"])
    return out


def _extract_cwd_and_branch(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    """Extract ``(cwd, branch)`` from Claude, Codex, or Grok payloads.

    Codex git lives on ``payload.payload.git.repository_url`` /
    ``payload.payload.git.branch`` (session_meta). Claude uses top-level
    ``cwd`` + ``gitBranch``.
    """
    if not isinstance(payload, dict):
        return (None, None)
    meta = extract_cwd_git(payload)
    return (meta["cwd"], meta["branch"])


# Quick-reject check used by ``_sanitize_for_jsonb`` to skip the
# expensive per-char walk on strings that don't contain any code point
# in the UTF-16 surrogate range (\uD800-\uDFFF). NUL fast-path is a
# plain ``"\x00" in s`` test inline.
_HAS_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def _sanitize_for_jsonb(value: Any) -> Any:
    """Recursively strip jsonb-incompatible code points from string values.

    Postgres's ``jsonb`` rejects two categories of input that
    daemon-side payloads occasionally carry:

    1. **U+0000 (NUL)** — Postgres' text storage layer uses NUL to
       terminate the C string, so jsonb can't store it. NEURA-653.
    2. **Lone UTF-16 surrogates** — half of a pair without its mate.
       Postgres ``jsonb`` rejects these as
       ``InvalidTextRepresentationError`` (NEURA-654).

    Both categories appear in real Claude / Codex transcripts: shell
    ``tool_result`` rows pick up NUL from binary stdout, hook stderr
    round-trips broken bytes from a parent process. None of it carries
    semantic meaning in this domain, so stripping the offending code
    points is safe.

    Pre-fix (NEURA-653 / NEURA-654 first iteration) we did this as a
    post-``json.dumps`` regex replace of ``\\u0000`` and lone surrogate
    JSON escape sequences. That regex had collateral damage (NEURA-658):
    when an assistant message contained the literal 6-char text
    ``\\u0000`` (e.g. when discussing this very bug in chat), the
    replace destroyed it and produced ``"\\"`` — an invalid JSON
    escape that 500'd the whole batch.

    Doing the sanitization on the dict BEFORE ``json.dumps`` sidesteps
    the ambiguity: we only see / strip the actual Unicode code points
    we care about, never their JSON-encoded textual representation.
    Idempotent on clean payloads; passthrough for non-string values.
    """
    if isinstance(value, str):
        if "\x00" not in value and not _HAS_SURROGATE_RE.search(value):
            return value
        out_chars: list[str] = []
        i = 0
        n = len(value)
        while i < n:
            ch = value[i]
            cp = ord(ch)
            if cp == 0x00:
                # Drop NUL outright.
                i += 1
                continue
            if 0xD800 <= cp <= 0xDBFF:
                # High surrogate. Keep only if a low surrogate follows
                # (= valid astral character represented via surrogate pair).
                if i + 1 < n and 0xDC00 <= ord(value[i + 1]) <= 0xDFFF:
                    out_chars.append(ch)
                    out_chars.append(value[i + 1])
                    i += 2
                    continue
                # Lone high — drop.
                i += 1
                continue
            if 0xDC00 <= cp <= 0xDFFF:
                # Lone low (any paired-low was already consumed above).
                i += 1
                continue
            out_chars.append(ch)
            i += 1
        return "".join(out_chars)
    if isinstance(value, dict):
        return {k: _sanitize_for_jsonb(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_for_jsonb(item) for item in value]
    return value


def _payload_for_jsonb(payload: dict[str, Any]) -> str:
    """Render ``payload`` for the ``payload jsonb`` column.

    Pre-encode sanitization via :func:`_sanitize_for_jsonb` (NUL + lone
    surrogates). Returns a JSON **string** because the telemetry
    :class:`~neura.db.connection.DatabasePool` does **not** register an
    asyncpg JSONB codec (unlike design_system / agent_workbench /
    agent_orchestrator). Default asyncpg ``jsonb_encode`` requires ``str``;
    passing a bare ``dict`` raises
    ``DataError: invalid input for query argument $N: ... (expected str, got dict)``
    and 500s every ``POST /api/telemetry/events`` batch (regression from
    282b4d0f, which assumed a registered codec that was never wired on
    this pool).

    SQL operators such as ``payload->>'name'`` still work — they operate
    on the stored JSONB column after Postgres parses the bound string.
    """
    sanitized = _sanitize_for_jsonb(payload)
    if not isinstance(sanitized, dict):
        sanitized = {}
    return json.dumps(sanitized)


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------


class TelemetryDeviceRepository(BaseRepository):
    """UPSERT-on-``(user_id, hostname)`` device registry."""

    TABLE = "telemetry_devices"

    async def register(
        self,
        *,
        user_id: str,
        hostname: str,
        os: str | None = None,
        daemon_version: str | None = None,
    ) -> dict:
        """Idempotent register / heartbeat.

        First call inserts a fresh row; subsequent calls bump
        ``last_seen_at`` and refresh ``os`` / ``daemon_version`` so the
        daemon's start-up registration doubles as a heartbeat.
        """
        rows = await self._execute(
            f"INSERT INTO {self.TABLE} (user_id, hostname, os, daemon_version) "
            "VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (user_id, hostname) DO UPDATE SET "
            "  last_seen_at = CURRENT_TIMESTAMP, "
            "  os = COALESCE(EXCLUDED.os, telemetry_devices.os), "
            "  daemon_version = COALESCE("
            "EXCLUDED.daemon_version, telemetry_devices.daemon_version"
            ") "
            "RETURNING *",
            (user_id, hostname, os, daemon_version),
        )
        return dict(rows[0]) if rows else {}

    async def get(self, device_id: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (device_id,),
        )
        return dict(rows[0]) if rows else None

    async def get_for_user(self, *, user_id: str, hostname: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE user_id = %s AND hostname = %s",
            (user_id, hostname),
        )
        return dict(rows[0]) if rows else None


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


class TelemetrySessionRepository(BaseRepository):
    """UPSERT-on-``(user_id, tool, external_session_id)`` session registry."""

    TABLE = "telemetry_sessions"

    async def upsert(
        self,
        *,
        user_id: str,
        tool: str,
        external_session_id: str,
        device_id: str | None = None,
        started_at: datetime | None = None,
        last_event_at: datetime | None = None,
        identity: dict[str, Any] | None = None,
    ) -> dict:
        """Insert-or-refresh the session row for this (user, tool, ext_id).

        ``started_at`` keeps the earliest observed event time and
        ``last_event_at`` advances to the latest observed event time so
        out-of-order batches don't compress the session duration.
        Identity columns are first-write-wins via ``COALESCE``.
        """
        ident = identity or {}
        rows = await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(user_id, tool, external_session_id, device_id, started_at, last_event_at, "
            " cwd, repo_owner, repo_name, branch, kind, family_id, parent_external_id, "
            " workflow_id, nick, agent_path, originator, github_issue, first_speaker, "
            " first_prompt_preview, repo_source) "
            "VALUES ("
            "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
            "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (user_id, tool, external_session_id) DO UPDATE SET "
            "  device_id = COALESCE(EXCLUDED.device_id, telemetry_sessions.device_id), "
            "  started_at = LEAST("
            "    COALESCE(telemetry_sessions.started_at, EXCLUDED.started_at), "
            "    COALESCE(EXCLUDED.started_at, telemetry_sessions.started_at)"
            "  ), "
            "  last_event_at = GREATEST("
            "    telemetry_sessions.last_event_at, "
            "    EXCLUDED.last_event_at"
            "  ), "
            "  cwd = COALESCE(telemetry_sessions.cwd, EXCLUDED.cwd), "
            "  branch = COALESCE(telemetry_sessions.branch, EXCLUDED.branch), "
            "  kind = CASE "
            "    WHEN telemetry_sessions.kind = 'human_root' "
            "     AND EXCLUDED.kind IN "
            "      ('spawned_subagent','workflow_run','workflow_agent') "
            "    THEN EXCLUDED.kind "
            "    ELSE COALESCE(telemetry_sessions.kind, EXCLUDED.kind) END, "
            "  family_id = COALESCE(telemetry_sessions.family_id, EXCLUDED.family_id), "
            "  parent_external_id = COALESCE("
            "    telemetry_sessions.parent_external_id, EXCLUDED.parent_external_id), "
            "  workflow_id = COALESCE(telemetry_sessions.workflow_id, EXCLUDED.workflow_id), "
            "  nick = COALESCE(telemetry_sessions.nick, EXCLUDED.nick), "
            "  agent_path = COALESCE(telemetry_sessions.agent_path, EXCLUDED.agent_path), "
            "  originator = COALESCE(telemetry_sessions.originator, EXCLUDED.originator), "
            "  github_issue = COALESCE(telemetry_sessions.github_issue, EXCLUDED.github_issue), "
            "  first_speaker = COALESCE("
            "    telemetry_sessions.first_speaker, EXCLUDED.first_speaker), "
            "  first_prompt_preview = COALESCE("
            "    telemetry_sessions.first_prompt_preview, EXCLUDED.first_prompt_preview), "
            # Provenance rank decides, not a hard-coded ``git_remote``
            # special case: ``git_remote`` > ``cwd_heuristic`` / ``mcp`` >
            # ``file_paths`` > nothing. Strictly greater, so equal ranks
            # stay first-write-wins. See :data:`REPO_SOURCE_RANKS`.
            #
            # ``(repo_owner, repo_name, repo_source)`` move as one tuple:
            # when the incoming attribution wins, all three come from it —
            # including a NULL owner — so a replaced name never keeps the
            # previous repo's owner (``alice/project-b``). When it loses,
            # an owner is only filled in for the *same* repo name, and a
            # source is never stamped on its own (a source with no name
            # would out-rank the ``file_paths`` fallback forever).
            "  repo_source = CASE "
            f"    WHEN {_repo_rank_sql('EXCLUDED.repo_source', 'EXCLUDED.repo_name')} "
            f"      > {_REPO_SOURCE_RANK_SQL_QUALIFIED} "
            "     AND EXCLUDED.repo_name IS NOT NULL THEN EXCLUDED.repo_source "
            "    ELSE telemetry_sessions.repo_source "
            "  END, "
            "  repo_owner = CASE "
            f"    WHEN {_repo_rank_sql('EXCLUDED.repo_source', 'EXCLUDED.repo_name')} "
            f"      > {_REPO_SOURCE_RANK_SQL_QUALIFIED} "
            "     AND EXCLUDED.repo_name IS NOT NULL THEN EXCLUDED.repo_owner "
            "    WHEN telemetry_sessions.repo_name IS NOT DISTINCT FROM EXCLUDED.repo_name "
            "    THEN COALESCE(telemetry_sessions.repo_owner, EXCLUDED.repo_owner) "
            "    ELSE telemetry_sessions.repo_owner "
            "  END, "
            "  repo_name = CASE "
            f"    WHEN {_repo_rank_sql('EXCLUDED.repo_source', 'EXCLUDED.repo_name')} "
            f"      > {_REPO_SOURCE_RANK_SQL_QUALIFIED} "
            "     AND EXCLUDED.repo_name IS NOT NULL THEN EXCLUDED.repo_name "
            "    ELSE COALESCE(telemetry_sessions.repo_name, EXCLUDED.repo_name) "
            "  END "
            "RETURNING *",
            (
                user_id,
                tool,
                external_session_id,
                device_id,
                started_at,
                last_event_at,
                ident.get("cwd"),
                ident.get("repo_owner"),
                ident.get("repo_name"),
                ident.get("branch"),
                ident.get("kind"),
                ident.get("family_id"),
                ident.get("parent_external_id"),
                ident.get("workflow_id"),
                ident.get("nick"),
                ident.get("agent_path"),
                ident.get("originator"),
                ident.get("github_issue"),
                ident.get("first_speaker"),
                ident.get("first_prompt_preview"),
                ident.get("repo_source"),
            ),
        )
        decoded = _decode_session_row(rows[0]) if rows else {}
        if decoded.get("id") and decoded.get("repo_name"):
            # Not ``upsert_session_repo``: that one is first-seen-wins, so
            # after a rank upgrade the fan-out would keep the replaced repo
            # as ``primary`` and ``?repo_key=<old>`` would still match.
            await self.sync_primary_session_repo(str(decoded["id"]))
        return decoded

    async def sync_primary_session_repo(self, session_id: str) -> None:
        """Make ``telemetry_session_repos``' ``primary`` row match the session.

        The session's scalar ``repo_*`` columns are the source of truth; the
        fan-out row is a copy the ``?repo_key=`` filter also reads. Drops a
        ``primary`` row for any other repo name, then upserts the current one.
        ``extra`` rows are left alone. Missing 011 is a no-op. For use inside
        an open transaction see :func:`_sync_primary_session_repo_on_cursor`.
        """
        delete_sql, upsert_sql = sync_primary_session_repo_sql("%s")
        try:
            await self._execute(delete_sql, (session_id,))
            await self._execute(upsert_sql, (session_id,))
        except Exception as exc:
            if _is_undefined_table(exc):
                return
            raise

    async def upsert_session_repo(
        self,
        *,
        session_id: str,
        repo_name: str | None,
        repo_owner: str | None = None,
        role: str = "extra",
        source: str | None = None,
        first_seen: datetime | None = None,
    ) -> None:
        """Record a primary or extra repo for a session. First-seen wins.

        Scalar session ``repo_*`` stays launch/first-wins. This table is
        how ``/sessions?repo_key=B`` finds extras without overwriting
        the launch repo. Missing 011 is a no-op.
        """
        name = (repo_name or "").strip()
        if not name:
            return
        owner = (repo_owner or "").strip()
        try:
            await self._execute(
                "INSERT INTO telemetry_session_repos "
                "(session_id, repo_owner, repo_name, role, source, first_seen) "
                "VALUES (%s, %s, %s, %s, %s, COALESCE(%s, CURRENT_TIMESTAMP)) "
                "ON CONFLICT (session_id, repo_name) DO UPDATE SET "
                "  role = CASE "
                "    WHEN telemetry_session_repos.role = 'primary' "
                "      OR EXCLUDED.role = 'primary' THEN 'primary' "
                "    ELSE telemetry_session_repos.role END, "
                "  repo_owner = CASE "
                "    WHEN telemetry_session_repos.repo_owner <> '' "
                "    THEN telemetry_session_repos.repo_owner "
                "    ELSE EXCLUDED.repo_owner END, "
                "  source = COALESCE(telemetry_session_repos.source, EXCLUDED.source)",
                (session_id, owner, name, role, source, first_seen),
            )
        except Exception as exc:
            if _is_undefined_table(exc):
                return
            raise

    async def upsert_edge(
        self,
        *,
        user_id: str,
        tool: str,
        src_external_id: str,
        dst_external_id: str,
        rel: str,
        via: str | None = None,
        label: str | None = None,
        occurred_at: datetime | None = None,
    ) -> dict:
        rows = await self._execute(
            "INSERT INTO telemetry_session_edges "
            "(user_id, tool, src_external_id, dst_external_id, rel, via, label, occurred_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (user_id, tool, src_external_id, dst_external_id, rel) DO UPDATE SET "
            "  via = COALESCE(EXCLUDED.via, telemetry_session_edges.via), "
            "  label = COALESCE(EXCLUDED.label, telemetry_session_edges.label) "
            "RETURNING *",
            (user_id, tool, src_external_id, dst_external_id, rel, via, label, occurred_at),
        )
        return dict(rows[0]) if rows else {}

    async def existing_edge_keys(
        self,
        *,
        user_id: str,
        src_external_ids: list[str],
    ) -> set[tuple[str, str, str, str]]:
        """Which ``(tool, src, dst, rel)`` links this user already has.

        Exists so the ingest route can spend its per-batch edge budget on
        edges it has not stored yet. The daemon's sqlite sidecar
        recomputes the *whole* edge set on every upload and that set only
        grows (``docs/telemetry-ingest.md``), so a cap applied to the raw
        request slice always re-upserts the same leading N edges and
        never reaches N+1 — a user past the cap would never get their
        newest links persisted at all. Subtracting what is already stored
        makes every upload advance by up to ``MAX_EDGES_PER_BATCH``
        *new* edges, so the set converges.

        Scoped by ``src_external_id`` rather than fetching the user's
        whole edge table: ``ix_telemetry_session_edges_src`` leads with
        ``user_id``, and the candidate srcs are bounded by the request
        body, which :class:`RequestBodyLimitMiddleware` already caps.
        """
        if not src_external_ids:
            return set()
        rows = await self._execute(
            "SELECT tool, src_external_id, dst_external_id, rel "
            "FROM telemetry_session_edges "
            "WHERE user_id = %s AND src_external_id = ANY(%s)",
            (user_id, sorted(set(src_external_ids))),
        )
        return {(r["tool"], r["src_external_id"], r["dst_external_id"], r["rel"]) for r in rows}

    async def get(self, session_id: str) -> dict | None:
        rows = await self._execute(
            "SELECT s.*, d.hostname AS hostname "
            f"FROM {self.TABLE} s "
            "LEFT JOIN telemetry_devices d "
            "  ON d.id = s.device_id AND d.user_id = s.user_id "
            "WHERE s.id = %s",
            (session_id,),
        )
        return _decode_session_row(rows[0]) if rows else None

    async def get_for_user(self, *, session_id: str, user_id: str) -> dict | None:
        """Authorization-scoped fetch — only returns the row if it belongs to *user_id*."""
        rows = await self._execute(
            "SELECT s.*, d.hostname AS hostname "
            f"FROM {self.TABLE} s "
            "LEFT JOIN telemetry_devices d "
            "  ON d.id = s.device_id AND d.user_id = s.user_id "
            "WHERE s.id = %s AND s.user_id = %s",
            (session_id, user_id),
        )
        return _decode_session_row(rows[0]) if rows else None

    async def get_by_external(
        self, *, user_id: str, tool: str, external_session_id: str
    ) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE user_id = %s AND tool = %s AND external_session_id = %s",
            (user_id, tool, external_session_id),
        )
        return _decode_session_row(rows[0]) if rows else None

    async def list_children(
        self, *, user_id: str, tool: str, parent_external_id: str
    ) -> list[dict]:
        """One level of subagent/workflow children, oldest first.

        Carries the same rollup columns as ``list_for_user`` so ``/tree``
        child rows render with the duration/turn/error anatomy the list
        rows use. Degrades to the bare row when
        ``telemetry_fact_sessions`` is absent.
        """
        args = (user_id, tool, parent_external_id)
        where = "s.user_id = %s AND s.tool = %s AND s.parent_external_id = %s"
        order = " ORDER BY s.started_at ASC NULLS LAST, s.created_at ASC"

        def sql(*, with_facts: bool) -> str:
            joins = _CHILD_COUNT_LATERAL
            columns = "s.*"
            if with_facts:
                columns = f"{columns}, {_SESSION_FACT_COLUMNS}"
                joins = _FACT_SESSIONS_JOIN + _CHILD_COUNT_LATERAL
            return (
                f"SELECT {columns}, c.child_count FROM {self.TABLE} s{joins} WHERE {where}{order}"
            )

        try:
            rows = await self._execute(sql(with_facts=True), args)
        except Exception as exc:
            if not _is_undefined_table(exc):
                raise
            rows = await self._execute(sql(with_facts=False), args)
        return [_decode_session_row(r) for r in rows]

    async def list_file_hotspots(
        self, *, session_id: str, user_id: str, limit: int = 24
    ) -> list[dict]:
        """Per-path access counts for one session. Empty if 009 is not applied."""
        try:
            rows = await self._execute(
                "SELECT path_rel, access, COUNT(*) AS n, "
                "MAX(occurred_at) AS last_at, "
                "COALESCE(SUM(lines_added), 0) AS lines_added, "
                "COALESCE(SUM(lines_removed), 0) AS lines_removed "
                "FROM telemetry_fact_file_access "
                "WHERE session_id = %s AND user_id = %s "
                "GROUP BY path_rel, access "
                "ORDER BY n DESC, last_at DESC "
                "LIMIT %s",
                (session_id, user_id, limit),
            )
        except Exception as exc:
            if _is_undefined_table(exc):
                logger.warning(
                    "telemetry.files.table_missing",
                    session_id=session_id,
                    user_id=user_id,
                )
                return []
            logger.exception(
                "telemetry.files.query_failed",
                session_id=session_id,
                user_id=user_id,
            )
            raise
        return [dict(r) for r in rows]

    async def list_space_touches(
        self,
        *,
        user_id: str,
        session_id: str | None = None,
        repo_name: str | None = None,
        limit: int = 8000,
    ) -> list[dict]:
        """Raw file/memory touches for the 3D space reconstruction.

        Prefer ``telemetry_fact_knowledge_touch`` (file + memory). If that
        table is missing or empty, try ``telemetry_fact_file_access``. If
        both are empty — the production case when 009/011 never backfilled
        existing transcripts — derive the same rows from ``telemetry_events``.
        """
        rows = await self._space_from_knowledge_touch(
            user_id=user_id, session_id=session_id, repo_name=repo_name, limit=limit
        )
        if rows:
            return rows
        rows = await self._space_from_file_access(
            user_id=user_id, session_id=session_id, repo_name=repo_name, limit=limit
        )
        if rows:
            return rows
        return await self._space_from_events(
            user_id=user_id, session_id=session_id, repo_name=repo_name, limit=limit
        )

    def _space_where(
        self,
        *,
        alias: str,
        user_id: str,
        session_id: str | None,
        repo_name: str | None,
        extra_clauses: list[str] | None = None,
    ) -> tuple[str, list[Any]]:
        clauses = [f"{alias}.user_id = %s"]
        args: list[Any] = [user_id]
        if extra_clauses:
            clauses.extend(extra_clauses)
        if session_id is not None:
            clauses.append(f"{alias}.session_id = %s")
            args.append(session_id)
        if repo_name is not None:
            clauses.append(
                f"({alias}.session_id IN ("
                "SELECT id FROM telemetry_sessions WHERE user_id = %s "
                "AND repo_name = %s))"
            )
            args.extend([user_id, repo_name])
        return " AND ".join(clauses), args

    async def _space_from_knowledge_touch(
        self,
        *,
        user_id: str,
        session_id: str | None,
        repo_name: str | None,
        limit: int,
    ) -> list[dict]:
        where, args = self._space_where(
            alias="t",
            user_id=user_id,
            session_id=session_id,
            repo_name=repo_name,
            extra_clauses=["t.kind IN ('file', 'memory')"],
        )
        if repo_name is not None:
            where = (
                f"({where}) OR (t.user_id = %s AND t.kind IN ('file', 'memory') "
                "AND (t.namespace = %s OR t.namespace LIKE %s))"
            )
            args.extend([user_id, repo_name, f"%/{repo_name}"])
        args.append(limit)
        try:
            rows = await self._execute(
                "SELECT t.locator, t.kind, t.action, t.occurred_at, t.session_id "
                "FROM telemetry_fact_knowledge_touch t "
                f"WHERE {where} "
                "ORDER BY t.occurred_at ASC "
                "LIMIT %s",
                tuple(args),
            )
        except Exception as exc:
            if _is_undefined_table(exc):
                return []
            raise
        return [dict(r) for r in rows]

    async def _space_from_file_access(
        self,
        *,
        user_id: str,
        session_id: str | None,
        repo_name: str | None,
        limit: int,
    ) -> list[dict]:
        where, args = self._space_where(
            alias="f",
            user_id=user_id,
            session_id=session_id,
            repo_name=repo_name,
        )
        if repo_name is not None:
            where = f"({where}) OR (f.user_id = %s AND f.repo_name = %s)"
            args.extend([user_id, repo_name])
        args.append(limit)
        try:
            rows = await self._execute(
                "SELECT f.path_rel AS locator, 'file' AS kind, f.access AS action, "
                "f.occurred_at, f.session_id "
                "FROM telemetry_fact_file_access f "
                f"WHERE {where} "
                "ORDER BY f.occurred_at ASC "
                "LIMIT %s",
                tuple(args),
            )
        except Exception as exc:
            if _is_undefined_table(exc):
                return []
            raise
        return [dict(r) for r in rows]

    async def _space_from_events(
        self,
        *,
        user_id: str,
        session_id: str | None,
        repo_name: str | None,
        limit: int,
    ) -> list[dict]:
        """Recompute space rows from the raw transcript (SoT).

        Fact tables only fill on *new* ingest after 009/011. Historical
        sessions that already edited code still have ``telemetry_events``.
        """
        type_placeholders = ", ".join(["%s"] * len(_SPACE_EVENT_TYPES))
        clauses = [
            "s.user_id = %s",
            f"e.type IN ({type_placeholders})",
            "pg_column_size(e.payload) < %s",
        ]
        args: list[Any] = [user_id, *_SPACE_EVENT_TYPES, _SPACE_EVENT_PAYLOAD_BYTES]
        if session_id is not None:
            clauses.append("e.session_id = %s")
            args.append(session_id)
        if repo_name is not None:
            clauses.append("s.repo_name = %s")
            args.append(repo_name)
        scan_cap = min(max(limit, 400), _SPACE_EVENT_SCAN_CAP)
        args.append(scan_cap)
        try:
            rows = await self._execute(
                "SELECT e.payload, e.occurred_at, e.session_id, e.seq, "
                "s.tool AS provider, s.repo_name, s.cwd "
                "FROM telemetry_events e "
                "JOIN telemetry_sessions s ON s.id = e.session_id "
                f"WHERE {' AND '.join(clauses)} "
                "ORDER BY e.occurred_at DESC, e.seq DESC "
                "LIMIT %s",
                tuple(args),
            )
        except Exception as exc:
            if _is_undefined_table(exc):
                return []
            logger.exception(
                "telemetry.space.events_failed",
                user_id=user_id,
                session_id=session_id,
                repo_name=repo_name,
            )
            return []
        events = [_decode_event_row(r) for r in rows]
        out = space_rows_from_event_payloads(events, limit=limit)
        if out:
            logger.info(
                "telemetry.space.from_events",
                user_id=user_id,
                session_id=session_id,
                repo_name=repo_name,
                events_scanned=len(events),
                touches=len(out),
            )
        return out

    async def list_session_memory(
        self,
        *,
        session_id: str,
        user_id: str,
        provider: str,
        cwd: str | None,
        repo_name: str | None,
        limit: int = 80,
    ) -> list[dict]:
        """Memory files on this agent's path (loaded index + reads + tree)."""
        from neura.telemetry.memory_files import claude_project_key, merge_memory_rows

        project_key = claude_project_key(cwd)
        repo_like = f"{repo_name}-%" if repo_name else None
        try:
            rows = await self._execute(
                "SELECT t.locator, t.action, t.via, t.extras, t.occurred_at, "
                "t.session_id, t.kind, "
                "e.payload->>'content' AS content, "
                "COALESCE(t.extras->>'role', e.payload->>'role') AS role, "
                "COALESCE(t.extras->>'project_key', e.payload->>'project_key') "
                "AS project_key, "
                "COALESCE(t.extras->>'scope', e.payload->>'scope') AS scope, "
                "COALESCE((t.extras->>'bytes')::bigint, NULL) AS bytes, "
                "COALESCE((t.extras->>'lines')::int, NULL) AS lines "
                "FROM telemetry_fact_knowledge_touch t "
                "LEFT JOIN telemetry_events e ON e.id = t.source_event_id "
                "WHERE t.user_id = %s AND t.provider = %s AND t.kind = 'memory' "
                "AND ("
                " t.session_id = %s "
                " OR COALESCE(t.extras->>'scope', '') = 'global' "
                " OR (%s::text IS NOT NULL "
                "AND COALESCE(t.extras->>'project_key', '') = %s::text) "
                " OR (%s::text IS NOT NULL AND %s::text LIKE "
                "(COALESCE(t.extras->>'project_key', '') || '-%%')) "
                " OR (%s::text IS NOT NULL "
                "AND COALESCE(t.extras->>'project_key', '') LIKE %s::text)"
                ") "
                "ORDER BY t.occurred_at DESC "
                "LIMIT %s",
                (
                    user_id,
                    provider,
                    session_id,
                    project_key,
                    project_key,
                    project_key,
                    project_key,
                    repo_like,
                    repo_like,
                    limit,
                ),
            )
        except Exception as exc:
            if _is_undefined_table(exc):
                logger.warning(
                    "telemetry.memory.table_missing",
                    session_id=session_id,
                    user_id=user_id,
                )
                return []
            logger.exception(
                "telemetry.memory.query_failed",
                session_id=session_id,
                user_id=user_id,
            )
            return []
        return merge_memory_rows(session_id=session_id, rows=[dict(r) for r in rows])

    async def list_memory_files(
        self, *, user_id: str, provider: str | None = None, limit: int = 200
    ) -> list[dict]:
        """Latest snapshot of each harness memory file for audit."""
        clauses = ["t.user_id = %s", "t.kind = 'memory'"]
        args: list[Any] = [user_id]
        if provider is not None:
            clauses.append("t.provider = %s")
            args.append(provider)
        args.append(limit)
        try:
            rows = await self._execute(
                "SELECT DISTINCT ON (t.namespace, t.locator) "
                "t.locator, t.action, t.via, t.extras, t.occurred_at, "
                "t.session_id, t.provider, "
                "e.payload->>'content' AS content, "
                "COALESCE(t.extras->>'role', e.payload->>'role') AS role, "
                "COALESCE(t.extras->>'project_key', e.payload->>'project_key') "
                "AS project_key, "
                "COALESCE(t.extras->>'scope', e.payload->>'scope') AS scope, "
                "COALESCE((t.extras->>'bytes')::bigint, NULL) AS bytes, "
                "COALESCE((t.extras->>'lines')::int, NULL) AS lines "
                "FROM telemetry_fact_knowledge_touch t "
                "LEFT JOIN telemetry_events e ON e.id = t.source_event_id "
                f"WHERE {' AND '.join(clauses)} "
                "ORDER BY t.namespace, t.locator, t.occurred_at DESC "
                "LIMIT %s",
                tuple(args),
            )
        except Exception as exc:
            if _is_undefined_table(exc):
                return []
            raise
        return [dict(r) for r in rows]

    def _session_list_sql(self, *, view: str, where: str, with_facts: bool) -> str:
        """Assemble the session-list SELECT shared by both list paths.

        One builder so ``list_for_user`` and its ``_list_for_user_scalar``
        fallback can never drift on the projected column set. The sessions
        table is aliased ``s`` — every caller-supplied predicate in
        ``where`` must be ``s.``-qualified, because the fact JOIN and the
        child-count lateral bring ambiguous column names into scope.

        ``with_facts=False`` drops the ``telemetry_fact_sessions`` JOIN
        (and, by contract, the caller drops any predicate that reads
        ``f.``) so a half-migrated database still lists sessions.
        """
        columns = _SESSION_SUMMARY_COLUMNS if view == "summary" else "s.*"
        joins = _CHILD_COUNT_LATERAL
        if with_facts:
            columns = f"{columns}, {_SESSION_FACT_COLUMNS}"
            joins = _FACT_SESSIONS_JOIN + _CHILD_COUNT_LATERAL
        return (
            f"SELECT {columns}, c.child_count "
            f"FROM {self.TABLE} s{joins} "
            f"WHERE {where} "
            "ORDER BY s.last_event_at DESC NULLS LAST, s.id DESC "
            "LIMIT %s"
        )

    async def list_for_user(
        self,
        *,
        user_id: str,
        tool: str | None = None,
        repo_name: str | None = None,
        repo_name_is_null: bool = False,
        before_last_event_at: datetime | None = None,
        before_id: str | None = None,
        view: str = "full",
        limit: int = 50,
        roll_up_children: bool = False,
        since: datetime | None = None,
        has_errors: bool = False,
        has_issue_ref: bool = False,
    ) -> list[dict]:
        """List a user's sessions, newest first by ``last_event_at``.

        Pagination uses a keyset cursor on ``(last_event_at, id)`` — the
        caller passes the last row's ``last_event_at`` + ``id`` to get
        the next page. Stable across inserts (unlike OFFSET) and cheap
        thanks to the ``ix_telemetry_sessions_user_last_event`` index.

        Sessions with no events yet (``last_event_at IS NULL``) sort
        last; the cursor predicate is paired so they paginate stably.

        ``repo_name`` and ``repo_name_is_null`` are mutually exclusive
        filters added in NEURA-656 to back the ``/repos`` grouping UI:

        * ``repo_name="neura"`` → only sessions in that repo.
        * ``repo_name_is_null=True`` → only sessions where the cwd-based
          derivation couldn't recover a repo (the "unsorted" bucket).

        Every row additionally carries the per-session rollup from
        ``telemetry_fact_sessions`` and a subagent ``child_count``. The
        facet params all default to today's behaviour:

        * ``roll_up_children=True`` — hide sessions whose parent would
          itself appear in *this* list. Load-bearing subtlety: the parent
          probe carries the same facets as the outer query, so a child is
          folded away only when its parent is really there to fold it
          under. An orphan (parent never ingested) and a child whose
          parent fails one of the facets both stay visible, otherwise
          rolling up silently deletes rows from the product.
        * ``since`` — only sessions active at/after this instant.
        * ``has_errors=True`` — hook blocks, tool denials or a detected
          stuck loop.
        * ``has_issue_ref=True`` — only sessions with a GitHub issue ref.
        """

        def build(*, with_facts: bool) -> tuple[str, tuple[Any, ...]]:
            clauses = ["s.user_id = %s", "s.external_session_id NOT LIKE %s"]
            args: list[Any] = [user_id, "memory:%"]
            if tool is not None:
                clauses.append("s.tool = %s")
                args.append(tool)
            if repo_name_is_null:
                clauses.append("s.repo_name IS NULL")
            elif repo_name is not None:
                clauses.append(
                    "(s.repo_name = %s OR s.id IN ("
                    "SELECT session_id FROM telemetry_session_repos WHERE repo_name = %s"
                    "))"
                )
                args.extend([repo_name, repo_name])
            if roll_up_children:
                # Mirrors every other facet onto the parent probe, so a
                # child is rolled up only when its parent would itself be
                # listed. See ``_roll_up_children_clause``.
                clause, roll_up_args = _roll_up_children_clause(
                    repo_name=repo_name,
                    repo_name_is_null=repo_name_is_null,
                    since=since,
                    has_errors=has_errors,
                    has_issue_ref=has_issue_ref,
                    with_facts=with_facts,
                )
                clauses.append(clause)
                args.extend(roll_up_args)
            if since is not None:
                clauses.append("s.last_event_at >= %s")
                args.append(since)
            if has_errors and with_facts:
                clauses.append(_HAS_ERRORS_CLAUSE)
            if has_issue_ref:
                clauses.append("s.github_issue IS NOT NULL")
            if before_last_event_at is not None and before_id is not None:
                # Keyset: rows strictly older than the cursor.
                clauses.append("(s.last_event_at, s.id) < (%s, %s)")
                args.extend([before_last_event_at, before_id])
            args.append(limit)
            sql = self._session_list_sql(
                view=view, where=" AND ".join(clauses), with_facts=with_facts
            )
            return sql, tuple(args)

        extras_filter = repo_name is not None and not repo_name_is_null
        sql, args = build(with_facts=True)
        try:
            rows = await self._execute(sql, args)
        except Exception as exc:
            if not _is_undefined_table(exc):
                raise
            # *Which* derived table is absent decides how far to degrade,
            # and the dispatch must not guess. Keying on "a repo filter is
            # set" sent a missing ``telemetry_fact_sessions`` down the
            # scalar path, which drops the ``telemetry_session_repos`` half
            # of the repo predicate — so sessions attributed to the repo
            # only as a path-prefix extra vanished without a trace.
            # Retrying without the fact JOIN separates the two cases
            # without parsing driver error text: it succeeds when the fact
            # table was the culprit and raises again when it wasn't.
            try:
                sql, args = build(with_facts=False)
                rows = await self._execute(sql, args)
            except Exception as retry_exc:
                if not _is_undefined_table(retry_exc):
                    raise
                if not extras_filter or repo_name is None:
                    raise
                return await self._list_for_user_scalar(
                    user_id=user_id,
                    tool=tool,
                    repo_name=repo_name,
                    before_last_event_at=before_last_event_at,
                    before_id=before_id,
                    view=view,
                    limit=limit,
                    roll_up_children=roll_up_children,
                    since=since,
                    has_errors=has_errors,
                    has_issue_ref=has_issue_ref,
                )
            if has_errors:
                # The fact table is the missing one, so the rows we just
                # fetched are unfiltered — ``has_errors`` was dropped from
                # both the outer clause and the roll-up probe. Handing them
                # back under a checked "Has errors" box is the one answer
                # that lies. Nothing can be *known* to carry an error when
                # no fact row exists, so the honest result is empty.
                return []
        return [_decode_session_row(r) for r in rows]

    async def _list_for_user_scalar(
        self,
        *,
        user_id: str,
        tool: str | None,
        repo_name: str,
        before_last_event_at: datetime | None,
        before_id: str | None,
        view: str,
        limit: int,
        roll_up_children: bool = False,
        since: datetime | None = None,
        has_errors: bool = False,
        has_issue_ref: bool = False,
    ) -> list[dict]:
        """Fallback when ``telemetry_session_repos`` is not migrated yet.

        Only the extras UNION is given up here — the repo predicate
        narrows to ``s.repo_name`` alone. Every other facet, ``has_errors``
        included, is honoured exactly as the main query honours it: this
        path is reached because the *rollup* table is missing, which says
        nothing about whether ``telemetry_fact_sessions`` is there. If it
        turns out to be missing too, ``has_errors`` becomes unsatisfiable
        and the result is empty rather than unfiltered, matching
        ``list_for_user``.
        """

        def build(*, with_facts: bool) -> tuple[str, tuple[Any, ...]]:
            clauses = [
                "s.user_id = %s",
                "s.repo_name = %s",
                "s.external_session_id NOT LIKE %s",
            ]
            args: list[Any] = [user_id, repo_name, "memory:%"]
            if tool is not None:
                clauses.append("s.tool = %s")
                args.append(tool)
            if roll_up_children:
                # ``with_extras=False``: the probe cannot consult
                # ``telemetry_session_repos`` on the very path taken
                # because that table is gone.
                clause, roll_up_args = _roll_up_children_clause(
                    repo_name=repo_name,
                    with_extras=False,
                    since=since,
                    has_errors=has_errors,
                    has_issue_ref=has_issue_ref,
                    with_facts=with_facts,
                )
                clauses.append(clause)
                args.extend(roll_up_args)
            if since is not None:
                clauses.append("s.last_event_at >= %s")
                args.append(since)
            if has_errors and with_facts:
                clauses.append(_HAS_ERRORS_CLAUSE)
            if has_issue_ref:
                clauses.append("s.github_issue IS NOT NULL")
            if before_last_event_at is not None and before_id is not None:
                clauses.append("(s.last_event_at, s.id) < (%s, %s)")
                args.extend([before_last_event_at, before_id])
            args.append(limit)
            sql = self._session_list_sql(
                view=view, where=" AND ".join(clauses), with_facts=with_facts
            )
            return sql, tuple(args)

        sql, args = build(with_facts=True)
        try:
            rows = await self._execute(sql, args)
        except Exception as exc:
            if not _is_undefined_table(exc):
                raise
            if has_errors:
                # Both derived tables are absent. See ``list_for_user``:
                # unfiltered rows under a checked "Has errors" box is the
                # one answer that lies.
                return []
            sql, args = build(with_facts=False)
            rows = await self._execute(sql, args)
        return [_decode_session_row(r) for r in rows]

    async def list_repos_for_user(self, *, user_id: str) -> list[dict]:
        """Return a per-repo rollup of the user's sessions (NEURA-656).

        One row per ``repo_name`` with the session count, most recent
        ``last_event_at``, and the distinct set of tools observed in
        that repo. Sessions whose repo could not be derived are grouped
        under the ``__none__`` sentinel used by the transcripts UI.
        Sorted by recency (``last_event_at DESC``). No pagination —
        repos per user are bounded by how many distinct projects an
        employee touches and aren't expected to exceed single-digit
        hundreds; if that ever changes, a cursor here is a follow-up.

        Each row also carries ``is_primary``: True when the key is some
        session's own ``repo_name``, False when it only ever appeared as
        an ``extra`` path-prefix repo. The distinction matters because
        the analytics substrate stamps ``telemetry_fact_events.repo_name``
        from the *primary* repo only, so an extra-only key can never
        match a CAGG row — a repo filter built from one silently returns
        an empty chart. ``BOOL_OR`` because a repo can be primary for one
        session and extra for another; primary anywhere makes it usable
        as a filter.

        Two counts, because one number cannot honestly label the list it
        sits above. ``session_count`` is every session in the repo;
        ``root_session_count`` counts only the rows a rolled-up list
        actually renders — the same ``parent_external_id IS NULL OR NOT
        EXISTS(parent)`` predicate ``list_for_user`` applies. Without it
        a repo whose newest fifteen sessions are subagent runs under one
        parent advertised "705 sessions" above a list that could never
        reach 705 rows. ``memory:`` sessions are excluded from both, as
        ``list_for_user`` has always excluded them: a count that includes
        rows the list is structurally unable to show is the same lie in a
        smaller denomination.

        The root predicate is evaluated **per counted repo**, not globally.
        ``GET /sessions?repo_key=X&roll_up_children=true`` mirrors ``X``
        onto its parent probe, so a child whose parent lives in a *different*
        repo is a top-level row under ``X`` — and subagents change repo all
        the time (a worktree sibling directory derives its own ``repo_name``,
        and a child with no recoverable cwd lands in ``__none__``). Counted
        with an unmirrored probe those children were ``is_root=false``
        everywhere, so the rail printed "Unattributed 0" over a list that
        then rendered fifteen rows. One predicate, two call sites: see
        ``repo_key_sql`` on :func:`_roll_up_children_clause`.
        """
        # No facets — an unfiltered rollup asks only "was this parent
        # ingested, and is it not a memory row" — except the repo, which is
        # mirrored per row because each union half counts a different key.
        primary_root_expr, is_root_args = _roll_up_children_clause(repo_key_sql="s.repo_name")
        extras_root_expr, _ = _roll_up_children_clause(repo_key_sql="r.repo_name")
        extras_sql = (
            "SELECT repo_key, COUNT(*)::int AS session_count, "
            "       COUNT(*) FILTER (WHERE is_root)::int AS root_session_count, "
            "       MAX(last_event_at) AS last_event_at, "
            "       ARRAY_AGG(DISTINCT tool) AS tools, "
            "       BOOL_OR(is_primary) AS is_primary "
            "FROM ("
            "  SELECT COALESCE(s.repo_name, '__none__') AS repo_key, "
            "         s.last_event_at, s.tool, s.id, TRUE AS is_primary, "
            f"         {primary_root_expr} AS is_root "
            f"  FROM {self.TABLE} s "
            "  WHERE s.user_id = %s AND s.external_session_id NOT LIKE %s "
            "  UNION "
            "  SELECT r.repo_name AS repo_key, s.last_event_at, s.tool, s.id, "
            "         FALSE AS is_primary, "
            f"         {extras_root_expr} AS is_root "
            "  FROM telemetry_session_repos r "
            f"  JOIN {self.TABLE} s ON s.id = r.session_id "
            "  WHERE s.user_id = %s AND s.external_session_id NOT LIKE %s "
            "    AND r.role = 'extra'"
            ") x "
            "GROUP BY repo_key "
            "ORDER BY MAX(last_event_at) DESC NULLS LAST"
        )
        # Placeholders are numbered in textual order, so each half
        # contributes its own copy of the probe's args before its WHERE.
        extras_args = (
            *is_root_args,
            user_id,
            "memory:%",
            *is_root_args,
            user_id,
            "memory:%",
        )
        try:
            rows = await self._execute(extras_sql, extras_args)
        except Exception as exc:
            if not _is_undefined_table(exc):
                raise
            # No ``telemetry_session_repos`` table → no extras exist, so
            # every key in this fallback is a primary ``repo_name`` and the
            # repo mirror must not reference the missing table either.
            # Same two-level shape as the extras query rather than a
            # ``FILTER`` over the correlated probe directly: ``is_root`` is
            # projected once per row in the inner SELECT, then aggregated
            # as a plain boolean column.
            is_root_expr, is_root_args = _roll_up_children_clause(
                repo_key_sql="s.repo_name", with_extras=False
            )
            rows = await self._execute(
                "SELECT repo_key, COUNT(*)::int AS session_count, "
                "       COUNT(*) FILTER (WHERE is_root)::int AS root_session_count, "
                "       MAX(last_event_at) AS last_event_at, "
                "       ARRAY_AGG(DISTINCT tool) AS tools, "
                "       TRUE AS is_primary "
                "FROM ("
                "  SELECT COALESCE(s.repo_name, '__none__') AS repo_key, "
                "         s.last_event_at, s.tool, "
                f"         {is_root_expr} AS is_root "
                f"  FROM {self.TABLE} s "
                "  WHERE s.user_id = %s AND s.external_session_id NOT LIKE %s"
                ") x "
                "GROUP BY repo_key "
                "ORDER BY MAX(last_event_at) DESC NULLS LAST",
                (*is_root_args, user_id, "memory:%"),
            )
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


@dataclass
class EventInput:
    """One event from a batch upload, pre-parsed by the daemon."""

    session_id: str  # internal telemetry_sessions.id
    type: str
    payload: dict[str, Any]
    occurred_at: datetime
    idempotency_key: str
    # Pre-encoded ``_payload_for_jsonb(payload)``, when the caller
    # already paid for it. ``api_telemetry._bound_event_payload``
    # serializes every payload to measure it against the per-event byte
    # cap; without this, the INSERT below would serialize the identical
    # dict a second time — doubling JSON work on the hottest path,
    # synchronously on the event loop, for a batch that may carry tens
    # of megabytes. ``None`` means "encode it yourself", which is what
    # the tests (the only other constructor today) rely on.
    payload_json: str | None = None


@dataclass
class BatchResult:
    """Outcome of a batch insert."""

    accepted: int
    deduped: int
    # Events whose raw row landed but whose ``derive()`` call raised,
    # so no fact row was written. Defaulted to 0: every existing
    # constructor (the ingest route, the API tests) passes only
    # ``accepted`` / ``deduped``. The durable, queryable record of
    # *which* rows still need re-deriving is
    # ``GET /api/telemetry/health``'s ``derivation_gap_count``; this
    # counter is the per-batch signal for logs and callers.
    derivation_failures: int = 0


class TelemetryEventRepository(BaseRepository):
    """Batch-insert event log keyed on ``idempotency_key``.

    Phase 2 (NEURA-647) extends this repo with per-event fact derivation:
    after the raw ``telemetry_events`` insert lands, each accepted row
    is projected via :func:`neura.telemetry.derivation.derive` into a
    :class:`FactEvent` and bulk-inserted into ``telemetry_fact_events``
    inside the same asyncpg transaction. ADR-0023 Decision 3 locks the
    failure mode: derivation errors are caught here, logged via
    structlog, and the raw insert still lands — the fact row is
    recomputable on-demand via ``scripts/backfill_fact_events.py``.

    Phase 3 (NEURA-648) extends this further with per-session shape
    rollup: after fact derivation, the derived ``FactEvent`` list is
    passed to :func:`neura.telemetry.session_shape.compute_shape_increment`
    and the resulting delta dict is UPSERTed into
    ``telemetry_fact_sessions``. The same derived list also feeds
    :func:`neura.telemetry.session_shape.stuck_loop_check` over the
    trailing window (most recent N facts from the session, not just
    this batch — pulled via a cheap ``ORDER BY occurred_at DESC LIMIT
    10`` query) to flip ``stuck_loop_detected`` + ``stuck_loop_tool``
    once. The shape update is wrapped in its own try/except so a
    shape-logic error never rolls back the raw + fact insert (same
    failure-mode contract as Phase 2).
    """

    TABLE = "telemetry_events"
    FACT_TABLE = "telemetry_fact_events"
    FACT_SESSIONS_TABLE = "telemetry_fact_sessions"

    # Number of trailing fact rows to scan for the stuck-loop detector.
    # Sized to ~5x the threshold (3) so a streak that started just
    # before this batch's first event still surfaces. The scan is a
    # single indexed query so the window can grow without budget
    # impact; 10 is the smallest value that comfortably covers the
    # "streak straddles two batches" case.
    _STUCK_LOOP_WINDOW = 10

    # Process-wide taxonomy cache. The first call loads
    # ``tool_taxonomy`` from the telemetry DB; subsequent calls reuse
    # the dict. The cache is at the class level rather than instance
    # so all repository instances (per-request / per-test) share it.
    # New rows added via a seed-only migration require a daemon restart
    # to surface — acceptable because seed updates are coordinated
    # deploys, not hot patches.
    _taxonomy_cache: dict[tuple[str, str], TaxonomyEntry] | None = None

    async def purge_substrate(self) -> None:
        """Wipe raw + derived telemetry so a keep-all resync can start clean.

        Devices stay — they are host bindings, not transcript rows.
        ``telemetry_session_edges`` is optional so this still runs
        before migration 008.
        """
        await self._execute(
            "TRUNCATE telemetry_events, telemetry_sessions, "
            "telemetry_fact_events, telemetry_fact_sessions, "
            "telemetry_fact_parallelism, telemetry_fact_transitions "
            "CASCADE"
        )
        with contextlib.suppress(Exception):
            await self._execute("TRUNCATE telemetry_session_edges CASCADE")
        with contextlib.suppress(Exception):
            await self._execute("TRUNCATE telemetry_fact_knowledge_touch CASCADE")
        with contextlib.suppress(Exception):
            await self._execute("TRUNCATE telemetry_session_repos CASCADE")

    async def insert_batch(self, events: list[EventInput]) -> BatchResult:
        """Insert a batch and return ``BatchResult``.

        Events are grouped by ``session_id`` and inserted under a
        per-session ``SELECT ... FOR UPDATE`` lock so concurrent batch
        uploads for the same session can't race on ``seq`` assignment.
        Cross-session locking is avoided — different sessions for the
        same user are inserted in parallel (each in its own tx round).

        Within a session group:

        1. Pre-fetch existing ``idempotency_key`` values for the batch's
           keys **within this session** (one query) — these are duped,
           subtracted from the work. The scope matters: the daemon's key
           is a hash over ``(external_session_id, type, occurred_at,
           intrinsic_id)`` and carries no user id, so an unscoped
           prefetch would let one user's replay suppress another user's
           events whenever both laptops saw the same
           ``external_session_id``. ``telemetry_sessions`` is unique on
           ``(user_id, tool, external_session_id)``, so scoping to the
           session scopes to the owning user (migration 014).
        2. Acquire the session row lock.
        3. ``SELECT COALESCE(MAX(seq) + 1, 0)`` to get the next seq.
        4. Single multi-VALUES ``INSERT`` with computed monotonic seqs.

        ``ON CONFLICT DO NOTHING`` — with no column target, so it
        absorbs the ``(session_id, idempotency_key)`` *and*
        ``(session_id, seq)`` constraints alike — is the backstop: if a
        concurrent batch slipped in a duplicate between step 1 and step
        4, the INSERT silently drops it and we recount.

        ``BatchResult.derivation_failures`` sums the per-session counts
        of accepted rows whose fact projection raised — see
        :meth:`_derive_and_insert_fact_events`. It is advisory: the raw
        rows always land, and the authoritative backlog lives in
        ``GET /api/telemetry/health``'s ``derivation_gap_count``.
        """
        if not events:
            return BatchResult(accepted=0, deduped=0)

        # Group by session.
        by_session: dict[str, list[EventInput]] = {}
        for ev in events:
            by_session.setdefault(ev.session_id, []).append(ev)

        total_accepted = 0
        total_deduped = 0
        total_derivation_failures = 0
        for session_id, group in by_session.items():
            accepted, deduped, derivation_failures = await self._insert_session_batch(
                session_id, group
            )
            total_accepted += accepted
            total_deduped += deduped
            total_derivation_failures += derivation_failures
        return BatchResult(
            accepted=total_accepted,
            deduped=total_deduped,
            derivation_failures=total_derivation_failures,
        )

    async def _insert_session_batch(
        self,
        session_id: str,
        events: list[EventInput],
    ) -> tuple[int, int, int]:
        """Insert one session's worth of events.

        Returns ``(accepted, deduped, derivation_failures)`` — the
        third element is the number of accepted rows whose
        :func:`derive` call raised, surfaced to the caller as
        :attr:`BatchResult.derivation_failures`.

        Phase 2 (NEURA-647): after the raw INSERT, each newly-accepted
        row is derived into a :class:`FactEvent` and bulk-inserted into
        ``telemetry_fact_events`` inside the same transaction. The
        ``RETURNING id, idempotency_key`` clause carries the freshly-
        generated event UUID back so the fact row's
        ``source_event_id`` can be populated correctly. Derivation
        failures are caught and logged; the raw insert always lands
        regardless (ADR-0023 Decision 3).

        Dedupe is scoped to ``session_id``, and therefore to the
        session's owning user — see :meth:`insert_batch` and migration
        014. Two users replaying the same ``external_session_id`` get
        two distinct sessions and both keep all of their events.
        """
        keys = [ev.idempotency_key for ev in events]

        async with self._transaction() as (_conn, cur):
            # 1. Lock the session row so concurrent uploads for the same
            #    session serialize on seq assignment. Also pull the
            #    session metadata the fact-row de-normalises
            #    (user_id, repo_name, branch, tool/provider) so the
            #    derivation step doesn't need a second round-trip per
            #    batch.
            await cur.execute(
                "SELECT id, user_id, tool, repo_owner, repo_name, repo_source, branch, cwd, "
                "       started_at, device_id "
                "FROM telemetry_sessions WHERE id = %s FOR UPDATE",
                (session_id,),
            )
            locked = await cur.fetchone()
            if not locked:
                # Session was deleted between upsert and event-insert.
                # Treat the whole batch as deduped — the caller can decide
                # whether to retry-with-upsert or surface a 404.
                return (0, len(events), 0)
            session_user_id = locked["user_id"]
            session_provider = locked["tool"]
            session_repo = locked.get("repo_name")
            session_branch = locked.get("branch")
            session_cwd = locked.get("cwd")
            session_started_at = locked.get("started_at")
            session_device_id = locked.get("device_id")
            session_owner = locked.get("repo_owner")
            session_source = locked.get("repo_source")
            stored_rank = _session_rank(session_source, session_repo)

            # 2. Pre-fetch existing idempotency_keys so we know which
            #    events are new before we burn seq numbers on them.
            #    Scoped to this session (migration 014): the daemon's
            #    key has no user id in it, so an unscoped lookup would
            #    drop user B's events as "already seen" whenever two
            #    laptops shared an external_session_id.
            await cur.execute(
                f"SELECT idempotency_key FROM {self.TABLE} "
                "WHERE session_id = %s AND idempotency_key = ANY(%s)",
                (session_id, keys),
            )
            existing_rows = await cur.fetchall()
            existing_keys = {r["idempotency_key"] for r in existing_rows}

            seen_new_keys: set[str] = set()
            new_events: list[EventInput] = []
            for ev in events:
                if ev.idempotency_key in existing_keys or ev.idempotency_key in seen_new_keys:
                    continue
                seen_new_keys.add(ev.idempotency_key)
                new_events.append(ev)
            deduped = len(events) - len(new_events)
            if not new_events:
                return (0, deduped, 0)

            # 3. Next monotonic seq for this session.
            await cur.execute(
                f"SELECT COALESCE(MAX(seq) + 1, 0) AS next_seq "
                f"FROM {self.TABLE} WHERE session_id = %s",
                (session_id,),
            )
            row = await cur.fetchone()
            next_seq = int(row["next_seq"]) if row else 0

            # 4. Bulk INSERT with computed seqs. ON CONFLICT keys catches
            #    the (rare) race where another batch slipped in between
            #    step 2 and now.
            placeholders = []
            args: list[Any] = []
            for offset, ev in enumerate(new_events):
                placeholders.append("(%s, %s, %s, %s, %s, %s)")
                args.extend(
                    [
                        session_id,
                        next_seq + offset,
                        ev.idempotency_key,
                        ev.type,
                        # Reuse the caller's encoding when it has one —
                        # ``_bound_event_payload`` produced it with this
                        # very function, so the bytes are identical.
                        (
                            ev.payload_json
                            if ev.payload_json is not None
                            else _payload_for_jsonb(ev.payload)
                        ),
                        ev.occurred_at,
                    ]
                )
            await cur.execute(
                f"INSERT INTO {self.TABLE} "
                "(session_id, seq, idempotency_key, type, payload, occurred_at) "
                f"VALUES {', '.join(placeholders)} "
                # No column target: one clause absorbs both the
                # (session_id, idempotency_key) and (session_id, seq)
                # constraints. Targeting a single one would 500 the
                # batch on the other — docs/telemetry-analytics.md §5
                # scar #3.
                "ON CONFLICT DO NOTHING "
                "RETURNING id, idempotency_key",
                tuple(args),
            )
            inserted_rows = await cur.fetchall()
            accepted_now = len(inserted_rows)
            race_deduped = len(new_events) - accepted_now

            # 5. Enrich the parent session with cwd / repo_name / branch
            #    before fact derivation so first-batch facts do not land
            #    with NULL repo metadata. ``COALESCE`` on every column
            #    means existing non-NULL session metadata still wins.
            self._enrich_session_metadata_from_events(events)
            cwd_value, branch_value = self._first_cwd_and_branch(events)
            git_owner, git_name = self._first_git_owner_name(events)

            # 5-pre. Daemon-resolved git contexts (migration 017). Consulted
            #     only when they could change the answer: no payload remote
            #     in this batch, and a stored attribution that ranks below
            #     ``git_context`` — or *is* a ``git_context``, which a longer
            #     root uploaded later (a submodule or worktree inside the
            #     clone first matched) must still be able to correct. The
            #     roots are the ones the session's device host uploaded; a
            #     session with no device has no host, so there is nothing
            #     to match against.
            git_context_roots: list[GitContextRoot] = []
            gc_match: GitContextAttribution | None = None
            match_cwd = cwd_value or session_cwd
            stored_is_git_context = session_source == REPO_SOURCE_GIT_CONTEXT and bool(session_repo)
            # Earlier batches already derived facts for this session.
            has_prior_events = next_seq > 0
            if (
                git_owner is None
                and (
                    stored_rank < repo_source_rank(REPO_SOURCE_GIT_CONTEXT) or stored_is_git_context
                )
                and session_device_id
            ):
                git_context_roots = await _git_context_roots_on_cursor(
                    cur, device_id=session_device_id, user_id=session_user_id
                )
                if git_context_roots:
                    # Touched paths are matched in 5b, once the accepted
                    # events are known — here only the cwd is.
                    gc_match = attribute_from_contexts(match_cwd, (), git_context_roots)

            gc_name = gc_match.repo_name if gc_match is not None else None
            if cwd_value is not None or git_name is not None or gc_name is not None:
                repo_name, derived_branch = derive_repo_from_cwd(cwd_value)
                if git_owner:
                    incoming_source = "git_remote"
                    repo_name = git_name or repo_name
                    incoming_owner = git_owner
                elif gc_name is not None and gc_match is not None:
                    # Before the cwd heuristic: git's own answer for this
                    # directory beats a guess from the directory's name.
                    incoming_source = REPO_SOURCE_GIT_CONTEXT
                    repo_name = gc_name
                    incoming_owner = gc_match.repo_owner
                    derived_branch = gc_match.branch or derived_branch
                else:
                    incoming_source = REPO_SOURCE_CWD
                    repo_name = git_name or repo_name
                    incoming_owner = None
                # No name, no claim: an attribution with nothing in it ranks
                # 0, so it can neither win nor be stamped — otherwise a
                # ``/home/dev/code`` batch would leave ``cwd_heuristic`` on
                # the row and lock out the ``file_paths`` fallback below.
                incoming_rank = repo_source_rank(incoming_source) if repo_name else 0
                effective_branch = branch_value or derived_branch
                # Every SET expression reads the pre-update row, so the rank
                # comparison is the same one for all three repo columns and
                # they move together. ``o`` is the pre-update ``repo_name``,
                # returned so the fan-out row is only re-synced on a change.
                #
                # Cast every bound text value. Catchup batches often have
                # cwd but no git remote, so git_owner is None — asyncpg
                # then raises IndeterminateDatatypeError on
                # ``AND $3 IS NOT NULL`` (prod 500s from devbox).
                await cur.execute(
                    "UPDATE telemetry_sessions SET "
                    "  cwd = COALESCE(cwd, %s::text), "
                    "  repo_owner = CASE "
                    f"    WHEN %s::int > {_REPO_SOURCE_RANK_SQL} THEN %s::text "
                    "    WHEN repo_name IS NOT DISTINCT FROM %s::text "
                    "    THEN COALESCE(repo_owner, %s::text) "
                    "    ELSE repo_owner END, "
                    "  repo_name = CASE "
                    f"    WHEN %s::int > {_REPO_SOURCE_RANK_SQL} THEN %s::text "
                    "    ELSE repo_name END, "
                    "  branch = COALESCE(branch, %s::text), "
                    "  repo_source = CASE "
                    f"    WHEN %s::int > {_REPO_SOURCE_RANK_SQL} THEN %s::text "
                    "    ELSE repo_source END "
                    "FROM (SELECT repo_name AS old_repo_name "
                    "      FROM telemetry_sessions WHERE id = %s) o "
                    "WHERE telemetry_sessions.id = %s "
                    "RETURNING telemetry_sessions.repo_name, telemetry_sessions.repo_owner, "
                    "          telemetry_sessions.repo_source, o.old_repo_name",
                    (
                        cwd_value,
                        incoming_rank,
                        incoming_owner,
                        repo_name,
                        incoming_owner,
                        incoming_rank,
                        repo_name,
                        effective_branch,
                        incoming_rank,
                        incoming_source,
                        session_id,
                        session_id,
                    ),
                )
                enriched = await cur.fetchone()
                if enriched and enriched["repo_name"] != enriched["old_repo_name"]:
                    await _sync_primary_session_repo_on_cursor(cur, session_id)
                    if (
                        has_prior_events
                        and enriched["repo_name"]
                        and enriched.get("repo_source") == REPO_SOURCE_GIT_CONTEXT
                    ):
                        await _restamp_prior_facts_on_cursor(
                            cur, session_id=session_id, repo_name=enriched["repo_name"]
                        )
                if session_cwd is None:
                    session_cwd = cwd_value
                if enriched:
                    # The row is the truth after the rank arbitration — not
                    # this batch's guess, which may have lost it.
                    session_repo = enriched["repo_name"]
                    session_owner = enriched.get("repo_owner")
                    session_source = enriched.get("repo_source")
                if session_branch is None:
                    session_branch = effective_branch

            # 5-corr. An existing ``git_context`` whose longest matching root
            #     now names a different repo: equal ranks never replace each
            #     other in the arbitration above, so it is corrected here.
            #     Only cwd evidence corrects it, and never a ``git_remote``
            #     (the row lock taken in step 1 makes the check exact).
            if (
                gc_match is not None
                and gc_match.via == "cwd"
                and gc_match.repo_name
                and session_source == REPO_SOURCE_GIT_CONTEXT
                and (session_owner, session_repo) != (gc_match.repo_owner, gc_match.repo_name)
            ):
                await cur.execute(
                    "UPDATE telemetry_sessions SET repo_owner = %s::text, repo_name = %s::text "
                    "WHERE id = %s AND repo_source = %s::text "
                    "  AND (repo_owner, repo_name) IS DISTINCT FROM (%s::text, %s::text) "
                    "RETURNING repo_name",
                    (
                        gc_match.repo_owner,
                        gc_match.repo_name,
                        session_id,
                        REPO_SOURCE_GIT_CONTEXT,
                        gc_match.repo_owner,
                        gc_match.repo_name,
                    ),
                )
                if await cur.fetchone():
                    session_repo = gc_match.repo_name
                    session_owner = gc_match.repo_owner
                    await _sync_primary_session_repo_on_cursor(cur, session_id)
                    if has_prior_events:
                        await _restamp_prior_facts_on_cursor(
                            cur, session_id=session_id, repo_name=gc_match.repo_name
                        )

            # ------------------------------------------------------------
            # Phase 2 fact derivation (NEURA-647). Map each accepted row's
            # idempotency_key → freshly generated event_id, then derive
            # + bulk-insert into ``telemetry_fact_events``. The helper
            # swallows derivation exceptions so a malformed payload
            # never rolls back the parent transaction — the raw row
            # still lands and the fact row is recomputable via the
            # backfill script.
            # ------------------------------------------------------------
            derived_facts: list[FactEvent] = []
            derivation_failures = 0
            if inserted_rows:
                key_to_event_id = {row["idempotency_key"]: row["id"] for row in inserted_rows}
                accepted_events = [ev for ev in new_events if ev.idempotency_key in key_to_event_id]

                # 5b. Last-resort attribution: the cwd told us nothing, but
                #     the files this batch touched usually carry a clone
                #     prefix we can read a repo out of. Runs *before* fact
                #     derivation so this batch's fact rows are stamped too,
                #     and only when the session is still unattributed — the
                #     extra extraction pass is not paid on the hot path.
                #     Git contexts go first: when the cwd sat under no
                #     stored root, the batch's touched absolute paths are
                #     matched against the same roots and the modal repo is
                #     written at the ``file_paths`` rank. Only then the regex
                #     locator (also ``file_paths``).
                # The slot a verified touched path may take: empty, or a
                # ``file_paths`` guess no stored root vouches for (a clone
                # prefix read wrong). A ``file_paths`` value that already
                # names one of the host's roots is git-verified; letting
                # every batch's own modal replace it would flip-flop.
                verified_identities = {
                    (r.repo_owner, r.repo_name) for r in git_context_roots if r.repo_name
                }
                replaceable_slot = session_repo is None or (
                    session_source == REPO_SOURCE_FILE_PATHS
                    and (session_owner, session_repo) not in verified_identities
                )
                if (
                    replaceable_slot
                    and git_context_roots
                    and not (gc_match is not None and gc_match.cwd_matched)
                ):
                    touched_match = attribute_from_contexts(
                        None,
                        self._touched_abs_paths(
                            accepted_events, provider=session_provider, cwd=session_cwd
                        ),
                        git_context_roots,
                    )
                    if touched_match.repo_name:
                        # Written at the ``file_paths`` rank, not
                        # ``git_context``: it is still evidence from what the
                        # session *touched*, only verified by git. At rank 3
                        # it would lock out the session's own cwd root if
                        # that root is uploaded later (equal ranks never
                        # replace each other).
                        await cur.execute(
                            "UPDATE telemetry_sessions SET "
                            "  repo_owner = %s::text, "
                            "  repo_name = %s::text, "
                            "  repo_source = %s::text "
                            "WHERE id = %s "
                            f"  AND {repo_source_rank(REPO_SOURCE_FILE_PATHS) + 1} "
                            f"      > {_REPO_SOURCE_RANK_SQL} "
                            "  AND (repo_owner, repo_name) "
                            "      IS DISTINCT FROM (%s::text, %s::text)",
                            (
                                touched_match.repo_owner,
                                touched_match.repo_name,
                                REPO_SOURCE_FILE_PATHS,
                                session_id,
                                touched_match.repo_owner,
                                touched_match.repo_name,
                            ),
                        )
                        if cur.rowcount:
                            replaced = session_repo is not None
                            session_repo = touched_match.repo_name
                            await _sync_primary_session_repo_on_cursor(cur, session_id)
                            if replaced or has_prior_events:
                                await _restamp_prior_facts_on_cursor(
                                    cur, session_id=session_id, repo_name=touched_match.repo_name
                                )

                if session_repo is None:
                    fp_owner, fp_name = self._repo_from_touched_paths(
                        accepted_events,
                        provider=session_provider,
                        cwd=session_cwd,
                    )
                    if fp_name:
                        await cur.execute(
                            "UPDATE telemetry_sessions SET "
                            # The whole tuple, owner included: a stray owner
                            # left on a nameless legacy row is not this
                            # repo's owner.
                            "  repo_owner = %s::text, "
                            "  repo_name = %s::text, "
                            "  repo_source = %s::text "
                            # Re-checked under the row lock rather than
                            # trusted from the local variable: a concurrent
                            # batch may have landed a real cwd in between.
                            f"WHERE id = %s AND repo_name IS NULL "
                            f"  AND {repo_source_rank(REPO_SOURCE_FILE_PATHS)} "
                            f"      > {_REPO_SOURCE_RANK_SQL}",
                            (fp_owner, fp_name, REPO_SOURCE_FILE_PATHS, session_id),
                        )
                        if cur.rowcount:
                            session_repo = fp_name
                            await _sync_primary_session_repo_on_cursor(cur, session_id)

                derived_facts, derivation_failures = await self._derive_and_insert_fact_events(
                    cur,
                    session_id=session_id,
                    user_id=session_user_id,
                    provider=session_provider,
                    repo_name=session_repo,
                    branch=session_branch,
                    accepted_events=accepted_events,
                    key_to_event_id=key_to_event_id,
                )
                key_to_seq = {
                    ev.idempotency_key: next_seq + offset for offset, ev in enumerate(new_events)
                }
                await self._insert_knowledge_touches(
                    cur,
                    session_id=session_id,
                    user_id=session_user_id,
                    provider=session_provider,
                    repo_name=session_repo,
                    cwd=session_cwd,
                    accepted_events=accepted_events,
                    key_to_event_id=key_to_event_id,
                    key_to_seq=key_to_seq,
                )

            # ------------------------------------------------------------
            # Phase 3 fact-sessions rollup (NEURA-648). Apply the per-batch
            # shape increment + run the stuck-loop check inside the same
            # transaction. The helper swallows shape-rollup exceptions
            # so a logic bug never rolls back the raw + fact insert
            # (ADR-0023 Decision 3).
            # ------------------------------------------------------------
            if derived_facts:
                await self._update_session_shape(
                    cur,
                    session_id=session_id,
                    user_id=session_user_id,
                    provider=session_provider,
                    repo_name=session_repo,
                    branch=session_branch,
                    started_at=session_started_at,
                    derived_facts=derived_facts,
                )

            return (accepted_now, deduped + race_deduped, derivation_failures)

    @staticmethod
    def _first_cwd_and_branch(events: list[EventInput]) -> tuple[str | None, str | None]:
        """Return the first ``(cwd, gitBranch)`` pair found across ``events``.

        Walks the batch in order; the first event whose payload carries
        a non-empty ``cwd`` wins. ``gitBranch`` is sourced independently
        — an event without ``cwd`` can still contribute a branch hint if
        a later event supplies the ``cwd``.
        """
        cwd: str | None = None
        branch: str | None = None
        for ev in events:
            event_cwd, event_branch = _extract_cwd_and_branch(ev.payload)
            if cwd is None and event_cwd:
                cwd = event_cwd
            if branch is None and event_branch:
                branch = event_branch
            if cwd is not None and branch is not None:
                break
        return (cwd, branch)

    @staticmethod
    def _first_git_owner_name(events: list[EventInput]) -> tuple[str | None, str | None]:
        for ev in events:
            meta = extract_cwd_git(ev.payload if isinstance(ev.payload, dict) else {})
            if meta.get("repo_name"):
                return meta.get("repo_owner"), meta.get("repo_name")
        return (None, None)

    @staticmethod
    def _repo_from_touched_paths(
        events: list[EventInput],
        *,
        provider: str,
        cwd: str | None,
    ) -> tuple[str | None, str | None]:
        """Modal ``(repo_owner, repo_name)`` across the batch's file touches.

        Uses the same extractor the knowledge-touch facts use, so the
        attribution can never disagree with the facts it is derived from.
        The work lives in :func:`neura.telemetry.file_access.repo_from_payloads`
        so ``scripts/backfill_telemetry_repo_attribution.py`` runs the
        identical code and cannot drift from ingest.
        """
        return repo_from_payloads(
            (ev.payload for ev in events if isinstance(ev.payload, dict)),
            provider=provider,
            cwd=cwd,
        )

    @staticmethod
    def _touched_abs_paths(
        events: list[EventInput],
        *,
        provider: str,
        cwd: str | None,
    ) -> list[tuple[str | None, int]]:
        """``(path_abs, 1)`` for every file touch in *events*.

        Same extractor as the knowledge-touch facts (and so as the
        re-attribution sweep, which reads those facts back), so ingest and
        the sweep match the same paths. Malformed payloads are skipped.
        """
        out: list[tuple[str | None, int]] = []
        for ev in events:
            if not isinstance(ev.payload, dict):
                continue
            try:
                touches = extract_knowledge_touches(
                    ev.payload, provider=provider, repo_name=None, cwd=cwd
                )
            except Exception:
                continue
            out.extend((touch.path_abs, 1) for touch in touches if touch.kind == "file")
        return out

    @staticmethod
    def _enrich_session_metadata_from_events(events: list[EventInput]) -> None:
        """Hook reserved for extra extractors; identity is applied in upsert."""
        return None

    # ------------------------------------------------------------------
    # Phase 2 (NEURA-647) — fact derivation helpers
    # ------------------------------------------------------------------

    async def _derive_and_insert_fact_events(
        self,
        cur: Any,
        *,
        session_id: str,
        user_id: str,
        provider: str,
        repo_name: str | None,
        branch: str | None,
        accepted_events: list[EventInput],
        key_to_event_id: dict[str, str],
    ) -> tuple[list[FactEvent], int]:
        """Project + bulk-insert ``FactEvent`` rows for an accepted batch.

        Called by :meth:`_insert_session_batch` after the raw events
        land. Uses the same cursor (= same transaction) so a fact-row
        insert that violates a CHECK constraint rolls back only the
        fact-side state, not the raw events that already INSERTed
        cleanly.

        Exceptions are caught at two granularities:

        1. **Per-event derivation** errors (one payload is malformed
           but the rest are fine) — log and skip that single fact
           row, keep deriving the rest.
        2. **Bulk INSERT** errors (CHECK constraint, FK violation) —
           log and swallow. ADR-0023 Decision 3: the raw insert wins;
           the backfill script can re-derive on a fix.

        Idempotent: ``ON CONFLICT (source_event_id) DO NOTHING`` means
        a retried-and-then-succeeded raw insert never duplicates a
        fact row even if the backfill script ran in between.

        Returns ``(facts, derivation_failures)``. ``facts`` is the list
        of successfully-derived facts so the Phase 3 shape rollup (the
        caller's :meth:`_update_session_shape`) can consume them
        without a second derivation pass; ``derivation_failures`` is
        the count of events in ``accepted_events`` whose
        :func:`derive` call raised (case 1 above), which the caller
        threads out as :attr:`BatchResult.derivation_failures`. Both
        are ``([], 0)`` on a taxonomy load failure (the bulk insert is
        skipped too) — nothing was attempted, so nothing failed
        per-event.

        Re-deriving a gap needs no new table. The raw rows always
        land, and ``GET /api/telemetry/health``'s
        ``derivation_gap_count`` (raw rows in the trailing 24h with no
        paired ``telemetry_fact_events`` row — see
        :meth:`TelemetryAggregateRepository.get_substrate_health`) is
        already the durable, queryable record of which rows are
        missing a fact. ``scripts/backfill_fact_events.py`` closes the
        gap. This counter is the cheap per-batch signal; the /health
        query is the source of truth.
        """
        if not accepted_events:
            return ([], 0)

        # Build the taxonomy lookup once per call. The cache means the
        # first call per process pays one round-trip; every subsequent
        # call hits a dict.
        await cur.execute("SAVEPOINT telemetry_taxonomy_load")
        try:
            taxonomy = await self._get_taxonomy(cur)
        except Exception:
            await cur.execute("ROLLBACK TO SAVEPOINT telemetry_taxonomy_load")
            logger.warning(
                "telemetry.fact.taxonomy_load_failed",
                session_id=session_id,
                exc_info=True,
            )
            return ([], 0)
        else:
            await cur.execute("RELEASE SAVEPOINT telemetry_taxonomy_load")

        facts: list[FactEvent] = []
        derivation_failures = 0
        for ev in accepted_events:
            event_id = key_to_event_id.get(ev.idempotency_key)
            if event_id is None:
                # Shouldn't happen — accepted_events is the filtered
                # subset of new_events whose keys are in the map. Belt
                # and braces.
                continue
            try:
                fact = derive(
                    event_id=event_id,
                    session_id=session_id,
                    user_id=user_id,
                    repo_name=repo_name,
                    branch=branch,
                    occurred_at=ev.occurred_at,
                    event_type=ev.type,
                    provider=provider,
                    payload=ev.payload,
                    taxonomy=taxonomy,
                )
            except Exception as exc:
                # The raw row is already in; only the fact projection
                # is lost. ``error`` + ``provider`` make the log line
                # triageable without pulling the traceback — which
                # payload shape, from which tool, broke which
                # extractor.
                derivation_failures += 1
                logger.warning(
                    "telemetry.fact.derivation_failed",
                    session_id=session_id,
                    event_id=event_id,
                    event_type=ev.type,
                    provider=provider,
                    error=type(exc).__name__,
                    exc_info=True,
                )
                continue
            facts.append(fact)

        if not facts:
            return ([], derivation_failures)

        await cur.execute("SAVEPOINT telemetry_fact_insert")
        try:
            await self._insert_fact_events(cur, facts)
        except Exception as exc:
            await cur.execute("ROLLBACK TO SAVEPOINT telemetry_fact_insert")
            logger.warning(
                "telemetry.fact.insert_failed",
                session_id=session_id,
                count=len(facts),
                provider=provider,
                error=type(exc).__name__,
                exc_info=True,
            )
            # Return the facts anyway so the shape rollup can still
            # advance counters from this batch — the per-event fact
            # rows are recomputable on demand, but the shape rollup
            # is the live read path the UI hits.
        else:
            await cur.execute("RELEASE SAVEPOINT telemetry_fact_insert")
        return (facts, derivation_failures)

    async def _insert_knowledge_touches(
        self,
        cur: Any,
        *,
        session_id: str,
        user_id: str,
        provider: str,
        repo_name: str | None,
        cwd: str | None,
        accepted_events: list[EventInput],
        key_to_event_id: dict[str, str],
        key_to_seq: dict[str, int] | None = None,
    ) -> None:
        """Append knowledge-touch facts for newly accepted events only.

        Deduped / already-ingested events never reach this method.
        Failures stay on a savepoint — a missing 011 table must not
        roll back the raw transcript. Extra repos are recorded without
        overwriting the session's launch ``repo_*``.
        """
        seq_map = key_to_seq or {}
        rows: list[tuple[Any, ...]] = []
        extras: list[tuple[str | None, str | None]] = []
        for ev in accepted_events:
            event_id = key_to_event_id.get(ev.idempotency_key)
            if event_id is None or not isinstance(ev.payload, dict):
                continue
            try:
                touches = extract_knowledge_touches(
                    ev.payload,
                    provider=provider,
                    repo_name=repo_name,
                    cwd=cwd,
                )
            except Exception:
                logger.warning(
                    "telemetry.knowledge_touch.extract_failed",
                    session_id=session_id,
                    event_id=event_id,
                    exc_info=True,
                )
                continue
            event_seq = seq_map.get(ev.idempotency_key)
            for touch in touches:
                extras.append((touch.repo_owner, touch.repo_name))
                extras_json = json.dumps(touch.extras) if touch.extras else None
                rows.append(
                    (
                        event_id,
                        session_id,
                        user_id,
                        provider,
                        ev.occurred_at,
                        touch.kind,
                        touch.namespace,
                        touch.locator,
                        touch.action,
                        event_seq,
                        touch.via,
                        touch.from_locator,
                        extras_json,
                    )
                )
        if rows:
            placeholders = ",".join(["(" + ", ".join(["%s"] * 13) + ")"] * len(rows))
            args: list[Any] = [item for row in rows for item in row]
            await cur.execute("SAVEPOINT telemetry_knowledge_touch_insert")
            try:
                await cur.execute(
                    "INSERT INTO telemetry_fact_knowledge_touch ("
                    "source_event_id, session_id, user_id, provider, occurred_at, "
                    "kind, namespace, locator, action, seq, via, from_locator, extras) "
                    f"VALUES {placeholders} "
                    "ON CONFLICT (source_event_id, occurred_at, namespace, locator, action) "
                    "DO NOTHING",
                    tuple(args),
                )
            except Exception:
                await cur.execute("ROLLBACK TO SAVEPOINT telemetry_knowledge_touch_insert")
                logger.warning(
                    "telemetry.knowledge_touch.insert_failed",
                    session_id=session_id,
                    count=len(rows),
                    exc_info=True,
                )
            else:
                await cur.execute("RELEASE SAVEPOINT telemetry_knowledge_touch_insert")

        seen_extra: set[tuple[str, str]] = set()
        for owner, name in extras:
            repo = (name or "").strip()
            if not repo or repo == (repo_name or ""):
                continue
            key = ((owner or "").strip(), repo)
            if key in seen_extra:
                continue
            seen_extra.add(key)
            await cur.execute("SAVEPOINT telemetry_session_repo_extra")
            try:
                await cur.execute(
                    "INSERT INTO telemetry_session_repos "
                    "(session_id, repo_owner, repo_name, role, source) "
                    "VALUES (%s, %s, %s, 'extra', 'path_prefix') "
                    "ON CONFLICT (session_id, repo_name) DO UPDATE SET "
                    "  role = CASE "
                    "    WHEN telemetry_session_repos.role = 'primary' THEN 'primary' "
                    "    ELSE telemetry_session_repos.role END, "
                    "  repo_owner = CASE "
                    "    WHEN telemetry_session_repos.repo_owner <> '' "
                    "    THEN telemetry_session_repos.repo_owner "
                    "    ELSE EXCLUDED.repo_owner END",
                    (session_id, key[0], repo),
                )
            except Exception:
                await cur.execute("ROLLBACK TO SAVEPOINT telemetry_session_repo_extra")
            else:
                await cur.execute("RELEASE SAVEPOINT telemetry_session_repo_extra")

    async def _insert_fact_events(
        self,
        cur: Any,
        facts: list[FactEvent],
    ) -> None:
        """Bulk-INSERT ``FactEvent`` rows.

        Single multi-VALUES statement with ``ON CONFLICT
        (source_event_id, occurred_at) DO NOTHING`` so re-runs (e.g. a
        live insert immediately followed by a stale backfill pass) are
        idempotent. The CHECK constraints in migration ``002_fact_events``
        validate ``event_type``, ``provider``, ``skill_source`` — if
        a fact row violates those, the whole INSERT raises and the
        caller's catch-all logs it.
        """
        # 32 columns per row — listed once in the ``columns`` string
        # below and once in the values builder below; both lists must
        # stay aligned. The dataclass attribute order intentionally
        # mirrors this column order for grep-ability.
        row_placeholder = "(" + ", ".join(["%s"] * 32) + ")"
        placeholders: list[str] = []
        args: list[Any] = []
        for f in facts:
            placeholders.append(row_placeholder)
            args.extend(
                [
                    f.session_id,
                    f.user_id,
                    f.repo_name,
                    f.branch,
                    f.occurred_at,
                    f.event_type,
                    f.provider,
                    f.gen_ai_system,
                    f.gen_ai_operation_name,
                    f.gen_ai_request_model,
                    f.gen_ai_response_model,
                    f.input_tokens,
                    f.output_tokens,
                    f.cache_read_tokens,
                    f.cache_create_tokens,
                    f.tool_call_id,
                    f.tool_name_raw,
                    f.tool_name_canonical,
                    f.tool_call_input_hash,
                    f.skill_name,
                    f.skill_source,
                    f.error_type,
                    f.file_path,
                    f.bash_command_class,
                    f.subagent_type,
                    f.slash_command,
                    f.hook_outcome,
                    f.denied_reason,
                    f.parent_event_id,
                    f.is_sidechain,
                    f.source_event_id,
                    f.speaker,
                ]
            )

        columns = (
            "session_id, user_id, repo_name, branch, occurred_at, "
            "event_type, provider, gen_ai_system, gen_ai_operation_name, "
            "gen_ai_request_model, gen_ai_response_model, input_tokens, "
            "output_tokens, cache_read_tokens, cache_create_tokens, "
            "tool_call_id, tool_name_raw, tool_name_canonical, "
            "tool_call_input_hash, skill_name, skill_source, error_type, "
            "file_path, bash_command_class, subagent_type, slash_command, "
            "hook_outcome, denied_reason, parent_event_id, is_sidechain, "
            "source_event_id, speaker"
        )
        await cur.execute(
            f"INSERT INTO {self.FACT_TABLE} ({columns}) "
            f"VALUES {', '.join(placeholders)} "
            "ON CONFLICT (source_event_id, occurred_at) DO NOTHING",
            tuple(args),
        )

    async def _get_taxonomy(
        self,
        cur: Any,
    ) -> dict[tuple[str, str], TaxonomyEntry]:
        """Lazy-load + cache the ``tool_taxonomy`` table.

        Process-wide cache (class-level). First call per process loads
        all rows in one round-trip; every subsequent call returns the
        cached dict. The cache is invalidated only by a process
        restart — coordinate seed-only migrations with deploys, not
        hot patches.
        """
        cached = type(self)._taxonomy_cache
        if cached is not None:
            return cached
        await cur.execute(
            "SELECT provider, tool_name_raw, tool_name_canonical, category FROM tool_taxonomy"
        )
        rows = await cur.fetchall()
        taxonomy: dict[tuple[str, str], TaxonomyEntry] = {}
        for row in rows:
            taxonomy[(row["provider"], row["tool_name_raw"])] = TaxonomyEntry(
                canonical=row["tool_name_canonical"],
                category=row["category"],
            )
        type(self)._taxonomy_cache = taxonomy
        return taxonomy

    @classmethod
    def _reset_taxonomy_cache_for_testing(cls) -> None:
        """Test-only — clear the class-level taxonomy cache."""
        cls._taxonomy_cache = None

    # ------------------------------------------------------------------
    # Phase 3 (NEURA-648) — fact_sessions rollup
    # ------------------------------------------------------------------

    async def _update_session_shape(
        self,
        cur: Any,
        *,
        session_id: str,
        user_id: str,
        provider: str,
        repo_name: str | None,
        branch: str | None,
        started_at: datetime | None,
        derived_facts: list[FactEvent],
    ) -> None:
        """UPSERT the shape rollup + run the stuck-loop check.

        Called from :meth:`_insert_session_batch` after the raw events
        and fact_events are in. Uses the same cursor (= same
        transaction) so a failed UPSERT rolls back only the rollup,
        not the source rows. Exceptions are caught + logged per
        ADR-0023 Decision 3 — the raw insert always wins.

        Stuck-loop window: the trailing ``_STUCK_LOOP_WINDOW`` (10)
        facts ordered by ``occurred_at DESC`` then re-sorted ascending
        for the detector. Pulled via a single indexed query against
        ``telemetry_fact_events`` so a streak that straddles two batches
        still surfaces. Smaller windows (e.g. just this batch) would
        miss the case where two streak events arrive in one batch and
        the third in the next.

        Sticky semantics: ``stuck_loop_detected`` flips to true once
        and is never reset by a subsequent clean batch. The UPSERT
        guards with ``GREATEST(EXCLUDED.stuck_loop_detected,
        existing.stuck_loop_detected)`` — once-true-always-true.
        ``stuck_loop_tool`` is captured only on the first trip
        (``COALESCE(existing, EXCLUDED)``).
        """
        if not derived_facts:
            return

        try:
            shape = compute_shape_increment(derived_facts)
        except Exception:
            logger.warning(
                "telemetry.session_shape.compute_failed",
                session_id=session_id,
                exc_info=True,
            )
            return

        # Stuck-loop window: fetch the trailing N derived facts (across
        # all batches in this session) sorted ascending so the detector
        # walks them in time order.
        await cur.execute("SAVEPOINT telemetry_session_shape_window")
        try:
            await cur.execute(
                f"SELECT tool_name_canonical, tool_call_input_hash, "  # noqa: S608
                "       error_type, event_type, occurred_at "
                f"FROM {self.FACT_TABLE} "
                "WHERE session_id = %s "
                "ORDER BY occurred_at DESC "
                "LIMIT %s",
                (session_id, self._STUCK_LOOP_WINDOW),
            )
            window_rows = await cur.fetchall()
        except Exception:
            await cur.execute("ROLLBACK TO SAVEPOINT telemetry_session_shape_window")
            logger.warning(
                "telemetry.session_shape.window_fetch_failed",
                session_id=session_id,
                exc_info=True,
            )
            window_rows = []
        else:
            await cur.execute("RELEASE SAVEPOINT telemetry_session_shape_window")

        # Reconstitute lightweight FactEvent rows for the detector.
        # We only need the four fields stuck_loop_check inspects —
        # building a minimal FactEvent (with required-arg placeholders)
        # keeps the dataclass contract; the detector ignores the rest.
        window_facts: list[FactEvent] = []
        for row in reversed(window_rows):  # ascending order
            try:
                window_facts.append(
                    FactEvent(
                        session_id=session_id,
                        user_id=user_id,
                        occurred_at=row["occurred_at"],
                        event_type=row.get("event_type") or "tool_call",
                        provider=provider,
                        source_event_id=session_id,  # unused by detector
                        tool_name_canonical=row.get("tool_name_canonical"),
                        tool_call_input_hash=row.get("tool_call_input_hash"),
                        error_type=row.get("error_type"),
                    )
                )
            except Exception:  # pragma: no cover — defensive
                continue

        stuck_now = False
        stuck_tool: str | None = None
        if window_facts:
            try:
                stuck_now, stuck_tool = stuck_loop_check(window_facts)
            except Exception:
                logger.warning(
                    "telemetry.session_shape.stuck_check_failed",
                    session_id=session_id,
                    exc_info=True,
                )

        # Started_at fallback: if the parent session row's started_at
        # is null (shouldn't happen in prod — the session upsert sets
        # it), use the earliest fact's occurred_at. ended_at always
        # advances to ``GREATEST(existing, max(this batch))``.
        max_at = shape.get("max_occurred_at")
        effective_started_at = started_at or (
            min(f.occurred_at for f in derived_facts) if derived_facts else max_at
        )

        await cur.execute("SAVEPOINT telemetry_session_shape")
        try:
            await self._upsert_fact_session(
                cur,
                session_id=session_id,
                user_id=user_id,
                provider=provider,
                repo_name=repo_name,
                branch=branch,
                started_at=effective_started_at,
                ended_at=max_at,
                shape=shape,
                stuck_loop_detected=stuck_now,
                stuck_loop_tool=stuck_tool,
            )
        except Exception:
            await cur.execute("ROLLBACK TO SAVEPOINT telemetry_session_shape")
            logger.warning(
                "telemetry.session_shape.update_failed",
                session_id=session_id,
                exc_info=True,
            )
        else:
            await cur.execute("RELEASE SAVEPOINT telemetry_session_shape")

    async def _upsert_fact_session(
        self,
        cur: Any,
        *,
        session_id: str,
        user_id: str,
        provider: str,
        repo_name: str | None,
        branch: str | None,
        started_at: datetime | None,
        ended_at: datetime | None,
        shape: dict[str, Any],
        stuck_loop_detected: bool,
        stuck_loop_tool: str | None,
    ) -> None:
        """Emit the UPSERT against ``telemetry_fact_sessions``.

        Counter columns ``SET col = existing + EXCLUDED.col`` on
        conflict. Token columns same. ``dominant_model`` and
        ``stuck_loop_tool`` use ``COALESCE(existing, EXCLUDED)`` so the
        first non-null value wins (the cross-batch reconciliation
        lives in the backfill / Phase 4 path). ``ended_at`` advances
        via ``GREATEST``. ``duration_sec`` is computed on every
        UPSERT from ``EXTRACT(EPOCH FROM (ended_at - started_at))``.
        ``updated_at`` refreshes to ``CURRENT_TIMESTAMP``.
        ``stuck_loop_detected`` is sticky-true via
        ``GREATEST(boolean::int, …)`` — once true, stays true.
        """
        await cur.execute(
            f"""
            INSERT INTO {self.FACT_SESSIONS_TABLE} (
                session_id, user_id, repo_name, branch, provider,
                started_at, ended_at,
                duration_sec,
                total_events, user_msgs, user_turn_count, asst_msgs,
                tool_calls, tool_results, files_touched_count,
                lines_edited_total, distinct_tools_used,
                distinct_skills_used, subagent_count, hook_block_count,
                tool_denial_count, interruption_count,
                plan_update_count, slash_commands_count,
                total_input_tokens, total_output_tokens,
                total_cache_read_tokens, total_cache_create_tokens,
                dominant_model,
                stuck_loop_detected, stuck_loop_tool,
                updated_at
            ) VALUES (
                %s::uuid, %s, %s, %s, %s,
                %s::timestamptz, %s::timestamptz,
                CASE WHEN %s::timestamptz IS NOT NULL AND %s::timestamptz IS NOT NULL
                     THEN GREATEST(
                         0,
                         EXTRACT(EPOCH FROM (
                             %s::timestamptz - %s::timestamptz
                         ))::int
                     )
                     ELSE NULL END,
                %s, %s, %s, %s,
                %s, %s, %s,
                %s, %s,
                %s, %s, %s,
                %s, %s,
                %s, %s,
                %s, %s,
                %s, %s,
                %s,
                %s, %s,
                CURRENT_TIMESTAMP
            )
            ON CONFLICT (session_id) DO UPDATE SET
                ended_at = GREATEST(
                    {self.FACT_SESSIONS_TABLE}.ended_at,
                    EXCLUDED.ended_at
                ),
                duration_sec = CASE
                    WHEN EXCLUDED.ended_at IS NOT NULL
                     AND {self.FACT_SESSIONS_TABLE}.started_at IS NOT NULL
                    THEN GREATEST(
                        0,
                        EXTRACT(EPOCH FROM (
                            GREATEST(
                                {self.FACT_SESSIONS_TABLE}.ended_at,
                                EXCLUDED.ended_at
                            )
                            - {self.FACT_SESSIONS_TABLE}.started_at
                        ))::int
                    )
                    ELSE {self.FACT_SESSIONS_TABLE}.duration_sec
                END,
                total_events =
                    {self.FACT_SESSIONS_TABLE}.total_events
                    + EXCLUDED.total_events,
                user_msgs =
                    {self.FACT_SESSIONS_TABLE}.user_msgs
                    + EXCLUDED.user_msgs,
                user_turn_count =
                    {self.FACT_SESSIONS_TABLE}.user_turn_count
                    + EXCLUDED.user_turn_count,
                asst_msgs =
                    {self.FACT_SESSIONS_TABLE}.asst_msgs
                    + EXCLUDED.asst_msgs,
                tool_calls =
                    {self.FACT_SESSIONS_TABLE}.tool_calls
                    + EXCLUDED.tool_calls,
                tool_results =
                    {self.FACT_SESSIONS_TABLE}.tool_results
                    + EXCLUDED.tool_results,
                files_touched_count =
                    {self.FACT_SESSIONS_TABLE}.files_touched_count
                    + EXCLUDED.files_touched_count,
                lines_edited_total =
                    {self.FACT_SESSIONS_TABLE}.lines_edited_total
                    + EXCLUDED.lines_edited_total,
                distinct_tools_used =
                    {self.FACT_SESSIONS_TABLE}.distinct_tools_used
                    + EXCLUDED.distinct_tools_used,
                distinct_skills_used =
                    {self.FACT_SESSIONS_TABLE}.distinct_skills_used
                    + EXCLUDED.distinct_skills_used,
                subagent_count =
                    {self.FACT_SESSIONS_TABLE}.subagent_count
                    + EXCLUDED.subagent_count,
                hook_block_count =
                    {self.FACT_SESSIONS_TABLE}.hook_block_count
                    + EXCLUDED.hook_block_count,
                tool_denial_count =
                    {self.FACT_SESSIONS_TABLE}.tool_denial_count
                    + EXCLUDED.tool_denial_count,
                interruption_count =
                    {self.FACT_SESSIONS_TABLE}.interruption_count
                    + EXCLUDED.interruption_count,
                plan_update_count =
                    {self.FACT_SESSIONS_TABLE}.plan_update_count
                    + EXCLUDED.plan_update_count,
                slash_commands_count =
                    {self.FACT_SESSIONS_TABLE}.slash_commands_count
                    + EXCLUDED.slash_commands_count,
                total_input_tokens =
                    {self.FACT_SESSIONS_TABLE}.total_input_tokens
                    + EXCLUDED.total_input_tokens,
                total_output_tokens =
                    {self.FACT_SESSIONS_TABLE}.total_output_tokens
                    + EXCLUDED.total_output_tokens,
                total_cache_read_tokens =
                    {self.FACT_SESSIONS_TABLE}.total_cache_read_tokens
                    + EXCLUDED.total_cache_read_tokens,
                total_cache_create_tokens =
                    {self.FACT_SESSIONS_TABLE}.total_cache_create_tokens
                    + EXCLUDED.total_cache_create_tokens,
                dominant_model = COALESCE(
                    {self.FACT_SESSIONS_TABLE}.dominant_model,
                    EXCLUDED.dominant_model
                ),
                stuck_loop_detected = (
                    {self.FACT_SESSIONS_TABLE}.stuck_loop_detected
                    OR EXCLUDED.stuck_loop_detected
                ),
                stuck_loop_tool = COALESCE(
                    {self.FACT_SESSIONS_TABLE}.stuck_loop_tool,
                    EXCLUDED.stuck_loop_tool
                ),
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                session_id,
                user_id,
                repo_name,
                branch,
                provider,
                started_at,
                ended_at,
                # duration_sec args (started_at IS NOT NULL, ended_at IS
                # NOT NULL, ended_at, started_at)
                ended_at,
                started_at,
                ended_at,
                started_at,
                # counter columns
                shape["total_events"],
                shape["user_msgs"],
                shape["user_turn_count"],
                shape["asst_msgs"],
                shape["tool_calls"],
                shape["tool_results"],
                shape["files_touched_count"],
                shape["lines_edited_total"],
                shape["distinct_tools_used"],
                shape["distinct_skills_used"],
                shape["subagent_count"],
                shape["hook_block_count"],
                shape["tool_denial_count"],
                shape["interruption_count"],
                shape["plan_update_count"],
                shape["slash_commands_count"],
                # token columns
                shape["total_input_tokens"],
                shape["total_output_tokens"],
                shape["total_cache_read_tokens"],
                shape["total_cache_create_tokens"],
                shape["dominant_model"],
                stuck_loop_detected,
                stuck_loop_tool,
            ),
        )

    async def list_for_session(
        self,
        *,
        session_id: str,
        after_seq: int = -1,
        event_type: str | None = None,
        tool_class: str | None = None,
        speaker: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        """Return a session's events ordered by ``seq ASC``.

        ``after_seq`` is the keyset cursor — pass the last row's ``seq``
        to get the next page. Default ``-1`` returns from seq 0.
        ``speaker`` filters user_message authorship after classifying
        from the payload (and the fact-table stamp when present).
        """
        clauses = ["session_id = %s", "seq > %s"]
        args: list[Any] = [session_id, after_seq]
        if event_type:
            clauses.append("type = %s")
            args.append(event_type)
        if tool_class:
            clause, clause_args = _tool_class_clause(tool_class)
            clauses.append(f"({clause})")
            args.extend(clause_args)
        where = " AND ".join(clauses)
        fetch_limit = limit
        if speaker:
            fetch_limit = min(max(limit * 4, limit), 2000)
        args.append(fetch_limit)
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE {where} ORDER BY seq ASC LIMIT %s",
            tuple(args),
        )
        decoded = [_decode_event_row(r) for r in rows]
        out: list[dict] = []
        for row in decoded:
            payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
            stamped = row.get("speaker")
            if row.get("type") == "user_message":
                row["speaker"] = stamped or classify_speaker(payload)
            elif not stamped:
                row["speaker"] = None
            if speaker and row.get("speaker") != speaker:
                continue
            out.append(row)
            if len(out) >= limit:
                break
        return out

    async def list_lineage_for_session(
        self,
        *,
        session_id: str,
        limit: int = LINEAGE_MAX_ROWS,
        timeout_ms: int = LINEAGE_TIMEOUT_MS,
    ) -> list[dict]:
        """Return the lineage columns for a whole session, seq ASC.

        Rows are ``{seq, type, occurred_at, uuid, parent_uuid,
        is_sidechain}`` and feed
        :func:`neura.telemetry.branching.classify_branches`, which needs
        the *entire* lineage (not just the page being rendered) to tell
        a rewind from an interleaved parallel tool call.

        ``occurred_at`` is a plain indexed column, not a payload
        projection, so it costs nothing next to the JSONB detoast below
        — and it carries rule (e5), the only signal that separates a
        real rewind from Claude's deferred ``stop_hook_summary`` chain
        (which is disjoint in file order but concurrent in wall time).

        **This is not a cheap query.** ``payload`` is TOASTed JSONB, so
        ``payload->>'uuid'`` detoasts and decompresses the whole payload
        of every row in the session — the projection list is narrow but
        the read is not, and there is no index supporting it. It is
        therefore bounded on both axes:

        * ``timeout_ms`` — a ``SET LOCAL statement_timeout`` so a
          pathological session cannot pin a pool connection after the
          client has given up. A cancel returns ``[]``, which
          ``classify_branches`` reads as "no lineage" and the route
          surfaces as ``branching="unavailable"``: every event stays
          active, which is the safe direction to fail.
        * ``limit`` — a hard row cap, so an unbounded session degrades
          instead of materialising millions of dicts. Truncation is
          logged; the classifier is NOT run on a partial lineage,
          because a lineage cut mid-session would read the truncation
          boundary as a pile of abandoned branches.

        Callers that page should cache the result rather than calling
        this per page (see ``api_telemetry._cached_branch_classification``).
        """
        try:
            rows = await self._execute_timed(
                "SELECT seq, type, occurred_at, "
                "payload->>'uuid' AS uuid, "
                "payload->>'parentUuid' AS parent_uuid, "
                "payload->>'isSidechain' AS is_sidechain "
                f"FROM {self.TABLE} WHERE session_id = %s ORDER BY seq ASC LIMIT %s",
                (session_id, limit + 1),
                timeout_ms=timeout_ms,
            )
        except Exception as exc:
            if not _is_query_canceled(exc):
                raise
            logger.warning(
                "telemetry.branching.lineage_timeout",
                session_id=session_id,
                timeout_ms=timeout_ms,
            )
            return []

        if len(rows) > limit:
            logger.warning(
                "telemetry.branching.lineage_truncated",
                session_id=session_id,
                limit=limit,
            )
            return []
        return rows

    async def _execute_timed(self, query: str, args: tuple = (), *, timeout_ms: int) -> list[dict]:
        """SELECT with ``SET LOCAL statement_timeout`` so a body scan cannot hang."""
        async with self._transaction() as (conn, cur):
            await conn.execute(  # type: ignore[attr-defined]
                f"SET LOCAL statement_timeout = '{int(timeout_ms)}ms'"
            )
            await cur.execute(query, args)
            return await cur.fetchall()

    async def search_messages_for_user(
        self,
        *,
        user_id: str,
        query: str,
        before_last_event_at: datetime | None = None,
        before_id: str | None = None,
        since: datetime | None = None,
        limit: int = 50,
        body_scan_timeout_ms: int = MESSAGE_SEARCH_BODY_TIMEOUT_MS,
    ) -> MessageSearchResult:
        """Find sessions whose user/assistant messages contain ``query``.

        One row per matching session (the first matching message by
        ``seq``), newest session activity first. Tool calls and system
        prompts are out of scope — only ``user_message`` /
        ``assistant_message`` text bodies are searched.

        Fast path: ``telemetry_sessions.first_prompt_preview ILIKE``
        (all-time). Event-body scan runs when ``since`` is set AND the
        preview path returned fewer than ``limit`` rows. The body scan
        starts from ``telemetry_sessions`` (indexed by user + recency)
        so it does not seq-scan the events hypertable. A statement
        timeout aborts a slow scan and returns preview hits rather
        than hanging the MCP tool.
        """
        needle = query.strip()
        if len(needle) < 2:
            return MessageSearchResult(rows=[], body_scan="skipped")

        pattern = _ilike_contains_pattern(needle)
        preview_clauses = [
            "s.user_id = %s",
            "s.external_session_id NOT LIKE %s",
            "s.first_prompt_preview ILIKE %s ESCAPE '\\'",
        ]
        preview_args: list[Any] = [user_id, "memory:%", pattern]
        if before_last_event_at is not None and before_id is not None:
            preview_clauses.append("(s.last_event_at, s.id) < (%s, %s)")
            preview_args.extend([before_last_event_at, before_id])
        preview_args.append(limit)
        preview_rows = await self._execute(
            "SELECT s.id, s.tool, s.external_session_id, s.started_at, "
            "s.last_event_at, s.cwd, s.repo_owner, s.repo_name, s.branch, "
            "s.kind, s.nick, s.parent_external_id, s.first_prompt_preview, "
            "s.first_speaker, d.hostname AS hostname, "
            "NULL::uuid AS event_id, 0 AS seq, 'user_message' AS event_type, "
            "s.started_at AS occurred_at, s.first_prompt_preview AS message_text, "
            "1 AS match_count "
            "FROM telemetry_sessions s "
            "LEFT JOIN telemetry_devices d "
            "  ON d.id = s.device_id AND d.user_id = s.user_id "
            f"WHERE {' AND '.join(preview_clauses)} "
            "ORDER BY s.last_event_at DESC NULLS LAST, s.id DESC "
            "LIMIT %s",
            tuple(preview_args),
        )

        event_rows: list[Any] = []
        body_scan = "skipped"
        if since is not None and len(preview_rows) < limit:
            body_scan = "complete"
            type_placeholders = ", ".join(["%s"] * len(_MESSAGE_EVENT_TYPES))
            event_clauses = [
                "s.user_id = %s",
                "s.external_session_id NOT LIKE %s",
                f"e.type IN ({type_placeholders})",
                "msg.message_text ILIKE %s ESCAPE '\\'",
                "s.last_event_at >= %s",
                "e.occurred_at >= %s",
            ]
            event_args: list[Any] = [
                user_id,
                "memory:%",
                *_MESSAGE_EVENT_TYPES,
                pattern,
                since,
                since,
            ]
            if preview_rows:
                id_placeholders = ", ".join(["%s"] * len(preview_rows))
                event_clauses.append(f"s.id NOT IN ({id_placeholders})")
                event_args.extend(str(r["id"]) for r in preview_rows)
            if before_last_event_at is not None and before_id is not None:
                event_clauses.append("(s.last_event_at, s.id) < (%s, %s)")
                event_args.extend([before_last_event_at, before_id])
            event_args.append(limit)
            # Session-first: ``ix_telemetry_sessions_user_last_event`` then
            # ``ix_telemetry_events_session_seq``. Do not scan events first.
            event_sql = (
                "SELECT * FROM ("
                "SELECT DISTINCT ON (s.id) "
                "s.id, s.tool, s.external_session_id, s.started_at, "
                "s.last_event_at, s.cwd, s.repo_owner, s.repo_name, s.branch, "
                "s.kind, s.nick, s.parent_external_id, s.first_prompt_preview, "
                "s.first_speaker, d.hostname AS hostname, "
                "e.id AS event_id, e.seq, e.type AS event_type, e.occurred_at, "
                "msg.message_text, "
                "COUNT(*) OVER (PARTITION BY s.id) AS match_count "
                "FROM telemetry_sessions s "
                "JOIN telemetry_events e ON e.session_id = s.id "
                "LEFT JOIN telemetry_devices d "
                "  ON d.id = s.device_id AND d.user_id = s.user_id "
                f"{_MESSAGE_TEXT_LATERAL} "
                f"WHERE {' AND '.join(event_clauses)} "
                "ORDER BY s.id, e.seq ASC"
                ") hits ORDER BY last_event_at DESC NULLS LAST, id DESC LIMIT %s"
            )
            try:
                event_rows = await self._execute_timed(
                    event_sql,
                    tuple(event_args),
                    timeout_ms=body_scan_timeout_ms,
                )
            except Exception as exc:
                if not _is_query_canceled(exc):
                    raise
                logger.warning(
                    "telemetry.search.body_scan_timeout",
                    user_id=user_id,
                    timeout_ms=body_scan_timeout_ms,
                )
                body_scan = "timed_out"
                event_rows = []

        merged: dict[str, dict] = {}
        for raw in [*preview_rows, *event_rows]:
            row = dict(raw)
            sid = str(row["id"])
            existing = merged.get(sid)
            if existing is None or int(row.get("seq") or 0) > int(existing.get("seq") or 0):
                merged[sid] = row
        rows = sorted(
            merged.values(),
            key=lambda r: (
                r.get("last_event_at") is not None,
                r.get("last_event_at") or datetime.min.replace(tzinfo=UTC),
                str(r["id"]),
            ),
            reverse=True,
        )[:limit]
        out: list[dict] = []
        for raw in rows:
            row = dict(raw)
            text = row.pop("message_text", "") or ""
            row["id"] = str(row["id"])
            row["event_id"] = str(row["event_id"]) if row.get("event_id") else None
            row["snippet"] = message_snippet(str(text), needle)
            row["match_count"] = int(row.get("match_count") or 1)
            out.append(row)
        return MessageSearchResult(rows=out, body_scan=body_scan)

    async def search_in_session(
        self,
        *,
        session_id: str,
        query: str,
        after_seq: int = -1,
        limit: int = 50,
        timeout_ms: int = SESSION_SEARCH_TIMEOUT_MS,
    ) -> SessionSearchResult:
        """Find events in one session whose serialized payload contains ``query``.

        Matches the *whole* serialized payload — JSON keys included —
        which is deliberately identical to what the reader's client-side
        Cmd-F does today over ``JSON.stringify(payload)``. The only
        difference is that this runs over the untruncated payload
        instead of the 500-char server-side summary the reader fetches,
        so a match past that cutoff is findable at all.

        Keyset-paginated on ``seq`` (``after_seq``), ``seq ASC``, so a
        session with more matches than ``limit`` can be walked. The scan
        is statement-timeout-bounded exactly like the cross-session body
        scan; a cancel returns ``scan="timed_out"`` with no rows rather
        than raising.

        Scoping is the caller's job: this takes a ``session_id`` it
        trusts, so the route must do its own 404-if-not-owned check
        first.
        """
        needle = query.strip()
        if len(needle) < 2:
            return SessionSearchResult(rows=[], scan="skipped")

        lowered = needle.lower()
        pattern = _ilike_contains_pattern(needle)
        sql = (
            "SELECT id, seq, type, occurred_at, "
            "position(lower(%s) in lower(payload::text)) AS match_pos, "
            "substring(payload::text from "
            f"greatest(1, position(lower(%s) in lower(payload::text)) - {_SESSION_SNIPPET_LEAD}) "
            f"for {_SESSION_SNIPPET_WIDTH}) AS snippet "
            f"FROM {self.TABLE} "
            "WHERE session_id = %s AND seq > %s AND payload::text ILIKE %s ESCAPE '\\' "
            "ORDER BY seq ASC LIMIT %s"
        )
        try:
            raw_rows = await self._execute_timed(
                sql,
                (lowered, lowered, session_id, after_seq, pattern, limit),
                timeout_ms=timeout_ms,
            )
        except Exception as exc:
            if not _is_query_canceled(exc):
                raise
            logger.warning(
                "telemetry.search.session_scan_timeout",
                session_id=session_id,
                timeout_ms=timeout_ms,
            )
            return SessionSearchResult(rows=[], scan="timed_out")

        out: list[dict] = []
        for raw in raw_rows:
            row = dict(raw)
            match_pos = int(row.pop("match_pos", 0) or 0)
            snippet, offset, match_length = _session_snippet(
                str(row.pop("snippet", "") or ""),
                needle,
                match_pos=match_pos,
            )
            row["id"] = str(row["id"])
            row["seq"] = int(row["seq"])
            row["snippet"] = snippet
            row["snippet_offset"] = offset
            row["match_length"] = match_length
            out.append(row)
        return SessionSearchResult(rows=out, scan="complete")
