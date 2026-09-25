"""Unit tests for :mod:`neura.github.review_themes` (project 033 recurring review themes)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest

from neura.github.review_themes import (
    GENERAL_AREA,
    MIN_COMMENTS,
    build_themes,
    path_area,
    path_glob,
    score,
    slip_type,
    theme_id,
    typicality_order,
)

NOW = datetime(2026, 9, 25, tzinfo=UTC)


# ---------------------------------------------------------------- lexicon


@pytest.mark.parametrize(
    ("body", "want"),
    [
        ("This can be None when the user has no email.", "null_handling"),
        ("`user.email` may be undefined here", "null_handling"),
        ("None of these callers need the flag.", "other"),  # trap: "none of"
        ("This swallows the exception and returns 200.", "error_handling"),
        ("Everything works except when the list is long.", "other"),  # trap: English "except"
        ("Two workers can hit this at once: race condition on the counter.", "concurrency"),
        ("This coroutine is never awaited.", "async_await"),
        ("The query is missing a WHERE on tenant_id.", "sql_query"),
        ("Possible SQL injection: the query interpolates user input.", "security_input"),
        ("The return type changed; callers expect a list.", "type_contract"),
        ("The file handle is never closed.", "resource_cleanup"),
        ("Please add tests for the empty-cart path.", "tests_missing"),
        ("This is quadratic on the hot path.", "performance"),
        ("Rename this variable.", "other"),
        ("Close to what we want, nice.", "other"),  # trap: "close" adjective
        ("It raises a good question about naming.", "other"),  # trap: "raises a question"
    ],
)
def test_slip_type_lexicon(body, want):
    assert slip_type(body) == want


def test_slip_type_ignores_quoted_and_code():
    body = "> this crashes on None\n\n```py\nawait foo()\n```\nLooks odd to me."
    assert slip_type(body) == "other"


def test_slip_type_falls_back_to_classifier_class():
    assert slip_type("Please cover this.", cls="missing_tests") == "tests_missing"
    assert slip_type("Please cover this.", rule_id="missing_tests.keyword") == "tests_missing"
    assert slip_type("Please cover this.", cls="design") == "other"


# ---------------------------------------------------------------- path area


@pytest.mark.parametrize(
    ("path", "area", "glob"),
    [
        ("src/neura/server/api.py", "src/neura/*.py", "src/neura/**/*.py"),
        ("frontend/app/page.tsx", "frontend/app/*.tsx", "frontend/app/**/*.tsx"),
        ("README.md", "*.md", "**/*.md"),
        ("scripts/run", "scripts/*", "scripts/**/*"),
        (None, GENERAL_AREA, "**/*"),
        ("", GENERAL_AREA, "**/*"),
    ],
)
def test_path_area_and_glob(path, area, glob):
    assert path_area(path) == area
    assert path_glob(area) == glob


# ---------------------------------------------------------------- clustering


def _c(i: int, pr: int, body: str, *, path: str = "src/neura/api.py", days_ago: int = 1,
       p: float | None = 0.2, linked: bool = True, addressed: bool | None = True,
       author: str = "me") -> dict:  # fmt: skip
    return {
        "comment_id": f"c{i:02d}",
        "body": body,
        "path": path,
        "ts": NOW - timedelta(days=days_ago),
        "repo_full_name": "org/neura",
        "pr_number": pr,
        "pr_url": f"https://github.com/org/neura/pull/{pr}",
        "pr_author": author,
        "addressed": addressed,
        "preventable_p": p,
        "linked": linked,
    }


def test_cluster_threshold_needs_three_comments_across_two_prs():
    same_pr = [_c(i, 1, "This swallows the exception.") for i in range(5)]
    assert build_themes(same_pr, now=NOW) == []
    two = [_c(1, 1, "swallows the exception"), _c(2, 2, "swallows the exception")]
    assert build_themes(two, now=NOW) == []
    three = [*two, _c(3, 2, "another unhandled exception")]
    themes = build_themes(three, now=NOW)
    assert len(themes) == 1 and themes[0]["n_comments"] == MIN_COMMENTS
    t = themes[0]
    assert t["slip_type"] == "error_handling" and t["path_area"] == "src/neura/*.py"
    assert t["n_prs"] == 2 and t["n_authors"] == 1
    assert t["id"] == theme_id("error_handling", "src/neura/*.py")
    assert t["title"] == "Error handling in src/neura/*.py"


def test_theme_metrics_and_score():
    rows = [
        _c(1, 1, "unhandled exception", p=0.9, addressed=True),
        _c(2, 2, "unhandled exception", p=0.1, addressed=False, days_ago=10),
        _c(3, 3, "unhandled exception", p=None, linked=False, addressed=None, author="them"),
    ]
    (t,) = build_themes(rows, now=NOW)
    assert t["addressed_rate"] == 0.5
    assert t["preventable_share"] == 0.5
    assert t["n_authors"] == 2
    assert t["last_seen"] == NOW - timedelta(days=1)
    want = 3 * (0.5 + 0.5) * math.exp(-1 / 30) * (1 + math.log(3))
    assert t["score"] == pytest.approx(want, abs=1e-3)
    assert t["draft"]["target"] == "prompt_habit"
    assert t["draft"]["target_path"] is None
    assert "prompt habit" in t["draft"]["note"]


def test_ranking_prefers_recent_and_frequent():
    old = [_c(i, i, "race condition here", days_ago=80) for i in range(1, 6)]
    new = [_c(10 + i, 10 + i, "unhandled exception", days_ago=1) for i in range(1, 4)]
    themes = build_themes(old + new, now=NOW)
    assert [t["slip_type"] for t in themes] == ["error_handling", "concurrency"]
    assert score(5, 0.0, 80, 5) < score(3, 0.0, 1, 3)


def test_repo_filter_and_limit():
    rows = [_c(i, i, "unhandled exception") for i in range(1, 4)]
    assert build_themes(rows, now=NOW, repo="other") == []
    assert len(build_themes(rows, now=NOW, repo="neura")) == 1
    assert len(build_themes(rows, now=NOW, repo="org/neura", limit=0)) == 0


def test_typicality_picks_the_central_exemplar():
    bodies = [
        "the retry loop swallows the timeout exception",
        "retry loop swallows timeout exception silently here",
        "retry swallows timeout exception",
        "completely unrelated wording about naming",
    ]
    order = typicality_order(bodies)
    assert order[0] in (0, 1, 2) and order[-1] == 3


# ---------------------------------------------------------------- draft


def test_draft_markdown_is_deterministic_and_complete():
    rows = [
        _c(1, 101, "This swallows the exception and returns 200. Please re-raise."),
        _c(2, 102, "The exception is swallowed here too."),
        _c(3, 103, "Unhandled exception when the API times out."),
        _c(4, 104, "Swallowed exception again."),
    ]
    (t,) = build_themes(rows, now=NOW)
    draft = t["draft"]
    assert draft["target"] == "claude_rule"
    assert draft["path_glob"] == "src/neura/**/*.py"
    assert draft["target_path"] == ".claude/rules/error-handling.md"
    assert draft["note"] is None
    md = draft["markdown"]
    assert md.startswith("---\nname: error-handling-src-neura\n")
    assert "paths:\n- src/neura/**/*.py\n---\n" in md
    assert "**Rule:** Never swallow errors" in md
    assert "**Why:** 4 review comments across 4 PRs (1 author)" in md
    assert "100% were addressed" in md and "0% were preventable" in md
    assert "**Do:**" in md and "**Don't:**" in md
    assert "```bash\nrg -n 'except Exception" in md and " src/neura\n```" in md
    evidence = [line for line in md.splitlines() if line.startswith("- <https://")]
    assert len(evidence) == 3
    assert build_themes(list(reversed(rows)), now=NOW)[0]["draft"] == draft
    assert len(t["exemplars"]) == 3
    assert {"comment_id", "pr_url", "path", "body_preview"} <= set(t["exemplars"][0])


def test_general_area_draft():
    rows = [_c(i, i, "Please add tests for this.", path="") for i in range(1, 4)]
    (t,) = build_themes(rows, now=NOW)
    assert t["path_area"] == GENERAL_AREA
    assert t["draft"]["path_glob"] == "**/*"
    assert "git diff --stat origin/main -- . tests/" in t["draft"]["markdown"]


def test_draft_neutralises_untrusted_paths_and_comment_text():
    import shlex

    import yaml

    from neura.github.review_themes import md_escape

    evil_path = "src/$(id)`x`/deep/f.py"
    body = "Unhandled exception: see [x](javascript:alert(1)) <img src=x> and more."
    rows = [
        {**_c(i, 200 + i, body), "path": evil_path, "pr_url": url}
        for i, url in enumerate(
            [
                "https://github.com/org/neura/pull/201",
                "javascript:alert(1)",
                "https://github.com/org/neura/pull/203) [x](javascript:alert(1)",
            ],
            start=1,
        )
    ]
    (t,) = build_themes(rows, now=NOW)
    md = t["draft"]["markdown"]
    # Frontmatter is valid YAML carrying the glob verbatim as data.
    front = md.split("---\n")[1]
    meta = yaml.safe_load(front)
    assert meta["paths"] == ["src/$(id)`x`/**/*.py"]
    assert set(meta) == {"name", "description", "paths"}
    # The shell check gets the directory as one quoted word.
    lines = md.splitlines()
    check = lines[lines.index("```bash") + 1]
    assert check.endswith(" " + shlex.quote("src/$(id)`x`"))
    assert shlex.split(check)[-1] == "src/$(id)`x`"
    # The heading escapes the backticks in the area.
    assert "# Error handling in src/$\\(id\\)\\`x\\`/\\*.py" in md
    # Comment text cannot open a fence, a link or HTML.
    dont = next(line for line in md.splitlines() if line.startswith("**Don't:**"))
    assert "](" not in dont and "<img" not in dont
    assert "\\[x\\]\\(javascript:alert\\(1\\)\\)" in dont
    assert md_escape("a ```py\nfence") == "a \\`\\`\\`py fence"
    # Only well-formed https links survive as evidence.
    tail = md.split("**Evidence:**")[1]
    evidence = [line for line in tail.splitlines() if line.startswith("- ")]
    assert evidence == ["- <https://github.com/org/neura/pull/201>"]
    assert "javascript:" not in md.split("**Evidence:**")[1]


def test_typicality_is_bounded_and_only_for_returned_themes(monkeypatch):
    from neura.github import review_themes as rt

    calls: list[int] = []
    real = rt.typicality_order

    def counting(bodies):
        calls.append(len(bodies))
        return real(bodies)

    monkeypatch.setattr(rt, "typicality_order", counting)
    big = [_c(i, 1000 + i, f"unhandled exception number {i}") for i in range(200)]
    other = [
        {**_c(5000 + i, 5000 + i, "race condition here", days_ago=80), "path": "lib/x/y.go"}
        for i in range(3)
    ]
    themes = rt.build_themes(big + other, now=NOW, limit=1)
    assert len(themes) == 1 and themes[0]["n_comments"] == 200
    assert calls == [rt.MAX_TYPICALITY_SAMPLE]
    # Deterministic: same sample and exemplars regardless of input order.
    again = rt.build_themes(list(reversed(big + other)), now=NOW, limit=1)
    assert again[0]["exemplars"] == themes[0]["exemplars"]


def test_catch_all_other_never_becomes_a_theme():
    # Comments the lexicon can't place share no fix, so no rule should be drafted from them.
    vague = [_c(i, i % 4, "Consider revisiting this approach.") for i in range(12)]
    assert all(t["slip_type"] != "other" for t in build_themes(vague, now=NOW))
    assert build_themes(vague, now=NOW) == []
    mixed = [*vague, *[_c(20 + i, i, "This swallows the exception.") for i in range(3)]]
    assert [t["slip_type"] for t in build_themes(mixed, now=NOW)] == ["error_handling"]
