from __future__ import annotations

import pytest

from neura.db.models.review import ReviewRepoSettings
from neura.reviews import limits


def test_contract_defaults() -> None:
    r = limits.caps_for("review", {})
    assert (r.time_s, r.tokens_in, r.tokens_out, r.turns) == (1200, 400_000, 40_000, 60)
    p = limits.caps_for("reply", {})
    assert (p.time_s, p.tokens_in, p.tokens_out, p.turns) == (300, 200_000, 8_000, 20)
    rates = limits.rate_caps({})
    assert (rates.per_pr_day_reviews, rates.per_pr_day_replies) == (6, 40)
    assert (rates.per_repo_hour_sandboxes, rates.max_sandboxes) == (20, 5)
    assert rates.session_max_context == 160_000


def test_env_overrides_and_bad_values() -> None:
    env = {"REVIEW_REVIEW_TIME_S": "30", "REVIEW_REPLY_TURNS": "nope", "REVIEW_MAX_SANDBOXES": "0"}
    assert limits.caps_for("review", env).time_s == 30
    assert limits.caps_for("reply", env).turns == 20
    assert limits.rate_caps(env).max_sandboxes == 5


def test_over_budget() -> None:
    caps = limits.caps_for("reply", {})
    assert limits.over_budget({"tokens_in": 10, "turns": 21}, caps) == "turns"
    assert limits.over_budget({"tokens_in": None}, caps) is None
    assert limits.over_budget(None, caps) is None


def _report(shards: int) -> dict:
    """``RunResult.sandbox`` of a sharded run, as neura-review ``runner.shards`` writes it."""
    plan = {"shards": [{"index": i + 1, "files": 10} for i in range(shards)]}
    return {
        "shards": {
            "plan": plan,
            "runs": [],
            "recommended_budgets": {
                "time_s": 1200,
                "tokens": 440_000 * shards,
                "turns": None,
                "shards": shards,
            },
        }
    }


def test_unsharded_caps_are_unchanged() -> None:
    caps = limits.caps_for("review", {})
    assert limits.shard_count({}) == 1
    assert limits.shard_count(None) == 1
    assert limits.scaled_for_shards(caps, 1) == caps


def test_three_shards_scale_tokens_and_turns_not_time() -> None:
    caps = limits.caps_for("review", {})
    assert limits.shard_count(_report(3)) == 3
    scaled = limits.scaled_for_shards(caps, 3)
    assert (scaled.time_s, scaled.tokens_in, scaled.tokens_out, scaled.turns) == (
        1200,
        1_200_000,
        120_000,
        180,
    )
    assert (
        limits.over_budget({"tokens_in": 1_100_000, "tokens_out": 110_000, "turns": 170}, scaled)
        is None
    )
    assert limits.over_budget({"tokens_out": 120_001}, scaled) == "tokens_out"
    assert limits.over_budget({"turns": 181}, scaled) == "turns"


def test_shard_count_falls_back_to_the_plan() -> None:
    plan_only = {"shards": {"shards": [{"index": 1}, {"index": 2}], "max_shards": 4}}
    assert limits.shard_count(plan_only) == 2
    no_recommendation = _report(3)
    del no_recommendation["shards"]["recommended_budgets"]
    assert limits.shard_count(no_recommendation) == 3


@pytest.mark.parametrize(
    "sandbox",
    [
        {"shards": None},
        {"shards": "3"},
        {"shards": []},
        {"shards": {"recommended_budgets": {"shards": "3"}}},
        {"shards": {"recommended_budgets": {"shards": True}}},
        {"shards": {"recommended_budgets": {"shards": 0}}},
        {"shards": {"recommended_budgets": {"shards": -2}}},
        {"shards": {"recommended_budgets": None, "plan": {"shards": []}}},
        {"shards": {"plan": "x"}},
        "not a mapping",
    ],
)
def test_malformed_shard_info_is_one_run(sandbox) -> None:
    assert limits.shard_count(sandbox) == 1


def test_shard_count_is_clamped_to_max_shards() -> None:
    assert limits.MAX_SHARDS == 4
    assert limits.shard_count(_report(9)) == 4
    big = {"shards": {"shards": [{"index": i} for i in range(12)]}}
    assert limits.shard_count(big) == 4
    caps = limits.caps_for("review", {})
    assert limits.scaled_for_shards(caps, 50) == limits.scaled_for_shards(caps, 4)
    assert limits.scaled_for_shards(caps, 0) == caps
    assert limits.scaled_for_shards(caps, 4).tokens_out == 160_000


def test_posting_kill_switch_beats_the_table() -> None:
    on = ReviewRepoSettings.defaults("a/b")
    assert limits.posting_allowed(on, {})
    assert not limits.posting_allowed(on, {"REVIEW_POSTING": "off"})
    assert not limits.posting_allowed(ReviewRepoSettings(repo="a/b", posting_enabled=False), {})
