"""Caps, skip rules and flags for live reviews (LIVE-CONTRACT section 6, founder F6).

Every number is env-overridable (``REVIEW_<KIND>_TIME_S``, ``..._TOKENS_IN``,
``..._TOKENS_OUT``, ``..._TURNS``; ``REVIEW_PER_PR_DAY_REVIEWS``,
``REVIEW_PER_PR_DAY_REPLIES``, ``REVIEW_PER_REPO_HOUR_SANDBOXES``,
``REVIEW_MAX_SANDBOXES``). ``REVIEW_POSTING=off`` is the global kill switch and
beats ``review_repo_settings.posting_enabled``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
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


def is_oversized(pr: Mapping[str, Any], settings: ReviewRepoSettings) -> bool:
    lines, files = pr_size(pr)
    return (lines is not None and lines > settings.max_changed_lines) or (
        files is not None and files > settings.max_changed_files
    )
