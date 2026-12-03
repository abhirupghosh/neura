"""Attribute session families to repositories with jev (telemetry migration 028).

Asks the jev evaluation model, once per eligible human session family, which
repository the family primarily worked in and which others it touched, and
writes the answer below every deterministic source (``repo_source='jev'``,
``telemetry_session_repos`` rows with ``source='jev'``). Eligibility, the
decision rule, the write rules (never over deterministic evidence) and the
spend controls are the hourly job's
(:mod:`neura.telemetry.repo_attribution_derivation`). Families never asked
come first, then those with a member still lacking a repository.

**Costs money** (jev input tokens, $0.042 / 1M through the Vercel AI Gateway,
always zero data retention). A backfill is refused unless
``TELEMETRY_REPO_INFERENCE_ENABLED`` is set (or ``--dry-run``). ``--dry-run``
builds every state and prints how many families a real run would ask about
and an (over-)estimate of the input tokens, without calling jev or writing
anything — run it first. The daily cap
``TELEMETRY_REPO_INFERENCE_DAILY_TOKEN_BUDGET`` applies, shared with the hourly
job; ``--max-tokens`` replaces it for this run (the spend is still recorded
against today) and also caps the run itself. A run the cap stops exits 3;
re-running continues, because answered families are no longer eligible.
``--limit`` bounds the families; ``--only-unattributed`` restricts the run to
families with a member that has no repository; ``--retry-failed`` also tries
families in failure backoff.

Candidates and labels come from the canonical repository catalog
(:mod:`neura.telemetry.repo_catalog`, question set ``repo_attribution.v2``):
a session whose repository names no catalog repository (``workspace``,
``worksheets``; not git-verified) counts as unattributed, and jev's answer may
replace it (the inference row keeps the replaced value).

``--normalize-only`` makes no model call: it moves deterministic
attributions under another spelling of a catalog repository onto its catalog
name (``platform-worktrees`` → ``platform``, ``pepper`` → ``platform``) —
sessions, their fan-out rows, fact rows and digests — and reports the names
left outside the catalog. Run it with ``--dry-run`` first for the counts. The
hourly job normalizes too, while inference is enabled.

``--evaluate N`` measures before anything is written: it samples ``N``
eligible families whose root has strong deterministic attribution
(``git_remote`` / ``git_context``) to a catalog repository, asks jev twice per
family — once with the full evidence block (minus the line that states the
label, and minus digest text that names a repository) and once *blind*
(transcript only: no paths, cwd, remotes, PR / commit repositories) — and
prints primary top-1 / top-2 accuracy, how often the threshold decided and how
precisely, and multi-repo precision / recall against the catalog labels
(labels outside the catalog are ignored; a family with none is skipped), plus a
sweep of precision / recall at p ∈ {0.6, 0.7, 0.8, 0.9, 0.95}. It never writes
to the database (not even the spend ledger); ``--max-tokens`` bounds it.
``--primary-min-p`` / ``--secondary-min-p`` override the decision thresholds.
``--answers-out FILE`` saves the raw answers (ids, repository names and
probabilities — never text) so ``--rescore FILE`` can re-threshold them later
without a call. ``--seed`` changes the sample; ``--verbose`` prints one line
per family.

Usage:

    infisical run -- uv run python scripts/backfill_session_repo_attribution.py \\
        --normalize-only --dry-run
    infisical run -- uv run python scripts/backfill_session_repo_attribution.py --normalize-only
    infisical run -- uv run python scripts/backfill_session_repo_attribution.py --dry-run
    infisical run -- uv run python scripts/backfill_session_repo_attribution.py \\
        --evaluate 50 --answers-out /tmp/repo-eval.json
    uv run python scripts/backfill_session_repo_attribution.py --rescore /tmp/repo-eval.json \\
        --primary-min-p 0.8
    infisical run -- uv run python scripts/backfill_session_repo_attribution.py \\
        --only-unattributed --limit 200

``TELEMETRY_DATABASE_URL`` is required (telemetry migration 028 applied:
``infisical run -- uv run alembic -c alembic_telemetry.ini upgrade head``)
except for ``--rescore``, and ``AI_GATEWAY_API_KEY`` unless ``--dry-run``,
``--normalize-only`` or ``--rescore``.

Exit codes: 0 done; 1 a family failed, another run holds the lock, the
gateway refused the key / model or stayed down (``gateway_unavailable``), a
read hit its statement timeout or the L1 state-family index is missing;
3 the token budget stopped the run (re-run to continue).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from collections.abc import Sequence
from contextlib import AsyncExitStack
from typing import Any
from urllib.parse import urlparse

import asyncpg

from neura.config import get_settings
from neura.telemetry import repo_attribution as ra
from neura.telemetry.jev import JevClient
from neura.telemetry.repo_attribution_derivation import (
    EvaluateResult,
    RunResult,
    rescore,
    run_backfill,
    run_evaluate,
    run_normalize,
)

logger = logging.getLogger("backfill_session_repo_attribution")

EXIT_FAILED = 1
EXIT_BUDGET = 3


def _connect_args(env: str) -> tuple[str, bool | str | None]:
    """DSN + ssl mode (same rules as ``scripts/backfill_session_digests.py``)."""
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
    return parsed._replace(query="").geturl(), ssl


def _positive(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return n


def _probability(value: str) -> float:
    p = float(value)
    if not 0.0 < p <= 1.0:
        raise argparse.ArgumentTypeError("must be in (0, 1]")
    return p


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Attribute session families to repositories (jev).")
    p.add_argument("--limit", type=_positive, default=None, help="Ask about at most N families.")
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Build the states and estimate the tokens; no jev call, no writes.",
    )
    p.add_argument(
        "--max-tokens",
        type=_positive,
        default=None,
        help=(
            "Input-token cap for this run and for today's ledger "
            "(default TELEMETRY_REPO_INFERENCE_DAILY_TOKEN_BUDGET)."
        ),
    )
    p.add_argument(
        "--retry-failed",
        action="store_true",
        help="Also try families in failure backoff or past the hourly job's attempt cap.",
    )
    p.add_argument(
        "--only-unattributed",
        action="store_true",
        help="Only families with a session that has no repository yet.",
    )
    p.add_argument(
        "--idle-minutes",
        type=_positive,
        default=None,
        help="Idle time a family needs (default TELEMETRY_REPO_INFERENCE_IDLE_MINUTES).",
    )
    p.add_argument(
        "--evaluate",
        type=_positive,
        default=None,
        metavar="N",
        help="Score jev (full vs blind state) on N git-attributed families; writes nothing.",
    )
    p.add_argument("--seed", default="", help="Sample seed for --evaluate.")
    p.add_argument("--verbose", action="store_true", help="--evaluate: print one line per family.")
    p.add_argument(
        "--primary-min-p",
        type=_probability,
        default=None,
        help=f"--evaluate / --rescore: primary threshold (default {ra.PRIMARY_MIN_P}).",
    )
    p.add_argument(
        "--secondary-min-p",
        type=_probability,
        default=None,
        help=f"--evaluate / --rescore: secondary threshold (default {ra.SECONDARY_MIN_P}).",
    )
    p.add_argument(
        "--answers-out",
        default=None,
        metavar="FILE",
        help="--evaluate: save the raw answers (no text) for --rescore.",
    )
    p.add_argument(
        "--rescore",
        default=None,
        metavar="FILE",
        help="Re-score a saved --evaluate run at new thresholds; no database, no calls.",
    )
    p.add_argument(
        "--normalize-only",
        action="store_true",
        help=(
            "Move attributions under another spelling onto the catalog name; no jev calls "
            "(with --dry-run: counts only)."
        ),
    )
    args = p.parse_args(argv)
    thresholds = args.primary_min_p is not None or args.secondary_min_p is not None
    if args.evaluate is not None and (
        args.dry_run or args.limit or args.only_unattributed or args.normalize_only or args.rescore
    ):
        p.error(
            "--evaluate takes only --max-tokens, --seed, --verbose, --answers-out and thresholds"
        )
    if args.rescore is not None and (
        args.dry_run or args.limit or args.only_unattributed or args.normalize_only
    ):
        p.error("--rescore takes only --primary-min-p / --secondary-min-p")
    if args.normalize_only and (args.limit or args.only_unattributed or args.retry_failed):
        p.error("--normalize-only takes only --dry-run")
    if thresholds and args.evaluate is None and args.rescore is None:
        p.error("--primary-min-p / --secondary-min-p apply to --evaluate and --rescore")
    if args.answers_out is not None and args.evaluate is None:
        p.error("--answers-out applies to --evaluate")
    return args


def _exit_code(stats: dict[str, Any]) -> int:
    if stats.get("status") in ("locked", "gateway_unavailable", "read_timeout", "index_missing"):
        return EXIT_FAILED
    if stats.get("gateway_error"):
        return EXIT_FAILED
    if stats.get("failed"):
        return EXIT_FAILED
    if stats.get("status") == "budget_exhausted" or stats.get("budget_exhausted"):
        return EXIT_BUDGET
    return 0


def _print_evaluation(
    stats: dict[str, Any], *, verbose: bool, answers_out: str | None = None
) -> None:
    rows = stats.pop("families", [])
    if answers_out:
        with open(answers_out, "w", encoding="utf-8") as fh:
            json.dump({"question_set": stats.get("question_set"), "families": rows}, fh)
        stats["answers_out"] = answers_out
    print(json.dumps(stats, indent=2, default=str))
    if verbose:
        for row in rows:
            brief = {k: v for k, v in row.items() if k not in ("full", "blind")}
            for mode in ("full", "blind"):
                got = row.get(mode) or {}
                brief[mode] = {k: v for k, v in got.items() if k not in ("answers", "candidates")}
            print(json.dumps(brief, default=str))


def _rescore(path: str, args: argparse.Namespace) -> int:
    with open(path, encoding="utf-8") as fh:
        saved = json.load(fh)
    rows = saved.get("families") if isinstance(saved, dict) else saved
    if not isinstance(rows, list):
        raise SystemExit(f"{path} is not a saved --evaluate run.")
    report = rescore(
        rows,
        primary_min_p=args.primary_min_p or ra.PRIMARY_MIN_P,
        secondary_min_p=args.secondary_min_p or ra.SECONDARY_MIN_P,
    )
    print(json.dumps(report, indent=2, default=str))
    return 0


async def _amain(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.rescore is not None:
        return _rescore(args.rescore, args)
    settings = get_settings()
    spends = not args.dry_run and not args.normalize_only
    if spends and args.evaluate is None and not settings.TELEMETRY_REPO_INFERENCE_ENABLED:
        raise SystemExit(
            "TELEMETRY_REPO_INFERENCE_ENABLED is off: the backfill spends jev tokens and writes "
            "attributions. Enable it deliberately, pass --dry-run, or --evaluate first."
        )
    if spends and not settings.AI_GATEWAY_API_KEY:
        raise SystemExit("AI_GATEWAY_API_KEY is not set. Run under `infisical run --`.")
    dsn, ssl = _connect_args("TELEMETRY_DATABASE_URL")
    started = time.monotonic()
    budget = args.max_tokens or settings.TELEMETRY_REPO_INFERENCE_DAILY_TOKEN_BUDGET

    def progress(total: RunResult) -> None:
        logger.info(
            "progress inferred=%d planned=%d primaries=%d filled=%d failed=%d skipped=%d "
            "tokens_in=%d estimated=%d cost=$%.4f elapsed=%.0fs",
            total.inferred,
            total.planned,
            total.primaries,
            total.sessions_filled,
            total.failed,
            total.skipped,
            total.input_tokens,
            total.estimated_tokens,
            total.cost_usd,
            time.monotonic() - started,
        )

    def eval_progress(total: EvaluateResult) -> None:
        logger.info(
            "evaluated=%d/%d tokens_in=%d elapsed=%.0fs",
            len(total.rows),
            total.sampled,
            total.full.input_tokens + total.blind.input_tokens,
            time.monotonic() - started,
        )

    async with AsyncExitStack() as stack:
        client: JevClient | None = None
        if spends:
            client = JevClient(settings.AI_GATEWAY_API_KEY, model=settings.JEV_MODEL)
            stack.push_async_callback(client.aclose)
        conn = await asyncpg.connect(dsn, ssl=ssl, command_timeout=600)
        stack.push_async_callback(conn.close)
        if args.normalize_only:
            stats = await run_normalize(conn, dry_run=args.dry_run)
            print(json.dumps(stats, indent=2, default=str))
            return _exit_code(stats)
        if args.evaluate is not None:
            assert client is not None
            stats = await run_evaluate(
                conn,
                client,
                n=args.evaluate,
                seed=args.seed,
                max_tokens=budget,
                primary_min_p=args.primary_min_p or ra.PRIMARY_MIN_P,
                secondary_min_p=args.secondary_min_p or ra.SECONDARY_MIN_P,
                progress=eval_progress,
            )
            _print_evaluation(stats, verbose=args.verbose, answers_out=args.answers_out)
            return _exit_code(stats)
        stats = await run_backfill(
            conn,
            client,
            idle_minutes=args.idle_minutes or settings.TELEMETRY_REPO_INFERENCE_IDLE_MINUTES,
            budget_tokens=budget,
            limit=args.limit,
            max_tokens=args.max_tokens,
            dry_run=args.dry_run,
            retry_failed=args.retry_failed,
            only_unattributed=args.only_unattributed,
            progress=progress,
        )
    print(json.dumps(stats, indent=2, default=str))
    return _exit_code(stats)


def main_exit_code(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return its exit code (what :func:`main` exits with)."""
    return asyncio.run(_amain(argv))


def main(argv: Sequence[str] | None = None) -> None:
    sys.exit(main_exit_code(argv))


if __name__ == "__main__":
    main()
