"""Recover ``telemetry_sessions.repo_owner/repo_name`` for already-ingested rows.

Why this exists
===============

On prod, ~89% of two teammates' ``telemetry_sessions`` rows carry
``repo_owner``/``repo_name`` NULL. Nothing was wrong with ingest volume —
the derivation was simply too narrow, and one parser was actively
harmful:

1. ``parse_github_repo_url`` had no host check, so a bare filesystem path
   used as a git remote (``/home/dev/code/neura-frontend``) parsed as
   ``("home", "dev")``. Because ``repo_source='git_remote'`` out-ranks
   ``cwd_heuristic``, that bogus pair then **overwrote** the correct
   cwd-derived repo. Those rows are identifiable: ``repo_owner = 'home'``.
2. ``derive_repo_from_cwd`` knew three path shapes and invented a fake
   repo key (``code``) for anything else.
3. Nothing fell back to the files a session actually touched.

The code fixes are in ``neura/telemetry/chat_network.py``,
``neura/telemetry/repo_derivation.py`` and
``neura/db/repositories/telemetry_repo.py``. This script applies the same
fixes to rows that were already written.

No drift by construction
========================

Every rule this script applies is the *same function* ingest calls:
:func:`~neura.telemetry.repo_derivation.derive_repo_from_cwd`,
:func:`~neura.telemetry.file_access.repo_from_payloads` and
:func:`~neura.telemetry.repo_derivation.modal_repo`. There is no
re-implemented heuristic here — if the backfill and ingest ever disagree
about a session, it is a bug in one shared function, not in two copies of
a rule.

What it does, per session
=========================

Candidate set: every session where ``repo_source IS DISTINCT FROM
'git_remote'`` **or** ``repo_owner = 'home'`` (the bogus-parse marker).
Sessions with a genuine, host-checked GitHub remote are never touched.

For each candidate, in order — first rule that yields a repo wins:

* ``reset_home`` — ``repo_owner = 'home'``: the stored attribution is
  known-bogus. It is discarded *before* the rules below run, so a session
  poisoned by rule 1 is re-derived from scratch rather than kept.
* ``cwd`` — ``derive_repo_from_cwd(cwd)`` under the widened rules
  (sibling ``<repo>-worktrees/<branch>`` roots, tool-private worktree
  roots, ``~/<repo>``, ``file://``, container-segment rejection).
  Writes ``repo_source='cwd_heuristic'``.
* ``file_paths`` — the modal repo across the session's file touches,
  read from ``telemetry_fact_knowledge_touch`` when those facts exist
  and re-extracted from ``telemetry_events.payload`` when they do not.
  Writes ``repo_source='file_paths'``.
* ``unrecoverable`` — nothing yielded a repo. A row whose only
  attribution was ``home/*`` is still cleared, because a wrong repo is
  worse than an honest NULL: it silently pollutes every repo facet.

``branch`` is filled from the same derivation when the column is NULL —
never overwritten, since a stored branch came from the daemon's own
``gitBranch`` and is better evidence than a directory name.

Safety
======

* ``--dry-run`` is the **default**. Nothing is written without ``--apply``.
* Writes are guarded in SQL as well as in Python: the UPDATE re-asserts
  the candidate predicate, so a concurrent ingest that landed a real
  (host-checked) remote mid-run wins the race, not this script. Rows lost
  that way are reported as ``lost to a live remote``, never counted as
  written.
* Idempotent: re-running converges. A session already carrying the value
  this script would write is counted ``unchanged`` and not updated.
* Batched by session id with an explicit ``--limit`` / ``--session-id``
  escape hatch, and one transaction per batch — a crash leaves earlier
  batches applied and later ones untouched, both self-consistent.
* Requires migration ``016_repo_source_file_paths`` (it writes
  ``repo_source='file_paths'``, which 009's CHECK constraint rejects).

Usage
=====

::

    # Report only — safe, the default.
    infisical run -- uv run python scripts/backfill_telemetry_repo_attribution.py

    # Same, scoped, with the per-rule recovery table.
    infisical run -- uv run python scripts/backfill_telemetry_repo_attribution.py \\
        --user-id <uuid> --limit 5000

    # Write.
    infisical run -- uv run python scripts/backfill_telemetry_repo_attribution.py --apply

The DSN comes from ``TELEMETRY_DATABASE_URL``. The prod internal host
does not speak TLS: pass ``?sslmode=disable`` in the URL and this script
honours it (same DSN handling as ``scripts/backfill_fact_transitions.py``
— TLS is never hard-coded to ``require``).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from collections import Counter
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlparse

import asyncpg

from neura.telemetry.file_access import repo_from_payloads
from neura.telemetry.repo_derivation import (
    REPO_SOURCE_CWD,
    REPO_SOURCE_FILE_PATHS,
    derive_repo_from_cwd,
    modal_repo,
)

logger = logging.getLogger("backfill_telemetry_repo_attribution")

# The owner the unguarded parser produced for ``/home/<user>/...`` remotes.
BOGUS_OWNER = "home"

# Rule labels, in the order they are attempted. Also the report order.
RULES = ("cwd", "file_paths", "unrecoverable")


# ---------------------------------------------------------------------------
# DSN handling — mirrors scripts/backfill_fact_transitions.py
# ---------------------------------------------------------------------------


def _normalise_dsn(dsn: str) -> str:
    return dsn.replace("postgresql+asyncpg://", "postgresql://", 1)


def _resolve_dsn() -> str:
    dsn = os.environ.get("TELEMETRY_DATABASE_URL", "").strip()
    if not dsn:
        raise SystemExit(
            "TELEMETRY_DATABASE_URL is not set. Run under `infisical run --` "
            "to inject the prod / staging DSN."
        )
    return _normalise_dsn(dsn)


def _ssl_arg_for(query: str, hostname: str | None) -> bool | str | None:
    """Resolve asyncpg's ``ssl=`` from the DSN query string.

    Explicit beats inferred: ``?sslmode=disable`` wins over the
    "non-local host ⇒ require" default. The prod internal telemetry host
    rejects TLS outright, so hard-coding ``require`` would make this
    script unusable exactly where it is needed.
    """
    if "sslmode=disable" in query or "ssl=disable" in query:
        return False
    if (
        "sslmode=require" in query
        or "ssl=require" in query
        or hostname not in ("localhost", "127.0.0.1", "::1")
    ):
        return "require"
    return None


# ---------------------------------------------------------------------------
# Candidate enumeration
# ---------------------------------------------------------------------------

_CANDIDATES_SQL = """
SELECT id::text AS session_id,
       user_id::text AS user_id,
       tool,
       cwd,
       branch,
       repo_owner,
       repo_name,
       repo_source
FROM telemetry_sessions
WHERE (repo_source IS DISTINCT FROM 'git_remote' OR repo_owner = $1)
  AND ($2::text IS NULL OR user_id::text = $2)
  AND ($3::text IS NULL OR id::text = $3)
ORDER BY id
"""

# Repo candidates already derived at ingest, cheapest source first. Only
# file touches carry a repo; ``memory/*`` namespaces never do.
_TOUCH_REPOS_SQL = """
SELECT extras->>'repo_owner' AS repo_owner,
       extras->>'repo_name'  AS repo_name,
       COUNT(*)::int         AS n
FROM telemetry_fact_knowledge_touch
WHERE session_id = $1
  AND kind = 'file'
  AND COALESCE(extras->>'repo_name', '') <> ''
GROUP BY 1, 2
"""

_EVENT_PAYLOADS_SQL = """
SELECT payload
FROM telemetry_events
WHERE session_id = $1
ORDER BY seq
LIMIT $2
"""

# Guarded write. The WHERE clause is the *same* predicate the candidate
# query uses, re-asserted at write time: if a concurrent ingest landed a
# real (host-checked) GitHub remote while this run was deciding, the
# remote wins and this UPDATE matches zero rows.
#
# The ``repo_owner = $6`` half is not optional. A bogus ``home/*`` row
# carries ``repo_source='git_remote'`` — the whole reason it out-ranked
# the truth — so a guard on ``repo_source`` alone would refuse to fix
# exactly the rows this script exists for.
_APPLY_SQL = """
UPDATE telemetry_sessions
SET repo_owner  = $2::text,
    repo_name   = $3::text,
    repo_source = $4::text,
    branch      = COALESCE(branch, $5::text)
WHERE id::text = $1
  AND (repo_source IS DISTINCT FROM 'git_remote' OR repo_owner = $6::text)
"""


async def _touch_repo_candidates(
    conn: asyncpg.Connection, session_id: str
) -> list[tuple[str | None, str | None]]:
    """Repo pairs from the session's knowledge-touch facts, one per touch."""
    rows = await conn.fetch(_TOUCH_REPOS_SQL, session_id)
    candidates: list[tuple[str | None, str | None]] = []
    for row in rows:
        candidates.extend([(row["repo_owner"], row["repo_name"])] * int(row["n"]))
    return candidates


async def _repo_from_events(
    conn: asyncpg.Connection,
    session_id: str,
    *,
    provider: str,
    cwd: str | None,
    max_events: int,
) -> tuple[str | None, str | None]:
    """Re-extract from raw payloads — the literal ingest path."""
    rows = await conn.fetch(_EVENT_PAYLOADS_SQL, session_id, max_events)
    payloads: list[dict[str, Any]] = []
    for row in rows:
        raw = row["payload"]
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError):
                continue
        if isinstance(raw, dict):
            payloads.append(raw)
    return repo_from_payloads(payloads, provider=provider, cwd=cwd)


# ---------------------------------------------------------------------------
# Per-session decision — pure apart from the two lookups it awaits
# ---------------------------------------------------------------------------


class Decision:
    """What a single session resolved to, and by which rule."""

    __slots__ = ("branch", "owner", "repo", "reset_home", "rule", "session_id", "source")

    def __init__(
        self,
        session_id: str,
        *,
        rule: str,
        owner: str | None,
        repo: str | None,
        source: str | None,
        branch: str | None,
        reset_home: bool,
    ) -> None:
        self.session_id = session_id
        self.rule = rule
        self.owner = owner
        self.repo = repo
        self.source = source
        self.branch = branch
        self.reset_home = reset_home


async def _decide(
    conn: asyncpg.Connection,
    row: asyncpg.Record,
    *,
    deep: bool,
    max_events: int,
) -> Decision:
    session_id = row["session_id"]
    reset_home = row["repo_owner"] == BOGUS_OWNER
    # A known-bogus pair is discarded before anything else, so a poisoned
    # session is re-derived from scratch rather than kept.
    stored_repo = None if reset_home else row["repo_name"]
    stored_owner = None if reset_home else row["repo_owner"]

    cwd_repo, cwd_branch = derive_repo_from_cwd(row["cwd"])
    if cwd_repo:
        return Decision(
            session_id,
            rule="cwd",
            owner=stored_owner,
            repo=cwd_repo,
            source=REPO_SOURCE_CWD,
            branch=row["branch"] or cwd_branch,
            reset_home=reset_home,
        )

    fp_owner, fp_repo = modal_repo(await _touch_repo_candidates(conn, session_id))
    if not fp_repo and deep:
        fp_owner, fp_repo = await _repo_from_events(
            conn,
            session_id,
            provider=row["tool"],
            cwd=row["cwd"],
            max_events=max_events,
        )
    if fp_repo:
        return Decision(
            session_id,
            rule="file_paths",
            owner=fp_owner or stored_owner,
            repo=fp_repo,
            source=REPO_SOURCE_FILE_PATHS,
            branch=row["branch"] or cwd_branch,
            reset_home=reset_home,
        )

    return Decision(
        session_id,
        rule="unrecoverable",
        # Nothing was recovered. Keep whatever was legitimately stored;
        # clear a ``home/*`` pair, because a wrong repo pollutes every
        # facet it appears in and an honest NULL does not.
        owner=stored_owner,
        repo=stored_repo,
        source=None if reset_home else row["repo_source"],
        branch=row["branch"] or cwd_branch,
        reset_home=reset_home,
    )


def _is_noop(row: asyncpg.Record, decision: Decision) -> bool:
    return (
        not decision.reset_home
        and row["repo_owner"] == decision.owner
        and row["repo_name"] == decision.repo
        and row["repo_source"] == decision.source
        and (row["branch"] is not None or decision.branch is None)
    )


# ---------------------------------------------------------------------------
# Backfill loop
# ---------------------------------------------------------------------------


async def _backfill(
    conn: asyncpg.Connection,
    *,
    apply: bool,
    user_id: str | None,
    session_id_filter: str | None,
    limit: int | None,
    batch_size: int,
    deep: bool,
    max_events: int,
) -> dict[str, Any]:
    rows = await conn.fetch(_CANDIDATES_SQL, BOGUS_OWNER, user_id, session_id_filter)
    if limit is not None:
        rows = rows[:limit]
    logger.info("candidates.loaded count=%d apply=%s deep=%s", len(rows), apply, deep)

    by_rule: Counter[str] = Counter()
    recovered_by_rule: Counter[str] = Counter()
    reset_home = 0
    unchanged = 0
    written = 0
    raced = 0
    failed = 0
    started = time.monotonic()
    pending: list[Decision] = []

    async def _flush() -> None:
        nonlocal written, failed, raced
        if not apply or not pending:
            pending.clear()
            return
        async with conn.transaction():
            for decision in pending:
                try:
                    status = await conn.execute(
                        _APPLY_SQL,
                        decision.session_id,
                        decision.owner,
                        decision.repo,
                        decision.source,
                        decision.branch,
                        BOGUS_OWNER,
                    )
                except Exception:
                    failed += 1
                    logger.warning(
                        "session.update_failed session_id=%s", decision.session_id, exc_info=True
                    )
                    continue
                # ``UPDATE 0`` means the race guard fired — a concurrent
                # ingest landed a real remote. Not an error, but it must
                # be visible: silently counting it as written would make
                # a run that changed nothing look successful.
                if status.rsplit(" ", 1)[-1] == "0":
                    raced += 1
                else:
                    written += 1
        pending.clear()

    for index, row in enumerate(rows, start=1):
        try:
            decision = await _decide(conn, row, deep=deep, max_events=max_events)
        except Exception:
            failed += 1
            logger.warning("session.decide_failed session_id=%s", row["session_id"], exc_info=True)
            continue

        by_rule[decision.rule] += 1
        if decision.reset_home:
            reset_home += 1
        if decision.repo and not row["repo_name"]:
            recovered_by_rule[decision.rule] += 1

        if _is_noop(row, decision):
            unchanged += 1
        else:
            pending.append(decision)

        if index % batch_size == 0:
            await _flush()
            elapsed = time.monotonic() - started
            logger.info(
                "progress seen=%d/%d written=%d unchanged=%d failed=%d rate=%.1f sess/s",
                index,
                len(rows),
                written,
                unchanged,
                failed,
                index / elapsed if elapsed > 0 else 0.0,
            )
    await _flush()

    return {
        "candidates": len(rows),
        "by_rule": dict(by_rule),
        "recovered_by_rule": dict(recovered_by_rule),
        "reset_home": reset_home,
        "unchanged": unchanged,
        "written": written,
        "raced": raced,
        "failed": failed,
    }


def _report(stats: dict[str, Any], *, apply: bool) -> None:
    mode = "APPLIED" if apply else "DRY RUN (no writes — pass --apply)"
    print(f"\n=== telemetry repo attribution backfill — {mode} ===")
    print(f"candidates            {stats['candidates']}")
    print(f"bogus home/* cleared  {stats['reset_home']}")
    print(f"already correct       {stats['unchanged']}")
    print(f"rows written          {stats['written']}")
    print(f"lost to a live remote {stats['raced']}")
    print(f"failed                {stats['failed']}")
    print("\nper-rule outcome (resolved / newly recovered from NULL):")
    for rule in RULES:
        resolved = stats["by_rule"].get(rule, 0)
        recovered = stats["recovered_by_rule"].get(rule, 0)
        print(f"  {rule:<16} {resolved:>8}   {recovered:>8}")
    print()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Recompute telemetry_sessions repo attribution using the same "
            "derivation functions ingest uses. Dry-run by default."
        ),
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write the recomputed attribution. Without this nothing is written.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Explicitly request the default (report only). Cannot be combined with --apply.",
    )
    parser.add_argument("--user-id", default=None, help="Scope to one telemetry user id.")
    parser.add_argument("--session-id", default=None, help="Scope to one session id.")
    parser.add_argument("--limit", type=int, default=None, help="Stop after N candidate sessions.")
    parser.add_argument(
        "--batch-size",
        type=int,
        default=500,
        help="Sessions per write transaction / progress line (default 500).",
    )
    parser.add_argument(
        "--deep",
        action="store_true",
        help=(
            "When a session has no knowledge-touch facts, re-extract repo "
            "candidates from its raw event payloads. Slower; use for "
            "sessions ingested before the fact table existed."
        ),
    )
    parser.add_argument(
        "--max-events",
        type=int,
        default=2000,
        help="Events per session to scan in --deep mode (default 2000).",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
    )
    args = parser.parse_args(argv)
    if args.apply and args.dry_run:
        parser.error("--apply and --dry-run are mutually exclusive.")
    return args


async def _amain(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    dsn = _resolve_dsn()
    parsed = urlparse(dsn)
    bare_dsn = parsed._replace(query="").geturl()
    ssl_arg = _ssl_arg_for(parsed.query, parsed.hostname)

    logger.info(
        "connecting host=%s db=%s ssl=%s apply=%s",
        parsed.hostname,
        parsed.path,
        ssl_arg,
        args.apply,
    )
    conn = await asyncpg.connect(bare_dsn, ssl=ssl_arg)
    try:
        stats = await _backfill(
            conn,
            apply=args.apply,
            user_id=args.user_id,
            session_id_filter=args.session_id,
            limit=args.limit,
            batch_size=args.batch_size,
            deep=args.deep,
            max_events=args.max_events,
        )
    finally:
        await conn.close()

    _report(stats, apply=args.apply)
    return 0 if stats["failed"] == 0 else 1


def main(argv: Sequence[str] | None = None) -> None:
    sys.exit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
