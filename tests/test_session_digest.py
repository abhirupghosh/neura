"""Session-family digests: prompt in, validated page out (``neura.telemetry.session_digest``).

The prompt is pinned by a golden file — regenerate it after a deliberate
change (and bump ``PROMPT_VERSION``) with::

    NEURA_UPDATE_GOLDEN=1 GITHUB_WEBHOOK_SECRET=x \\
        uv run pytest tests/test_session_digest.py --no-cov
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from neura.telemetry import session_digest as sd
from neura.telemetry.session_digest import (
    CommitFact,
    DigestParseError,
    DigestUnit,
    FamilyFacts,
    PullRequestFact,
    QuestionFact,
    build_artifacts,
    build_prompt,
    clip_middle,
    parse_digest,
    prompt_fingerprint,
    redact_digest,
    render_markdown,
    select_units,
)

T0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
_GOLDEN = Path(__file__).resolve().parent / "fixtures" / "telemetry" / "digest" / "prompt.txt"


def unit(
    i: int, speaker: str, text: str, *, session: str = "root", root: bool = True
) -> DigestUnit:
    return DigestUnit(
        session_id=session,
        seq=i,
        speaker=speaker,
        occurred_at=T0 + timedelta(minutes=i),
        text=text,
        is_root=root,
    )


def family_units() -> list[DigestUnit]:
    return [
        unit(1, "human", "Fix the stale alembic head in neura"),
        unit(2, "assistant", "Looking at the migration tree."),
        unit(
            3,
            "parent_agent",
            "You are a reviewer. Check the chain.",
            session="child",
            root=False,
        ),
        unit(4, "assistant", "Two heads diverged.", session="child", root=False),
        unit(5, "reasoning", "Maybe rebase instead of merging."),
        unit(6, "assistant", "I rebased the migration because two heads diverged."),
        unit(7, "compaction", "Summary: the agent fixed the head."),
        unit(8, "assistant", "Done — PR opened."),
    ]


def family_facts() -> FamilyFacts:
    return FamilyFacts(
        tool="claude",
        repo="abhirupghosh/neura",
        branch="fix-head",
        session_count=2,
        started_at=T0,
        last_activity_at=T0 + timedelta(hours=2),
        repos=["abhirupghosh/neura", "abhirupghosh/agent-skills"],
        branches=["fix-head"],
        prs=[PullRequestFact("abhirupghosh", "neura", 412, "high")],
        commits=[CommitFact("abc1234def", "abhirupghosh/neura", "fix-head")],
        outcome_signal="satisfied",
        outcome_confidence=0.82,
        failure_modes=[("retry_spiral", 3)],
        questions=[QuestionFact("Rebase or merge?", "Rebase")],
        files_touched=["src/neura/db/migrations_telemetry/versions/025_session_digests.py"],
    )


# ---------------------------------------------------------------- prompt


def test_prompt_matches_the_golden_file() -> None:
    system, user, _ = build_prompt(family_units(), family_facts())
    actual = f"{system}\n\n=== USER ===\n{user}\n"
    if os.environ.get("NEURA_UPDATE_GOLDEN") == "1":
        _GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        _GOLDEN.write_text(actual)
    assert _GOLDEN.exists(), "missing golden prompt; regenerate with NEURA_UPDATE_GOLDEN=1"
    assert actual == _GOLDEN.read_text()


def test_prompt_fingerprint_is_pinned_to_the_version() -> None:
    """Editing the prompt, the selection, the schema or the rendering moves the
    fingerprint: bump ``PROMPT_VERSION`` (stored digests carry it) and repin."""
    assert (sd.PROMPT_VERSION, prompt_fingerprint()) == ("3", "946d81cb01c916d1")


def test_prompt_names_facts_and_marks_subagents() -> None:
    _, user, selection = build_prompt(family_units(), family_facts())
    assert "Agent brief (subagent): You are a reviewer." in user
    assert "abhirupghosh/neura#412 (high)" in user
    assert "abc1234def (abhirupghosh/neura @ fix-head)" in user
    assert "Outcome signal from an evaluator: satisfied (confidence 0.82)" in user
    assert "Failure signals: retry_spiral ×3" in user
    assert "The agent asked: Rebase or merge? → answered: Rebase" in user
    assert "Also worked in: abhirupghosh/agent-skills" in user
    assert selection.omitted == 0


def test_empty_facts_say_so() -> None:
    _, user, _ = build_prompt([unit(1, "human", "hi")], FamilyFacts(tool="codex"))
    assert "- (none recorded)" in user
    assert "Repository: unknown" in user


# ---------------------------------------------------------------- selection


def test_clip_middle_keeps_head_and_tail() -> None:
    text = "a" * 100 + "b" * 100
    out = clip_middle(text, 60)
    assert len(out) <= 60 and out.startswith("a") and out.endswith("b") and "[…]" in out
    assert clip_middle("short", 60) == "short"


def test_selection_drops_the_middle_first_and_marks_gaps() -> None:
    units = [unit(0, "human", "first ask")]
    units += [unit(i, "assistant", f"filler {i} " + "x" * 400) for i in range(1, 40)]
    units.append(unit(40, "human", "final ask"))
    units.append(unit(41, "assistant", "the end"))
    selection = select_units(units, budget_chars=4_000)
    kept = [u.text for _, u, _ in selection.units]
    # Human prompts and the session's final assistant turn always fit.
    assert kept[0] == "first ask" and "final ask" in kept and kept[-1] == "the end"
    # Filler is admitted from the ends inwards: the middle is what goes.
    filler = [i for i, u, _ in selection.units if u.text.startswith("filler")]
    assert filler and min(filler) == 1 and max(filler) == 39
    assert 20 not in filler
    assert selection.omitted == len(units) - len(selection.units) > 0
    _, user, _ = build_prompt(units, FamilyFacts(tool="claude"), budget_chars=4_000)
    assert "messages omitted …]" in user


def test_units_never_read_are_marked_where_they_were() -> None:
    """A family read as head + tail: the gap between them is marked, not hidden."""
    head = [unit(i, "human", f"head {i}") for i in range(2)]
    tail = [unit(100 + i, "human", f"tail {i}") for i in range(2)]
    _, user, selection = build_prompt(
        [*head, *tail], FamilyFacts(tool="claude"), unloaded=96, unloaded_at=2
    )
    lines = user.splitlines()
    gap = lines.index("[… 96 messages omitted …]")
    assert "head 1" in lines[gap - 1] and "tail 0" in lines[gap + 1]
    assert selection.omitted == 96
    # Dropped units next to the join add to the same marker.
    units = [*head, unit(50, "assistant", "x" * 5_000), *tail]
    _, user, selection = build_prompt(
        units, FamilyFacts(tool="claude"), budget_chars=200, unloaded=96, unloaded_at=3
    )
    assert "[… 97 messages omitted …]" in user
    assert selection.omitted == 97
    # A join past every kept unit lands in the trailing marker.
    _, user, _ = build_prompt(
        [*head, unit(9, "assistant", "x" * 5_000)],
        FamilyFacts(tool="claude"),
        budget_chars=100,
        unloaded=5,
        unloaded_at=2,
    )
    assert user.rstrip().endswith("[… 6 messages omitted …]")
    # Nothing unloaded: no marker between adjacent units.
    _, user, selection = build_prompt([*head, *tail], FamilyFacts(tool="claude"))
    assert "omitted" not in user and selection.omitted == 0


def test_rationale_outranks_plain_assistant_text() -> None:
    plain = [unit(i, "assistant", f"plain {i} " + "y" * 500) for i in range(1, 10)]
    why = unit(5, "assistant", "We chose X because Y. " + "z" * 500)
    units = [unit(0, "human", "ask"), *plain[:4], why, *plain[4:], unit(20, "assistant", "end")]
    selection = select_units(units, budget_chars=700)
    kept = [u.text for _, u, _ in selection.units]
    assert any(t.startswith("We chose X") for t in kept)
    assert not any(t.startswith("plain") for t in kept)


def test_each_subagent_brief_is_top_priority() -> None:
    units = [unit(0, "human", "ask")]
    for n in range(3):
        units.append(unit(n + 1, "parent_agent", f"brief {n}", session=f"c{n}", root=False))
        units.append(
            unit(n + 10, "parent_agent", "follow-up " + "q" * 900, session=f"c{n}", root=False)
        )
    selection = select_units(units, budget_chars=600)
    kept = [u.text for _, u, _ in selection.units]
    assert {"brief 0", "brief 1", "brief 2"} <= set(kept)
    assert not any(t.startswith("follow-up") for t in kept)


def test_speaker_caps_clip_long_units() -> None:
    selection = select_units([unit(0, "reasoning", "r" * 10_000)])
    (_, _, text) = selection.units[0]
    assert len(text) <= sd.SPEAKER_CAPS["reasoning"]


# ---------------------------------------------------------------- parsing


def _answer(**overrides: object) -> str:
    base: dict[str, object] = {
        "title": "Fix the head",
        "goal": "g",
        "outcome": "partial",
        "summary": "s",
        "decisions": [],
        "dead_ends": [],
        "gotchas": [],
        "follow_ups": [],
    }
    base.update(overrides)
    return json.dumps(base)


def test_parse_accepts_fences_and_prose() -> None:
    assert parse_digest(f"```json\n{_answer()}\n```").title == "Fix the head"
    assert parse_digest(f"Here you go:\n{_answer()}\nThanks").outcome == "partial"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not json at all", "digest answer is not JSON"),
        ("[1, 2]", "digest answer is not a JSON object"),
        (json.dumps({"goal": "x"}), "digest answer failed validation: title"),
        (_answer(title="   "), "digest answer failed validation: title"),
    ],
)
def test_parse_rejects_unusable_answers_without_quoting_them(content: str, message: str) -> None:
    with pytest.raises(DigestParseError) as exc:
        parse_digest(content)
    assert str(exc.value) == message


def test_parse_coerces_and_bounds() -> None:
    out = parse_digest(
        _answer(
            title="  A  very\nspecific title.  ",
            outcome="SHIPPED",
            decisions=[
                {"what": "use x", "alternatives_rejected": "y"},
                {"what": ""},
                "a bare decision",
                {"why": "no what"},
            ],
            gotchas=[{"symptom": "s" * 5_000}],
            follow_ups=["do it", 7, "", "  later  "],
            dead_ends=[{"tried": f"t{i}"} for i in range(30)],
            extra="ignored",
        )
    )
    assert out.title == "A very specific title"
    assert out.outcome == "shipped"
    assert [d.what for d in out.decisions] == ["use x", "a bare decision"]
    assert out.decisions[0].alternatives_rejected == ["y"]
    assert len(out.gotchas[0].symptom) <= sd.MAX_ITEM_CHARS
    assert out.follow_ups == ["do it", "later"]
    assert len(out.dead_ends) == sd.MAX_LIST_ITEMS
    assert parse_digest(_answer(outcome="merged")).outcome == "unknown"


# ---------------------------------------------------------------- redaction + page


def test_every_model_string_is_redacted() -> None:
    out = parse_digest(
        _answer(
            title=f"Rotate {GHP}",
            decisions=[{"what": "w", "why": f"token {GHP}", "alternatives_rejected": [GHP]}],
            follow_ups=[f"revoke {GHP}"],
        )
    )
    red = redact_digest(out)
    blob = json.dumps(
        [red.title, red.decisions, red.follow_ups, red.summary, red.goal], ensure_ascii=False
    )
    assert GHP not in blob
    assert red.redaction_hits == 4


def _fragments(token: str, size: int = 12) -> list[str]:
    return [token[i : i + size] for i in range(len(token) - size + 1)]


def _leaks(text: str) -> bool:
    return any(f in text for f in _fragments(GHP))


def _edges(limit: int) -> list[int]:
    """Token start positions around where :func:`clip_middle` cuts a ``limit`` string."""
    keep = limit - len(" […] ")
    head = keep * 2 // 3
    return list(range(head - len(GHP) - 3, head + 4))


@pytest.mark.parametrize("field", ["follow_ups", "why"])
def test_a_secret_straddling_the_clip_edge_is_redacted_whole(field: str) -> None:
    """The validators collapse whitespace and cut the middle out; redaction runs
    first, on the model's own text, so the cut never leaves a short fragment."""
    limit = sd.MAX_ITEM_CHARS
    for pos in _edges(limit):
        # Head edge: the token starts just before the cut. Tail edge: a long
        # string whose kept tail starts inside the token.
        for text in (
            "w" * pos + " " + GHP + " " + "z" * limit,
            "z" * limit + " " + GHP + " " + "w" * (limit // 3 - 10 + (pos % 40)),
        ):
            if field == "follow_ups":
                out = parse_digest(_answer(follow_ups=[text]))
            else:
                out = parse_digest(_answer(decisions=[{"what": "w", "why": text}]))
            red = redact_digest(out)
            blob = json.dumps([red.follow_ups, red.decisions], ensure_ascii=False)
            assert not _leaks(blob), (field, pos)
            assert red.redaction_hits >= 1


def test_a_secret_on_its_own_line_is_redacted_before_lines_are_joined() -> None:
    out = parse_digest(
        _answer(
            follow_ups=[f"rotate the key\n{GHP}\nthen redeploy"],
            summary="Done.\n" + GHP + "\n" + "s" * sd.MAX_SUMMARY_CHARS,
        )
    )
    red = redact_digest(out)
    assert not _leaks(json.dumps([red.follow_ups, red.summary]))
    assert "[REDACTED:" in red.follow_ups[0]


def test_both_redaction_passes_are_counted() -> None:
    out = parse_digest(_answer(title=f"Rotate {GHP}"))
    assert redact_digest(out).redaction_hits == 1


@pytest.mark.parametrize("value", [5, 1.5, True, {"a": "b"}, None])
def test_odd_alternatives_rejected_never_escape_validation(value: object) -> None:
    out = parse_digest(_answer(decisions=[{"what": "w", "alternatives_rejected": value}]))
    assert out.decisions[0].alternatives_rejected == []


def test_alternatives_rejected_keeps_only_strings() -> None:
    out = parse_digest(
        _answer(decisions=[{"what": "w", "alternatives_rejected": ["a", 3, None, "", "b"]}])
    )
    assert out.decisions[0].alternatives_rejected == ["a", "b"]


def test_artifacts_come_from_facts() -> None:
    artifacts = build_artifacts(family_facts())
    assert artifacts["prs"] == [
        {
            "repo": "abhirupghosh/neura",
            "number": 412,
            "url": "https://github.com/abhirupghosh/neura/pull/412",
            "confidence": "high",
        }
    ]
    assert artifacts["commits"] == [
        {"sha": "abc1234def", "repo": "abhirupghosh/neura", "branch": "fix-head"}
    ]
    assert artifacts["repos"] == ["abhirupghosh/neura", "abhirupghosh/agent-skills"]
    # A secret-shaped path is redacted; ordinary paths are not.
    leaky = build_artifacts(FamilyFacts(tool="claude", files_touched=[f"/tmp/{GHP}", "a.py"]))
    assert leaky["files_touched"][1] == "a.py" and GHP not in leaky["files_touched"][0]


def test_rendered_page_has_every_section() -> None:
    out = parse_digest(
        _answer(
            decisions=[
                {"what": "rebase", "why": "heads diverged", "alternatives_rejected": ["merge"]}
            ],
            dead_ends=[{"tried": "stamp", "why_failed": "hid the head"}],
            gotchas=[{"symptom": "two heads", "cause": "parallel work", "fix": "rebase"}],
            follow_ups=["add a CI check"],
        )
    )
    page = render_markdown(redact_digest(out), build_artifacts(family_facts()))
    assert page.startswith("# Fix the head\n")
    assert "**Outcome:** partial" in page
    assert "- rebase — heads diverged (rejected: merge)" in page
    assert "- stamp — hid the head" in page
    assert "- two heads — cause: parallel work — fix: rebase" in page
    assert "- add a CI check" in page
    assert "[abhirupghosh/neura#412](https://github.com/" in page
    assert "Commit `abc1234def` in abhirupghosh/neura" in page
    # No table syntax: the redactor's table pass must not see one.
    assert "|" not in page


# ---------------------------------------------------------------- effort fields (v3, project 035)


def _effort(**fields: Any) -> str:
    return json.dumps({"title": "Fix the ingest dedupe", **fields})


def test_effort_fields_round_trip() -> None:
    out = parse_digest(
        _effort(
            useful_work=True,
            useful_work_reason="Merged the fix",
            complexity="Medium",
            human_equiv_hours=6,
        )
    )
    digest = redact_digest(out)
    assert (digest.useful_work, digest.complexity, digest.human_equiv_hours) == (
        True,
        "medium",
        6.0,
    )
    assert digest.useful_work_reason == "Merged the fix"


def test_hours_are_clamped_to_the_complexity_ceiling() -> None:
    out = parse_digest(_effort(useful_work=True, complexity="small", human_equiv_hours=30))
    assert out.human_equiv_hours == 2.0


def test_no_useful_work_means_zero_hours() -> None:
    out = parse_digest(_effort(useful_work=False, complexity="large", human_equiv_hours=12))
    assert out.human_equiv_hours == 0.0


@pytest.mark.parametrize(
    "fields",
    [
        {"useful_work": True, "human_equiv_hours": 3},  # hours without a size
        {"useful_work": True, "complexity": "huge", "human_equiv_hours": 3},
        {"useful_work": True, "complexity": "small", "human_equiv_hours": -1},
        {"useful_work": True, "complexity": "small", "human_equiv_hours": "3"},
        {"useful_work": True, "complexity": "small", "human_equiv_hours": True},
    ],
)
def test_untrustworthy_hours_become_null(fields: dict[str, Any]) -> None:
    assert parse_digest(_effort(**fields)).human_equiv_hours is None


def test_v2_answers_without_effort_fields_still_parse() -> None:
    out = parse_digest(_effort())
    assert (out.useful_work, out.complexity, out.human_equiv_hours) == (None, None, None)
