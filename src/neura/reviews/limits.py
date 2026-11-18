"""Caps, skip rules and flags for live reviews (LIVE-CONTRACT section 6, founder F6).

Every number is env-overridable (``REVIEW_<KIND>_TIME_S``, ``..._TOKENS_IN``,
``..._TOKENS_OUT``, ``..._TURNS``; ``REVIEW_PER_PR_DAY_REVIEWS``,
``REVIEW_PER_PR_DAY_REPLIES``, ``REVIEW_PER_REPO_HOUR_SANDBOXES``,
``REVIEW_MAX_SANDBOXES``). ``REVIEW_POSTING=off`` is the global kill switch and
beats ``review_repo_settings.posting_enabled``.

A review the runner splits into parallel shard runs (neura-review LIVE-CONTRACT
amendment A3) reports usage summed over its shards; :func:`shard_count` reads the
count from the run's sandbox evidence (never more than :data:`MAX_SHARDS`).

An ensemble review (amendment A4) sums usage over every generation pass and gate batch;
:func:`ensemble_runs` reads ``sandbox["ensemble"]["cost"]["cli_runs"]``. :func:`run_count`
takes the larger of the two counts and :func:`scaled_for_runs` multiplies the token and turn
caps by it, never more than :data:`MAX_ENSEMBLE_RUNS` times.
:func:`primary_context_tokens` is the archived session's own context (pass 0), which session
rollover compares, rather than the sum over every run.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from neura.db.models.review import ReviewRepoSettings


@dataclass(frozen=True)
class JobCaps:
    time_s: int
    tokens_in: int
    tokens_out: int
    turns: int


_DEFAULT_CAPS: dict[str, JobCaps] = {
    "review": JobCaps(time_s=1200, tokens_in=400_000, tokens_out=40_000, turns=60),
    "reply": JobCaps(time_s=300, tokens_in=200_000, tokens_out=8_000, turns=20),
    # Recheck: 150k tokens total; split as in + a small out allowance.
    "recheck": JobCaps(time_s=600, tokens_in=150_000, tokens_out=150_000, turns=30),
}

PER_PR_DAY_REVIEWS = 6
PER_PR_DAY_REPLIES = 40
PER_REPO_HOUR_SANDBOXES = 20
MAX_SANDBOXES = 5
REVIEW_DEBOUNCE_S = 600
RECHECK_DEBOUNCE_S = 60
SESSION_MAX_CONTEXT = 160_000
LOOP_GUARD_BOT_REPLIES = 3
# neura-review ``router.shards.ShardPolicy.max_shards``: the most CLI runs one job makes.
MAX_SHARDS = 4
# LIVE-CONTRACT A4: the most CLI runs (passes plus gate batches) of any ensemble Neura accepts.
MAX_ENSEMBLE_RUNS = 12
# Command verbs answered with a fixed text: their reply jobs never start a sandbox.
SANDBOX_FREE_VERBS = frozenset({"help", "review", "rest", "waive"})


def _env_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def caps_for(kind: str, env: Mapping[str, str] | None = None) -> JobCaps:
    env = os.environ if env is None else env
    base = _DEFAULT_CAPS[kind]
    prefix = f"REVIEW_{kind.upper()}_"
    return JobCaps(
        time_s=_env_int(env, prefix + "TIME_S", base.time_s),
        tokens_in=_env_int(env, prefix + "TOKENS_IN", base.tokens_in),
        tokens_out=_env_int(env, prefix + "TOKENS_OUT", base.tokens_out),
        turns=_env_int(env, prefix + "TURNS", base.turns),
    )


@dataclass(frozen=True)
class RateCaps:
    per_pr_day_reviews: int
    per_pr_day_replies: int
    per_repo_hour_sandboxes: int
    max_sandboxes: int
    session_max_context: int


def rate_caps(env: Mapping[str, str] | None = None) -> RateCaps:
    env = os.environ if env is None else env
    return RateCaps(
        per_pr_day_reviews=_env_int(env, "REVIEW_PER_PR_DAY_REVIEWS", PER_PR_DAY_REVIEWS),
        per_pr_day_replies=_env_int(env, "REVIEW_PER_PR_DAY_REPLIES", PER_PR_DAY_REPLIES),
        per_repo_hour_sandboxes=_env_int(
            env, "REVIEW_PER_REPO_HOUR_SANDBOXES", PER_REPO_HOUR_SANDBOXES
        ),
        max_sandboxes=_env_int(env, "REVIEW_MAX_SANDBOXES", MAX_SANDBOXES),
        session_max_context=_env_int(env, "REVIEW_SESSION_MAX_CONTEXT", SESSION_MAX_CONTEXT),
    )


def over_budget(usage: Mapping[str, Any] | None, caps: JobCaps) -> str | None:
    """The first exceeded cap (``tokens_in``, ``tokens_out``, ``turns``) or None."""
    if not usage:
        return None
    for key, limit in (
        ("tokens_in", caps.tokens_in),
        ("tokens_out", caps.tokens_out),
        ("turns", caps.turns),
    ):
        value = usage.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > limit:
            return key
    return None


def _positive_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def shard_count(sandbox: Any) -> int:
    """How many shard runs a review's usage sums over, from ``RunResult.sandbox``.

    Reads ``sandbox["shards"]["recommended_budgets"]["shards"]`` (set once the shards
    ran), else the length of the plan's ``shards`` list (``sandbox["shards"]["plan"]``
    after the run, or ``sandbox["shards"]`` itself when the run stopped before the
    report). Anything absent or malformed is 1 (an unsharded run); the count is
    clamped to :data:`MAX_SHARDS`.
    """
    report = sandbox.get("shards") if isinstance(sandbox, Mapping) else None
    if not isinstance(report, Mapping):
        return 1
    count: int | None = None
    recommended = report.get("recommended_budgets")
    if isinstance(recommended, Mapping):
        count = _positive_int(recommended.get("shards"))
    if count is None:
        plan = report.get("plan")
        plan = plan if isinstance(plan, Mapping) else report
        runs = plan.get("shards")
        if isinstance(runs, list) and runs:
            count = len(runs)
    return min(count or 1, MAX_SHARDS)


def scaled_for_shards(caps: JobCaps, shards: int) -> JobCaps:
    """``caps`` scaled for an A3 sharded run (``shards`` clamped to ``1..MAX_SHARDS``).

    ``time_s`` is unchanged: the shards run side by side in one sandbox within the
    job's wall clock. Kept for callers of the A3 name; see :func:`scaled_for_runs`.
    """
    return scaled_for_runs(caps, max(1, min(shards, MAX_SHARDS)))


def ensemble_runs(sandbox: Any) -> int | None:
    """CLI runs an ensemble review made, from ``sandbox["ensemble"]["cost"]["cli_runs"]``.

    None when the run was not an ensemble. An ensemble report without ``cost`` (a job that
    failed before or while the ensemble ran) counts as one run, as A4 says.
    """
    report = sandbox.get("ensemble") if isinstance(sandbox, Mapping) else None
    if not isinstance(report, Mapping):
        return None
    cost = report.get("cost")
    runs = _positive_int(cost.get("cli_runs")) if isinstance(cost, Mapping) else None
    return min(runs or 1, MAX_ENSEMBLE_RUNS)


def run_count(sandbox: Any) -> int:
    """How many CLI runs a review's usage sums over: shards (A3) or ensemble runs (A4)."""
    return max(shard_count(sandbox), ensemble_runs(sandbox) or 1)


def scaled_for_runs(caps: JobCaps, runs: int) -> JobCaps:
    """``caps`` with ``tokens_in``, ``tokens_out`` and ``turns`` times ``runs`` (1..12)."""
    n = max(1, min(runs, MAX_ENSEMBLE_RUNS))
    if n == 1:
        return caps
    return replace(
        caps, tokens_in=caps.tokens_in * n, tokens_out=caps.tokens_out * n, turns=caps.turns * n
    )


def primary_context_tokens(sandbox: Any) -> int | None:
    """Pass 0's context tokens (uncached input plus cache writes) for session rollover.

    None when the run was not an ensemble or pass 0 left no usage; the caller then keeps the
    summed ``tokens_in``.
    """
    report = sandbox.get("ensemble") if isinstance(sandbox, Mapping) else None
    cost = report.get("cost") if isinstance(report, Mapping) else None
    primary = cost.get("primary") if isinstance(cost, Mapping) else None
    if not isinstance(primary, Mapping):
        return None
    inp, cache_w = primary.get("input_tokens"), primary.get("cache_write_tokens")
    if not isinstance(inp, int) and not isinstance(cache_w, int):
        return None
    return (inp if isinstance(inp, int) else 0) + (cache_w if isinstance(cache_w, int) else 0)


async def review_cap_hit(
    jobs_repo: Any,
    repo: str,
    pr_number: int,
    now: datetime,
    *,
    exclude_job: str | None = None,
    tenant_id: str,
    env: Mapping[str, str] | None = None,
) -> str | None:
    """The rate cap a review of the PR would hit now: ``pr_day`` or ``repo_hour``, else None.

    One count for the review job and for the router answering ``@platform review``, so the two
    agree. The repo-hour count leaves out static command replies, which use no sandbox.
    """
    rates = rate_caps(env)
    reviews_today = await jobs_repo.count_jobs_since(
        now - timedelta(days=1),
        kind="review",
        repo=repo,
        pr_number=pr_number,
        exclude_job=exclude_job,
        tenant_id=tenant_id,
    )
    if reviews_today >= rates.per_pr_day_reviews:
        return "pr_day"
    sandboxes_hour = await jobs_repo.count_jobs_since(
        now - timedelta(hours=1),
        repo=repo,
        exclude_job=exclude_job,
        exclude_command_verbs=SANDBOX_FREE_VERBS,
        tenant_id=tenant_id,
    )
    if sandboxes_hour >= rates.per_repo_hour_sandboxes:
        return "repo_hour"
    return None


def posting_allowed(settings: ReviewRepoSettings, env: Mapping[str, str] | None = None) -> bool:
    """``REVIEW_POSTING=off`` beats the table; otherwise the per-repo flag (default on)."""
    env = os.environ if env is None else env
    if env.get("REVIEW_POSTING", "").strip().lower() in {"off", "false", "0", "no"}:
        return False
    return settings.posting_enabled


def pr_size(pr: Mapping[str, Any]) -> tuple[int | None, int | None]:
    """(changed lines, changed files) from a webhook ``pull_request`` object."""
    adds, dels, files = pr.get("additions"), pr.get("deletions"), pr.get("changed_files")
    lines = adds + dels if isinstance(adds, int) and isinstance(dels, int) else None
    return lines, files if isinstance(files, int) else None
