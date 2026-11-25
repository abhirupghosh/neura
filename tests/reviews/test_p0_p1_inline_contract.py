"""Tests for the P0+P1-only inline review contract, max_inline cap, kill switches, and telemetry."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from neura.reviews import render_bridge as rb
from neura.reviews.telemetry import (
    merged_reviewed_prs_count_query,
    merged_with_open_blocking_query,
    summarize_merged_with_open_blocking,
)

from .helpers import GOLDEN_FINGERPRINTS, finding, review_doc
from .poster_fakes import RUN_ID, FakeGitHub, FakeStore


def test_env_helpers_parse_defaults_and_kill_switches() -> None:
    assert rb.max_inline_from_env({}) == 8
    assert rb.max_inline_from_env({"NEURA_REVIEW_MAX_INLINE": "4"}) == 4
    assert rb.max_inline_from_env({"NEURA_REVIEW_MAX_INLINE": "0"}) == 0
    assert rb.max_inline_from_env({"NEURA_REVIEW_MAX_INLINE": "-2"}) == 8
    assert rb.max_inline_from_env({"NEURA_REVIEW_MAX_INLINE": "bad"}) == 8

    assert rb.inline_p2_from_env({}) is False
    assert rb.inline_p2_from_env({"NEURA_REVIEW_INLINE_P2": "1"}) is True
    assert rb.inline_p2_from_env({"NEURA_REVIEW_INLINE_P2": "true"}) is True
    assert rb.inline_p2_from_env({"NEURA_REVIEW_INLINE_P2": "0"}) is False

    assert rb.severity_version_from_env({}) == "v2"
    assert rb.severity_version_from_env({"NEURA_REVIEW_SEVERITY_VERSION": "v1"}) == "v1"


@pytest.mark.asyncio
async def test_poster_default_posts_p0_p1_inline_and_tracks_p2_in_summary_with_stable_id() -> None:
    pytest.importorskip("neura_review.render")
    from neura.reviews.poster import ReviewPoster

    store, gh = FakeStore(), FakeGitHub()
    poster = ReviewPoster(store, gh, env={})
    result = await poster.publish_review(RUN_ID)
    assert result.posted is True
    # Golden review has 1 P1 (inline) and 1 P2 (summary-only by default).
    assert result.inline_posted == 1
    assert len(gh.review_comments) == 1
    assert rb.finding_fingerprint_of(gh.review_comments[0]["body"]) == GOLDEN_FINGERPRINTS[0]

    summary_body = gh.issue_comments[0]["body"]
    p2_fp = GOLDEN_FINGERPRINTS[1]
    assert "summary (P2)" in summary_body
    assert f"`{p2_fp}`" in summary_body
    dispositions = rb.summary_dispositions_of(summary_body)
    assert dispositions[p2_fp]["severity"] == "P2"
    assert dispositions[p2_fp]["reason"] == "severity_p2"
    assert dispositions[p2_fp]["status"] == "open"


@pytest.mark.asyncio
async def test_poster_inline_p2_kill_switch_restores_p2_inline() -> None:
    pytest.importorskip("neura_review.render")
    from neura.reviews.poster import ReviewPoster

    store, gh = FakeStore(), FakeGitHub()
    poster = ReviewPoster(store, gh, env={"NEURA_REVIEW_INLINE_P2": "1"})
    result = await poster.publish_review(RUN_ID)
    assert result.posted is True
    assert result.inline_posted == 2
    assert len(gh.review_comments) == 2


@pytest.mark.asyncio
async def test_poster_max_inline_cap_never_drops_blocking_p0_p1_findings() -> None:
    pytest.importorskip("neura_review.render")
    from neura.reviews.poster import ReviewPoster

    blocking_p1s = [
        {
            **finding(0, start_line=10 + i, end_line=10 + i),
            "severity": "P1",
            "blocking": True,
            "mechanism_key": f"blk-mech-{i}",
            "title": f"Blocking bug {i}",
        }
        for i in range(10)
    ]
    optional_p1 = {
        **finding(0, start_line=50, end_line=50),
        "severity": "P1",
        "blocking": False,
        "mechanism_key": "opt-mech-0",
        "title": "Non-blocking candidate",
    }
    doc = review_doc(findings=[*blocking_p1s, optional_p1])
    store, gh = FakeStore(doc=doc), FakeGitHub()
    poster = ReviewPoster(store, gh, env={"NEURA_REVIEW_MAX_INLINE": "8"})
    result = await poster.publish_review(RUN_ID)
    assert result.posted is True
    # All 10 blocking P1 findings stay inline; the non-blocking one overflows to summary.
    assert result.inline_posted == 10
    assert "summary (inline budget)" in gh.issue_comments[0]["body"]


@pytest.mark.asyncio
async def test_poster_max_inline_caps_non_blocking_when_inline_p2_enabled() -> None:
    pytest.importorskip("neura_review.render")
    from neura.reviews.poster import ReviewPoster

    p2s = [
        {
            **finding(1, start_line=10 + i, end_line=10 + i),
            "severity": "P2",
            "blocking": False,
            "mechanism_key": f"p2-mech-{i}",
            "title": f"P2 finding {i}",
        }
        for i in range(12)
    ]
    doc = review_doc(findings=p2s)
    store, gh = FakeStore(doc=doc), FakeGitHub()
    poster = ReviewPoster(
        store,
        gh,
        env={"NEURA_REVIEW_INLINE_P2": "1", "NEURA_REVIEW_MAX_INLINE": "8"},
    )
    result = await poster.publish_review(RUN_ID)
    assert result.posted is True
    assert result.inline_posted == 8
    assert "summary (inline budget)" in gh.issue_comments[0]["body"]


def test_updated_summary_tracks_summary_only_p2_dispositions() -> None:
    pytest.importorskip("neura_review.render")
    doc = review_doc()
    p1_fp, p2_fp = doc["findings"][0]["fingerprint"], doc["findings"][1]["fingerprint"]
    # P2 still open -> present in summary_dispositions with stable id.
    body_open = rb.render_updated_summary(doc, {p1_fp: "fixed", p2_fp: "open"}, env={})
    assert f"`{p1_fp}` fixed" in body_open
    dispositions = rb.summary_dispositions_of(body_open)
    assert dispositions[p2_fp]["status"] == "open"
    assert dispositions[p2_fp]["severity"] == "P2"

    # P2 deferred -> moves to 'Since the review' with stable id + disposition.
    body_deferred = rb.render_updated_summary(doc, {p1_fp: "fixed", p2_fp: "deferred"}, env={})
    assert f"`{p2_fp}` deferred" in body_deferred


def test_merged_with_open_blocking_guardrail_query_and_summary() -> None:
    since = datetime(2026, 11, 20, tzinfo=UTC)
    until = datetime(2026, 11, 25, tzinfo=UTC)
    sql, args = merged_with_open_blocking_query(
        "platform", repo="abhirupghosh/platform", since=since, until=until, limit=50
    )
    assert "f.blocking IS TRUE" in sql
    assert "f.severity IN ('P0', 'P1')" in sql
    assert "f.status IN ('open', 'disputed')" in sql
    assert "COUNT(*) OVER () AS total_breaching" in sql
    assert "SUM(b.open_p0_count) OVER () AS total_p0" in sql
    assert "SUM(b.open_p1_count) OVER () AS total_p1" in sql
    assert "g.merged_at_remote IS NOT NULL OR g.state = 'merged'" in sql
    assert args == ["abhirupghosh/platform", since, until, "platform", "abhirupghosh/platform", 50]

    count_sql, count_args = merged_reviewed_prs_count_query(
        "platform", repo="abhirupghosh/platform", since=since, until=until
    )
    assert "r.status IN ('completed', 'degraded')" in count_sql
    assert count_args == [
        "abhirupghosh/platform",
        since,
        until,
        "platform",
        "abhirupghosh/platform",
    ]

    clean = summarize_merged_with_open_blocking([], total_merged_reviewed=20)
    assert clean.prs_merged_with_open_blocking == 0
    assert clean.breached is False
    assert clean.rate == 0.0

    breach = summarize_merged_with_open_blocking(
        [
            {
                "repo": "abhirupghosh/platform",
                "pr_number": 3263,
                "title": "Add action deny route",
                "author_login": "alice",
                "merged_at_remote": datetime(2026, 11, 24, 12, 0, tzinfo=UTC),
                "url": "https://github.com/abhirupghosh/platform/pull/3263",
                "open_blocking_count": 2,
                "open_p0_count": 1,
                "open_p1_count": 1,
                "fingerprints": ["1111111111111111", "2222222222222222"],
            }
        ],
        total_merged_reviewed=25,
    )
    assert breach.breached is True
    assert breach.prs_merged_with_open_blocking == 1
    assert breach.open_blocking_p0 == 1 and breach.open_blocking_p1 == 1
    assert breach.rate == pytest.approx(1 / 25)
    payload = breach.to_dict()
    assert payload["metric"] == "prs_merged_with_open_blocking_p0_p1"
    assert payload["prs"][0]["fingerprints"] == ["1111111111111111", "2222222222222222"]

    # When query rows are capped by LIMIT, window totals drive headline counts and rate.
    capped = summarize_merged_with_open_blocking(
        [
            {
                "repo": "abhirupghosh/platform",
                "pr_number": 3263,
                "title": "Sample PR",
                "author_login": "alice",
                "merged_at_remote": datetime(2026, 11, 24, 12, 0, tzinfo=UTC),
                "url": "https://github.com/abhirupghosh/platform/pull/3263",
                "open_blocking_count": 2,
                "open_p0_count": 1,
                "open_p1_count": 1,
                "fingerprints": ["1111111111111111", "2222222222222222"],
                "total_breaching": 125,
                "total_p0": 40,
                "total_p1": 110,
            }
        ],
        total_merged_reviewed=500,
    )
    assert len(capped.prs) == 1
    assert capped.prs_merged_with_open_blocking == 125
    assert capped.open_blocking_p0 == 40
    assert capped.open_blocking_p1 == 110
    assert capped.rate == pytest.approx(125 / 500)
