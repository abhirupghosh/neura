from __future__ import annotations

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


def test_posting_kill_switch_beats_the_table() -> None:
    on = ReviewRepoSettings.defaults("a/b")
    assert limits.posting_allowed(on, {})
    assert not limits.posting_allowed(on, {"REVIEW_POSTING": "off"})
    assert not limits.posting_allowed(ReviewRepoSettings(repo="a/b", posting_enabled=False), {})


def test_oversized() -> None:
    s = ReviewRepoSettings.defaults("a/b")
    assert limits.is_oversized({"additions": 2000, "deletions": 1001, "changed_files": 1}, s)
    assert limits.is_oversized({"additions": 1, "deletions": 1, "changed_files": 151}, s)
    assert not limits.is_oversized({"additions": 1, "deletions": 1, "changed_files": 2}, s)
    assert not limits.is_oversized({}, s)
