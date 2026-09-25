"""Unit tests for :mod:`neura.telemetry.prompt_features` (project 033 §2).

One block per feature, each with at least one false-positive trap. Prompt
texts are modelled on real human prompts from the telemetry corpus (paths,
pasted pytest output, Linear ids, etc.), anonymised.
"""

from __future__ import annotations

import re
import time

import pytest

import neura.telemetry.prompt_features as pf
from neura.telemetry.prompt_features import (
    LENGTH_BONUS,
    RULE_VERSION,
    SCORE_WEIGHTS,
    VAGUE_PENALTY_CAP,
    PromptFeatures,
    extract_path_refs,
    extract_prompt_features,
    score,
    split_text,
)

SPECIFIC = (
    "In `src/neura/telemetry/session_prs.py`, `extract_session` drops Grok tool results "
    "(see NEURA-812). It should keep them so that branch links resolve. Run "
    "`uv run pytest tests/test_telemetry_session_prs.py` to verify. Don't touch the migrations."
)


def f(text: str) -> PromptFeatures:
    return extract_prompt_features(text)


# ----------------------------------------------------------------- splitting


def test_split_separates_code_urls_and_prose():
    s = split_text("see ```x = 1``` and `foo()` at https://example.com/a/b.py ok")
    assert s.fences == ["```x = 1```"]
    assert s.inline_code == ["foo()"]
    assert s.urls == ["https://example.com/a/b.py"]
    assert "foo" not in s.prose and "example.com" not in s.prose


# ----------------------------------------------------------------- paths


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("look at src/neura/config.py:42", ["src/neura/config.py"]),
        ("the config.py file", ["config.py"]),
        ("under src/neura please", ["src/neura"]),
        ("in ./scripts and ~/code/x", ["./scripts", "~/code/x"]),
        ("frontend/app/(dash)/page.tsx broke", ["frontend/app/(dash)/page.tsx"]),
        ("a/b/c layout", ["a/b/c"]),
    ],
)
def test_path_refs_found(text, expected):
    got = extract_path_refs(text)
    for e in expected:
        assert any(g.startswith(e.split("(")[0]) for g in got), (e, got)


@pytest.mark.parametrize(
    "text",
    [
        "and/or either way",  # conjunction, not a path
        "about 1/2 of the time",  # fraction
        "/review this branch",  # slash command
        "https://github.com/o/r/blob/main/src/app.py",  # URL that looks like a path
        "use e.g. the default",  # abbreviation with dots
        "version 1.2.3 shipped",  # version number
    ],
)
def test_path_refs_false_positive_traps(text):
    assert extract_path_refs(text) == []


def test_url_is_link_not_path():
    feats = f("broken: https://github.com/o/r/pull/12/files#diff-src/app.py")
    assert feats.path_refs == 0
    assert feats.link_refs == 1


# ----------------------------------------------------------------- identifiers


def test_identifiers_backticks_and_code_shapes():
    feats = f("rename `load_windows` and fix fetchPrHeads in SessionWindow via run_backfill()")
    got = set(feats.matches["identifier_refs"])
    assert {"load_windows", "fetchPrHeads", "SessionWindow", "run_backfill()"} <= got


def test_identifiers_ignore_plain_words_and_path_parts():
    feats = f("Please make the dashboard faster in src/neura/session_prs.py")
    assert feats.identifier_refs == 0


# ----------------------------------------------------------------- error trace


def test_error_trace_python_traceback_in_fence():
    text = (
        "tests fail:\n```\nTraceback (most recent call last):\n"
        "  File \"src/app.py\", line 12, in main\nKeyError: 'x'\n```"
    )
    feats = f(text)
    assert feats.has_error_trace
    assert feats.code_fences == 1


@pytest.mark.parametrize(
    "text",
    [
        "FAILED tests/test_api.py::test_login - AssertionError",
        "npm ERR! code ELIFECYCLE",
        "  at Object.<anonymous> (src/index.ts:10:5)",
        "error TS2345: Argument of type",
        "curl returned HTTP 502 from the gateway",
    ],
)
def test_error_trace_other_ecosystems(text):
    assert f(text).has_error_trace


def test_error_trace_trap_word_error_in_prose():
    assert not f("improve the error handling in the login form").has_error_trace
    assert not f("add an ErrorBoundary component").has_error_trace


# ----------------------------------------------------------------- acceptance


def test_acceptance_criteria():
    feats = f("The page should show 20 rows. Done when the CSV export matches.")
    assert feats.acceptance_criteria == 2


def test_acceptance_trap_should_i_and_must_not():
    feats = f("should I use redis here? it must not block")
    assert feats.acceptance_criteria == 0
    assert feats.constraints == 1


# ----------------------------------------------------------------- verification


def test_verification_in_prose_and_inline_code():
    feats = f("fix the parser, then run the tests and verify with `uv run pytest -k parser`")
    assert feats.verification >= 2


def test_verification_trap_test_as_noun():
    assert f("the test data looks wrong in the fixture").verification == 0


# ----------------------------------------------------------------- constraints


def test_constraints_in_prose():
    feats = f("Only change the API layer; don't touch the frontend and avoid new deps.")
    assert feats.constraints == 3


def test_constraints_trap_dont_inside_code():
    feats = f("this breaks:\n```js\n// don't do this\nonly(x)\n```\nwhy?")
    assert feats.constraints == 0
    assert f("the `dont_retry` flag").constraints == 0


def test_constraints_curly_apostrophe():
    assert f("don’t push to main").constraints == 1


# ----------------------------------------------------------------- examples / repro


def test_examples_fence_and_markers():
    feats = f("format dates, e.g. 2026-09-25, for example in the header")
    assert feats.example_markers == 2 and feats.has_example
    assert not f("format dates nicely").has_example


def test_repro_steps_explicit_phrase():
    assert f("Steps to reproduce: open settings, click save").has_repro_steps


def test_repro_steps_numbered_list_with_error():
    text = "1. open /settings\n2. click Save\nthen TypeError: x is undefined"
    assert f(text).has_repro_steps


def test_repro_trap_numbered_plan_without_error():
    assert not f("1. add the column\n2. run the migration\n3. open a PR").has_repro_steps


# ----------------------------------------------------------------- links


def test_link_refs():
    feats = f(
        "per NEURA-812 and #397 (also abhirupghosh/neura#12) and "
        "https://linear.app/platform/issue/NEURA-9/x"
    )
    assert feats.link_refs == 4


@pytest.mark.parametrize("text", ["encode as UTF-8", "use ISO-8601 dates", "SHA-256 digest"])
def test_link_trap_standards_are_not_tickets(text):
    assert f(text).link_refs == 0


def test_link_trap_markdown_heading():
    assert f("#1 priority is speed").link_refs == 1  # a bare #N is a ref; see open question
    assert f("## Heading\nbody").link_refs == 0


# ----------------------------------------------------------------- mood / asks


@pytest.mark.parametrize(
    ("text", "mood"),
    [
        ("Why does the build fail on main?", "question"),
        ("Can you fix the flaky test?", "imperative"),
        ("Add a retry to the uploader.", "imperative"),
        ("Add a retry. Why is it flaky?", "mixed"),
        ("The uploader is flaky.", "statement"),
    ],
)
def test_mood(text, mood):
    assert f(text).mood == mood


def test_multiple_asks_list_items_and_also():
    feats = f("- add the column\n- backfill it\n- update the docs\nAlso write tests.")
    assert feats.asks == 4 and feats.multiple_asks


def test_multiple_asks_trap_also_without_verb():
    assert f("Fix the header, also the footer looks off").asks == 1


# ----------------------------------------------------------------- vagueness


def test_vague_hits():
    feats = f("fix it somehow and clean up the stuff etc")
    assert feats.vague_hits == 5


@pytest.mark.parametrize(
    "text",
    [
        "configure better-auth sessions",  # library name
        "edit /etc/hosts",  # path, not "etc"
        "```\n# fix it later\n```",  # inside code
        "use `things` as the variable",  # inline code
    ],
)
def test_vague_traps(text):
    assert f(text).vague_hits == 0


# ----------------------------------------------------------------- length / score


def test_length_bin_reuses_productivity_buckets():
    assert f("fix it").length_bin == "a. <20 chars"
    assert f("x" * 600).length_bin == "e. 500-1499"


def test_specific_prompt_scores_high_and_vague_low():
    hi = f(SPECIFIC)
    lo = f("fix it")
    assert hi.specificity_score >= 70
    assert lo.specificity_score == 0
    assert hi.rule_version == RULE_VERSION


def test_score_is_transparent_sum():
    feats = PromptFeatures(
        rule_version=RULE_VERSION, chars=100, words=40, length_bin="c", mood="imperative"
    )
    feats.path_refs = 1
    feats.verification = 1
    assert score(feats) == SCORE_WEIGHTS["path_ref"] + SCORE_WEIGHTS["verification"] + LENGTH_BONUS
    feats.vague_hits = 10
    assert score(feats) == max(0, 35 - VAGUE_PENALTY_CAP)


def test_score_bounds():
    everything = (
        "In src/app.py `run_job` fails (NEURA-1):\n```\nTraceback (most recent call last):\n"
        'File "src/app.py", line 1\nValueError: x\n```\nSteps to reproduce: run it. '
        "It should return 200, e.g. for /health. Don't change the API. Run the tests to verify. "
        + "word "
        * 40
    )
    assert f(everything).specificity_score == 100
    assert f("").specificity_score == 0


def test_matches_are_capped():
    feats = f(" ".join(f"src/m{i}.py" for i in range(20)))
    assert feats.path_refs == 20
    assert len(feats.matches["path_refs"]) == 5


# ---------------------------------------------------------------- ReDoS / linear-time guard

_ADVERSARIAL_SIZE = 100_000


def _adversarial_inputs() -> list[tuple[str, str]]:
    n = _ADVERSARIAL_SIZE
    units = [
        "a",
        " ",
        "\n",
        " \n",
        "(",
        "[",
        "a.",
        "a/",
        "a_",
        "aB",
        "a(",
        "a:",
        ":1",
        "a-",
        "`",
        "/",
        "1. ",
        "- ",
        "a ",
        "#1",
        "A-1",
        "a@",
        ". ",
        "'",
        "~",
        "\t",
        "a()",
        "e.g. ",
    ]
    prefixes = ["", "    at ", 'File "', "E  ", "expected ", "leave ", "```", "./", "also "]
    out: list[tuple[str, str]] = []
    for pre in prefixes:
        for u in units:
            out.append((f"{pre!r}+{u!r}*", pre + u * (n // len(u))))
    out.append(("stack frames", ("    at " + "a" * 200 + "\n") * (n // 208)))
    return out


def _all_module_regexes() -> list[tuple[str, re.Pattern[str]]]:
    pats = [(k, v) for k, v in vars(pf).items() if isinstance(v, re.Pattern)]
    pats += [(f"ERROR_TRACE_PATTERNS[{i}]", p) for i, p in enumerate(pf.ERROR_TRACE_PATTERNS)]
    return pats


def _elapsed(fn, budget: float = 0.0) -> float:
    """Best-of-3 wall time; stops after the first run that fits ``budget`` (CI noise guard)."""
    best = float("inf")
    for _ in range(3):
        t0 = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t0)
        if best <= budget:
            break
    return best


def test_every_regex_is_linear_on_adversarial_input():
    """Each module regex scans a 100KB pathological string in < 50ms (no backtracking blowup)."""
    inputs = _adversarial_inputs()
    slow = []
    for name, rx in _all_module_regexes():
        for label, text in inputs:
            dt = _elapsed(lambda rx=rx, text=text: sum(1 for _ in rx.finditer(text)), 0.05)
            if dt > 0.05:
                slow.append(f"{name} on {label}: {dt * 1000:.0f}ms")
    assert not slow, slow


def test_stack_frame_regex_reported_case_is_fast():
    text = "    at " + "a" * _ADVERSARIAL_SIZE
    assert _elapsed(lambda: pf.extract_prompt_features(text)) < 0.5


def test_extract_is_bounded_on_adversarial_input():
    slow = []
    for label, text in _adversarial_inputs():
        dt = _elapsed(lambda text=text: pf.extract_prompt_features(text), 1.0)
        if dt > 1.0:
            slow.append(f"{label}: {dt * 1000:.0f}ms")
    assert not slow, slow


def test_long_prompt_is_truncated_but_counts_use_full_text():
    head = "In src/a.py fix it. "
    text = head + ("word " * 20_000) + " Run pytest to verify."
    feats = f(text)
    assert feats.chars == len(text)
    assert feats.words == len(text.split())
    assert feats.path_refs == 1  # head survives the cap
    assert feats.verification >= 1  # tail survives the cap


def test_stack_frame_still_detected():
    assert f("boom\n    at handler (src/app.js:10:5)\n").has_error_trace
    assert f("boom\n    at src/app.js:10:5\n").has_error_trace
    assert f("  E   AssertionError").has_error_trace
