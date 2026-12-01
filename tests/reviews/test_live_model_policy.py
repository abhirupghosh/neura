"""Contract tests for choosing a live reviewer from commit author evidence."""

from __future__ import annotations

import pytest

from neura.reviews.live_model_policy import HUGE_PR_FILES, choose_live_review

_OPUS = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
_CODEX = "Co-Authored-By: Codex <noreply@openai.com>"
_SONNET = "Agent-Model: claude-sonnet-4-6"


def _commits(*trailers: str | None) -> list[tuple[str, str]]:
    return [
        (f"{index:040x}", f"Implement change {index}\n\n{trailer}" if trailer else "Human change")
        for index, trailer in enumerate(trailers, start=1)
    ]


@pytest.mark.parametrize(
    "marker",
    [
        _OPUS,
        "Co-Authored-By: Claude Opus <noreply@anthropic.com>",
        "Agent-Model: claude-opus-5-5",
        "Agent-Model: claude-opus-5-5-20261101",
        "Agent: claude/opus-5.5",
    ],
)
def test_explicit_opus_author_gets_sol_reviewer(marker: str) -> None:
    selection = choose_live_review(_commits(marker))

    assert (selection.reviewer, selection.model, selection.effort) == (
        "codex",
        "gpt-6.1-sol",
        "medium",
    )
    assert selection.author_model == "opus"
    assert selection.reason


@pytest.mark.parametrize(
    "marker",
    [
        None,
        "Co-Authored-By: Claude <noreply@anthropic.com>",
        "Claude-Session: 6ba7b810-9dad-11d1-80b4-00c04fd430c8",
        "Agent: claude",
        "Agent-Model: unknown-model",
        _SONNET,
        _CODEX,
        "Co-Authored-By: OpenAI Codex <codex@openai.com>",
        "Agent-Session: codex:6ba7b810-9dad-11d1-80b4-00c04fd430c8",
    ],
)
def test_non_opus_or_unknown_author_gets_opus_reviewer(marker: str | None) -> None:
    selection = choose_live_review(_commits(marker))

    assert (selection.reviewer, selection.model, selection.effort) == (
        "claude",
        "claude-opus-5-5",
        "medium",
    )
    assert selection.reason


def test_empty_history_gets_opus_reviewer() -> None:
    selection = choose_live_review([])

    assert (selection.reviewer, selection.model, selection.effort) == (
        "claude",
        "claude-opus-5-5",
        "medium",
    )


@pytest.mark.parametrize(
    "message",
    [
        "Use Claude Opus 5.5 for reviews",
        "Agent-Model: claude-opus-5-5",
        "Implement change\n\nReviewed using Claude Opus 5.5.",
        "Implement change\n\nReview-Model: claude-opus-5-5",
        "Implement change\n\nReviewer: Claude Opus 5.5",
        "Implement change\n\n> Agent-Model: claude-opus-5-5",
        "Implement change\n\n```text\nAgent-Model: claude-opus-5-5\n```",
        "Implement change\n\n```text\nAgent-Model: claude-opus-5-5",
        "Implement change\n\n```text\nExample trailers:\n\nAgent-Model: claude-opus-5-5",
        "Implement change\n\nAgent-Model: claude-opus-5-5\n\nAdditional prose.",
        "Implement change\n\nAgent-Model: claude-opus-5-5\nThis is prose, not a trailer.",
        "Implement change\n\nAgent-Model: claude-opus-5-5\n\nReviewed-By: Human <a@b.test>",
        "Implement change\n\nCo-Authored-By: Claude Opus 5.5 <person@example.com>",
        "Implement change\n\nCo-Authored-By: Claude Opus 5.5",
    ],
)
def test_mentions_and_non_author_evidence_do_not_select_sol(message: str) -> None:
    selection = choose_live_review([("a" * 40, message)])

    assert (selection.reviewer, selection.model) == ("claude", "claude-opus-5-5")


def test_author_evidence_can_share_final_block_with_other_trailers() -> None:
    selection = choose_live_review(
        _commits(f"Signed-Off-By: Human <human@example.com>\n{_OPUS}\nIssue: #123\n")
    )

    assert (selection.reviewer, selection.model) == ("codex", "gpt-6.1-sol")


@pytest.mark.parametrize(
    ("markers", "reviewer"),
    [
        pytest.param([_OPUS, None], "codex", id="half-attributable-is-enough"),
        pytest.param([_OPUS, None, None], "claude", id="below-half-is-incomplete"),
        pytest.param([_OPUS, _OPUS, _OPUS, _CODEX], "codex", id="three-quarters-opus"),
        pytest.param([_OPUS, _OPUS, _CODEX], "claude", id="below-three-quarters-opus"),
        pytest.param([_OPUS, _CODEX], "claude", id="evenly-mixed"),
        pytest.param([_OPUS, _OPUS, _OPUS, _SONNET], "codex", id="sonnet-counts-as-other"),
        pytest.param([_OPUS, _SONNET], "claude", id="sonnet-prevents-opus-majority"),
    ],
)
def test_confidence_thresholds(markers: list[str | None], reviewer: str) -> None:
    selection = choose_live_review(_commits(*markers))

    assert selection.reviewer == reviewer
    assert selection.model == {"claude": "claude-opus-5-5", "codex": "gpt-6.1-sol"}[reviewer]
    assert selection.effort == "medium"


@pytest.mark.parametrize(
    "codex_marker",
    [
        _CODEX,
        "Co-Authored-By: OpenAI Codex <codex@openai.com>",
        "Agent-Session: codex:session-123",
    ],
)
def test_multiple_models_on_one_commit_split_its_weight(codex_marker: str) -> None:
    # One half Opus commit plus one full Opus commit reaches exactly 75 percent.
    selection = choose_live_review(_commits(f"{_OPUS}\n{codex_marker}", _OPUS))

    assert (selection.reviewer, selection.model) == ("codex", "gpt-6.1-sol")


@pytest.mark.parametrize(
    "codex_marker",
    [
        _CODEX,
        "Co-Authored-By: OpenAI Codex <codex@openai.com>",
        "Agent-Session: codex:session-123",
    ],
)
def test_codex_author_evidence_prevents_incorrect_opus_majority(codex_marker: str) -> None:
    selection = choose_live_review(_commits(_OPUS, _OPUS, codex_marker))

    assert (selection.reviewer, selection.model) == ("claude", "claude-opus-5-5")


def test_duplicate_opus_markers_do_not_outvote_another_model_on_same_commit() -> None:
    selection = choose_live_review(
        _commits(f"{_OPUS}\nAgent-Model: claude-opus-5-5\nAgent: claude/opus-5.5\n{_CODEX}")
    )

    assert (selection.reviewer, selection.model) == ("claude", "claude-opus-5-5")


def test_distinct_claude_models_split_commit_weight() -> None:
    selection = choose_live_review(_commits(f"{_OPUS}\n{_SONNET}", _OPUS))

    assert (selection.reviewer, selection.model) == ("codex", "gpt-6.1-sol")


def test_truncated_history_defaults_to_opus_even_with_unanimous_opus_evidence() -> None:
    selection = choose_live_review(_commits(_OPUS, _OPUS), truncated=True)

    assert (selection.reviewer, selection.model, selection.effort) == (
        "claude",
        "claude-opus-5-5",
        "medium",
    )


@pytest.mark.parametrize(
    ("override", "model", "author_marker"),
    [
        ("claude", "claude-opus-5-5", _OPUS),
        ("codex", "gpt-6.1-sol", _CODEX),
    ],
)
@pytest.mark.parametrize("truncated", [False, True])
def test_explicit_override_uses_matching_provider_and_model(
    override: str, model: str, author_marker: str, truncated: bool
) -> None:
    selection = choose_live_review(
        _commits(author_marker), reviewer_override=override, truncated=truncated
    )

    assert (selection.reviewer, selection.model, selection.effort) == (
        override,
        model,
        "medium",
    )


@pytest.mark.parametrize("override", ["", "unknown", "sonnet", "gpt-6.1-sol"])
def test_invalid_reviewer_override_is_rejected(override: str) -> None:
    with pytest.raises(ValueError):
        choose_live_review(_commits(_OPUS), reviewer_override=override)


def test_decision_record_preserves_model_and_commit_evidence() -> None:
    commits = _commits(_OPUS, None)
    selection = choose_live_review(commits)
    record = selection.record()

    assert record["reviewer"] == "codex"
    assert record["model"] == "gpt-6.1-sol"
    assert record["effort"] == "medium"
    assert record["author_model"] == "opus"
    assert record["commits_seen"] == 2
    assert record["attributed_commits"] == 1
    assert record["evidence"] == ((commits[0][0], "opus"),)
    assert record["reason"] == selection.reason
    assert record["policy"]


@pytest.mark.parametrize("author_marker", [None, _CODEX, _OPUS, _SONNET])
def test_huge_pr_goes_to_sol_whoever_wrote_it(author_marker: str | None) -> None:
    selection = choose_live_review(_commits(author_marker), in_scope_files=HUGE_PR_FILES + 1)

    assert (selection.reviewer, selection.model, selection.effort) == (
        "codex",
        "gpt-6.1-sol",
        "medium",
    )
    assert selection.reason == "huge_pr"
    assert selection.record()["in_scope_files"] == HUGE_PR_FILES + 1


def test_huge_pr_rule_covers_truncated_history() -> None:
    selection = choose_live_review(_commits(_CODEX), truncated=True, in_scope_files=1000)

    assert (selection.reviewer, selection.reason) == ("codex", "huge_pr")


@pytest.mark.parametrize("files", [None, 0, 1, HUGE_PR_FILES])
def test_pr_at_or_under_the_threshold_keeps_the_author_rule(files: int | None) -> None:
    selection = choose_live_review(_commits(_CODEX), in_scope_files=files)

    assert (selection.reviewer, selection.model) == ("claude", "claude-opus-5-5")
    assert selection.reason != "huge_pr"
    assert selection.in_scope_files == files


def test_explicit_override_beats_the_huge_pr_rule() -> None:
    selection = choose_live_review(
        _commits(_CODEX), reviewer_override="claude", in_scope_files=HUGE_PR_FILES * 10
    )

    assert (selection.reviewer, selection.model, selection.effort) == (
        "claude",
        "claude-opus-5-5",
        "medium",
    )
    assert selection.reason == "explicit_reviewer_override"


def test_threshold_is_about_three_hundred_files() -> None:
    assert HUGE_PR_FILES == 300
