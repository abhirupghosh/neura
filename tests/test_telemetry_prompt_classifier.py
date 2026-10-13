from __future__ import annotations

import pytest

from neura.telemetry.prompt_classifier import classify_message, classify_session, extract_user_text


def _claude(text: str, **extra):
    return {
        "type": "user",
        "userType": "external",
        "message": {"role": "user", "content": text},
        **extra,
    }


@pytest.mark.parametrize(
    ("text", "extra", "expected"),
    [
        ("fix the login bug", {}, "human"),
        ("/compact", {}, "slash"),
        ("<command-name>/review</command-name>", {}, "slash"),
        ("Another Claude session sent a message:\n<teammate-message>hi", {}, "injected"),
        ("<task-notification>\n<task-id>x</task-id>", {}, "injected"),
        ("This session is being continued from a previous conversation", {}, "injected"),
        ("Stop hook feedback:\n[You are deciding", {}, "injected"),
        ("do the thing", {"agentId": "a1"}, "subagent"),
        ("do the thing", {"isSidechain": True}, "subagent"),
        ("do the thing", {"isMeta": True}, "injected"),
        ("do the thing", {"userType": ""}, "injected"),
        ("", {}, "empty"),
    ],
)
def test_claude_messages(text, extra, expected):
    payload = _claude(text, **extra)
    got_text, _ = extract_user_text(payload)
    assert classify_message(tool="claude", text=got_text, payload=payload) == expected


def test_system_reminder_is_stripped_before_classifying():
    payload = {
        "type": "user",
        "userType": "external",
        "message": {
            "content": [
                {"type": "text", "text": "<system-reminder>skills...</system-reminder>"},
                {"type": "text", "text": "ship it"},
            ]
        },
    }
    text, is_tool_result = extract_user_text(payload)
    assert (text, is_tool_result) == ("ship it", False)
    assert classify_message(tool="claude", text=text, payload=payload) == "human"


def test_reminder_only_line_stays_injected():
    payload = {
        "type": "user",
        "userType": "external",
        "message": {"content": "<system-reminder>x</system-reminder>"},
    }
    text, _ = extract_user_text(payload)
    assert classify_message(tool="claude", text=text, payload=payload) == "injected"


def test_tool_result_detected():
    payload = {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}}
    assert extract_user_text(payload) == ("", True)


def test_codex_duplicate_and_human():
    event = {"type": "event_msg", "payload": {"type": "user_message", "message": "yes."}}
    item = {
        "type": "response_item",
        "payload": {"role": "user", "content": [{"type": "input_text", "text": "yes."}]},
    }
    assert classify_message(tool="codex", text="yes.", payload=event) == "human"
    assert classify_message(tool="codex", text="yes.", payload=item) == "dup"


def test_grok_requires_user_query():
    assert (
        classify_message(tool="grok", text="<user_query>\nmerged\n</user_query>", payload={})
        == "human"
    )
    assert (
        classify_message(tool="grok", text="Adversarially verify this finding", payload={})
        == "injected"
    )


@pytest.mark.parametrize(
    ("tool", "kind", "originator", "messages", "expected"),
    [
        ("codex", "spawned_subagent", None, [], "subagent_session"),
        ("codex", "human_root", "codex_exec", [], "headless_agent"),
        ("codex", "human_root", "Claude Code", [], "headless_agent"),
        ("grok", "human_root", None, [("<system-reminder>skills", {})], "grok_agent"),
        ("grok", "human_root", None, [("<user_query>hi</user_query>", {})], "interactive"),
        (
            "claude",
            "human_root",
            None,
            [("review this", {"agentId": "a1"})],
            "claude_subagent_transcript",
        ),
        (
            "codex",
            "human_root",
            "codex-tui",
            [("The following is the Codex agent history ...", {})],
            "guardian_review",
        ),
        # Ingest now stores a guardian review as spawned (Codex starts it);
        # its productivity class does not change with it.
        (
            "codex",
            "spawned_subagent",
            "Codex Desktop",
            [("The following is the Codex agent history ...", {})],
            "guardian_review",
        ),
        ("claude", "human_root", None, [("hello", {})], "interactive"),
    ],
)
def test_session_classes(tool, kind, originator, messages, expected):
    assert (
        classify_session(tool=tool, kind=kind, originator=originator, messages=messages) == expected
    )
