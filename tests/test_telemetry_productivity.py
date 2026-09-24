"""Unit tests for the productivity metric math (project 032).

Small hand-computed fixtures for every rule ported from the offline
``team-productivity-report`` script: prompt extraction and dedup, agent run /
human wait split, engaged blocks, concurrency, question pairing, the report's
percentile, and the per-person summary.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from neura.telemetry.productivity import (
    HourlyPrompt,
    HourlyQuestion,
    HourlySession,
    SessionInput,
    UserLine,
    compact_user_payload,
    compute_user_hourly,
    derive_question,
    derive_session,
    engaged_blocks,
    hour_of,
    is_agent_marked,
    length_bucket,
    pair_answers,
    pct,
    repo_label,
    summarize_person,
)

T0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC).timestamp()


def _claude(text: str, **extra) -> dict:
    return {"type": "user", "userType": "external", "message": {"content": text}, **extra}


def _minutes(*offsets: float) -> list[int]:
    return [int((T0 + o * 60) // 60) for o in offsets]


# ---------------------------------------------------------------- helpers


def test_pct_matches_report_index_rule():
    assert pct([1, 2, 3, 4], 0.5) == 3  # sorted[int(0.5 * 4)], the upper median
    assert pct([5, None, 1], 0.9) == 5
    assert pct([], 0.5) is None
    assert pct([None], 0.5) is None


def test_length_bucket_and_repo_label():
    assert length_bucket(19) == "a. <20 chars"
    assert length_bucket(20) == "b. 20-79"
    assert length_bucket(5000) == "g. 5k+"
    assert repo_label("neura", "/x/y") == "neura"
    assert repo_label(None, "/home/me/code/thing/") == "(no repo) thing"
    assert repo_label(None, None) == "(no repo) -"


def test_agent_marker_detection():
    assert is_agent_marked("...\n\U0001f916 Generated with [Claude Code](x)")
    assert is_agent_marked("Co-Authored-By: Claude Opus")
    assert not is_agent_marked("plain body")
    assert not is_agent_marked(None)


def test_compact_payload_drops_tool_results_and_keeps_classifier_fields():
    assert compact_user_payload({"message": {"content": [{"type": "tool_result"}]}}) is None
    compact = compact_user_payload(
        {
            "type": "event_msg",
            "payload": {
                "type": "user_message",
                "message": "hi <system-reminder>x</system-reminder>",
            },
        }
    )
    assert compact is not None
    assert compact["message"] == "hi"
    assert compact["payload"]["type"] == "user_message"


# ---------------------------------------------------------------- sessions


def test_agent_run_and_human_wait_split():
    s = SessionInput(id="s1", user_id="u", tool="claude", repo_name="neura")
    lines = [UserLine(T0, _claude("Fix the bug")), UserLine(T0 + 600, _claude("now test it"))]
    facts = derive_session(s, lines, _minutes(0, 0.5, 3, 10, 11, 13))
    assert facts.session_class == "interactive"
    first, second = facts.prompts
    # Last activity before the next prompt is minute 3 -> run ends at minute 4.
    assert first.agent_run_sec == 240 and first.human_wait_sec == 360
    assert second.agent_run_sec == 240 and second.human_wait_sec is None
    assert [p.prompt_index for p in facts.prompts] == [1, 2]
    assert facts.first_active_ts == T0 and facts.last_active_ts == T0 + 14 * 60


def test_agent_run_is_clamped_to_the_next_prompt():
    s = SessionInput(id="s1", user_id="u", tool="claude")
    # Next prompt at +90 s but activity only in minute 0: run ends at next prompt.
    lines = [UserLine(T0, _claude("one")), UserLine(T0 + 90, _claude("two"))]
    facts = derive_session(s, lines, _minutes(0))
    assert facts.prompts[0].agent_run_sec == 60
    assert facts.prompts[0].human_wait_sec == 30


def test_injected_and_tool_result_lines_are_not_prompts():
    s = SessionInput(id="s1", user_id="u", tool="claude")
    lines = [
        UserLine(T0, _claude("<system-reminder>only</system-reminder>")),
        UserLine(T0 + 1, {"message": {"content": [{"type": "tool_result", "content": "x"}]}}),
        UserLine(T0 + 2, _claude("Caveat: the messages below")),
        UserLine(T0 + 3, _claude("real prompt")),
        UserLine(T0 + 4, {"type": "user", "userType": "internal", "message": {"content": "hm"}}),
    ]
    facts = derive_session(s, lines, _minutes(0))
    assert [p.preview for p in facts.prompts] == ["real prompt"]


def test_duplicate_prompt_within_three_seconds_is_counted_once():
    s = SessionInput(id="s1", user_id="u", tool="claude")
    lines = [UserLine(T0, _claude("same")), UserLine(T0 + 1, _claude("same"))]
    assert len(derive_session(s, lines, _minutes(0)).prompts) == 1


def test_codex_response_item_duplicate_is_dropped():
    s = SessionInput(id="c1", user_id="u", tool="codex")
    event = {"type": "event_msg", "payload": {"type": "user_message", "message": "ship it"}}
    dup = {
        "type": "response_item",
        "payload": {"type": "message", "content": [{"type": "input_text", "text": "ship it"}]},
    }
    facts = derive_session(s, [UserLine(T0, event), UserLine(T0 + 0.2, dup)], _minutes(0))
    assert len(facts.prompts) == 1
    assert facts.prompts[0].kind == "human"


def test_slash_command_and_session_classes():
    s = SessionInput(id="s1", user_id="u", tool="claude")
    facts = derive_session(s, [UserLine(T0, _claude("/commit"))], _minutes(0))
    assert facts.prompts[0].kind == "slash"

    headless = SessionInput(id="h", user_id="u", tool="codex", originator="codex_exec")
    assert derive_session(headless, [], _minutes(0)).session_class == "headless_agent"

    sub = SessionInput(id="sub", user_id="u", tool="claude")
    lines = [UserLine(T0, _claude("do x", isSidechain=True))]
    assert derive_session(sub, lines, []).session_class == "claude_subagent_transcript"

    quiet = SessionInput(id="q", user_id="u", tool="claude")
    lines = [UserLine(T0, _claude("<task-notification>done</task-notification>"))]
    assert derive_session(quiet, lines, _minutes(0)).session_class == "interactive_no_prompt"


# ---------------------------------------------------------------- questions


def _ask_call(*labels: str) -> dict:
    return {
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_q",
                    "name": "AskUserQuestion",
                    "input": {
                        "questions": [
                            {"question": "Which way?", "options": [{"label": x} for x in labels]}
                        ]
                    },
                }
            ]
        }
    }


def test_pair_answers_takes_first_result_mentioning_the_call_id():
    candidates = [
        (T0 + 10, '{"id": "toolu_q", "name": "AskUserQuestion"}'),  # the call itself
        (T0 + 60, '{"type": "tool_result", "tool_use_id": "toolu_q", "content": "a"}'),
        (T0 + 90, '{"type": "tool_result", "tool_use_id": "toolu_q", "content": "b"}'),
    ]
    answers = pair_answers(["toolu_q", "toolu_missing"], candidates)
    assert answers["toolu_q"][0] == T0 + 60
    assert "toolu_missing" not in answers


def test_question_latency_and_first_option():
    answer_text = (
        '{"type": "tool_result", "tool_use_id": "toolu_q", "content": '
        '"User has answered your questions: \\"Which way?\\"=\\"Left\\""}'
    )
    q = derive_question(
        source_event_id="e1",
        ts=T0,
        tool_name="AskUserQuestion",
        tool_call_id="toolu_q",
        is_sidechain=False,
        call_payload=_ask_call("Left", "Right"),
        answer=(T0 + 150, answer_text),
    )
    assert q.answered and q.answer_latency_sec == 150
    assert q.options == 2 and q.questions == 1
    assert q.picked_first_option is True and q.custom_answer is False
    assert q.question_preview == "Which way?"
    assert not q.is_plan_approval and not q.rejected


def _answered(pairs: str) -> str:
    return (
        '{"type": "tool_result", "tool_use_id": "toolu_q", "content": '
        f'"User has answered your questions: {pairs}. You can now continue."}}'
    )


def test_first_option_is_judged_on_the_selected_answer_not_the_echoed_question():
    """Claude echoes the question; a first label inside it is not a pick."""
    q = derive_question(
        source_event_id="e4",
        ts=T0,
        tool_name="AskUserQuestion",
        tool_call_id="toolu_q",
        is_sidechain=False,
        call_payload=_ask_call("Left", "Right"),
        answer=(T0 + 5, _answered('\\"Go Left or Right?\\"=\\"Right\\"')),
    )
    assert q.picked_first_option is False
    assert q.answer_chars == len("Right")
    assert q.answer_preview == "Right"
    other = derive_question(
        source_event_id="e5",
        ts=T0,
        tool_name="AskUserQuestion",
        tool_call_id="toolu_q",
        is_sidechain=False,
        call_payload=_ask_call("Left", "Right"),
        answer=(T0 + 5, _answered('\\"Left or Right?\\"=\\"Other: go up\\"')),
    )
    assert other.picked_first_option is False and other.custom_answer is True
    left = derive_question(
        source_event_id="e6",
        ts=T0,
        tool_name="AskUserQuestion",
        tool_call_id="toolu_q",
        is_sidechain=False,
        call_payload=_ask_call("Left", "Right"),
        answer=(T0 + 5, _answered('\\"Which way?\\"=\\"Left\\"')),
    )
    assert left.picked_first_option is True and left.answer_chars == 4


def test_unanswered_rejected_and_plan_approval():
    q = derive_question(
        source_event_id="e2",
        ts=T0,
        tool_name="ExitPlanMode",
        tool_call_id="c",
        is_sidechain=True,
        call_payload={"plan": "do it"},
        answer=(T0 + 5, '{"type": "tool_result", "content": "The user doesn\'t want to proceed"}'),
    )
    assert q.is_plan_approval and q.in_subagent and q.rejected
    unanswered = derive_question(
        source_event_id="e3",
        ts=T0,
        tool_name="request_user_input",
        tool_call_id=None,
        is_sidechain=None,
        call_payload={},
        answer=None,
    )
    assert not unanswered.answered and unanswered.answer_latency_sec is None


# ---------------------------------------------------------------- hourly


def test_engaged_blocks_merge_gaps_up_to_fifteen_minutes():
    assert engaged_blocks([T0, T0 + 600, T0 + 2400]) == [(T0, T0 + 600), (T0 + 2400, T0 + 2400)]
    assert engaged_blocks([]) == []


def _prompt(sid: str, offset_min: float, index: int = 1, **kw) -> HourlyPrompt:
    base = dict(kind="human", chars=10, words=2, agent_run_sec=120.0, human_wait_sec=60.0)
    base.update(kw)
    return HourlyPrompt(session_id=sid, ts=T0 + offset_min * 60, prompt_index=index, **base)


def test_hourly_engaged_minutes_span_hours():
    # Block 10:50-10:55 (+5 tail) -> 10 minutes in hour 10, 0 in hour 11.
    prompts = [_prompt("s", 50), _prompt("s", 55, 2)]
    h = compute_user_hourly([], prompts, [])
    assert h[hour_of(T0)]["engaged_minutes"] == 10
    # A block that crosses the hour boundary splits across both hours.
    h = compute_user_hourly([], [_prompt("s", 58)], [])
    assert h[hour_of(T0)]["engaged_minutes"] == 2
    assert h[hour_of(T0 + 3600)]["engaged_minutes"] == 3


def test_hourly_concurrency_and_agent_minutes():
    sessions = [
        HourlySession("a", "interactive", _minutes(0, 1, 2)),
        HourlySession("b", "interactive", _minutes(1, 2)),
        HourlySession("c", "headless_agent", _minutes(5)),
        HourlySession("d", "subagent_session", _minutes(70)),
        HourlySession("e", "interactive_no_prompt", _minutes(3)),
    ]
    h = compute_user_hourly(sessions, [], [])
    ten = h[hour_of(T0)]
    assert ten["agent_minutes_steered"] == 5
    assert ten["agent_minutes_background"] == 2
    assert ten["peak_concurrent_steered"] == 2
    assert ten["parallel_minutes_2plus"] == 2
    assert ten["headless_runs"] == 1
    assert h[hour_of(T0 + 3600)]["subagent_runs"] == 1


def test_hourly_prompt_and_question_metrics():
    prompts = [
        _prompt("a", 0, 1),
        _prompt("a", 5, 2, kind="slash", human_wait_sec=None),
        _prompt("b", 6, 3),
    ]
    questions = [HourlyQuestion(T0, True, 90.0), HourlyQuestion(T0 + 60, False, None)]
    ten = compute_user_hourly([], prompts, questions)[hour_of(T0)]
    assert ten["human_prompts"] == 3 and ten["slash_commands"] == 1
    assert ten["prompt_chars"] == 30 and ten["prompt_words"] == 6
    assert ten["distinct_sessions_steered"] == 2
    assert ten["sessions_started_steered"] == 1  # only prompt_index == 1 starts a session
    assert ten["agent_run_minutes_after_prompts"] == pytest.approx(6.0)
    assert ten["human_wait_minutes"] == pytest.approx(2.0)
    assert ten["agent_questions_asked"] == 2 and ten["agent_questions_answered"] == 1
    assert ten["question_answer_minutes"] == pytest.approx(1.5)


# ---------------------------------------------------------------- summary


def test_summarize_person_headline_metrics():
    at = datetime.fromtimestamp(T0, UTC)
    prompts = [
        {"occurred_at": at, "session_id": "a", "kind": "human", "chars": 600, "words": 100,
         "agent_run_sec": 60.0, "human_wait_sec": 120.0},
        {"occurred_at": at + timedelta(minutes=5), "session_id": "a", "kind": "slash",
         "chars": 7, "words": 1, "agent_run_sec": 180.0, "human_wait_sec": None},
        {"occurred_at": at + timedelta(days=1), "session_id": "b", "kind": "human",
         "chars": 50, "words": 9, "agent_run_sec": 30.0, "human_wait_sec": 30.0},
    ]  # fmt: skip
    sessions = [{"session_class": c} for c in ("interactive", "interactive", "headless_agent")]
    questions = [
        {"session_class": "interactive", "is_plan_approval": False, "answered": True,
         "answer_latency_sec": 120.0, "picked_first_option": True},
        {"session_class": "interactive", "is_plan_approval": True, "answered": True,
         "answer_latency_sec": 10.0, "picked_first_option": False},
    ]  # fmt: skip
    prs = [
        {"created_at": at, "merged_at": at + timedelta(hours=3), "additions": 10,
         "deletions": 4, "comments": 2, "review_threads": 1, "reviews": 1,
         "body": "Generated with Claude Code"},
        {"created_at": at, "merged_at": None, "additions": 1, "deletions": 1, "comments": 0,
         "review_threads": 0, "reviews": 0, "body": ""},
    ]  # fmt: skip
    m = summarize_person(
        prompts=prompts,
        sessions=sessions,
        questions=questions,
        engaged_minutes=120,
        agent_minutes=360,
        prs=prs,
        issues_opened=1,
        prs_reviewed_for_others=4,
        local_date=lambda d: d.date(),
    )
    assert m["active_days"] == 2 and m["human_prompts"] == 3
    assert m["slash_commands"] == 1
    assert m["prompt_chars_median"] == 50
    assert m["prompts_over_500_chars_pct"] == pytest.approx(33.3)
    assert m["steered_sessions"] == 2 and m["prompts_per_session_median"] == 2
    assert m["headless_agent_runs"] == 1
    assert m["agent_run_per_prompt_median_min"] == 1.0
    assert m["human_wait_median_min"] == 2.0
    assert m["engaged_hours"] == 2.0 and m["agent_hours_per_engaged_hour"] == 3.0
    assert m["agent_questions_asked"] == 1 and m["plan_approvals"] == 1
    assert m["question_answer_latency_median_min"] == 2.0
    assert m["picked_first_option_pct"] == 100
    assert m["prs_opened"] == 2 and m["prs_merged"] == 1
    assert m["median_hours_to_merge"] == 3.0 and m["merged_lines_changed"] == 14
    assert m["agent_marked_prs_pct"] == 50
    assert m["prompts_per_merged_pr"] == 3.0 and m["merged_prs_per_engaged_hour"] == 0.5


def test_summarize_person_without_github_or_prompts_is_null_safe():
    m = summarize_person(
        prompts=[],
        sessions=[],
        questions=[],
        engaged_minutes=0,
        agent_minutes=0,
        prs=[],
        issues_opened=None,
        prs_reviewed_for_others=None,
        local_date=lambda d: d.date(),
    )
    assert m["human_prompts"] == 0 and m["prompts_per_active_day"] is None
    assert m["prs_opened"] is None and m["issues_opened"] is None
    assert m["agent_hours_per_engaged_hour"] is None
