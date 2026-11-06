"""Re-derive token usage on existing fact rows after the project 035 ingest fix.

Ingest now counts each usage record once, at its per-field maximum (Claude Code
repeats one reply's ``usage`` on every content-block line, with ``output_tokens``
growing across them) and reads Codex
``token_count`` usage, which it ignored before. Rows ingested earlier still
carry the old counts. This script fixes them, one session at a time:

1. Re-derive the usage-bearing raw events (Claude ``assistant_message``;
   Codex ``token_usage``, ``turn_context``, ``session_meta``) with the current
   :func:`neura.telemetry.derivation.derive`, in ``occurred_at`` order, and
   run :func:`~neura.telemetry.derivation.dedupe_usage` over them.
2. ``UPDATE`` those fact rows in place: ``gen_ai_response_id``, the four
   token columns, and the request model when one was found.
3. Recompute the session's ``telemetry_fact_sessions`` token totals and
   ``dominant_model`` from its fact rows.

Each session is one transaction, and every step is a pure function of the
raw events, so the script is idempotent and safe to stop and re-run.
``backfill_fact_events.py`` can't do this: it only inserts missing rows.

Usage (dry run first: it prints per-session before/after totals and writes
nothing)::

    infisical run -- uv run python scripts/rederive_token_usage.py --dry-run --limit 20
    infisical run -- uv run python scripts/rederive_token_usage.py --since 2026-01-01

Requires telemetry migration ``032_fact_event_response_id``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

import asyncpg
from backfill_fact_events import _load_taxonomy, _resolve_dsn

from neura.telemetry.derivation import (
    FactEvent,
    TaxonomyEntry,
    carry_usage_model,
    dedupe_usage,
    derive,
)

logger = logging.getLogger("rederive_token_usage")

#: Raw event types whose facts can carry usage or the model, per provider.
USAGE_EVENT_TYPES: dict[str, tuple[str, ...]] = {
    "claude": ("assistant_message",),
    "codex": ("token_usage", "turn_context", "session_meta"),
}

_SESSIONS_SQL = """
SELECT s.id, s.tool, s.user_id, s.repo_name, s.branch
FROM telemetry_sessions s
WHERE s.tool = ANY($1::text[])
  AND ($2::timestamptz IS NULL OR s.started_at >= $2)
  AND ($3::timestamptz IS NULL OR s.started_at <  $3)
  AND ($4::uuid IS NULL OR s.id > $4)
ORDER BY s.id
LIMIT $5
"""

_EVENTS_SQL = """
SELECT id, type, payload, occurred_at
FROM telemetry_events
WHERE session_id = $1 AND type = ANY($2::text[])
ORDER BY occurred_at, id
"""

_UPDATE_FACTS_SQL = """
UPDATE telemetry_fact_events f
SET gen_ai_response_id = v.rid,
    input_tokens = v.i, output_tokens = v.o,
    cache_read_tokens = v.cr, cache_create_tokens = v.cw,
    gen_ai_request_model = COALESCE(v.model, f.gen_ai_request_model)
FROM unnest($2::text[], $3::timestamptz[], $4::text[], $5::int[], $6::int[], $7::int[],
            $8::int[], $9::text[]) AS v(eid, at, rid, i, o, cr, cw, model)
WHERE f.session_id = $1 AND f.source_event_id::text = v.eid AND f.occurred_at = v.at
"""

#: Same weights as ``session_shape``: tokens issued plus one per fact naming the model.
_RECOMPUTE_SESSION_SQL = """
WITH totals AS (
  SELECT COALESCE(sum(input_tokens), 0) AS i, COALESCE(sum(output_tokens), 0) AS o,
         COALESCE(sum(cache_read_tokens), 0) AS cr,
         COALESCE(sum(cache_create_tokens), 0) AS cw
  FROM telemetry_fact_events WHERE session_id = $1
), dominant AS (
  SELECT COALESCE(gen_ai_response_model, gen_ai_request_model) AS model
  FROM telemetry_fact_events
  WHERE session_id = $1 AND COALESCE(gen_ai_response_model, gen_ai_request_model) IS NOT NULL
  GROUP BY 1
  ORDER BY sum(COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0) + 1) DESC, 1
  LIMIT 1
)
UPDATE telemetry_fact_sessions fs
SET total_input_tokens = t.i, total_output_tokens = t.o,
    total_cache_read_tokens = t.cr, total_cache_create_tokens = t.cw,
    dominant_model = COALESCE((SELECT model FROM dominant), fs.dominant_model)
FROM totals t
WHERE fs.session_id = $1
"""

_SESSION_TOTALS_SQL = """
SELECT total_input_tokens AS i, total_output_tokens AS o,
       total_cache_read_tokens AS cr, total_cache_create_tokens AS cw, dominant_model
FROM telemetry_fact_sessions WHERE session_id = $1
"""


def rederive_facts(
    session: dict[str, Any],
    events: Sequence[dict[str, Any]],
    taxonomy: dict[tuple[str, str], TaxonomyEntry],
) -> list[FactEvent]:
    """Pure: the session's usage facts, re-derived and de-duplicated."""
    facts: list[FactEvent] = []
    for ev in events:
        payload = ev["payload"]
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = {}
        if not isinstance(payload, dict):
            payload = {}
        try:
            facts.append(
                derive(
                    event_id=str(ev["id"]),
                    session_id=str(session["id"]),
                    user_id=session["user_id"],
                    repo_name=session["repo_name"],
                    branch=session["branch"],
                    occurred_at=ev["occurred_at"],
                    event_type=ev["type"],
                    provider=session["tool"],
                    payload=payload,
                    taxonomy=taxonomy,
                )
            )
        except Exception:
            logger.warning("derivation_failed event_id=%s", ev["id"], exc_info=True)
    dedupe_usage(facts, {})
    carry_usage_model(facts, None)  # the whole session, in order
    return facts


def update_args(session_id: str, facts: Sequence[FactEvent]) -> tuple[Any, ...]:
    return (
        session_id,
        [f.source_event_id for f in facts],
        [f.occurred_at for f in facts],
        [f.gen_ai_response_id for f in facts],
        [f.input_tokens for f in facts],
        [f.output_tokens for f in facts],
        [f.cache_read_tokens for f in facts],
        [f.cache_create_tokens for f in facts],
        [f.gen_ai_request_model for f in facts],
    )


async def rederive_session(
    conn: asyncpg.Connection,
    session: dict[str, Any],
    taxonomy: dict[tuple[str, str], TaxonomyEntry],
    *,
    dry_run: bool,
) -> dict[str, Any]:
    sid = session["id"]
    events = await conn.fetch(_EVENTS_SQL, sid, list(USAGE_EVENT_TYPES[session["tool"]]))
    facts = rederive_facts(session, [dict(e) for e in events], taxonomy)
    before = await conn.fetchrow(_SESSION_TOTALS_SQL, sid)
    async with conn.transaction():
        if facts:
            await conn.execute(_UPDATE_FACTS_SQL, *update_args(str(sid), facts))
        await conn.execute(_RECOMPUTE_SESSION_SQL, sid)
        after = await conn.fetchrow(_SESSION_TOTALS_SQL, sid)
        if dry_run:
            # Roll back by raising out of the transaction block.
            raise _DryRunRollbackError(dict(before or {}), dict(after or {}))
    return {"before": dict(before or {}), "after": dict(after or {})}


class _DryRunRollbackError(Exception):
    def __init__(self, before: dict[str, Any], after: dict[str, Any]) -> None:
        super().__init__("dry run")
        self.result = {"before": before, "after": after}


async def run(
    conn: asyncpg.Connection,
    *,
    since: datetime | None,
    until: datetime | None,
    limit: int | None,
    dry_run: bool,
    page_size: int = 200,
) -> dict[str, int]:
    taxonomy = await _load_taxonomy(conn)
    cursor = None
    done = failed = 0
    while limit is None or done + failed < limit:
        page = page_size if limit is None else min(page_size, limit - done - failed)
        sessions = await conn.fetch(
            _SESSIONS_SQL, list(USAGE_EVENT_TYPES), since, until, cursor, page
        )
        if not sessions:
            break
        for row in sessions:
            session = dict(row)
            cursor = session["id"]
            try:
                result = await rederive_session(conn, session, taxonomy, dry_run=dry_run)
            except _DryRunRollbackError as dry:
                result = dry.result
            except Exception:
                failed += 1
                logger.warning("session_failed session_id=%s", session["id"], exc_info=True)
                continue
            done += 1
            if dry_run:
                logger.info("session=%s tool=%s %s", session["id"], session["tool"], result)
        logger.info("progress sessions=%d failed=%d", done, failed)
    return {"sessions": done, "failed": failed}


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--since", type=datetime.fromisoformat, default=None)
    parser.add_argument("--until", type=datetime.fromisoformat, default=None)
    parser.add_argument("--limit", type=int, default=None, help="Stop after N sessions.")
    parser.add_argument("--dry-run", action="store_true", help="Report, write nothing.")
    return parser.parse_args(argv)


async def _amain(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    dsn = _resolve_dsn()
    parsed = urlparse(dsn)
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    ssl_arg = False if "sslmode=disable" in parsed.query else (None if local else "require")
    conn = await asyncpg.connect(parsed._replace(query="").geturl(), ssl=ssl_arg)
    try:
        stats = await run(
            conn, since=args.since, until=args.until, limit=args.limit, dry_run=args.dry_run
        )
    finally:
        await conn.close()
    logger.info("done sessions=%d failed=%d", stats["sessions"], stats["failed"])
    return 0 if stats["failed"] == 0 else 1


def main(argv: Sequence[str] | None = None) -> None:
    sys.exit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
