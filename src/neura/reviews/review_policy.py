"""Which review a PR gets beyond today's default (neura-review LIVE-CONTRACT amendment A4).

neura-review owns the policies (``neura_review.packer.review_policy``); this module is
Neura's configuration of them and the guard rails around them:

* ``REVIEW_STAGING_ENSEMBLE`` (default on) is the kill switch. ``off`` sends every PR down
  today's path, including PRs that already had an ensemble review.
* ``REVIEW_ENSEMBLE_BASES`` (default ``staging``) is the comma-separated list of base branch
  names whose PRs get the policy, matched exactly as neura-review does.
* A policy that names an effort above ``high`` anywhere is refused here as well as in
  neura-review (owner rule: never ``xhigh``), so a bad pin can never reach a sandbox.

The ensemble runs once per PR (``neura.reviews.staging`` decides when); every other review and
reply of such a PR keeps the policy's reviewer pin, so the CLI session continues.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import structlog

log = structlog.get_logger(__name__)

FORBIDDEN_EFFORTS = frozenset({"xhigh", "max"})
DEFAULT_BASES = ("staging",)
_OFF = frozenset({"off", "0", "false", "no", "disabled"})


@dataclass(frozen=True)
class ReviewerPin:
    """The CLI, model and effort every review and reply of a policy PR uses."""

    agent: str
    model: str
    effort: str

    def record(self) -> dict[str, str]:
        return {"agent": self.agent, "model": self.model, "effort": self.effort}


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get("REVIEW_STAGING_ENSEMBLE", "on").strip().lower() not in _OFF


def ensemble_bases(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    env = os.environ if env is None else env
    raw = env.get("REVIEW_ENSEMBLE_BASES")
    if raw is None or not raw.strip():
        return DEFAULT_BASES
    return tuple(b.strip() for b in raw.split(",") if b.strip())


def _efforts(value: Any) -> Iterable[str]:
    """Every string under an ``effort`` or ``efforts`` key, at any depth."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key == "effort" and isinstance(item, str):
                yield item
            elif key == "efforts" and isinstance(item, Mapping):
                yield from (v for v in item.values() if isinstance(v, str))
            else:
                yield from _efforts(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _efforts(item)


def is_policy_base(base_ref: str | None, env: Mapping[str, str] | None = None) -> bool:
    """True when ``base_ref`` is a configured policy base (exact match), switch or not."""
    return bool(base_ref) and base_ref in ensemble_bases(env)


def forbidden_efforts(policy: Any) -> list[str]:
    """Efforts above ``high`` anywhere in ``policy.to_dict()`` (empty when the policy is safe)."""
    try:
        record = policy.to_dict()
    except Exception:  # an unreadable policy is not a safe one
        return ["unreadable"]
    return sorted({e for e in _efforts(record) if e.strip().lower() in FORBIDDEN_EFFORTS})


def policy_for_base_ref(base_ref: str | None, env: Mapping[str, str] | None = None) -> Any | None:
    """The neura-review policy for a PR whose base branch is ``base_ref``, or None.

    None when the kill switch is off, the base is not configured, the installed neura-review
    has no policies, or the policy names a forbidden effort (logged).
    """
    if not base_ref or not enabled(env):
        return None
    try:
        from neura_review.packer import review_policy as policies
    except ImportError:
        log.warning("reviews.policy_unavailable", base_ref=base_ref)
        return None
    policy = policies.policy_for_base_ref(base_ref, bases=ensemble_bases(env))
    if policy is None:
        return None
    bad = forbidden_efforts(policy)
    if bad:
        log.error("reviews.policy_rejected_effort", policy=getattr(policy, "id", "?"), efforts=bad)
        return None
    return policy


def default_policy(env: Mapping[str, str] | None = None) -> Any | None:
    """The policy of the first configured base (the one whose reviewer pin replies keep)."""
    bases = ensemble_bases(env)
    return policy_for_base_ref(bases[0], env) if bases else None


def reviewer_pin(policy: Any | None) -> ReviewerPin | None:
    if policy is None:
        return None
    r = policy.reviewer
    if str(r.effort).lower() in FORBIDDEN_EFFORTS:
        return None
    return ReviewerPin(agent=str(r.agent), model=str(r.model), effort=str(r.effort))


def policy_record(policy: Any) -> dict[str, Any]:
    """The few policy facts a job result and a log line carry."""
    return {
        "id": str(policy.id),
        "name": str(policy.name),
        "version": int(policy.version),
        "reviewer": reviewer_pin(policy).record() if reviewer_pin(policy) else None,
        "time_s": int(policy.time_s),
        "max_runs": int(policy.max_runs()),
    }
