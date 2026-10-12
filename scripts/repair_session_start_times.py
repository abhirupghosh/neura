"""Repair telemetry session starts stored as the epoch-0 placeholder (1970-01-01).

Sessions whose first upload chunk held only untimestamped lines (most Claude
sessions: ``permission-mode``, ``file-history-snapshot`` and friends come
first) were stored with ``started_at = 1970-01-01T00:00:00Z``, and their
``telemetry_fact_sessions`` rollup with a ~56-year ``duration_sec``. Ingest
no longer writes the placeholder, and heals a row on the session's next
batch; this script repairs the rest. See
:mod:`neura.telemetry.session_start_repair` for the two passes.

**Dry run by default.** Without ``--apply`` (alias ``--yes``) the script
prints the target host / database, the counts, the pre-image it would use
and the parallelism refresh it would run, and writes nothing. With it, the
script first copies every row it can touch into
``<prefix>_sessions`` / ``<prefix>_fact_sessions`` (first capture wins, so a
re-run never overwrites the original values), then runs the passes. The
prefix is the earliest existing ``telemetry_start_repair_preimage_<yyyymmdd>``
(a new one dated today when there is none), or ``--preimage-prefix``: a
resume on a later day keeps adding to the first capture.

**When to run.** Once, after the release carrying the ingest fix is deployed
(running it earlier is harmless but a still-old ingest can re-break a row).
Idempotent and resumable: a re-run finds only what is left and reports 0
updated once everything is repaired. Each transaction runs under
``lock_timeout`` 5 s / ``statement_timeout`` 60 s; a batch that hits either
is retried at half the size (down to 1). Any other error stops the run with
the exact command to resume it (``--pass <pass> --start-after <id>``).

    infisical run -- uv run python scripts/repair_session_start_times.py
    infisical run -- uv run python scripts/repair_session_start_times.py --apply
    infisical run -- uv run python scripts/repair_session_start_times.py --apply \\
        --refresh-parallelism
    infisical run -- uv run python scripts/repair_session_start_times.py --apply \\
        --refresh-parallelism --since 2026-05-01 --until 2026-10-11

``TELEMETRY_DATABASE_URL`` is required. Exit codes: 0 done (or dry run), 1 a
pass or the parallelism refresh stopped (re-run with the printed command to
continue).

The parallelism rollup keys a session on its start day, so a session stored
at the placeholder was counted on 1970-01-01. ``--refresh-parallelism``
recomputes every ``(user_id, day)`` between the earliest and latest repaired
start, then deletes those rows. The range is read back from the pre-image
(every repaired row is in it), so a re-run after a refresh that stopped
finds it again even though the passes have nothing left to do. Before the
refresh starts, and in its place without the flag, the script prints the
range and the equivalent manual commands (runbook
``docs/telemetry-analytics.md`` 9.9). ``--refresh-parallelism --since D
--until D`` (both days inclusive) runs the refresh alone over that range,
without the passes or the pre-image.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlparse

import asyncpg

from neura.telemetry.session_start_repair import (
    DEFAULT_FACT_BATCH,
    DEFAULT_SESSION_BATCH,
    PLACEHOLDER_DAY,
    PassResult,
    RepairInterruptedError,
    backfill_parallelism_command,
    capture_preimage,
    check_prefix,
    count_placeholder_starts,
    refresh_parallelism,
    repair,
    repaired_range,
    resolve_preimage_prefix,
)

logger = logging.getLogger("repair_session_start_times")

EXIT_FAILED = 1
_PASSES = {"both": ("sessions", "facts"), "sessions": ("sessions",), "facts": ("facts",)}


def _connect_args(env: str) -> tuple[str, bool | str | None, str | None, str]:
    """DSN, ssl mode, host and database (ssl rules as ``scripts/backfill_session_digests.py``)."""
    dsn = os.environ.get(env, "").strip()
    if not dsn:
        raise SystemExit(f"{env} is not set. Run under `infisical run --`.")
    dsn = dsn.replace("postgresql+asyncpg://", "postgresql://", 1)
    parsed = urlparse(dsn)
    query = parsed.query
    ssl: bool | str | None
    if "sslmode=disable" in query or "ssl=disable" in query:
        ssl = False
    elif "require" in query or parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        ssl = "require"
    else:
        ssl = None
    return parsed._replace(query="").geturl(), ssl, parsed.hostname, parsed.path.lstrip("/")


def _positive(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return n


def _uuid(value: str) -> str:
    import uuid

    try:
        return str(uuid.UUID(value))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not a uuid: {value!r}") from exc


def _prefix(value: str) -> str:
    try:
        return check_prefix(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not an ISO date: {value!r}") from exc


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=(
            "Repair telemetry session starts stored as the 1970-01-01 placeholder. "
            "Dry run by default."
        )
    )
    p.add_argument(
        "--apply",
        "--yes",
        dest="apply",
        action="store_true",
        help="Capture the pre-image, then write. Without this nothing is written.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Explicitly request the default (counts only). Cannot be combined with --apply.",
    )
    p.add_argument(
        "--pass",
        dest="passes",
        choices=sorted(_PASSES),
        default="both",
        help="Which pass(es) to run (default both, sessions first).",
    )
    p.add_argument(
        "--start-after",
        type=_uuid,
        default=None,
        help="Resume the first selected pass after this id (printed when a pass stops).",
    )
    p.add_argument(
        "--session-batch-size",
        type=_positive,
        default=DEFAULT_SESSION_BATCH,
        help=f"Sessions per batch in pass 1 (default {DEFAULT_SESSION_BATCH}; halves on timeout).",
    )
    p.add_argument(
        "--fact-batch-size",
        type=_positive,
        default=DEFAULT_FACT_BATCH,
        help=f"Rollup rows per batch in pass 2 (default {DEFAULT_FACT_BATCH}; halves on timeout).",
    )
    p.add_argument(
        "--preimage-prefix",
        type=_prefix,
        default=None,
        help=(
            "Pre-image table prefix (<prefix>_sessions, <prefix>_fact_sessions). Default: "
            "the earliest existing telemetry_start_repair_preimage_<yyyymmdd>, else today's."
        ),
    )
    p.add_argument(
        "--refresh-parallelism",
        action="store_true",
        help=(
            "After the passes, recompute every (user, day) in the repaired start range "
            "(read from the pre-image), then delete the 1970-01-01 parallelism rows."
        ),
    )
    p.add_argument(
        "--since",
        type=_day,
        default=None,
        help="With --refresh-parallelism: refresh only, from this day (inclusive), no passes.",
    )
    p.add_argument(
        "--until",
        type=_day,
        default=None,
        help="With --refresh-parallelism: refresh only, up to this day (inclusive), no passes.",
    )
    args = p.parse_args(argv)
    if args.apply and args.dry_run:
        p.error("--apply and --dry-run are mutually exclusive.")
    if (args.since is None) != (args.until is None):
        p.error("--since and --until go together.")
    if args.since is not None:
        if not args.refresh_parallelism:
            p.error("--since/--until select the parallelism refresh: add --refresh-parallelism.")
        if args.since > args.until:
            p.error("--since is after --until.")
        if args.passes != "both" or args.start_after is not None:
            p.error("--since/--until run the refresh alone: drop --pass and --start-after.")
    return args


def _print_pass(label: str, r: PassResult) -> None:
    print(
        f"{label}: scanned={r.scanned} updated={r.updated} real_start={r.real_starts} "
        f"no_real_start={r.updated - r.real_starts} batches={r.batches} "
        f"final_batch_size={r.batch_size} last_id={r.cursor}"
    )


def _resume_hint(exc: RepairInterruptedError, args: argparse.Namespace) -> str:
    """The command that resumes where the run stopped.

    ``--start-after`` resumes the first selected pass; a later pass always
    starts from the beginning, so a stopped pass 1 resumes as ``both``.
    """
    rest = "facts" in _PASSES[args.passes] and exc.pass_name == "sessions"
    pass_arg = "both" if rest else exc.pass_name
    extra = "".join(
        [
            f" --preimage-prefix {args.preimage_prefix}" if args.preimage_prefix else "",
            " --refresh-parallelism" if args.refresh_parallelism else "",
        ]
    )
    return (
        "re-run to continue: scripts/repair_session_start_times.py --apply "
        f"--pass {pass_arg} --start-after {exc.cursor}{extra}"
    )


def _refresh_hints(since: date, until: date, args: argparse.Namespace) -> list[str]:
    """How to (re)run the parallelism refresh for ``since..until`` by hand."""
    prefix = f" --preimage-prefix {args.preimage_prefix}" if args.preimage_prefix else ""
    return [
        f"parallelism range: {since.isoformat()}..{until.isoformat()} (both days inclusive)",
        "  this script:  scripts/repair_session_start_times.py --apply --refresh-parallelism "
        f"--since {since.isoformat()} --until {until.isoformat()}{prefix}",
        f"  or manually:  {backfill_parallelism_command(since, until)}; then "
        "DELETE FROM telemetry_fact_parallelism "
        f"WHERE day = '{PLACEHOLDER_DAY.isoformat()}'",
    ]


async def _refresh(conn: Any, since: date, until: date, args: argparse.Namespace) -> int:
    """Print the range and the manual commands, then run the refresh."""
    for line in _refresh_hints(since, until, args):
        print(line)
    if not args.apply:
        return 0
    try:
        refreshed = await refresh_parallelism(conn, since, until)
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError) as exc:
        print(f"parallelism refresh stopped: {type(exc).__name__}: {exc}", file=sys.stderr)
        print(
            "the 1970-01-01 rows are dropped only after every day is recomputed; "
            "re-run either command above to finish",
            file=sys.stderr,
        )
        return EXIT_FAILED
    print(
        f"parallelism: recomputed {refreshed['upserted']} (user, day) rows "
        f"{since.isoformat()}..{until.isoformat()}, then deleted {refreshed['deleted']} rows "
        f"on {PLACEHOLDER_DAY.isoformat()}"
    )
    return 0


async def _run(args: argparse.Namespace) -> int:
    dsn, ssl, host, database = _connect_args("TELEMETRY_DATABASE_URL")
    mode = "APPLY" if args.apply else "DRY RUN (no writes; pass --apply)"
    print(f"target: host={host} db={database} mode={mode}")
    try:
        conn = await asyncpg.connect(dsn=dsn, ssl=ssl)
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError) as exc:
        print(f"could not connect: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_FAILED
    try:
        if args.since is not None:
            # The refresh alone: no passes, no pre-image.
            return await _refresh(conn, args.since, args.until, args)

        before = await count_placeholder_starts(conn)
        print(
            f"to repair: sessions={before['sessions']} fact_sessions={before['fact_sessions']} "
            f"(settled fact rows with no real start: {before['fact_sessions_settled']})"
        )
        prefix, exists = await resolve_preimage_prefix(
            conn, args.preimage_prefix, datetime.now(UTC).date()
        )
        print(
            f"pre-image: {prefix}_sessions / {prefix}_fact_sessions "
            f"({'existing, rows not captured yet are added' if exists else 'new'})"
        )
        if not args.apply:
            span = await repaired_range(conn, prefix) if exists else None
            if span is not None:
                print("already repaired, per the pre-image:")
                for line in _refresh_hints(span[0].date(), span[1].date(), args):
                    print(line)
            return 0

        preimage = await capture_preimage(conn, prefix)
        print(
            f"pre-image: {preimage.prefix}_sessions +{preimage.sessions_added} rows, "
            f"{preimage.prefix}_fact_sessions +{preimage.fact_sessions_added} rows"
        )
        try:
            result = await repair(
                conn,
                session_batch_size=args.session_batch_size,
                fact_batch_size=args.fact_batch_size,
                passes=_PASSES[args.passes],
                start_after=args.start_after,
            )
        except RepairInterruptedError as exc:
            logger.error("repair stopped: %s", exc)
            _print_pass(f"{exc.pass_name} (partial)", exc.partial)
            print(f"repair stopped: {exc}", file=sys.stderr)
            print(_resume_hint(exc, args), file=sys.stderr)
            return EXIT_FAILED
        if "sessions" in _PASSES[args.passes]:
            _print_pass("sessions", result.sessions)
        if "facts" in _PASSES[args.passes]:
            _print_pass("fact_sessions", result.fact_sessions)
        run_span = result.real_start_range
        if run_span is None:
            print("repaired real starts (this run): none")
        else:
            print(
                f"repaired real starts (this run): min={run_span[0].isoformat()} "
                f"max={run_span[1].isoformat()}"
            )
        after = await count_placeholder_starts(conn)
        print(
            f"left: sessions={after['sessions']} fact_sessions={after['fact_sessions']} "
            f"(settled fact rows with no real start: {after['fact_sessions_settled']})"
        )
        # Every run's repairs, read back from the pre-image: a re-run after a
        # refresh that stopped repairs nothing but still finds the range.
        span = await repaired_range(conn, prefix)
        if span is None:
            print("parallelism: nothing repaired, nothing to refresh")
            return 0
        since, until = span[0].date(), span[1].date()
        if not args.refresh_parallelism:
            print("parallelism refresh not run (pass --refresh-parallelism, or by hand):")
            for line in _refresh_hints(since, until, args):
                print(line)
            return 0
        return await _refresh(conn, since, until, args)
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError) as exc:
        print(
            f"stopped: {type(exc).__name__}: {exc}; every committed batch stays, "
            "re-run to continue",
            file=sys.stderr,
        )
        return EXIT_FAILED
    finally:
        with contextlib.suppress(Exception):
            await conn.close()


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return asyncio.run(_run(_parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
