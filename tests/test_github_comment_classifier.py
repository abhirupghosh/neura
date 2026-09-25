"""Unit tests for :mod:`neura.github.comment_classifier` (Project 033 §4)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from neura.github.comment_classifier import (
    COMMENT_CLASSES,
    FEEDBACK_CLASSES,
    RULE_VERSION,
    CommentInput,
    classify_comment,
    clean_body,
)


def _cls(body: str, **kw: object) -> str:
    kw.setdefault("kind", "review_comment")
    kw.setdefault("reviewer_kind", "human")
    return classify_comment(CommentInput(body=body, **kw)).comment_class  # type: ignore[arg-type]


GREPTILE_P1 = (
    '<a href="#"><img alt="P1" src="https://greptile-static-assets.s3.amazonaws.com/'
    'badges/p1.svg" align="top"></a> **Missing await on `save()`**\n\n'
    "The coroutine is never awaited so the row is silently dropped."
)
GREPTILE_P3 = (
    '<img alt="P3" src="https://greptile-static-assets.s3.amazonaws.com/badges/p3.svg"> '
    "Variable could be named more clearly."
)
GREPTILE_SUMMARY = (
    "<h3>Greptile Summary</h3>\n\nThis PR fixes a bug in the cache and adds tests.\n\n"
    "<h3>Confidence Score: 4/5</h3>\n- Safe to merge; one crash path remains?"
)
CODERABBIT_ISSUE = (
    "_⚠️ Potential issue_ | _🟠 Major_\n\n**Guard against None.**\n\n"
    "<details><summary>🤖 Prompt for AI Agents</summary>fix the bug</details>"
)
CODERABBIT_REFACTOR = "_🛠️ Refactor suggestion_\n\nExtract the retry loop into a helper."
CODERABBIT_NIT = "_🧹 Nitpick (assertive)_\n\nPrefer f-strings here."
CODERABBIT_WALKTHROUGH = (
    "<!-- This is an auto-generated comment: summarize by coderabbit.ai -->\n"
    "## Walkthrough\nAdds tests and fixes a crash."
)

CASES: dict[str, dict[str, list[str]]] = {
    "spec_mismatch": {
        "pos": [
            "This is not what we asked for in the ticket.",
            "The issue says pagination should be cursor based, this is offset.",
            "Out of scope for this PR, please drop the refactor.",
            "I think you misunderstood the requirement here.",
            GREPTILE_P1.replace("The coroutine", "The spec says the coroutine"),
        ],
        "neg": [
            "This crashes on empty input.",
            "Please add a docstring.",
        ],
    },
    "defect": {
        "pos": [
            "This will crash when `user` is None.",
            "Won't this throw a KeyError if the header is missing?",  # rhetorical ?
            "Race condition: two workers can claim the same row.",
            GREPTILE_P1,
            CODERABBIT_ISSUE,
            "**logic:** the loop is off-by-one and skips the last item",
        ],
        "neg": [
            "No bug here, just curious why we loop twice?",
            "> This will crash when user is None\n\nThanks, good catch!",  # quoted text
            GREPTILE_SUMMARY,
        ],
    },
    "missing_tests": {
        "pos": [
            "Please add a unit test for the empty-list case.",
            "This branch is untested.",
            "Missing tests for the retry path.",
        ],
        "neg": [
            "The test here looks fine to me, LGTM",
            "Rename testutil to helpers.",
        ],
    },
    "design": {
        "pos": [
            "Consider extracting this into a shared helper.",
            "This duplicates the logic in sync.py.",
            "This belongs in the repository layer, not the route.",
            CODERABBIT_REFACTOR,
        ],
        "neg": [
            "nit: trailing whitespace",
            "Why is this here?",
        ],
    },
    "docs": {
        "pos": [
            "Please add a docstring explaining the retry semantics.",
            "Update the README with the new flag.",
            "Can you document why we sleep here",
        ],
        "neg": [
            "This leaks the file handle.",
            "nit: unit spacing",
        ],
    },
    "nit": {
        "pos": [
            "nit: trailing whitespace",
            "Nit - prefer `pathlib` here",
            "typo in variable name",
            GREPTILE_P3,
            CODERABBIT_NIT,
            "[nitpick] Consider a constant.",
        ],
        "neg": [
            "Add a unit test to commit this behaviour",  # 'nit' inside words
            "Is the community edition supported",  # 'nit' inside 'community'
        ],
    },
    "question": {
        "pos": [
            "Why do we need this?",
            "Is this called anywhere else? Just checking.",
            "what happens on retry",
        ],
        "neg": [
            "LGTM",
            "Couldn't this deadlock?",  # rhetorical: defect wins
        ],
    },
    "ack": {
        "pos": [
            "LGTM",
            "Looks good, thanks!",
            "👍",
        ],
        "neg": [
            "Thanks, but this will crash on empty input.",
            "Looks good overall but I left a question on the parser, "
            "and I would like another reviewer to take a look before we merge it please.",
        ],
    },
    "other": {
        "pos": [
            "I pinged the infra team about this.",
            GREPTILE_SUMMARY,
            CODERABBIT_WALKTHROUGH,
        ],
        "neg": [
            "nit: spacing",
            "Why?",
        ],
    },
}


@pytest.mark.parametrize(
    ("cls", "body"),
    [(c, b) for c, d in CASES.items() for b in d["pos"]],
)
def test_positive(cls: str, body: str) -> None:
    assert _cls(body) == cls


@pytest.mark.parametrize(
    ("cls", "body"),
    [(c, b) for c, d in CASES.items() for b in d["neg"]],
)
def test_negative(cls: str, body: str) -> None:
    assert _cls(body) != cls


def test_every_class_has_enough_examples() -> None:
    for cls in FEEDBACK_CLASSES:
        assert len(CASES[cls]["pos"]) >= 3, cls
        assert len(CASES[cls]["neg"]) >= 2, cls


def test_ci_bot_excluded() -> None:
    r = classify_comment(
        CommentInput(
            body="Coverage dropped; tests failing", kind="issue_comment", reviewer_kind="ci_bot"
        )
    )
    assert (r.comment_class, r.rule_id) == ("excluded", "excluded.ci_bot")


def test_pr_author_reply_excluded_but_not_ai() -> None:
    r = classify_comment(
        CommentInput(
            body="fixed", kind="review_comment", author_login="Alice", pr_author_login="alice"
        )
    )
    assert r.comment_class == "excluded"
    # An AI reviewer acting under the PR author login is still feedback.
    r2 = classify_comment(
        CommentInput(
            body="This crashes",
            kind="review_comment",
            reviewer_kind="ai_reviewer",
            author_login="bot",
            pr_author_login="bot",
        )
    )
    assert r2.comment_class == "defect"


def test_empty_bodies() -> None:
    assert _cls("", kind="review", state="approved") == "ack"
    assert _cls("", kind="review", state="commented") == "excluded"


def test_suggestion_block_recorded_and_stripped() -> None:
    body = "```suggestion\nif x is None: raise ValueError('bug')\n```"
    r = classify_comment(CommentInput(body=body, kind="review_comment"))
    assert r.has_suggestion is True
    assert r.comment_class == "nit"  # suggestion-only, code text ignored
    assert r.rule_id == "nit.suggestion_only"


def test_code_block_content_ignored() -> None:
    assert _cls("```python\nraise Bug()  # crash\n```\nI pinged infra.") == "other"


def test_result_carries_rule_version() -> None:
    r = classify_comment(CommentInput(body="nit: x", kind="review_comment"))
    assert r.rule_version == RULE_VERSION
    assert r.rule_id == "nit.keyword"


def test_clean_body_strips_quotes_and_html() -> None:
    assert clean_body("> quoted crash\n<!-- hidden -->real `code` text") == "real text"


def test_classes_match_migration_check() -> None:
    src = (
        Path(__file__).resolve().parents[1]
        / "src/neura/db/migrations/versions/076_github_pr_comment_facts.py"
    ).read_text()
    block = re.search(r"_CLASSES = \((.*?)\)", src, re.S)
    assert block is not None
    assert set(re.findall(r'"(\w+)"', block.group(1))) == COMMENT_CLASSES
