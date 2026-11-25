"""Full-text search over the L1 session text (telemetry migration 024).

``telemetry_session_text`` holds one redacted natural-language unit per row —
a human prompt, a parent agent's brief, assistant text, a compaction summary,
readable reasoning — with a stored ``tsvector`` behind a GIN index
(:mod:`neura.telemetry.session_text_derivation` writes it). Two reads live
here:

* :meth:`TelemetrySessionTextRepository.search_families` — cross-session
  search. ``websearch_to_tsquery`` + ``ts_rank_cd`` over the matching units
  (at most :data:`MAX_RANKED_CANDIDATES` of them), rolled up to the session
  *family* (the subagent / spawn tree under one root), best-matching units
  per family with ``ts_headline`` snippets. No lookback cap and no ``ILIKE``
  body scan: the GIN index answers, a request deadline bounds the
  pathological query (a term in every unit), and at most
  :data:`SEARCH_CONCURRENCY` searches hold telemetry-pool connections at
  once. Each result says how much of the corpus it covered
  (:class:`SearchCoverage`): sessions still under older rules, sessions with
  text the projection has not reached, and when the projection last ran.
* :meth:`TelemetrySessionTextRepository.search_in_session` — the reader's
  in-session search. Matches the session's units by full text *or* literal
  substring (a path fragment or error code is not a word), so JSON keys in
  raw payloads no longer match. Events past the session's projection
  watermark — the hour since the last projection, a session the job has not
  reached, or one whose rows predate the current rule version — are searched
  in their raw message text instead: paged by ``seq`` with no text predicate,
  redacted, and only then matched, so a live session stays searchable
  without the search becoming an oracle for redacted secrets (neither which
  rows come back, nor the resume cursor, nor how long the scan takes depends
  on what the raw text held). An optional speaker set applies to both halves.
* :meth:`TelemetrySessionTextRepository.list_turns` — the user-turn rail.
  Human turns only (``parent_agent`` is not a user turn), one per ``seq``,
  with the first assistant reply before the next human turn.

Snippets are plain text plus highlight spans in UTF-16 code units — the unit
JavaScript's ``String.slice`` indexes by, matching the in-session contract
(:func:`_utf16_len`). Everything returned
is redacted: L1 rows are stored redacted, and raw tail text passes through
:func:`neura.telemetry.redaction.redact_text` before it is windowed, so a
window edge can never cut a secret in half and leak the remainder.

``visibility`` on the rows is reserved for per-session controls and is not
read here (team sees everything, D2).
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import weakref
from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

import structlog

from neura.db.repositories.base import BaseRepository
from neura.db.repositories.telemetry_repo import _is_query_canceled, _is_undefined_table
from neura.telemetry.redacted_cut import drop_partial_token
from neura.telemetry.redaction import REDACTION_VERSION, redact_text
from neura.telemetry.repo_catalog import canonicalize, is_canonical_sql, matches_repo_sql
from neura.telemetry.session_digest import scrub_stored_digest
from neura.telemetry.session_text import (
    RULE_VERSION,
    SessionContext,
    extract_units,
    is_harness_text,
)
from neura.telemetry.session_text_derivation import STATE_COMPUTED_THROUGH, TextSession
from neura.telemetry.transcript_types import FamilySearchScan, SessionSearchScan

logger = structlog.get_logger(__name__)

#: Cross-session search budget. The GIN index answers ordinary queries in
#: milliseconds; this only bounds a query whose terms match most of the
#: corpus (every unit ranks, then aggregates), which is better refused than
#: left holding a pool connection.
SEARCH_TIMEOUT_MS = 8_000
#: In-session search reads one session (primary key leads with
#: ``session_id``), plus the unprojected tail of its raw events.
SESSION_SEARCH_TIMEOUT_MS = 5_000
#: Best-matching units returned per family.
MATCHES_PER_FAMILY = 3
#: Shortest query either search runs; shorter returns ``scan="skipped"``.
MIN_QUERY_CHARS = 2
#: User-turn rail preview: stored text collapsed to one line and cut here.
#: The text is already redacted; the cut does not redact again.
TURN_PREVIEW_CHARS = 180

#: Highlight markers handed to ``ts_headline``. Private-use code points, so
#: they cannot collide with anything a transcript plausibly contains; they are
#: stripped back out by :func:`parse_headline`.
HL_START = "\ue000"
HL_STOP = "\ue001"
#: Two fragments of up to 30 words around the best matches. Fragments are
#: joined with an ellipsis so a snippet never pretends to be one sentence.
HEADLINE_OPTIONS = (
    f"StartSel={HL_START}, StopSel={HL_STOP}, MaxWords=30, MinWords=12, "
    'ShortWord=2, MaxFragments=2, FragmentDelimiter=" … "'
)
#: Literal-match window for the in-session snippet: characters of context
#: before the match, and total width.
WINDOW_LEAD = 120
WINDOW_WIDTH = 320

_MARKER_SPLIT_RE = re.compile(f"({HL_START}|{HL_STOP})")

#: Event types whose raw message text the unprojected tail is searched in.
_MESSAGE_EVENT_TYPES = ("user_message", "assistant_message")

#: Longest stretch of one not-yet-projected message the tail scan redacts and
#: matches. Redaction is CPU-bound regex holding the GIL; a bound per message
#: keeps one batch from running seconds past the request's budget. A match
#: past it is found once the projection reaches the event (L1 has no cap).
TAIL_TEXT_CAP = 16_384
#: Block types holding message prose: Claude / Grok ``text``, Codex
#: ``input_text`` / ``output_text``.
_TAIL_BLOCK_TYPES = ("text", "input_text", "output_text")


def _json_str(path: str) -> str:
    """``payload#>>path`` when that is a non-empty JSON string, else NULL —
    never the JSON text of an object or array."""
    return (
        f"CASE WHEN jsonb_typeof(e.payload#>'{path}') = 'string' "
        f"THEN NULLIF(e.payload#>>'{path}', '') END"
    )


_BLOCK_TYPES_SQL = ", ".join(f"'{t}'" for t in _TAIL_BLOCK_TYPES)
#: Where a message keeps its body as one string, first match wins.
_SINGLE_TEXT_SQL = ",\n        ".join(
    _json_str(path)
    for path in (
        "{text}",
        "{message,content}",
        "{payload,text}",
        "{payload,message}",
        "{payload,content}",
        "{content}",
    )
)

# Pulls only the spoken/written message body — never tool names, paths, or
# raw JSON keys: the text of the events the L1 session text has not
# projected yet. One array element per text block, each cut to
# TAIL_TEXT_CAP + 1 characters (the +1 tells a cut block from one that fit):
# blocks are redacted one at a time and joined as L1 joins them, so a token
# that would be redacted standing alone on its line is not glued onto the
# previous block's last line, where context-dependent rules would miss it.
_MESSAGE_TEXT_LATERAL = f"""
LEFT JOIN LATERAL (
  SELECT COALESCE(
    (
      SELECT ARRAY[left(s, {TAIL_TEXT_CAP + 1})]
      FROM (SELECT COALESCE(
        {_SINGLE_TEXT_SQL}
      ) AS s) single
      WHERE s IS NOT NULL
    ),
    (
      SELECT array_agg(left(block->>'text', {TAIL_TEXT_CAP + 1}) ORDER BY ord)
      FROM jsonb_array_elements(
        CASE
          WHEN jsonb_typeof(e.payload->'message'->'content') = 'array'
            THEN e.payload->'message'->'content'
          WHEN jsonb_typeof(e.payload->'content') = 'array'
            THEN e.payload->'content'
          WHEN jsonb_typeof(e.payload->'payload'->'content') = 'array'
            THEN e.payload->'payload'->'content'
          ELSE '[]'::jsonb
        END
      ) WITH ORDINALITY AS b(block, ord)
      WHERE jsonb_typeof(block->'text') = 'string'
        AND block->>'text' <> ''
        AND COALESCE(block->>'type', 'text') IN ({_BLOCK_TYPES_SQL})
    )
  ) AS message_blocks
) msg ON TRUE
"""

#: Raw message events read per round trip of the unprojected-tail scan. Fixed,
#: and independent of the query: the tail is paged by ``seq`` alone and
#: matched only after redaction, so how far a request scans can never depend
#: on whether the raw text matched (a guessed prefix of somebody's secret
#: would otherwise move the cursor differently from a wrong guess).
TAIL_BATCH_SIZE = 200
#: Round trips the unprojected tail may take for one page. Past this bound —
#: or past the request's time budget — the page is returned (possibly short)
#: with a resume cursor at the last event scanned.
MAX_TAIL_BATCHES = 10
#: Least time worth starting another tail batch with; below it the scan stops
#: and hands back its cursor instead of starting a statement doomed to cancel.
MIN_BATCH_BUDGET_MS = 100
#: How long a coverage count (:class:`SearchCoverage`) is reused per filter
#: set. The counts move only as ingest and the hourly projection run.
COVERAGE_TTL_S = 60.0
#: Coverage counts cached at once (one per distinct filter set).
MAX_COVERAGE_ENTRIES = 256
#: ``{(rule version, filter key): (monotonic expiry, coverage)}``, process-wide.
_coverage_cache: dict[tuple[Any, ...], tuple[float, SearchCoverage]] = {}
#: Searches (cross-session or in-session) that may hold a telemetry-pool
#: connection at once, per process. The pool (``telemetry_pool``, max 10) is
#: shared with ``/events`` ingest and the projection job: type-ahead and an
#: agent's fan-out must not be able to take all of it. A search that cannot
#: get a slot within its budget answers ``timed_out``.
SEARCH_CONCURRENCY = 3
#: Most matching units one cross-session search ranks. Ranking is per unit
#: (``ts_rank_cd`` on every match, before the family rollup and the page), so
#: a term in a large share of the corpus would otherwise rank all of it on
#: every page. Past the cap the ranking covers an arbitrary subset and the
#: result says so (``capped``, ``scan="partial"``).
MAX_RANKED_CANDIDATES = 50_000
#: One slot semaphore per event loop (tests run several loops in a process).
_search_slots: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)


def _ilike_contains_pattern(query: str) -> str:
    """Turn a user query into an ESCAPE-'\\\\' ILIKE '%query%' pattern."""
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _utf16_len(text: str) -> int:
    """Length of ``text`` in UTF-16 code units.

    The offset contract with the reader is defined in UTF-16 code units,
    NOT Python code points, because the only consumer is JavaScript
    ``String.prototype.slice`` — and JS strings are indexed in UTF-16.
    The two agree for the BMP and diverge by one unit per astral
    character (emoji, which Claude transcripts carry routinely).
    """
    return len(text.encode("utf-16-le")) // 2


@dataclass(frozen=True)
class FamilySearchFilters:
    """Facets of a cross-session search. Every one narrows; none widens.

    ``user_id`` is the owner filter (``scope=mine`` sets it to the caller).
    ``repo_name`` is a repository facet key: a catalog repository
    (:mod:`neura.telemetry.repo_catalog`) matches every spelling telemetry
    uses for it, any other key its stored spelling case-insensitively.
    ``repo_name_is_null`` selects units whose session has no catalog
    repository (none, or a name like ``workspace`` the facets hide). ``branch`` matches
    any branch the unit's session or its family root was on: the unit's own
    copy, either record branch, or a ``telemetry_session_branches`` row (see
    :func:`_unit_candidates`; :func:`_coverage_branch` for the coverage
    count, :func:`_digest_branch_clause` for digests). ``speakers`` keeps units
    spoken by any of the listed speakers. ``since`` / ``until`` bound the
    unit's ``occurred_at`` (``until`` exclusive). ``has_pr`` keeps families
    in which some projected session has a linked pull request.
    """

    user_id: str | None = None
    repo_name: str | None = None
    repo_name_is_null: bool = False
    branch: str | None = None
    tool: str | None = None
    speakers: tuple[str, ...] = ()
    since: datetime | None = None
    until: datetime | None = None
    has_pr: bool = False


@dataclass
class FamilyMatch:
    """One matching unit inside a family hit."""

    session_id: str
    seq: int
    unit_index: int
    speaker: str
    occurred_at: datetime | None
    rank: float
    snippet: str
    #: ``(offset, length)`` spans in UTF-16 code units within ``snippet``.
    highlights: list[tuple[int, int]] = field(default_factory=list)
    event_id: str | None = None
    event_type: str | None = None


@dataclass
class FamilyDigest:
    """The family's digest (telemetry migration 025), as a search hit shows it.

    ``title`` labels the family whenever it has a digest; ``snippet`` /
    ``highlights`` are set only when the digest itself matched the query
    (``matched``).
    """

    title: str
    outcome: str
    matched: bool = False
    snippet: str = ""
    #: ``(offset, length)`` spans in UTF-16 code units within ``snippet``.
    highlights: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class FamilyHit:
    """One session family, with its best-matching units (best first).

    ``matches`` is empty when only the family's digest matched.
    """

    family_root_session_id: str
    best_rank: float
    match_count: int
    session_count: int
    last_match_at: datetime | None
    matches: list[FamilyMatch] = field(default_factory=list)
    digest: FamilyDigest | None = None


@dataclass(frozen=True)
class SearchCoverage:
    """What a cross-session search could not see, in the search's own scope.

    * ``stale_sessions`` — projected under older redaction / extraction rules;
      left out of the ranking until the stale sweep re-projects them.
    * ``pending_sessions`` — text the ranking cannot see yet: activity past
      the session's projection watermark (the projection runs hourly), a
      session never projected (backlog, the job disabled, before the first
      backfill), or a projection that failed, was purged or is mid-rebuild.
    * ``indexed_through`` — when the hourly projection last completed: text
      ingested before it is searchable unless its session is counted above.

    Counted over the sessions the search's owner / repo / branch / tool /
    window filters select (a speaker or ``has_pr`` facet is not applied, so
    the counts can only over-state what is missing).
    """

    stale_sessions: int = 0
    pending_sessions: int = 0
    indexed_through: datetime | None = None
    #: Digests in scope stored under an older redaction version: left out of
    #: the ranking until the hourly re-scrub reaches them, so a family that
    #: matches only in its digest may be missing. Counted with the ranking
    #: (never cached), and only while the digest table exists.
    stale_digests: int = 0

    @property
    def gaps(self) -> bool:
        return self.stale_sessions > 0 or self.pending_sessions > 0 or self.stale_digests > 0


@dataclass
class FamilySearchResult:
    """A page of families. ``total`` counts every matching family.

    ``scan`` is a :data:`~neura.telemetry.transcript_types.FamilySearchScan`:
    ``partial`` when :class:`SearchCoverage` reports sessions the ranking
    could not see, or when the query matched more than
    :data:`MAX_RANKED_CANDIDATES` units and only that many were ranked
    (``capped``).
    """

    hits: list[FamilyHit]
    total: int
    scan: FamilySearchScan
    coverage: SearchCoverage = field(default_factory=SearchCoverage)
    capped: bool = False

    @property
    def stale_sessions(self) -> int:
        return self.coverage.stale_sessions

    @property
    def pending_sessions(self) -> int:
        return self.coverage.pending_sessions

    @property
    def indexed_through(self) -> datetime | None:
        return self.coverage.indexed_through

    @property
    def stale_digests(self) -> int:
        return self.coverage.stale_digests


@dataclass
class InSessionSearchResult:
    """In-session hits (seq ASC) plus whether the scan finished.

    ``resume_after_seq`` is set when the tail scan stopped before reaching
    the end of the session without filling the page — at
    :data:`MAX_TAIL_BATCHES` or the request's time budget (``scan="partial"``),
    or on a statement timeout after some progress (``scan="timed_out"``): the
    page may be short, and the next one starts after that seq rather than
    ending the search. ``scan="complete"`` never carries a resume cursor.
    """

    rows: list[dict[str, Any]]
    scan: SessionSearchScan
    resume_after_seq: int | None = None


def parse_headline(raw: str) -> tuple[str, list[tuple[int, int]]]:
    """Strip ``ts_headline`` markers; return the text and highlight spans.

    Whitespace runs collapse to one space first (fragments keep the source's
    newlines and indentation, which a one-line snippet cannot show). Spans are
    ``(offset, length)`` in UTF-16 code units; an unclosed marker is dropped.
    """
    collapsed = " ".join(raw.split())
    parts: list[str] = []
    highlights: list[tuple[int, int]] = []
    position = 0
    opened: int | None = None
    for part in _MARKER_SPLIT_RE.split(collapsed):
        if part == HL_START:
            opened = position
        elif part == HL_STOP:
            if opened is not None and position > opened:
                highlights.append((opened, position - opened))
            opened = None
        elif part:
            parts.append(part)
            position += _utf16_len(part)
    return "".join(parts), highlights


def link_query(snippet: str, highlights: list[tuple[int, int]], query: str) -> str:
    """The ``q`` a deep link to a cross-session match carries: its highlighted words.

    The transcript's find (:meth:`TelemetrySessionTextRepository.search_in_session`)
    reads ``q`` as plain words, all required, never as the cross-session
    search's web-style operators: ``redis -wip`` would ask for "wip" too and
    ``redis or valkey`` for both words, missing the very unit the link opens.
    The highlighted words are in that unit by construction. With no usable
    spans it falls back to ``query``. Spans are UTF-16 code units.
    """
    units = snippet.encode("utf-16-le")
    words: dict[str, str] = {}
    for offset, length in highlights:
        if length <= 0 or offset < 0 or 2 * (offset + length) > len(units):
            continue
        word = units[2 * offset : 2 * (offset + length)].decode("utf-16-le", errors="ignore")
        words.setdefault(word.lower(), word)
    return " ".join(words.values()) or query


def window_snippet(text: str, needle: str) -> tuple[str, int, int] | None:
    """A window around the first case-insensitive literal ``needle`` in ``text``.

    Returns ``(snippet, offset, match_length)`` — offsets in UTF-16 code
    units, the match measured as it appears in the whitespace-collapsed text —
    or ``None`` when the needle does not occur. Call it on redacted text only.
    """
    collapsed = " ".join(text.split())
    target = " ".join(needle.split())
    if not collapsed or not target:
        return None
    found = re.search(re.escape(target), collapsed, re.IGNORECASE)
    if found is None:
        return None
    start = max(0, found.start() - WINDOW_LEAD)
    end = min(len(collapsed), max(start + WINDOW_WIDTH, found.end()))
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(collapsed) else ""
    snippet = f"{prefix}{collapsed[start:end]}{suffix}"
    offset = _utf16_len(prefix + collapsed[start : found.start()])
    return snippet, offset, _utf16_len(found.group(0))


def _head_snippet(text: str) -> str:
    """The opening of ``text`` when a unit matched without a usable window."""
    collapsed = " ".join(text.split())
    if len(collapsed) <= WINDOW_WIDTH:
        return collapsed
    return collapsed[:WINDOW_WIDTH] + "…"


def _one_line(text: object, *, limit: int = TURN_PREVIEW_CHARS) -> str:
    """Stored text as one line, cut to ``limit`` characters. Does not redact."""
    return " ".join(str(text or "").split())[:limit]


def _payload_dict(payload: object) -> dict[str, Any]:
    """A telemetry payload as a dict. asyncpg returns jsonb as text."""
    if isinstance(payload, str):
        try:
            parsed = json.loads(payload)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    if isinstance(payload, dict):
        return payload
    return {}


def tail_speaker_context(row: dict[str, Any]) -> SessionContext:
    """Speaker context for one unprojected tail event.

    Uses :attr:`TextSession.context`, the same parent rule the projection
    stores under. A raw ``parent_external_id`` would mark a Codex fork and a
    UUID-named Claude session as a child, and ``speaker=human`` would drop
    prompts the projection keeps as human.
    """
    parent = row.get("parent_external_id")
    originator = row.get("originator")
    kind = row.get("kind")
    return TextSession(
        id=str(row.get("id") or ""),
        user_id="",
        tool=str(row.get("tool") or ""),
        external_session_id=str(row.get("external_session_id") or ""),
        kind=kind if isinstance(kind, str) else None,
        parent_external_id=str(parent) if parent else None,
        originator=str(originator) if originator else None,
    ).context


def _unit_speakers(event_type: object, payload: object, ctx: SessionContext) -> frozenset[str]:
    """Speakers :func:`extract_units` would store for one raw event."""
    mapping = _payload_dict(payload)
    if not mapping:
        return frozenset()
    return frozenset(
        speaker for speaker, _text in extract_units(str(event_type or ""), mapping, ctx)
    )


class TelemetrySessionTextRepository(BaseRepository):
    """Reads over ``telemetry_session_text`` / ``telemetry_session_text_state``."""

    TABLE = "telemetry_session_text"

    async def _timed(
        self, statements: list[tuple[str, tuple[Any, ...]]], *, timeout_ms: int
    ) -> list[list[dict]]:
        """Run SELECTs in one transaction under ``SET LOCAL statement_timeout``."""
        out: list[list[dict]] = []
        async with self._transaction() as (conn, cur):
            await conn.execute(  # type: ignore[attr-defined]
                f"SET LOCAL statement_timeout = '{int(timeout_ms)}ms'"
            )
            for query, args in statements:
                await cur.execute(query, args)  # type: ignore[attr-defined]
                out.append(await cur.fetchall())  # type: ignore[attr-defined]
        return out

    async def search_families(
        self,
        *,
        query: str,
        filters: FamilySearchFilters | None = None,
        offset: int = 0,
        limit: int = 30,
        matches_per_family: int = MATCHES_PER_FAMILY,
        timeout_ms: int = SEARCH_TIMEOUT_MS,
    ) -> FamilySearchResult:
        """Rank session families by their best-matching units and their digest.

        A family's score is its best unit rank (``ts_rank_cd`` with length
        normalisation, so a 20k-character unit does not outrank a precise
        sentence by bulk) plus its digest's rank (title, goal and page,
        weighted in that order): a family whose digest also matches outranks
        one that only mentions the words, and a family matching *only* in its
        digest — the concept, in words its transcript never used — is a hit
        too (with no unit matches). Families then order by latest match and
        id — a total order, so ``offset`` pages are stable while the corpus
        is. Pass ``limit + 1`` to learn whether another page exists.

        ``timeout_ms`` bounds the whole request — the wait for a search slot
        (:data:`SEARCH_CONCURRENCY`), the probe and the ranking share it.
        """
        needle = query.strip()
        if len(needle) < MIN_QUERY_CHARS:
            return FamilySearchResult(hits=[], total=0, scan="skipped")
        f = filters or FamilySearchFilters()
        page_args = (max(0, offset), max(1, limit), max(1, matches_per_family))
        deadline = time.monotonic() + timeout_ms / 1000
        try:
            async with _search_slot(deadline) as acquired:
                if not acquired:
                    logger.warning(
                        "telemetry.session_text.search_busy",
                        concurrency=SEARCH_CONCURRENCY,
                        timeout_ms=timeout_ms,
                    )
                    return FamilySearchResult(hits=[], total=0, scan="timed_out")
                # The probe runs alone first: a query it rejects never reaches
                # the ranking statement, which would otherwise rank the corpus.
                nodes, indexable, coverage = await self._probe(
                    needle, f, timeout_ms=_remaining_ms(deadline)
                )
                if nodes == 0 or not indexable:
                    # Nothing but stop words / punctuation matches nothing; a
                    # negation alone (``-wip``) matches nearly everything and
                    # no index can answer it. Say so rather than "no results"
                    # or a corpus-wide rank that ends in the statement timeout.
                    return FamilySearchResult(hits=[], total=0, scan="skipped")
                sql, args = _family_search_sql(self.TABLE, needle, f, page_args)
                try:
                    # The stale-digest count first, so the ranking stays last.
                    stale_rows, rows = await self._timed(
                        [_stale_digests_statement(f), (sql, args)],
                        timeout_ms=_remaining_ms(deadline),
                    )
                except Exception as exc:
                    if not _is_undefined_table(exc):
                        raise
                    # Digests (telemetry migration 025) not applied here yet:
                    # rank the units alone rather than failing the search.
                    logger.warning("telemetry.session_text.search_without_digests")
                    sql, args = _family_search_sql(self.TABLE, needle, f, page_args, digests=False)
                    (rows,) = await self._timed([(sql, args)], timeout_ms=_remaining_ms(deadline))
                else:
                    stale_digests = int((stale_rows[0] if stale_rows else {}).get("stale") or 0)
                    if stale_digests:
                        coverage = replace(coverage, stale_digests=stale_digests)
        except Exception as exc:
            if _is_undefined_table(exc):
                return FamilySearchResult(hits=[], total=0, scan="unavailable")
            if not _is_query_canceled(exc):
                raise
            logger.warning(
                "telemetry.session_text.search_timeout",
                timeout_ms=timeout_ms,
                scoped_to_user=f.user_id is not None,
            )
            return FamilySearchResult(hits=[], total=0, scan="timed_out")

        hits: dict[str, FamilyHit] = {}
        total = 0
        capped = False
        for row in rows:
            family_id = str(row["family_id"])
            total = int(row.get("total") or 0)
            # Either side past its cap (each fetches one extra row to say so).
            capped = (
                capped
                or int(row.get("candidates") or 0) > MAX_RANKED_CANDIDATES
                or int(row.get("digest_candidates") or 0) > MAX_RANKED_CANDIDATES
            )
            hit = hits.get(family_id)
            if hit is None:
                hit = FamilyHit(
                    family_root_session_id=family_id,
                    best_rank=float(row.get("best_rank") or 0.0),
                    match_count=int(row.get("match_count") or 0),
                    session_count=int(row.get("session_count") or 0),
                    last_match_at=row.get("last_match_at"),
                    digest=_family_digest(row),
                )
                hits[family_id] = hit
            if row.get("session_id") is None:
                # A family matching only in its digest has no unit rows.
                continue
            snippet, highlights = parse_headline(str(row.get("headline") or ""))
            hit.matches.append(
                FamilyMatch(
                    session_id=str(row["session_id"]),
                    seq=int(row["seq"]),
                    unit_index=int(row.get("unit_index") or 0),
                    speaker=str(row.get("speaker") or ""),
                    occurred_at=row.get("occurred_at"),
                    rank=float(row.get("rank") or 0.0),
                    snippet=snippet,
                    highlights=highlights,
                    event_id=row.get("event_id"),
                    event_type=row.get("event_type"),
                )
            )
        # Sessions and digests under older rules are not ranked at all (they
        # may hold what the current rules redact), and text past a session's
        # projection is not in L1 yet: until all are caught up — and when
        # only a capped subset of the matches was ranked — a miss is not
        # proof of absence.
        return FamilySearchResult(
            hits=list(hits.values()),
            total=total,
            scan="partial" if coverage.gaps or capped else "complete",
            coverage=coverage,
            capped=capped,
        )

    async def _probe(
        self, needle: str, filters: FamilySearchFilters, *, timeout_ms: int
    ) -> tuple[int, bool, SearchCoverage]:
        """``(tsquery nodes, index-answerable, coverage)`` for a query.

        ``querytree`` is ``T`` when nothing in the query can use the GIN
        index — a lone negation. The coverage (:class:`SearchCoverage`) is
        cached per filter set for :data:`COVERAGE_TTL_S`.
        """
        probe = (
            "SELECT numnode(q)::int AS nodes, querytree(q) <> 'T' AS indexable "
            "FROM websearch_to_tsquery('english', %s) AS q"
        )
        statements: list[tuple[str, tuple[Any, ...]]] = [(probe, (needle,))]
        now = time.monotonic()
        cache_key, coverage_sql, coverage_args = _coverage_statement(filters)
        cached = _coverage_cache.get(cache_key)
        coverage: SearchCoverage | None = None
        if cached is not None and cached[0] > now:
            coverage = cached[1]
        else:
            statements.append((coverage_sql, coverage_args))
        results = await self._timed(statements, timeout_ms=timeout_ms)
        if coverage is None:
            # An aggregate without GROUP BY: always exactly one row.
            row = results[1][0]
            coverage = SearchCoverage(
                stale_sessions=int(row["stale"]),
                pending_sessions=int(row["pending"]),
                indexed_through=row["indexed_through"],
            )
            _remember_coverage(cache_key, now + COVERAGE_TTL_S, coverage)
        probe_row = results[0][0]
        return int(probe_row["nodes"]), bool(probe_row["indexable"]), coverage

    async def projected_seq(self, session_id: str) -> int:
        """The session's projection watermark; ``-1`` when it has none.

        Also ``-1`` when the stored rows were produced under an older
        :data:`~neura.telemetry.session_text.RULE_VERSION`: until the job
        re-projects the session, its L1 rows may hold what the current rules
        redact, so in-session search reads the raw events (redacted now)
        instead.
        """
        try:
            rows = await self._execute(
                "SELECT projected_seq, rule_version FROM telemetry_session_text_state "
                "WHERE session_id = %s::uuid",
                (session_id,),
            )
        except Exception as exc:
            if _is_undefined_table(exc):
                return -1
            raise
        if not rows or rows[0].get("projected_seq") is None:
            return -1
        if rows[0].get("rule_version") != RULE_VERSION:
            return -1
        return int(rows[0]["projected_seq"])

    async def list_turns(
        self,
        *,
        session_id: str,
        after_seq: int = -1,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Human turns in one session, ``seq`` ASC, one row per ``seq``.

        The lowest ``unit_index`` at that seq is the turn. ``text`` and
        ``assistant_text`` are the stored redacted text, collapsed to one
        line and cut to :data:`TURN_PREVIEW_CHARS` (not redacted again).
        ``assistant_text`` is the first assistant unit with ``seq`` greater
        than the turn and less than the next human turn in the session, or
        ``None``. ``parent_agent`` is not a turn and does not end the window.

        One extra human row is read so the last returned turn still stops
        before the next human, which may sit on the following page. Rows
        projected under an older rule version are not served: they may hold
        text the current rules redact, and this read has no raw-tail
        fallback. Nothing projected (or the table not migrated) is ``[]``.
        """
        # ``lead`` runs over the extra row; the outer filter drops it.
        sql = f"""
WITH human AS (
  SELECT DISTINCT ON (t.seq) t.seq, t.occurred_at, t.text
  FROM {self.TABLE} t
  WHERE t.session_id = %s::uuid
    AND t.seq > %s
    AND t.speaker = 'human'
    AND EXISTS (
      SELECT 1 FROM telemetry_session_text_state st
      WHERE st.session_id = t.session_id AND st.rule_version = %s
    )
  ORDER BY t.seq, t.unit_index
  LIMIT %s
),
bounded AS (
  SELECT seq, occurred_at, text,
         lead(seq) OVER (ORDER BY seq) AS next_human_seq,
         row_number() OVER (ORDER BY seq) AS n
  FROM human
)
SELECT b.seq, b.occurred_at, b.text,
       (
         SELECT a.text
         FROM {self.TABLE} a
         WHERE a.session_id = %s::uuid
           AND a.speaker = 'assistant'
           AND a.seq > b.seq
           AND (b.next_human_seq IS NULL OR a.seq < b.next_human_seq)
         ORDER BY a.seq, a.unit_index
         LIMIT 1
       ) AS assistant_text
FROM bounded b
WHERE b.n <= %s
ORDER BY b.seq
"""
        args = (session_id, after_seq, RULE_VERSION, limit + 1, session_id, limit)
        try:
            rows = await self._execute(sql, args)
        except Exception as exc:
            if _is_undefined_table(exc):
                return []
            raise
        out: list[dict[str, Any]] = []
        for row in rows:
            assistant = row.get("assistant_text")
            preview = _one_line(assistant) if assistant is not None else None
            if preview == "":
                preview = None
            out.append(
                {
                    "seq": int(row["seq"]),
                    "occurred_at": row.get("occurred_at"),
                    "speaker": "human",
                    "text": _one_line(row.get("text")),
                    "assistant_text": preview,
                }
            )
        return out

    async def search_in_session(
        self,
        *,
        session_id: str,
        query: str,
        after_seq: int = -1,
        limit: int = 50,
        timeout_ms: int = SESSION_SEARCH_TIMEOUT_MS,
        speakers: Collection[str] | None = None,
    ) -> InSessionSearchResult:
        """Hits in one session, one per source event, ``seq`` ASC.

        Rows are ``{id, seq, type, occurred_at, speaker, snippet,
        snippet_offset, match_length}`` — the in-session contract, where
        ``id`` is the source event and ``snippet_offset`` / ``match_length``
        locate the (first) highlighted match in UTF-16 code units, or ``-1``
        when the snippet carries none.

        Projected events (``seq`` up to the watermark) are matched in L1:
        full text or literal substring, the literal match preferred for the
        snippet. Later events have their raw user / assistant message text
        redacted, then matched by literal substring (:meth:`_tail_hits`).
        ``speakers``, when set, keeps only those speakers on both halves.
        The tail has no stored speaker, so each raw event is classified with
        :func:`neura.telemetry.session_text.extract_units` (the projection's
        rules, not a second copy). An event that extracts to nothing, or only
        to a speaker outside the set, is not a hit. ``None`` searches every
        speaker, tail included, exactly as before.
        ``timeout_ms`` bounds the whole request, not each statement.
        Keyset-paginated on ``after_seq`` (see
        :attr:`InSessionSearchResult.resume_after_seq`); scoping is the
        caller's job.
        """
        needle = query.strip()
        if len(needle) < MIN_QUERY_CHARS:
            return InSessionSearchResult(rows=[], scan="skipped")
        allowed = tuple(dict.fromkeys(speakers)) if speakers else None
        # One budget for the whole request: every statement gets what is left
        # of it, so up to MAX_TAIL_BATCHES round trips cannot each take a
        # fresh ``timeout_ms``. The wait for a search slot spends it too.
        deadline = time.monotonic() + timeout_ms / 1000
        async with _search_slot(deadline) as acquired:
            if not acquired:
                logger.warning(
                    "telemetry.session_text.session_search_busy",
                    session_id=session_id,
                    concurrency=SEARCH_CONCURRENCY,
                )
                return InSessionSearchResult(rows=[], scan="timed_out")
            return await self._search_in_session(
                session_id=session_id,
                needle=needle,
                after_seq=after_seq,
                limit=limit,
                timeout_ms=timeout_ms,
                deadline=deadline,
                speakers=allowed,
            )

    async def _search_in_session(
        self,
        *,
        session_id: str,
        needle: str,
        after_seq: int,
        limit: int,
        timeout_ms: int,
        deadline: float,
        speakers: tuple[str, ...] | None,
    ) -> InSessionSearchResult:
        pattern = _ilike_contains_pattern(needle)
        watermark = await self.projected_seq(session_id)
        rows: list[dict[str, Any]] = []
        tail = _TailScan(cursor=max(after_seq, watermark))
        try:
            if after_seq < watermark:
                rows.extend(
                    await self._l1_hits(
                        session_id=session_id,
                        needle=needle,
                        pattern=pattern,
                        after_seq=after_seq,
                        watermark=watermark,
                        limit=limit,
                        timeout_ms=_remaining_ms(deadline),
                        speakers=speakers,
                    )
                )
            if len(rows) < limit:
                await self._tail_hits(
                    rows,
                    tail,
                    session_id=session_id,
                    needle=needle,
                    limit=limit,
                    deadline=deadline,
                    speakers=speakers,
                )
        except Exception as exc:
            if not _is_query_canceled(exc):
                raise
            logger.warning(
                "telemetry.session_text.session_search_timeout",
                session_id=session_id,
                timeout_ms=timeout_ms,
            )
            # Rows found before the cancel are served. The cursor resumes past
            # the tail events already scanned — only when that is progress, so
            # a client following it can never be handed its own request back.
            resume = tail.cursor if tail.started and tail.cursor > after_seq else None
            return InSessionSearchResult(rows=rows, scan="timed_out", resume_after_seq=resume)
        if tail.resume and tail.cursor <= after_seq:
            # Out of budget before the tail moved: nothing to resume from.
            return InSessionSearchResult(rows=rows, scan="timed_out")
        if tail.resume:
            # Stopped at the batch or time bound with events left unread: the
            # page is "so far", never "the whole session".
            return InSessionSearchResult(rows=rows, scan="partial", resume_after_seq=tail.cursor)
        return InSessionSearchResult(rows=rows, scan="complete")

    async def _l1_hits(
        self,
        *,
        session_id: str,
        needle: str,
        pattern: str,
        after_seq: int,
        watermark: int,
        limit: int,
        timeout_ms: int,
        speakers: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        # Pick the unit per event first, headline only the page: ts_headline
        # is the expensive part and must not run for every candidate unit.
        # A find-in-transcript reads the query as text, never as operators:
        # ``websearch_to_tsquery`` would turn ``-rf`` into "not rf" and match
        # nearly every unit. ``plainto_tsquery`` keeps stemming and ANDs the
        # words at any position, so every hit the cross-session search found
        # (an AND of the same words) is found again on the deep link it opens.
        # A phrase parser would drop non-adjacent words and show 0 matches.
        # Its `or` / `-term` operators are not read here, so a deep link
        # carries the hit's highlighted words instead (:func:`link_query`).
        speaker_clause = ""
        speaker_args: tuple[Any, ...] = ()
        if speakers:
            speaker_clause = "\n    AND t.speaker = ANY(%s::text[])"
            speaker_args = (list(speakers),)
        sql = f"""
WITH p AS (SELECT plainto_tsquery('english', %s) AS tsq),
m AS (
  SELECT DISTINCT ON (t.seq) t.session_id, t.seq, t.unit_index
  FROM {self.TABLE} t CROSS JOIN p
  WHERE t.session_id = %s::uuid AND t.seq > %s AND t.seq <= %s
    AND (t.tsv @@ p.tsq OR t.text ILIKE %s ESCAPE '\\')
    -- Before the LIMIT: a unit whose source event was purged has nothing to
    -- jump to, and dropping it after the LIMIT would end the page early.
    AND EXISTS (
      SELECT 1 FROM telemetry_events e WHERE e.session_id = t.session_id AND e.seq = t.seq
    )
    AND EXISTS (
      SELECT 1 FROM telemetry_session_text_state st
      WHERE st.session_id = t.session_id AND st.rule_version = %s
    ){speaker_clause}
  ORDER BY t.seq, (t.text ILIKE %s ESCAPE '\\') DESC, t.unit_index
  LIMIT %s
)
SELECT t.seq, t.occurred_at, t.speaker, t.text,
       ts_headline('english', t.text, p.tsq, %s) AS headline,
       ev.id::text AS event_id, ev.type AS event_type
FROM m
JOIN {self.TABLE} t
  ON t.session_id = m.session_id AND t.seq = m.seq AND t.unit_index = m.unit_index
CROSS JOIN p
LEFT JOIN LATERAL (
  SELECT e.id, e.type FROM telemetry_events e
  WHERE e.session_id = t.session_id AND e.seq = t.seq
  ORDER BY e.id LIMIT 1
) ev ON TRUE
ORDER BY t.seq
"""
        # Only reached with a watermark, so the L1 tables exist: an unmigrated
        # database reads as unprojected in :meth:`projected_seq`.
        args = (
            needle,
            session_id,
            after_seq,
            watermark,
            pattern,
            RULE_VERSION,
            *speaker_args,
            pattern,
            limit,
            HEADLINE_OPTIONS,
        )
        (raw,) = await self._timed([(sql, args)], timeout_ms=timeout_ms)
        out: list[dict[str, Any]] = []
        for row in raw:
            # Every row has a source event: the ``EXISTS`` before the LIMIT
            # drops purged ones, and the LATERAL reads the same snapshot.
            text = str(row.get("text") or "")
            window = window_snippet(text, needle)
            if window is not None:
                snippet, offset, length = window
            else:
                snippet, spans = parse_headline(str(row.get("headline") or ""))
                if not snippet:
                    snippet = _head_snippet(text)
                offset, length = spans[0] if spans else (-1, 0)
            out.append(
                {
                    "id": str(row["event_id"]),
                    "seq": int(row["seq"]),
                    "type": str(row.get("event_type") or ""),
                    "occurred_at": row.get("occurred_at"),
                    "speaker": row.get("speaker"),
                    "snippet": snippet,
                    "snippet_offset": offset,
                    "match_length": length,
                }
            )
        return out

    async def _tail_hits(
        self,
        out: list[dict[str, Any]],
        scan: _TailScan,
        *,
        session_id: str,
        needle: str,
        limit: int,
        deadline: float,
        speakers: tuple[str, ...] | None = None,
    ) -> None:
        """Append raw-tail hits to ``out`` until it holds ``limit`` rows.

        The tail is read in :data:`TAIL_BATCH_SIZE` message events by ``seq``
        with no text predicate; every message is redacted block by block (each
        block's first :data:`TAIL_TEXT_CAP` characters), and only the redacted
        text is matched. A match that lived inside a secret is never seen at
        all, and neither the hits, nor ``resume_after_seq``, nor the latency
        depend on the query: how far a request scans is set by the batch
        bound and by how long redaction takes, which is the same for a right
        guess at somebody's token as for a wrong one.

        Stops when the page fills, the tail runs out, :data:`MAX_TAIL_BATCHES`
        is reached or the request's ``deadline`` is hit — checked before each
        batch and between the rows of one, so a batch of long messages cannot
        run past it. The last two set ``scan.resume`` with ``scan.cursor`` at
        the last event redacted. Appends in place (and advances ``scan`` as it
        goes) so what was found before a statement timeout is still served.
        """
        types = ", ".join(["%s"] * len(_MESSAGE_EVENT_TYPES))
        # Payload is only needed to classify a speaker filter. Omitting it
        # keeps the unfiltered scan's statement identical.
        payload_sql = ", e.payload" if speakers else ""
        sql = (
            "SELECT e.id::text AS id, e.seq, e.type, e.occurred_at, msg.message_blocks"
            f"{payload_sql} "
            "FROM telemetry_events e "
            f"{_MESSAGE_TEXT_LATERAL} "
            f"WHERE e.session_id = %s::uuid AND e.seq > %s AND e.type IN ({types}) "
            # Codex stores every message twice; L1 keeps the response_item
            # and drops the event_msg copy, and so does the tail.
            "AND coalesce(e.payload->>'type', '') <> 'event_msg' "
            "ORDER BY e.seq ASC LIMIT %s"
        )
        ctx = SessionContext(tool="")
        seen_context = speakers is None
        allowed = set(speakers) if speakers else set()
        for _ in range(MAX_TAIL_BATCHES):
            budget = _remaining_ms(deadline)
            if budget < MIN_BATCH_BUDGET_MS:
                scan.resume = True
                return
            if not seen_context:
                ctx = await self._speaker_context(session_id, timeout_ms=budget)
                seen_context = True
                budget = _remaining_ms(deadline)
                if budget < MIN_BATCH_BUDGET_MS:
                    scan.resume = True
                    return
            scan.started = True
            (raw,) = await self._timed(
                [(sql, (session_id, scan.cursor, *_MESSAGE_EVENT_TYPES, TAIL_BATCH_SIZE))],
                timeout_ms=budget,
            )
            # Redaction is CPU-bound regex: off the event loop, and bounded by
            # the deadline row by row. Each block is redacted whole (to its
            # cap) before it is matched or windowed, so a window edge never
            # cuts a secret short of the length its pattern needs.
            texts = await asyncio.to_thread(
                _redact_rows, [row.get("message_blocks") for row in raw], deadline
            )
            for row, text in zip(raw, texts, strict=False):
                scan.cursor = int(row["seq"])
                # Speaker is decided from the raw event, not from whether the
                # needle matched, so a filter cannot move the resume cursor.
                if speakers is not None and not (
                    _unit_speakers(row.get("type"), row.get("payload"), ctx) & allowed
                ):
                    continue
                # Injected context (AGENTS.md, environment, system reminders)
                # arrives as a user message; L1 drops it, so the tail does too.
                if row.get("type") == "user_message" and is_harness_text(text):
                    continue
                window = window_snippet(text, needle)
                if window is None:
                    continue
                snippet, offset, length = window
                out.append(
                    {
                        "id": str(row["id"]),
                        "seq": scan.cursor,
                        "type": str(row.get("type") or ""),
                        "occurred_at": row.get("occurred_at"),
                        "speaker": None,
                        "snippet": snippet,
                        "snippet_offset": offset,
                        "match_length": length,
                    }
                )
                if len(out) >= limit:
                    return
            if len(texts) < len(raw):
                # Out of time mid-batch: resume after the last row redacted.
                scan.resume = True
                return
            if len(raw) < TAIL_BATCH_SIZE:
                return
        scan.resume = True

    async def _speaker_context(self, session_id: str, *, timeout_ms: int) -> SessionContext:
        """Who drives the session, for classifying an unprojected tail event.

        The same context the projection stores (:meth:`TextSession.context`).
        Missing session (or an unmigrated table) is an empty context, so
        extraction yields no speaker and a speaker filter keeps nothing from
        the tail rather than guessing ``human``.
        """
        sql = (
            "SELECT id::text AS id, tool, external_session_id, kind, "
            "parent_external_id, originator "
            "FROM telemetry_sessions WHERE id = %s::uuid"
        )
        try:
            (rows,) = await self._timed([(sql, (session_id,))], timeout_ms=timeout_ms)
        except Exception as exc:
            if _is_undefined_table(exc):
                return SessionContext(tool="")
            raise
        if not rows:
            return SessionContext(tool="")
        return tail_speaker_context(rows[0])


@dataclass
class _TailScan:
    """Progress of one request's unprojected-tail scan.

    ``cursor`` is the last ``seq`` scanned (the tail's start before any);
    ``started`` says a tail statement was issued; ``resume`` says the scan
    stopped with tail events possibly left unread.
    """

    cursor: int
    started: bool = False
    resume: bool = False


def _family_digest(row: dict[str, Any]) -> FamilyDigest | None:
    """The digest columns of a ranking row, redacted again if stored under older rules."""
    title = row.get("digest_title")
    if not title:
        return None
    outcome = str(row.get("digest_outcome") or "unknown")
    if row.get("digest_redaction_version") != REDACTION_VERSION:
        # The one re-scrub definition, so a list and a search hit label the
        # same family alike.
        title = scrub_stored_digest({"title": title})[0]["title"]
    headline = row.get("digest_headline")
    if not headline:
        return FamilyDigest(title=title, outcome=outcome)
    snippet, highlights = parse_headline(_MARKDOWN_MARKS_RE.sub("", str(headline)))
    return FamilyDigest(
        title=title, outcome=outcome, matched=True, snippet=snippet, highlights=highlights
    )


#: Markdown the stored digest page carries (headings, bold) — noise in a snippet.
_MARKDOWN_MARKS_RE = re.compile(r"(?m)^#+\s+|\*\*")


def _repo_facet(column: str, sessions_sql: str, repo_key: str) -> tuple[str, list[Any]]:
    """``column`` (a row's own repository) or a fan-out row of ``sessions_sql`` is ``repo_key``.

    ``sessions_sql`` is a subquery template over ``telemetry_session_repos r``
    whose ``{match}`` is the condition on ``r.repo_name``; it yields the ids
    the row's id column is tested against. The same facet the session list
    and the repo rollup apply (:func:`neura.db.repositories.telemetry_repo.repo_key_clause`).
    """
    ref = canonicalize(None, repo_key)
    if ref is None:
        return (
            f"(lower({column}) = lower(%s) OR "
            + sessions_sql.format(match="lower(r.repo_name) = lower(%s)")
            + ")",
            [repo_key, repo_key],
        )
    return (
        f"({matches_repo_sql(column, ref)} OR "
        + sessions_sql.format(match=matches_repo_sql("r.repo_name", ref))
        + ")",
        [],
    )


#: Every session that was ever on the facet's branch (the ``branch_sessions``
#: ``WITH`` item, trailing comma included): its record says so
#: (``telemetry_sessions.branch``, first-write-wins) or
#: ``telemetry_session_branches`` (telemetry migration 019, filled by the
#: hourly session-PR job) saw it there. ``UNION`` keeps each id once.
_BRANCH_SESSIONS_CTE = """
branch_sessions AS MATERIALIZED (
  SELECT bs.id FROM telemetry_sessions bs WHERE bs.branch = %s
  UNION
  SELECT sb.session_id FROM telemetry_session_branches sb WHERE sb.branch = %s
),"""

#: The ranking's unit scan: GIN matches with the caller's facets, under the
#: current rules (rows written under older redaction / extraction rules wait
#: for their re-projection instead of being served: they may hold what newer
#: rules redact). ``{extra}`` is the branch arm, if any.
_UNIT_SCAN = """
    SELECT t.session_id, t.seq, t.unit_index
    FROM {table} t CROSS JOIN p
    JOIN telemetry_session_text_state st
      ON st.session_id = t.session_id AND st.rule_version = %s
    WHERE {where}{extra}
    LIMIT %s"""

#: A unit is on the branch by its own copy, by its session, or by its root.
_BRANCH_ARMS = (
    " AND t.branch = %s",
    " AND t.session_id IN (SELECT id FROM branch_sessions)",
    " AND t.family_root_session_id IN (SELECT id FROM branch_sessions)",
)


def _unit_candidates(
    table: str, where: list[str], where_args: list[Any], branch: str | None, cap: int
) -> tuple[str, list[Any]]:
    """The candidate units the ranking scores, at most ``cap`` of them, and the args.

    Without a branch facet: one capped scan of the GIN matches. With one, a
    unit is in when any branch its session or family root was on is the
    value (:data:`_BRANCH_SESSIONS_CTE`), or its own copy
    ``telemetry_session_text.branch`` is (the event's ``gitBranch``, which
    reaches ``telemetry_session_branches`` only with the hourly job). A
    session's record branch is first-write-wins, so the PR pattern (start on
    ``staging``, ``git checkout -b fix/x``) is only found by ``fix/x``
    through those other two.

    The three arms are separate scans, each with its own ``cap``, unioned
    (deduplicated) and capped again. Each session-level arm is a plain
    semi-join on ``branch_sessions``: for a rare branch the planner walks
    the few sessions through ``pk_telemetry_session_text`` /
    ``ix_telemetry_session_text_family`` instead of the GIN matches, and for
    a common one hashes the set. ``OR``-ing the arms instead forces either an
    uncorrelated ``IN`` under ``OR`` (no semi-join; once its hashed subplan
    outgrows ``hash_mem`` it is rescanned per candidate) or a correlated
    probe per GIN match (measured 2026-10-11 on 1M units / 200k sessions:
    3 to 5 s for a rare branch under a common term, against 0.2 s here).
    The cap stays exact: when any arm is cut at ``cap`` the union reaches
    ``cap`` and the extra row still says the cap was hit.

    The returned SQL selects ``family_root_session_id, session_id, seq,
    unit_index, occurred_at, tsv`` as ``t``'s columns.
    """
    where_sql = " AND ".join(where)
    if branch is None:
        scan = _UNIT_SCAN.format(table=table, where=where_sql, extra="")
        sql = scan.replace(
            "SELECT t.session_id, t.seq, t.unit_index",
            "SELECT t.family_root_session_id, t.session_id, t.seq, t.unit_index,\n"
            "           t.occurred_at, t.tsv",
            1,
        )
        return sql, [RULE_VERSION, *where_args, cap]
    arms: list[str] = []
    args: list[Any] = []
    for extra in _BRANCH_ARMS:
        arms.append(
            "    (" + _UNIT_SCAN.format(table=table, where=where_sql, extra=extra).strip() + ")"
        )
        args.extend([RULE_VERSION, *where_args, *([branch] if "%s" in extra else []), cap])
    sql = (
        "\n    SELECT t.family_root_session_id, t.session_id, t.seq, t.unit_index,"
        "\n           t.occurred_at, t.tsv"
        "\n    FROM (\n" + "\n    UNION\n".join(arms) + "\n    ) k"
        f"\n    JOIN {table} t"
        "\n      ON t.session_id = k.session_id AND t.seq = k.seq AND t.unit_index = k.unit_index"
        "\n    LIMIT %s"
    )
    return sql, [*args, cap]


#: A session with a state row under the current rules that holds text past
#: its projection: the projection failed, was purged or is mid-rebuild
#: (``last_error``), or events exist past its watermark. The events probe
#: (one backward index read on ``(session_id, seq)``) runs only for sessions
#: active since their last projection, or with events ingested since the
#: projection's own watermark (``recent``: a late upload of old events).
_PAST_PROJECTION = """st.last_error IS NOT NULL
             OR ((s.last_event_at > st.projected_at
                  OR s.id IN (SELECT session_id FROM recent))
                 AND EXISTS (
                   SELECT 1 FROM telemetry_events e
                   WHERE e.session_id = s.id AND e.seq > st.projected_seq))"""


def _coverage_branch(branch: str) -> tuple[str, list[Any], str, str, list[Any]]:
    """The branch facet on a coverage row (a session): ``(cte, cte_args, joins,
    clause, clause_args)``.

    The ranking's three arms, judged per session:

    - the session or its family root is in ``branch_sessions`` (its record
      branch, or a ``telemetry_session_branches`` row). Both sides of these
      joins carry real statistics, so the planner hashes the smaller one;
      each id is once in the set, so the ``LEFT JOIN`` s never multiply a row.
    - a unit's own copy (``telemetry_session_text.branch``, the event's
      ``gitBranch`` before the hourly job records it) names the branch.
      Probed only for a session that is otherwise off the branch and pending
      under the current rules (:data:`_PAST_PROJECTION`): only such a
      session can be counted, and a primary-key range read per session is
      cheap for that small set. A stale session is not probed: the ranking
      serves none of its units, and after a rule bump every session is
      stale, so the probe would read the whole table.

    Where the count is still narrower than what the ranking will find once
    the projection catches up: a session with no state row has no family
    root yet (``resolve_family_roots`` walks it at projection), so it is
    judged by its own record and branch rows only; and text past a
    projection is not read for its ``gitBranch``, so a session that moved
    onto the branch after its last projection counts only once the hourly
    job has recorded the branch.
    """
    return (
        _BRANCH_SESSIONS_CTE,
        [branch, branch],
        "\nLEFT JOIN branch_sessions bf_own ON bf_own.id = s.id"
        "\nLEFT JOIN branch_sessions bf_root ON bf_root.id = st.family_root_session_id",
        "(bf_own.id IS NOT NULL OR bf_root.id IS NOT NULL"
        "\n   OR (st.rule_version = %s AND ("
        + _PAST_PROJECTION
        + ")\n       AND EXISTS (SELECT 1 FROM telemetry_session_text tx"
        "\n                   WHERE tx.session_id = s.id AND tx.branch = %s)))",
        [RULE_VERSION, branch],
    )


def _digest_branch_clause(branch: str) -> tuple[str, list[Any]]:
    """The branch facet on a digest (the family's): the root alone is judged.

    Its digest copy, its record branch, or a ``telemetry_session_branches``
    row. Correlated probes on the primary key / the ``(session_id, branch,
    repo_full_name)`` unique index: a digest is one row per family, so the
    probes run once per matching family, not per unit.
    """
    return (
        "(d.branch = %s "
        "OR EXISTS (SELECT 1 FROM telemetry_sessions bs "
        "WHERE bs.id = d.family_root_session_id AND bs.branch = %s) "
        "OR EXISTS (SELECT 1 FROM telemetry_session_branches sb "
        "WHERE sb.session_id = d.family_root_session_id AND sb.branch = %s))",
        [branch, branch, branch],
    )


def _digest_scope(f: FamilySearchFilters) -> tuple[list[str], list[Any]]:
    """The facet clauses on ``telemetry_session_digests d`` and their arguments.

    A digest is the family's, so it is filtered on the root's owner / tool /
    repo / branch and the family's activity span; it has no speaker, so a
    speaker facet leaves digests out (``FALSE``).
    """
    clauses: list[str] = []
    args: list[Any] = []

    def add(clause: str, *values: Any) -> None:
        clauses.append(clause)
        args.extend(values)

    if f.speakers:
        clauses.append("FALSE")
    if f.user_id is not None:
        add("d.user_id = %s", f.user_id)
    if f.repo_name_is_null:
        clauses.append(f"NOT {is_canonical_sql('d.repo_name')}")
    elif f.repo_name:
        clause, clause_args = _repo_facet(
            "d.repo_name",
            "d.family_root_session_id IN ("
            "SELECT st.family_root_session_id FROM telemetry_session_repos r "
            "JOIN telemetry_session_text_state st ON st.session_id = r.session_id "
            "WHERE {match})",
            f.repo_name,
        )
        add(clause, *clause_args)
    if f.branch:
        clause, clause_args = _digest_branch_clause(f.branch)
        add(clause, *clause_args)
    if f.tool:
        add("d.tool = %s", f.tool)
    if f.since is not None:
        add("d.family_last_activity_at >= %s", f.since)
    if f.until is not None:
        add("d.family_started_at < %s", f.until)
    return clauses, args


def _stale_digests_statement(f: FamilySearchFilters) -> tuple[str, tuple[Any, ...]]:
    """How many digests in ``f``'s scope the ranking skips for an older redactor.

    Counted over the scope, not the query: whether a stale (not yet
    re-redacted) digest matches a term is exactly what must not be answered.
    One row per family, so a scan of the digest table is cheap.
    """
    scope, scope_args = _digest_scope(f)
    sql = (
        "SELECT count(*)::int AS stale FROM telemetry_session_digests d "
        "WHERE d.redaction_version <> %s" + "".join(f" AND {c}" for c in scope)
    )
    return sql, (REDACTION_VERSION, *scope_args)


def _family_search_sql(
    table: str,
    needle: str,
    f: FamilySearchFilters,
    page_args: tuple[int, int, int],
    *,
    digests: bool = True,
) -> tuple[str, tuple[Any, ...]]:
    """The ranking statement and its arguments (``%s`` in order of appearance).

    ``digests=False`` leaves the digest table out entirely (a database where
    telemetry migration 025 is not applied yet).
    """
    offset, limit, matches_per_family = page_args
    where = ["t.tsv @@ p.tsq"]
    where_args: list[Any] = []

    def add(clause: str, value: Any) -> None:
        where.append(clause)
        where_args.append(value)

    if f.user_id is not None:
        add("t.user_id = %s", f.user_id)
    if f.repo_name_is_null:
        where.append(f"NOT {is_canonical_sql('t.repo_name')}")
    elif f.repo_name:
        # The same repo the session list and the repo facet counts match:
        # the session's primary repo or one it also worked in.
        clause, clause_args = _repo_facet(
            "t.repo_name",
            "t.session_id IN (SELECT r.session_id FROM telemetry_session_repos r WHERE {match})",
            f.repo_name,
        )
        where.append(clause)
        where_args.extend(clause_args)
    if f.tool:
        add("t.tool = %s", f.tool)
    if f.speakers:
        add("t.speaker = ANY(%s::text[])", list(f.speakers))
    if f.since is not None:
        add("t.occurred_at >= %s", f.since)
    if f.until is not None:
        add("t.occurred_at < %s", f.until)
    candidates, candidate_args = _unit_candidates(
        table, where, where_args, f.branch or None, MAX_RANKED_CANDIDATES + 1
    )
    branch_cte = _BRANCH_SESSIONS_CTE if f.branch else ""
    # In order of appearance: p, branch_sessions, the candidate scan(s).
    args: list[Any] = [needle, *([f.branch, f.branch] if f.branch else []), *candidate_args]

    digest_cte = ""
    digest_union = ""
    digest_page_cte = ""
    digest_columns = (
        "NULL::text AS digest_title, NULL::text AS digest_outcome, "
        "NULL::text AS digest_redaction_version, NULL::text AS digest_headline"
    )
    digest_join = ""
    digest_count = "0"
    if digests:
        # The digest side of the same facets. A digest is the family's, so it
        # is filtered on the root's owner / tool / repo / branch and the
        # family's activity span; it has no speaker, so a speaker facet
        # leaves digests out. Digests stored under an older redactor wait for
        # the hourly re-scrub, like stale L1 rows — and, like them, are
        # counted as a coverage gap (:func:`_stale_digests_statement`).
        scope, scope_args = _digest_scope(f)
        dwhere = ["d.tsv @@ p.tsq", "d.redaction_version = %s", *scope]
        args.append(REDACTION_VERSION)
        args.extend(scope_args)
        # One past the cap, like the units: the extra row says it was hit.
        args.append(MAX_RANKED_CANDIDATES + 1)
        digest_cte = f"""
digest_hits AS MATERIALIZED (
  SELECT d.family_root_session_id AS family_id, ts_rank_cd(d.tsv, p.tsq, 1)::float8 AS rank,
         d.family_last_activity_at AS occurred_at
  FROM telemetry_session_digests d CROSS JOIN p
  WHERE {" AND ".join(dwhere)}
  LIMIT %s
),"""
        digest_union = """
    UNION ALL
    SELECT family_id, NULL::float8, rank, NULL::uuid, occurred_at FROM digest_hits"""
        # Once per family on the page (materialized: the final SELECT joins
        # up to matches_per_family rows per family), over the stored page
        # alone — it already opens with the title, outcome and goal.
        digest_page_cte = """,
digest_page AS MATERIALIZED (
  SELECT pg.family_id, d.title AS digest_title, d.outcome AS digest_outcome,
         d.redaction_version AS digest_redaction_version,
         CASE WHEN pg.digest_rank IS NOT NULL
              THEN ts_headline('english', d.summary_md, p.tsq, %s) END AS digest_headline
  FROM page pg CROSS JOIN p
  JOIN telemetry_session_digests d ON d.family_root_session_id = pg.family_id
)"""
        digest_columns = (
            "dp.digest_title, dp.digest_outcome, dp.digest_redaction_version, dp.digest_headline"
        )
        digest_join = "LEFT JOIN digest_page dp ON dp.family_id = pg.family_id"
        digest_count = "(SELECT count(*) FROM digest_hits)"

    # Family-level facet, applied after the rollup so it is evaluated once
    # per family rather than once per matching unit.
    pr_filter = (
        "WHERE family_id IN (SELECT st.family_root_session_id "
        "FROM telemetry_session_prs pr JOIN telemetry_session_text_state st "
        "ON st.session_id = pr.session_id) "
        if f.has_pr
        else ""
    )
    # In order of appearance: page, top, digest_page (its headline), then the
    # final SELECT's unit headline.
    args.extend([offset, limit, matches_per_family])
    if digests:
        args.append(HEADLINE_OPTIONS)
    args.append(HEADLINE_OPTIONS)

    sql = f"""
WITH p AS (SELECT websearch_to_tsquery('english', %s) AS tsq),{branch_cte}
hits AS MATERIALIZED (
  SELECT t.family_root_session_id AS family_id, t.session_id, t.seq, t.unit_index,
         t.occurred_at, ts_rank_cd(t.tsv, p.tsq, 1)::float8 AS rank
  FROM (
    -- The GIN matches, at most MAX_RANKED_CANDIDATES + 1 of them, unordered:
    -- ts_rank_cd runs per unit, so it must not run over the whole corpus
    -- for a term in most of it. The extra row says the cap was hit.{candidates}
  ) t CROSS JOIN p
),{digest_cte}
families AS (
  SELECT family_id,
         coalesce(max(unit_rank), 0) + coalesce(max(digest_rank), 0) AS best_rank,
         max(digest_rank) AS digest_rank,
         count(session_id)::int AS match_count,
         count(DISTINCT session_id)::int AS session_count,
         max(occurred_at) AS last_match_at
  FROM (
    SELECT family_id, rank AS unit_rank, NULL::float8 AS digest_rank, session_id, occurred_at
    FROM hits{digest_union}
  ) u {pr_filter}
  GROUP BY family_id
),
page AS (
  SELECT f.*, count(*) OVER ()::int AS total,
         (SELECT count(*) FROM hits)::int AS candidates,
         {digest_count}::int AS digest_candidates
  FROM families f
  ORDER BY f.best_rank DESC, f.last_match_at DESC NULLS LAST, f.family_id DESC
  OFFSET %s LIMIT %s
),
top AS (
  SELECT * FROM (
    SELECT h.*, row_number() OVER (
      PARTITION BY h.family_id
      ORDER BY h.rank DESC, h.occurred_at DESC, h.session_id, h.seq, h.unit_index
    ) AS rn
    FROM hits h WHERE h.family_id IN (SELECT family_id FROM page)
  ) ranked WHERE rn <= %s
){digest_page_cte}
SELECT pg.family_id::text AS family_id, pg.best_rank, pg.match_count, pg.session_count,
       pg.last_match_at, pg.total, pg.candidates, pg.digest_candidates,
       tp.session_id::text AS session_id, tp.seq,
       tp.unit_index, tp.rank, t.speaker, t.occurred_at,
       CASE WHEN t.session_id IS NOT NULL THEN ts_headline('english', t.text, p.tsq, %s) END
         AS headline,
       ev.id::text AS event_id, ev.type AS event_type,
       {digest_columns}
FROM page pg
CROSS JOIN p
LEFT JOIN top tp ON tp.family_id = pg.family_id
LEFT JOIN {table} t
  ON t.session_id = tp.session_id AND t.seq = tp.seq AND t.unit_index = tp.unit_index
LEFT JOIN LATERAL (
  SELECT e.id, e.type FROM telemetry_events e
  WHERE e.session_id = tp.session_id AND e.seq = tp.seq
  ORDER BY e.id LIMIT 1
) ev ON TRUE
{digest_join}
ORDER BY pg.best_rank DESC, pg.last_match_at DESC NULLS LAST, pg.family_id DESC, tp.rn
"""
    return sql, tuple(args)


def _remaining_ms(deadline: float) -> int:
    """Milliseconds left until ``deadline`` (a :func:`time.monotonic` value).

    Never below 1: ``statement_timeout = 0`` means *no* timeout in Postgres,
    so a spent budget must still cancel the next statement, not unbound it.
    """
    return max(1, int((deadline - time.monotonic()) * 1000))


def _slots() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    slots = _search_slots.get(loop)
    if slots is None:
        slots = _search_slots[loop] = asyncio.Semaphore(SEARCH_CONCURRENCY)
    return slots


@asynccontextmanager
async def _search_slot(deadline: float) -> AsyncIterator[bool]:
    """Hold one of :data:`SEARCH_CONCURRENCY` search slots; yields whether one
    was acquired before ``deadline`` (a :func:`time.monotonic` value)."""
    slots = _slots()
    try:
        await asyncio.wait_for(slots.acquire(), timeout=max(0.0, deadline - time.monotonic()))
    except TimeoutError:
        yield False
        return
    try:
        yield True
    finally:
        slots.release()


def _minute_floor(at: datetime) -> datetime:
    return at.replace(second=0, microsecond=0)


def _coverage_statement(
    f: FamilySearchFilters,
) -> tuple[tuple[Any, ...], str, tuple[Any, ...]]:
    """``(cache key, sql, args)`` of the coverage count for ``f``'s scope.

    Counts over ``telemetry_sessions`` — not the L1 rows, which a session
    the projection never reached does not have — with the filters the
    session row carries: owner, repo (primary or extra, as the ranking
    matches it), branch, tool, and the window as "active at some point in
    it". The window is widened to whole minutes so the cache is reused
    across a client's ``now - N days`` (over-counting is the honest side).

    A session with text the ranking cannot see is *pending* when it has no
    state row, or when its state row holds text past its projection
    (:data:`_PAST_PROJECTION`). The branch facet is the ranking's, judged
    per session (:func:`_coverage_branch`).
    """
    where: list[str] = []
    branch = _coverage_branch(f.branch) if f.branch else None
    cte, cte_args, joins, branch_clause, branch_args = branch or ("", [], "", "", [])
    # In order of appearance: w, branch_sessions, the SELECT list, the WHERE.
    args: list[Any] = [STATE_COMPUTED_THROUGH, *cte_args, RULE_VERSION, RULE_VERSION]
    since = _minute_floor(f.since) if f.since is not None else None
    until = (
        _minute_floor(f.until) + timedelta(minutes=1)
        if f.until is not None and f.until != _minute_floor(f.until)
        else f.until
    )
    if f.user_id is not None:
        where.append("s.user_id = %s")
        args.append(f.user_id)
    if f.repo_name_is_null:
        where.append(f"NOT {is_canonical_sql('s.repo_name')}")
    elif f.repo_name:
        repo_clause, repo_args = _repo_facet(
            "s.repo_name",
            "s.id IN (SELECT r.session_id FROM telemetry_session_repos r WHERE {match})",
            f.repo_name,
        )
        where.append(repo_clause)
        args.extend(repo_args)
    if branch:
        where.append(branch_clause)
        args.extend(branch_args)
    if f.tool:
        where.append("s.tool = %s")
        args.append(f.tool)
    if since is not None:
        where.append("COALESCE(s.last_event_at, s.created_at) >= %s")
        args.append(since)
    if until is not None:
        where.append("COALESCE(s.started_at, s.created_at) < %s")
        args.append(until)
    sql = f"""
WITH w AS (
  SELECT value_at FROM telemetry_productivity_state WHERE key = %s
),
recent AS (
  SELECT DISTINCT e.session_id FROM telemetry_events e JOIN w ON e.ingested_at >= w.value_at
){("," + cte.rstrip(",")) if branch else ""}
SELECT
  count(*) FILTER (WHERE st.session_id IS NOT NULL AND st.rule_version <> %s)::int AS stale,
  count(*) FILTER (
    WHERE st.session_id IS NULL
       OR (st.rule_version = %s AND (
             {_PAST_PROJECTION}))
  )::int AS pending,
  (SELECT value_at FROM w) AS indexed_through
FROM telemetry_sessions s
LEFT JOIN telemetry_session_text_state st ON st.session_id = s.id{joins}
{"WHERE " + " AND ".join(where) if where else ""}
"""
    key = (
        RULE_VERSION,
        f.user_id,
        f.repo_name.lower() if f.repo_name else None,
        f.repo_name_is_null,
        f.branch,
        f.tool,
        since,
        until,
    )
    return key, sql, tuple(args)


def _remember_coverage(key: tuple[Any, ...], expiry: float, coverage: SearchCoverage) -> None:
    if len(_coverage_cache) >= MAX_COVERAGE_ENTRIES:
        now = time.monotonic()
        for stale_key in [k for k, (exp, _) in _coverage_cache.items() if exp <= now]:
            del _coverage_cache[stale_key]
        if len(_coverage_cache) >= MAX_COVERAGE_ENTRIES:
            _coverage_cache.clear()
    _coverage_cache[key] = (expiry, coverage)


def message_text(blocks: Any) -> str:
    """One tail message's redacted text: each block cut to its share of
    :data:`TAIL_TEXT_CAP` and redacted on its own, joined as L1 joins units
    (``"\n\n"``), so a token alone on its line is judged alone on its line.

    A block cut at the cap first loses the token run the cut may sit in
    (:func:`~neura.telemetry.redacted_cut.drop_partial_token`): a secret's
    clipped prefix is too short for its pattern to recognise.
    """
    if isinstance(blocks, str):
        blocks = [blocks]
    if not isinstance(blocks, list | tuple):
        return ""
    budget = TAIL_TEXT_CAP
    parts: list[str] = []
    for block in blocks:
        if budget <= 0:
            break
        if not isinstance(block, str) or not block.strip():
            continue
        # Cut before stripping: SQL hands a block over at most one character
        # past the cap, so a cut block stripped first (one leading newline)
        # fits the budget exactly and would keep a clipped token's prefix.
        cut = len(block) > budget
        text = block[:budget]
        if cut:
            text = drop_partial_token(text)
            budget = 0
        else:
            budget -= len(text)
        text = text.strip()
        if not text:
            continue
        redacted = redact_text(text).strip()
        if redacted:
            parts.append(redacted)
    return "\n\n".join(parts)


def _redact_rows(rows: list[Any], deadline: float) -> list[str]:
    """:func:`message_text` for each row, in order, until ``deadline``.

    Always redacts at least one row, so a batch makes progress; returns
    fewer texts than rows when the deadline stops it.
    """
    out: list[str] = []
    for blocks in rows:
        if out and time.monotonic() >= deadline:
            break
        out.append(message_text(blocks))
    return out
