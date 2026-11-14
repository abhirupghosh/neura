"""Neura's configuration of the A4 review policies, and the ensemble run accounting in limits."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from neura.reviews import limits
from neura.reviews import review_policy as rp

pytest.importorskip("neura_review.packer.review_policy")


def test_staging_base_gets_e3_staging_and_nothing_else_does() -> None:
    policy = rp.policy_for_base_ref("staging", env={})
    assert policy is not None and policy.id == "e3-staging-v1"
    for base in ("main", "Staging", "staging-2", "refs/heads/staging", "", None):
        assert rp.policy_for_base_ref(base, env={}) is None


def test_kill_switch_and_configured_bases() -> None:
    assert rp.policy_for_base_ref("staging", env={"REVIEW_STAGING_ENSEMBLE": "off"}) is None
    assert not rp.enabled({"REVIEW_STAGING_ENSEMBLE": "0"})
    assert rp.enabled({})  # ships on
    env = {"REVIEW_ENSEMBLE_BASES": "release, staging"}
    assert rp.ensemble_bases(env) == ("release", "staging")
    assert rp.policy_for_base_ref("release", env=env) is not None
    assert rp.policy_for_base_ref("staging", env={"REVIEW_ENSEMBLE_BASES": "release"}) is None


def test_reviewer_pin_is_codex_sol_high() -> None:
    pin = rp.reviewer_pin(rp.policy_for_base_ref("staging", env={}))
    assert pin == rp.ReviewerPin("codex", "gpt-6.1-sol", "high")
    record = rp.policy_record(rp.policy_for_base_ref("staging", env={}))
    assert record["id"] == "e3-staging-v1" and record["time_s"] == 3600 and record["max_runs"] == 11


def test_no_effort_above_high_anywhere_in_the_shipped_policy() -> None:
    assert rp.forbidden_efforts(rp.policy_for_base_ref("staging", env={})) == []


def test_a_policy_naming_xhigh_is_refused(monkeypatch) -> None:
    from neura_review.packer import review_policy as policies

    real = policies.E3_STAGING
    bad = SimpleNamespace(
        id="bad-v1",
        to_dict=lambda: {**real.to_dict(), "ensemble": {"gate": {"efforts": {"codex": "xhigh"}}}},
        reviewer=real.reviewer,
    )
    monkeypatch.setattr(policies, "policy_for_base_ref", lambda base, bases=(): bad)
    assert rp.forbidden_efforts(bad) == ["xhigh"]
    assert rp.policy_for_base_ref("staging", env={}) is None
    worse = SimpleNamespace(to_dict=lambda: {"passes": [{"effort": "max"}]})
    assert rp.forbidden_efforts(worse) == ["max"]


# ----------------------------------------------------------------- run accounting

# A holdout result (document-intelligence#130, hc-combo-e3-k3-solhigh), trimmed to what Neura reads.
HOLDOUT_ENSEMBLE = {
    "spec": {"name": "e3-staging"},
    "generation_s": 1240.1,
    "gate_s": 410.2,
    "stats": {"posted": 5, "summary_only": 2},
    "cost": {
        "cli_runs": 7,
        "total": {"input_tokens": 757_107, "output_tokens": 86_511, "turns": 7},
        "primary": {
            "input_tokens": 120_400,
            "output_tokens": 15_002,
            "cache_read_tokens": 1_800_000,
            "cache_write_tokens": None,
            "turns": 1,
        },
    },
}
HOLDOUT_USAGE = {"tokens_in": 1_303_945, "tokens_out": 162_291, "turns": 10}


def test_ensemble_runs_reads_cli_runs_and_clamps() -> None:
    assert limits.ensemble_runs({"ensemble": HOLDOUT_ENSEMBLE}) == 7
    assert limits.ensemble_runs({}) is None
    assert limits.ensemble_runs({"ensemble": {"spec": {}}}) == 1  # failed job: no cost
    assert limits.ensemble_runs({"ensemble": {"cost": {"cli_runs": 40}}}) == 12
    assert limits.ensemble_runs({"ensemble": {"cost": {"cli_runs": "7"}}}) == 1


def test_run_count_takes_shards_or_ensemble_runs() -> None:
    assert limits.run_count({}) == 1
    assert limits.run_count({"shards": {"recommended_budgets": {"shards": 3}}}) == 3
    assert limits.run_count({"ensemble": HOLDOUT_ENSEMBLE}) == 7


def test_the_largest_holdout_ensemble_fits_the_scaled_caps() -> None:
    caps = limits.caps_for("review", env={})
    assert limits.over_budget(HOLDOUT_USAGE, caps) == "tokens_in"  # what A4 fixes
    scaled = limits.scaled_for_runs(caps, limits.run_count({"ensemble": HOLDOUT_ENSEMBLE}))
    assert limits.over_budget(HOLDOUT_USAGE, scaled) is None
    runaway = {"tokens_in": 400_000 * 13, "tokens_out": 1, "turns": 1}
    assert limits.over_budget(runaway, limits.scaled_for_runs(caps, 99)) == "tokens_in"
    assert limits.scaled_for_runs(caps, 0) == caps


def test_primary_context_tokens_is_pass_zero() -> None:
    assert limits.primary_context_tokens({"ensemble": HOLDOUT_ENSEMBLE}) == 120_400
    null_primary = {"ensemble": {"cost": {"cli_runs": 3, "primary": None}}}
    assert limits.primary_context_tokens(null_primary) is None
    assert limits.primary_context_tokens({}) is None
    writes = {"ensemble": {"cost": {"primary": {"input_tokens": 5, "cache_write_tokens": 7}}}}
    assert limits.primary_context_tokens(writes) == 12
