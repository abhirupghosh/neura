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
        unit_index=0,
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
    assert (sd.PROMPT_VERSION, prompt_fingerprint()) == ("1", "a2d0e5ff8b4c4271")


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
