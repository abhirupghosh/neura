"""Unit tests for :mod:`neura.github.comment_classifier` (Project 033 §4)."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

import pytest

from neura.github.comment_classifier import (
    COMMENT_CLASSES,
    FEEDBACK_CLASSES,
    MAX_BODY_CHARS,
    RULE_VERSION,
    CommentInput,
    classify_comment,
    clean_body,
)
from neura.github.comment_facts import reply_says_addressed


def _cls(body: str, **kw: object) -> str:
    kw.setdefault("kind", "review_comment")
    # Structured AI markers only count for AI-reviewer authors.
    kw.setdefault("reviewer_kind", "ai_reviewer" if body in _AI_BODIES else "human")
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

_AI_BODIES = frozenset(
    {
        GREPTILE_P1,
        GREPTILE_P3,
        GREPTILE_SUMMARY,
        CODERABBIT_ISSUE,
        CODERABBIT_REFACTOR,
        CODERABBIT_NIT,
        CODERABBIT_WALKTHROUGH,
        "**logic:** the loop is off-by-one and skips the last item",
        "[nitpick] Consider a constant.",
    }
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


# ---------------------------------------------------------------------------
# Quoted / fenced AI markers (Codex review finding 5)
# ---------------------------------------------------------------------------

_QUOTED_P1 = (
    '> <img alt="P1" src="https://greptile-static-assets.s3.amazonaws.com/badges/p1.svg">'
    " **Missing await**\n\nThanks!"
)


@pytest.mark.parametrize("reviewer_kind", ["human", "ai_reviewer", "unknown"])
def test_quoted_ai_badge_is_not_a_defect(reviewer_kind: str) -> None:
    r = classify_comment(
        CommentInput(body=_QUOTED_P1, kind="review_comment", reviewer_kind=reviewer_kind)
    )
    assert r.comment_class == "ack"
    assert not r.rule_id.startswith("ai.")


def test_fenced_ai_marker_ignored() -> None:
    body = "```\n_⚠️ Potential issue_\n```\nThanks, makes sense"
    assert _cls(body, reviewer_kind="ai_reviewer") == "ack"


def test_ai_markers_ignored_for_human_authors() -> None:
    # A human pasting a badge inline is not a structured AI finding.
    r = classify_comment(
        CommentInput(body=GREPTILE_P3, kind="review_comment", reviewer_kind="human")
    )
    assert not r.rule_id.startswith("ai.")


# ---------------------------------------------------------------------------
# Adversarial timing (Codex review finding 1): every pattern must be linear
# ---------------------------------------------------------------------------

_N = 100_000
_ADVERSARIAL = {
    "open_tag": "<a" * (_N // 2),
    "open_img": "<img" * (_N // 4),
    "md_image_open": "![" * (_N // 2),
    "md_image_link_open": "![a](" * (_N // 5),
    "html_comment_open": "<!--" * (_N // 4),
    "details_open": "<details" * (_N // 8),
    "fence_open": "~~~```" * (_N // 6),
    "backticks": "`a" * (_N // 2),
    "underscores": "_!" * (_N // 2),
    "nitpick": "_nitpick " * (_N // 9),
    "question_space": "? " * (_N // 2),
    "hashes": "#" * _N,
    "stars": "**" * (_N // 2),
    "quote_lines": "> x\n" * (_N // 4),
    "spaces": " " * _N,
    "words": "add " * (_N // 4),
    "confidence": "confidence score: " * (_N // 18),
    "fixed_words": "not fixed " * (_N // 10),
}


def _module_patterns() -> list[tuple[str, re.Pattern[str]]]:
    from neura.github import comment_classifier as cc
    from neura.github import comment_facts as cf

    found: list[tuple[str, re.Pattern[str]]] = []
    for mod in (cc, cf):
        for name, value in vars(mod).items():
            if isinstance(value, re.Pattern):
                found.append((f"{mod.__name__}.{name}", value))
            elif isinstance(value, tuple):
                for item in value:
                    if isinstance(item, tuple):
                        found.extend(
                            (f"{mod.__name__}.{name}:{item[0]}", x)
                            for x in item
                            if isinstance(x, re.Pattern)
                        )
    assert len(found) > 20
    return found


def _elapsed(fn: Any, *args: Any) -> float:
    start = time.perf_counter()
    fn(*args)
    return time.perf_counter() - start


@pytest.mark.parametrize("label", sorted(_ADVERSARIAL))
def test_every_pattern_linear_on_adversarial_input(label: str) -> None:
    text = _ADVERSARIAL[label]
    for name, pattern in _module_patterns():
        took = min(_elapsed(pattern.sub, " ", text) for _ in range(2))
        assert took < 0.05, f"{name} took {took:.3f}s on {label}"


@pytest.mark.parametrize("label", sorted(_ADVERSARIAL))
def test_classify_and_clean_fast_on_adversarial_input(label: str) -> None:
    text = _ADVERSARIAL[label]
    ci = CommentInput(body=text, kind="review_comment", reviewer_kind="ai_reviewer")
    assert min(_elapsed(classify_comment, ci) for _ in range(2)) < 0.05
    assert min(_elapsed(clean_body, text) for _ in range(2)) < 0.05
    assert min(_elapsed(reply_says_addressed, text) for _ in range(2)) < 0.05


def test_body_is_capped() -> None:
    body = "x " * MAX_BODY_CHARS + " this will crash"
    assert "crash" not in clean_body(body)
