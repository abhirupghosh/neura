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
'git_remote'``, plus any row carrying a known-bogus attribution (see
:func:`_is_bogus`) whatever its source.

The same precedence ingest uses decides every write
(:data:`~neura.telemetry.repo_derivation.REPO_SOURCE_RANKS`): a candidate
is written only when its rank is **strictly greater** than what is
stored. What is stored ranks as follows:

* **0 — recomputed from scratch.** A known-bogus pair (``home/dev``,
  ``../repo``, a dot-prefixed tool directory as the repo name), an empty
  row, or a value this script's own rules produced (``cwd_heuristic``,
  ``file_paths``) — those are pure functions of ``cwd`` and the touched
  paths, so re-running the fixed functions over the same inputs is a
  correction, not an overwrite of better evidence.
* **protected** — ``mcp`` (ranked with ``cwd_heuristic``), legacy rows
  with a name but no source (pre-009; ranked as ``cwd_heuristic`` exactly
  as ingest does), and ``git_remote`` / ``git_context`` (the top rung). No
  rule here out-ranks them, so they are never touched unless known-bogus.
* **replaceable** — ``jev`` (telemetry migration 028, the lowest rung):
  any repo this script derives replaces it; with nothing derived it is
  kept, like any other stored value worth more than a NULL.

Rules, first one that yields a repo wins:

* ``cwd`` — ``derive_repo_from_cwd(cwd)`` under the widened rules. Ranked
  ``cwd_heuristic``, writes ``repo_source='cwd_heuristic'``.
* ``file_paths`` — the modal repo across the session's file touches,
  read from ``telemetry_fact_knowledge_touch`` (or, with ``--deep``,
  re-extracted from ``telemetry_events.payload``). Ranked ``file_paths``,
  below every observed source and above ``jev``.
* ``protected`` — a stored attribution that out-ranks every candidate.
  Left alone.
* ``unrecoverable`` — nothing yielded a repo and nothing is protected.
  The row is cleared to NULL: a wrong repo pollutes every facet it
  appears in, an honest NULL does not.

``(repo_owner, repo_name, repo_source)`` are written as one tuple. An
owner survives only when the repo name is unchanged; a new name never
inherits the previous repo's owner.

``branch`` is filled from the same derivation when the column is NULL —
never overwritten, since a stored branch came from the daemon's own
``gitBranch`` and is better evidence than a directory name.

Safety
======

* ``--dry-run`` is the **default**. Nothing is written without ``--apply``.
* Optimistic concurrency: the UPDATE matches only if the row still holds
  the exact ``(owner, name, source)`` this run read. If a concurrent ingest
  changed it mid-run, ingest wins and the row is reported as ``lost to a
  live ingest``, never counted as written.
* Each session is written under its own savepoint inside the batch
  transaction, so one failing row (lock timeout, deadlock with ingest)
  rolls back only itself. ``written`` is only counted once the batch
  commits.
* Idempotent: re-running converges. A session already carrying the value
  this script would write is counted ``unchanged`` and not updated.
* Every written session also gets, in the same savepoint: its
  ``telemetry_session_repos`` ``primary`` row re-pointed (the
  ``?repo_key=`` filter reads it), and its ``telemetry_fact_events.repo_name``
  re-stamped (the ``/agg/*`` analytics read it). Skip the latter with
  ``--no-sync-facts``. The continuous aggregates are **not** refreshed
  here — run ``CALL refresh_continuous_aggregate('<agg>', NULL, NULL)``
  for each CAGG afterwards (the script prints the list).
* Requires migration ``016_repo_source_file_paths`` (it writes
  ``repo_source='file_paths'``, which 009's CHECK constraint rejects).
  ``--apply`` refuses to start without it.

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
import re
import sys
import time
from collections import Counter
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlparse

import asyncpg

from neura.db.repositories.telemetry_repo import sync_primary_session_repo_sql
from neura.telemetry.file_access import repo_from_payloads
from neura.telemetry.repo_derivation import (
    REPO_SOURCE_CWD,
    REPO_SOURCE_FILE_PATHS,
    derive_repo_from_cwd,
    modal_repo,
    repo_locator_from_path,
    repo_source_rank,
)

logger = logging.getLogger("backfill_telemetry_repo_attribution")

# Owners the unguarded parser produced from filesystem-path remotes
# (``/home/<user>/...``, ``/Users/<user>/...``).
BOGUS_OWNERS = frozenset({"home", "Users"})

# Mirrors ``repo_derivation``'s bare-homedir rule: the old fallback never
# derived a repo from ``/home/<user>`` itself.
_BARE_HOMEDIR_RE = re.compile(r"^(?:/Users|/home)/[^/]+$")

# A GitHub owner is alphanumeric-led; ``..`` / ``.`` came from a relative
# path remote (``git clone ../neura-frontend``).
_OWNER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

# Sources this script's own rules produce. They are pure functions of the
# session's cwd and touched paths, so a stored value of either is
# re-derived with the fixed functions rather than protected.
RECOMPUTED_SOURCES = frozenset({REPO_SOURCE_CWD, REPO_SOURCE_FILE_PATHS})

# Rule labels, in the order they are attempted. Also the report order.
RULES = ("cwd", "file_paths", "protected", "unrecoverable")


def _is_junk_cwd_name(name: str, cwd: str | None) -> bool:
    """True when a stored cwd-derived name is exactly what the old rules invented.

    The pre-fix fallback stamped a cwd's *last* segment as the repo key (never
    a bare homedir's — that returned NULL). So a stored name equal to its own
    cwd's last segment, or a dot directory, is provably a guess. Any other
    match — a username that happens to equal a repo name — is not evidence.
    """
    if name.startswith("."):
        return True
    path = (cwd or "").removeprefix("file://").rstrip("/")
    if not path or _BARE_HOMEDIR_RE.match(path):
        return False
    return path.rsplit("/", 1)[-1] == name


def _is_bogus(owner: str | None, name: str | None) -> bool:
    """True for an attribution no correct parser could have produced."""
    if owner and (owner in BOGUS_OWNERS or not _OWNER_RE.match(owner)):
        return True
    return bool(name) and name.startswith(".")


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
WHERE (repo_source IS DISTINCT FROM 'git_remote'
       OR repo_owner = ANY($1::text[])
       OR repo_owner LIKE '.%'
       OR repo_name LIKE '.%')
  AND ($2::text IS NULL OR user_id::text = $2)
  AND ($3::text IS NULL OR id::text = $3)
ORDER BY id
"""

# Repo candidates already derived at ingest, cheapest source first. Only
# file touches carry a repo; ``memory/*`` namespaces never do.
# The stored ``extras->>'repo_name'`` was computed by the locator as it was
# at ingest time, which read ``~/code/neura-worktrees/<branch>/…`` as a
# repo called ``neura-worktrees`` and ``~/code/worksheets/…`` as
# ``worksheets``. So only the absolute path is trusted, and the repo is
# recomputed from it with today's locator — the same function ingest uses.
# Touches with no absolute path were relativised against the session's own
# repo, so they carry no independent evidence and are skipped.
_TOUCH_REPOS_SQL = """
SELECT extras->>'path_abs'   AS path_abs,
       extras->>'repo_owner' AS repo_owner,
       extras->>'repo_name'  AS repo_name,
       COUNT(*)::int         AS n
FROM telemetry_fact_knowledge_touch
WHERE session_id = $1
  AND kind = 'file'
  AND COALESCE(extras->>'path_abs', '') <> ''
GROUP BY 1, 2, 3
"""

_EVENT_PAYLOADS_SQL = """
SELECT payload
FROM telemetry_events
WHERE session_id = $1
ORDER BY seq
LIMIT $2
"""

# Optimistic write: matches only if the row still holds exactly the
# ``(owner, name, source)`` this run read. A concurrent ingest that changed
# it in between wins, and this UPDATE matches zero rows.
_APPLY_SQL = """
UPDATE telemetry_sessions
SET repo_owner  = $2::text,
    repo_name   = $3::text,
    repo_source = $4::text,
    branch      = COALESCE(branch, $5::text)
WHERE id = $1::uuid
  AND repo_owner  IS NOT DISTINCT FROM $6::text
  AND repo_name   IS NOT DISTINCT FROM $7::text
  AND repo_source IS NOT DISTINCT FROM $8::text
"""

# Facts carry a de-normalised copy of the session's repo_name, and the
# ``/agg/*`` analytics (and the CAGGs over them) filter on it.
_SYNC_FACTS_SQL = """
UPDATE telemetry_fact_events
SET repo_name = $2::text
WHERE session_id = $1::uuid
  AND repo_name IS DISTINCT FROM $2::text
"""

_SYNC_PRIMARY_DELETE_SQL, _SYNC_PRIMARY_UPSERT_SQL = sync_primary_session_repo_sql("$1")

_MIGRATION_016_SQL = """
SELECT pg_get_constraintdef(oid)
FROM pg_constraint
WHERE conname = 'ck_telemetry_sessions_repo_source'
"""

_CAGGS_SQL = "SELECT view_name FROM timescaledb_information.continuous_aggregates"


async def _touch_repo_candidates(
    conn: asyncpg.Connection, session_id: str
) -> list[tuple[str | None, str | None]]:
    """Repo pairs from the session's knowledge-touch facts, one per touch."""
    rows = await conn.fetch(_TOUCH_REPOS_SQL, session_id)
    candidates: list[tuple[str | None, str | None]] = []
    for row in rows:
        located = repo_locator_from_path(row["path_abs"])
        if not located:
            continue
        repo = located[0]
        # An owner is only evidence for the repo it was recorded against.
        owner = row["repo_owner"] if row["repo_name"] == repo else None
        candidates.extend([(owner, repo)] * int(row["n"]))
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

    __slots__ = (
        "branch",
        "owner",
        "repo",
        "reset_home",
        "rule",
        "session_id",
        "source",
    )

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
    stored_owner = row["repo_owner"]
    stored_repo = row["repo_name"]
    stored_source = row["repo_source"]
    bogus = _is_bogus(stored_owner, stored_repo)

    # What the stored attribution is worth. Bogus, empty, or produced by
    # this script's own (now fixed) rules ⇒ 0: re-derived from scratch.
    # Anything else keeps the rank ingest gives it, with the same legacy
    # carve-out (a name but no source ⇒ cwd_heuristic).
    if bogus or not stored_repo or stored_source in RECOMPUTED_SOURCES:
        stored_rank = 0
    elif stored_source is None:
        stored_rank = repo_source_rank(REPO_SOURCE_CWD)
    else:
        stored_rank = repo_source_rank(stored_source)
    # An owner may only survive if it belongs to the repo being written.
    keep_owner = None if bogus else stored_owner

    cwd_repo, cwd_branch = derive_repo_from_cwd(row["cwd"])
    branch = row["branch"] or cwd_branch

    candidate: tuple[str, str | None, str, str] | None = None
    if cwd_repo:
        owner = keep_owner if stored_repo == cwd_repo else None
        candidate = ("cwd", owner, cwd_repo, REPO_SOURCE_CWD)
    elif stored_rank < repo_source_rank(REPO_SOURCE_FILE_PATHS):
        # Only pay for the touch lookup when file_paths could actually win.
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
            owner = fp_owner or (keep_owner if stored_repo == fp_repo else None)
            candidate = ("file_paths", owner, fp_repo, REPO_SOURCE_FILE_PATHS)

    if candidate and repo_source_rank(candidate[3]) > stored_rank:
        rule, owner, repo, source = candidate
        return Decision(
            session_id,
            rule=rule,
            owner=owner,
            repo=repo,
            source=source,
            branch=branch,
            reset_home=bogus,
        )

    # A stored ``file_paths`` value is replaced by a better candidate, but
    # never cleared for want of one: a run without ``--deep`` (or after the
    # knowledge-touch facts were pruned) simply has less evidence than the
    # run that recovered it. ``cwd_heuristic`` is different — its only input,
    # the cwd column, is always here, so "the fixed rules find no repo" is
    # itself evidence.
    keep_file_paths = not bogus and bool(stored_repo) and stored_source == REPO_SOURCE_FILE_PATHS
    # A stored ``cwd_heuristic`` name is only cleared when it is provably
    # junk: a dot directory, or its own cwd's last segment — exactly what the
    # old last-segment fallback invented (see :func:`_is_junk_cwd_name`). Anything else
    # may have come from a *later* batch's cwd — ``telemetry_sessions.cwd``
    # keeps the first one — and no candidate here is not evidence against it.
    keep_cwd_name = (
        not bogus
        and bool(stored_repo)
        and stored_source == REPO_SOURCE_CWD
        and not _is_junk_cwd_name(stored_repo, row["cwd"])
    )
    if stored_rank > 0 or keep_file_paths or keep_cwd_name:
        # ``mcp``, ``git_remote`` or a legacy row — better evidence than
        # anything derivable here.
        return Decision(
            session_id,
            rule="protected",
            owner=stored_owner,
            repo=stored_repo,
            source=stored_source,
            branch=branch,
            reset_home=False,
        )

    # Nothing recovered and nothing worth protecting: an honest NULL.
    return Decision(
        session_id,
        rule="unrecoverable",
        owner=None,
        repo=None,
        source=None,
        branch=branch,
        reset_home=bogus,
    )


def _is_noop(row: asyncpg.Record, decision: Decision) -> bool:
    return (
        row["repo_owner"] == decision.owner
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
    sync_facts: bool = True,
) -> dict[str, Any]:
    rows = await conn.fetch(_CANDIDATES_SQL, sorted(BOGUS_OWNERS), user_id, session_id_filter)
    if limit is not None:
        rows = rows[:limit]
    logger.info("candidates.loaded count=%d apply=%s deep=%s", len(rows), apply, deep)

    by_rule: Counter[str] = Counter()
    recovered_by_rule: Counter[str] = Counter()
    replaced_by_rule: Counter[str] = Counter()
    reset_home = 0
    unchanged = 0
    written = 0
    raced = 0
    failed = 0
    facts_restamped = 0
    started = time.monotonic()
    pending: list[tuple[asyncpg.Record, Decision]] = []

    async def _write_one(row: asyncpg.Record, decision: Decision) -> tuple[bool, int]:
        """One session, under its own savepoint. Returns (written, facts)."""
        async with conn.transaction():
            status = await conn.execute(
                _APPLY_SQL,
                decision.session_id,
                decision.owner,
                decision.repo,
                decision.source,
                decision.branch,
                row["repo_owner"],
                row["repo_name"],
                row["repo_source"],
            )
            # ``UPDATE 0``: the row changed under us — ingest wins. Not an
            # error, but never counted as written.
            if status.rsplit(" ", 1)[-1] == "0":
                return False, 0
            await conn.execute(_SYNC_PRIMARY_DELETE_SQL, decision.session_id)
            await conn.execute(_SYNC_PRIMARY_UPSERT_SQL, decision.session_id)
            facts = 0
            if sync_facts:
                fact_status = await conn.execute(
                    _SYNC_FACTS_SQL, decision.session_id, decision.repo
                )
                facts = int(fact_status.rsplit(" ", 1)[-1] or 0)
            return True, facts

    async def _flush() -> None:
        nonlocal written, failed, raced, facts_restamped
        if not apply or not pending:
            pending.clear()
            return
        batch_written = batch_raced = batch_failed = batch_facts = 0
        try:
            async with conn.transaction():
                for row, decision in pending:
                    # Nested ``transaction()`` is a savepoint: a failing row
                    # (lock timeout, deadlock with ingest) rolls back only
                    # itself instead of aborting the whole batch.
                    try:
                        ok, facts = await _write_one(row, decision)
                    except Exception:
                        batch_failed += 1
                        logger.warning(
                            "session.update_failed session_id=%s",
                            decision.session_id,
                            exc_info=True,
                        )
                        continue
                    if ok:
                        batch_written += 1
                        batch_facts += facts
                    else:
                        batch_raced += 1
        except Exception:
            # The batch itself did not commit: nothing in it was written.
            failed += len(pending)
            logger.warning("batch.commit_failed size=%d", len(pending), exc_info=True)
        else:
            written += batch_written
            raced += batch_raced
            failed += batch_failed
            facts_restamped += batch_facts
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
        elif decision.repo and row["repo_name"] and decision.repo != row["repo_name"]:
            # Made visible so a dry run that replaces attributions never
            # reads as harmless.
            replaced_by_rule[decision.rule] += 1

        if _is_noop(row, decision):
            unchanged += 1
        else:
            pending.append((row, decision))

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
        "replaced_by_rule": dict(replaced_by_rule),
        "reset_home": reset_home,
        "unchanged": unchanged,
        "written": written,
        "raced": raced,
        "failed": failed,
        "facts_restamped": facts_restamped,
    }


def _report(stats: dict[str, Any], *, apply: bool) -> None:
    mode = "APPLIED" if apply else "DRY RUN (no writes — pass --apply)"
    print(f"\n=== telemetry repo attribution backfill — {mode} ===")
    print(f"candidates            {stats['candidates']}")
    print(f"bogus pairs reset     {stats['reset_home']}")
    print(f"already correct       {stats['unchanged']}")
    print(f"rows written          {stats['written']}")
    print(f"lost to a live ingest {stats['raced']}")
    print(f"failed                {stats['failed']}")
    print(f"fact rows re-stamped  {stats.get('facts_restamped', 0)}")
    print("\nper-rule outcome (resolved / recovered from NULL / replaced a different repo):")
    for rule in RULES:
        resolved = stats["by_rule"].get(rule, 0)
        recovered = stats["recovered_by_rule"].get(rule, 0)
        replaced = stats.get("replaced_by_rule", {}).get(rule, 0)
        print(f"  {rule:<16} {resolved:>8}   {recovered:>8}   {replaced:>8}")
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
        "--no-sync-facts",
        action="store_true",
        help=(
            "Do not re-stamp telemetry_fact_events.repo_name for written "
            "sessions. The /agg/* analytics will then disagree with the "
            "sessions list until the facts are re-stamped."
        ),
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
        if args.apply:
            constraint = await conn.fetchval(_MIGRATION_016_SQL)
            if not constraint or "file_paths" not in constraint:
                raise SystemExit(
                    "Telemetry migration 016 is not applied (ck_telemetry_sessions_repo_source "
                    "does not admit 'file_paths'). Run `alembic -c alembic_telemetry.ini "
                    "upgrade head` first."
                )
        stats = await _backfill(
            conn,
            apply=args.apply,
            user_id=args.user_id,
            session_id_filter=args.session_id,
            limit=args.limit,
            batch_size=args.batch_size,
            deep=args.deep,
            max_events=args.max_events,
            sync_facts=not args.no_sync_facts,
        )
        caggs = [r["view_name"] for r in await conn.fetch(_CAGGS_SQL)] if args.apply else []
    finally:
        await conn.close()

    _report(stats, apply=args.apply)
    if caggs and stats["written"]:
        print("Refresh the continuous aggregates so /agg/* sees the new repos:")
        for view in caggs:
            print(f"  CALL refresh_continuous_aggregate('{view}', NULL, NULL);")
        print()
    return 0 if stats["failed"] == 0 else 1


def main(argv: Sequence[str] | None = None) -> None:
    sys.exit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
