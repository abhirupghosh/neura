"""Full-text search over the L1 session text (telemetry migration 024).

``telemetry_session_text`` holds one redacted natural-language unit per row —
a human prompt, a parent agent's brief, assistant text, a compaction summary,
readable reasoning — with a stored ``tsvector`` behind a GIN index
(:mod:`neura.telemetry.session_text_derivation` writes it). Two reads live
here:

* :meth:`TelemetrySessionTextRepository.search_families` — cross-session
  search. ``websearch_to_tsquery`` + ``ts_rank_cd`` over every matching unit,
  rolled up to the session *family* (the subagent / spawn tree under one
  root), best-matching units per family with ``ts_headline`` snippets. No
  lookback cap and no ``ILIKE`` body scan: the GIN index answers, and a
  statement timeout bounds the pathological query (a term in every unit).
* :meth:`TelemetrySessionTextRepository.search_in_session` — the reader's
  in-session search. Matches the session's units by full text *or* literal
  substring (a path fragment or error code is not a word), so JSON keys in
  raw payloads no longer match. Events past the session's projection
  watermark — the hour since the last projection, a session the job has not
  reached, or one whose rows predate the current rule version — are searched
  in their raw message text instead, and a raw match counts only if it
  survives redaction, so a live session stays searchable without the search
  becoming an oracle for redacted secrets.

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
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import structlog

from neura.db.repositories.base import BaseRepository
from neura.db.repositories.telemetry_repo import _is_query_canceled, _is_undefined_table
from neura.telemetry.redaction import redact_text
from neura.telemetry.session_text import RULE_VERSION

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

# Pulls only the spoken/written message body — never tool names, paths, or
# raw JSON keys: the text of the events the L1 session text has not
# projected yet.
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

#: Round trips the unprojected tail may take to fill one page of in-session
#: hits. A raw literal match that only occurs inside text redaction removes is
#: dropped (otherwise whether a hit comes back would reveal a guessed prefix
#: of somebody's secret), so a page can need several batches. Past this
#: bound the page is returned short with a resume cursor.
MAX_TAIL_BATCHES = 10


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
    ``repo_name`` matches case-insensitively; ``repo_name_is_null`` selects
    units whose session has no attributed repo. ``speakers`` keeps units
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
class FamilyHit:
    """One session family, with its best-matching units (best first)."""

    family_root_session_id: str
    best_rank: float
    match_count: int
    session_count: int
    last_match_at: datetime | None
    matches: list[FamilyMatch] = field(default_factory=list)


@dataclass
class FamilySearchResult:
    """A page of families. ``total`` counts every matching family.

    ``scan`` is ``complete``, ``timed_out`` (statement timeout — refine the
    query), ``skipped`` (query too short, or nothing but stop words) or
    ``unavailable`` (the L1 table is not migrated on this database).
    """

    hits: list[FamilyHit]
    total: int
    scan: str


@dataclass
class InSessionSearchResult:
    """In-session hits (seq ASC) plus whether the scan finished.

    ``resume_after_seq`` is set when the tail scan stopped at
    :data:`MAX_TAIL_BATCHES` before filling the page: the page may be short,
    and the next one starts after that seq rather than ending the search.
    """

    rows: list[dict[str, Any]]
    scan: str  # "complete" | "timed_out" | "skipped"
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
        """Rank session families by their best-matching units.

        Families order by best unit rank (``ts_rank_cd`` with length
        normalisation, so a 20k-character unit does not outrank a precise
        sentence by bulk), then by latest match, then id — a total order, so
        ``offset`` pages are stable while the corpus is. Pass ``limit + 1`` to
        learn whether another page exists.
        """
        needle = query.strip()
        if len(needle) < MIN_QUERY_CHARS:
            return FamilySearchResult(hits=[], total=0, scan="skipped")
        f = filters or FamilySearchFilters()

        args: list[Any] = [needle, RULE_VERSION]
        where = ["t.tsv @@ p.tsq"]

        def add(clause: str, value: Any) -> None:
            where.append(clause)
            args.append(value)

        if f.user_id is not None:
            add("t.user_id = %s", f.user_id)
        if f.repo_name_is_null:
            where.append("t.repo_name IS NULL")
        elif f.repo_name:
            # The same repo the session list and the repo facet counts match:
            # the session's primary repo or one it also worked in.
            where.append(
                "(lower(t.repo_name) = lower(%s) OR t.session_id IN ("
                "SELECT r.session_id FROM telemetry_session_repos r "
                "WHERE lower(r.repo_name) = lower(%s)))"
            )
            args.extend([f.repo_name, f.repo_name])
        if f.branch:
            add("t.branch = %s", f.branch)
        if f.tool:
            add("t.tool = %s", f.tool)
        if f.speakers:
            add("t.speaker = ANY(%s::text[])", list(f.speakers))
        if f.since is not None:
            add("t.occurred_at >= %s", f.since)
        if f.until is not None:
            add("t.occurred_at < %s", f.until)
        # Family-level facet, applied after the rollup so it is evaluated
        # once per family rather than once per matching unit.
        pr_filter = (
            "WHERE family_id IN (SELECT st.family_root_session_id "
            "FROM telemetry_session_prs pr JOIN telemetry_session_text_state st "
            "ON st.session_id = pr.session_id) "
            if f.has_pr
            else ""
        )
        args.extend([max(0, offset), max(1, limit), max(1, matches_per_family), HEADLINE_OPTIONS])

        sql = f"""
WITH p AS (SELECT websearch_to_tsquery('english', %s) AS tsq),
hits AS MATERIALIZED (
  SELECT t.family_root_session_id AS family_id, t.session_id, t.seq, t.unit_index,
         t.occurred_at, ts_rank_cd(t.tsv, p.tsq, 1)::float8 AS rank
  FROM {self.TABLE} t CROSS JOIN p
  -- Rows written under older redaction / extraction rules wait for their
  -- re-projection instead of being served: they may hold what newer rules
  -- redact.
  JOIN telemetry_session_text_state st
    ON st.session_id = t.session_id AND st.rule_version = %s
  WHERE {" AND ".join(where)}
),
families AS (
  SELECT family_id, max(rank) AS best_rank, count(*)::int AS match_count,
         count(DISTINCT session_id)::int AS session_count,
         max(occurred_at) AS last_match_at
  FROM hits {pr_filter}
  GROUP BY family_id
),
page AS (
  SELECT f.*, count(*) OVER ()::int AS total
  FROM families f
  ORDER BY f.best_rank DESC, f.last_match_at DESC, f.family_id DESC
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
)
SELECT pg.family_id::text AS family_id, pg.best_rank, pg.match_count, pg.session_count,
       pg.last_match_at, pg.total, tp.session_id::text AS session_id, tp.seq,
       tp.unit_index, tp.rank, t.speaker, t.occurred_at,
       ts_headline('english', t.text, p.tsq, %s) AS headline,
       ev.id::text AS event_id, ev.type AS event_type
FROM page pg
JOIN top tp ON tp.family_id = pg.family_id
JOIN {self.TABLE} t
  ON t.session_id = tp.session_id AND t.seq = tp.seq AND t.unit_index = tp.unit_index
CROSS JOIN p
LEFT JOIN LATERAL (
  SELECT e.id, e.type FROM telemetry_events e
  WHERE e.session_id = tp.session_id AND e.seq = tp.seq
  ORDER BY e.id LIMIT 1
) ev ON TRUE
ORDER BY pg.best_rank DESC, pg.last_match_at DESC, pg.family_id DESC, tp.rn
"""
        probe = "SELECT numnode(websearch_to_tsquery('english', %s))::int AS nodes"
        try:
            probe_rows, rows = await self._timed(
                [(probe, (needle,)), (sql, tuple(args))], timeout_ms=timeout_ms
            )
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
        if not probe_rows or int(probe_rows[0].get("nodes") or 0) == 0:
            # Nothing but stop words / punctuation: the tsquery is empty and
            # matches nothing. Say so rather than "no results".
            return FamilySearchResult(hits=[], total=0, scan="skipped")

        hits: dict[str, FamilyHit] = {}
        total = 0
        for row in rows:
            family_id = str(row["family_id"])
            total = int(row.get("total") or 0)
            hit = hits.get(family_id)
            if hit is None:
                hit = FamilyHit(
                    family_root_session_id=family_id,
                    best_rank=float(row.get("best_rank") or 0.0),
                    match_count=int(row.get("match_count") or 0),
                    session_count=int(row.get("session_count") or 0),
                    last_match_at=row.get("last_match_at"),
                )
                hits[family_id] = hit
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
        return FamilySearchResult(hits=list(hits.values()), total=total, scan="complete")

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

    async def search_in_session(
        self,
        *,
        session_id: str,
        query: str,
        after_seq: int = -1,
        limit: int = 50,
        timeout_ms: int = SESSION_SEARCH_TIMEOUT_MS,
    ) -> InSessionSearchResult:
        """Hits in one session, one per source event, ``seq`` ASC.

        Rows are ``{id, seq, type, occurred_at, speaker, snippet,
        snippet_offset, match_length}`` — the in-session contract, where
        ``id`` is the source event and ``snippet_offset`` / ``match_length``
        locate the (first) highlighted match in UTF-16 code units, or ``-1``
        when the snippet carries none.

        Projected events (``seq`` up to the watermark) are matched in L1:
        full text or literal substring, the literal match preferred for the
        snippet. Later events are matched by literal substring in their raw
        user / assistant message text, and kept only when the needle survives
        redaction of that text. Keyset-paginated on ``after_seq`` (see
        :attr:`InSessionSearchResult.resume_after_seq`); scoping is the
        caller's job.
        """
        needle = query.strip()
        if len(needle) < MIN_QUERY_CHARS:
            return InSessionSearchResult(rows=[], scan="skipped")
        pattern = _ilike_contains_pattern(needle)
        watermark = await self.projected_seq(session_id)
        rows: list[dict[str, Any]] = []
        resume: int | None = None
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
                        timeout_ms=timeout_ms,
                    )
                )
            if len(rows) < limit:
                resume = await self._tail_hits(
                    rows,
                    session_id=session_id,
                    needle=needle,
                    pattern=pattern,
                    after_seq=max(after_seq, watermark),
                    limit=limit,
                    timeout_ms=timeout_ms,
                )
        except Exception as exc:
            if not _is_query_canceled(exc):
                raise
            logger.warning(
                "telemetry.session_text.session_search_timeout",
                session_id=session_id,
                timeout_ms=timeout_ms,
            )
            return InSessionSearchResult(rows=rows, scan="timed_out")
        return InSessionSearchResult(rows=rows, scan="complete", resume_after_seq=resume)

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
    ) -> list[dict[str, Any]]:
        # Pick the unit per event first, headline only the page: ts_headline
        # is the expensive part and must not run for every candidate unit.
        sql = f"""
WITH p AS (SELECT websearch_to_tsquery('english', %s) AS tsq),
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
    )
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
        try:
            (raw,) = await self._timed(
                [
                    (
                        sql,
                        (
                            needle,
                            session_id,
                            after_seq,
                            watermark,
                            pattern,
                            RULE_VERSION,
                            pattern,
                            limit,
                            HEADLINE_OPTIONS,
                        ),
                    )
                ],
                timeout_ms=timeout_ms,
            )
        except Exception as exc:
            if _is_undefined_table(exc):
                return []
            raise
        out: list[dict[str, Any]] = []
        for row in raw:
            if not row.get("event_id"):
                continue  # source event gone (purged): nothing to jump to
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
        *,
        session_id: str,
        needle: str,
        pattern: str,
        after_seq: int,
        limit: int,
        timeout_ms: int,
    ) -> int | None:
        """Append raw-tail hits to ``out`` until it holds ``limit`` rows.

        The SQL matches the raw, unredacted message text, so a row only counts
        when the needle still occurs once that text is redacted: a match that
        lived inside a secret must not come back at all, or a reader could
        confirm a guessed prefix of somebody else's token one character at a
        time. Dropped rows mean a batch can come up short, so batches continue
        after the last raw seq read until the page fills, the tail runs out,
        or :data:`MAX_TAIL_BATCHES` is reached — then the last seq read is
        returned as the resume cursor. Appends in place so rows found before
        a statement timeout are still served.
        """
        batch = limit - len(out)
        if batch <= 0:
            return None
        types = ", ".join(["%s"] * len(_MESSAGE_EVENT_TYPES))
        sql = (
            "SELECT e.id::text AS id, e.seq, e.type, e.occurred_at, msg.message_text "
            "FROM telemetry_events e "
            f"{_MESSAGE_TEXT_LATERAL} "
            f"WHERE e.session_id = %s::uuid AND e.seq > %s AND e.type IN ({types}) "
            "AND msg.message_text ILIKE %s ESCAPE '\\' "
            "ORDER BY e.seq ASC LIMIT %s"
        )
        cursor = after_seq
        for _ in range(MAX_TAIL_BATCHES):
            (raw,) = await self._timed(
                [(sql, (session_id, cursor, *_MESSAGE_EVENT_TYPES, pattern, batch))],
                timeout_ms=timeout_ms,
            )
            # Redaction is CPU-bound regex over whole messages: off the event
            # loop. The whole message is redacted before it is windowed, so a
            # window edge never cuts a secret short of the length its pattern
            # needs.
            texts = await asyncio.to_thread(
                _redact_all, [str(row.get("message_text") or "") for row in raw]
            )
            for row, text in zip(raw, texts, strict=True):
                cursor = int(row["seq"])
                window = window_snippet(text, needle)
                if window is None:
                    continue  # the literal hit was inside something redacted
                snippet, offset, length = window
                out.append(
                    {
                        "id": str(row["id"]),
                        "seq": cursor,
                        "type": str(row.get("type") or ""),
                        "occurred_at": row.get("occurred_at"),
                        "speaker": None,
                        "snippet": snippet,
                        "snippet_offset": offset,
                        "match_length": length,
                    }
                )
                if len(out) >= limit:
                    return None
            if len(raw) < batch:
                return None
        return cursor


def _redact_all(texts: list[str]) -> list[str]:
    return [redact_text(text) for text in texts]
