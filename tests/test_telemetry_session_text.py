"""Unit tests for :mod:`neura.telemetry.session_text` (L1 extraction, S1).

Payloads mirror the raw JSONL lines the code-telemetry daemon uploads (event
``type`` as its parser assigns it): Claude Code transcripts, Codex rollouts
(``response_item`` + ``event_msg`` duplicates) and Grok ``chat_history``.
"""

from __future__ import annotations

import importlib.util
import time
from pathlib import Path
from typing import Any

import pytest

from neura.telemetry.redaction import REDACTION_VERSION
from neura.telemetry.session_text import (
    EXTRACTION_VERSION,
    MAX_UNIT_CHARS,
    RULE_VERSION,
    SPEAKERS,
    TEXT_EVENT_FILTER_SQL,
    TEXT_EVENT_TYPES,
    SessionContext,
    extract_units,
    extraction_fingerprint,
    is_harness_text,
    project_event,
    session_context,
    slash_command_text,
    split_text,
)

CLAUDE = SessionContext(tool="claude")
CLAUDE_CHILD = SessionContext(tool="claude", is_child=True)
CODEX = SessionContext(tool="codex")
CODEX_CHILD = SessionContext(tool="codex", is_child=True)
CODEX_EXEC = SessionContext(tool="codex", automated=True)
GROK = SessionContext(tool="grok")
GROK_CHILD = SessionContext(tool="grok", is_child=True)
GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
WORKFLOW_BRIEF = (
    "[Workflow harness — user request] The harness relays the user request.\n"
    "  build the search API\n"
    "[Workflow harness — computed task] You are a reviewer. Check the diff."
)


# ---------------------------------------------------------------- payload builders


def claude_user(content: Any, **extra: Any) -> dict:
    return {
        "type": "user",
        "userType": "external",
        "uuid": "00000000-0000-0000-0000-0000000000a1",
        "sessionId": "4760be90-3eb2-4f49-8264-0e1e5082e208",
        "gitBranch": "feat/x",
        "message": {"role": "user", "content": content},
        **extra,
    }


def claude_assistant(*blocks: dict, **extra: Any) -> dict:
    return {
        "type": "assistant",
        "uuid": "00000000-0000-0000-0000-0000000000a2",
        "message": {"model": "claude-opus-4-7", "content": list(blocks)},
        **extra,
    }


def claude_queued(
    prompt: Any, *, origin: dict | None = None, mode: str = "prompt", **extra: Any
) -> dict:
    """A prompt typed while a turn ran: Claude Code writes only this attachment line."""
    attachment: dict[str, Any] = {
        "type": "queued_command",
        "prompt": prompt,
        "source_uuid": "8c7c43cc-6497-4472-b438-c53aa75aa952",
        "commandMode": mode,
        "timestamp": "2026-09-19T15:52:53.751Z",
    }
    if origin is not None:
        attachment["origin"] = origin
    return {
        "parentUuid": "ada0034e-6349-411c-80c5-6a7aa27ba135",
        "isSidechain": False,
        "attachment": attachment,
        "type": "attachment",
        "uuid": "f13c82f1-843f-444a-ac21-34e0b89f4a80",
        "timestamp": "2026-09-19T15:52:53.751Z",
        "rendered": [
            {
                "content": "<system-reminder>\nThe user sent a new message while you were "
                f"working:\n{prompt}\n</system-reminder>"
            }
        ],
        "sessionId": "1114945d-3eee-4624-9a55-6f7f41e124f4",
        "userType": "external",
        "entrypoint": "cli",
        "gitBranch": "HEAD",
        **extra,
    }


HUMAN = {"kind": "human"}


def codex_line(kind: str, inner: dict) -> dict:
    return {"timestamp": "2026-10-02T10:15:33.443Z", "type": kind, "payload": inner}


def codex_message(role: str, *texts: str, block: str = "input_text") -> dict:
    return codex_line(
        "response_item",
        {
            "type": "message",
            "id": "msg_01a0fc1c-af42-7313-94d6-a32cbebd701c",
            "role": role,
            "content": [{"type": block, "text": t} for t in texts],
        },
    )


# ---------------------------------------------------------------- Claude


class TestClaude:
    def test_human_prompt(self) -> None:
        payload = claude_user("Fix the flaky alembic test please")
        assert extract_units("user_message", payload, CLAUDE) == [
            ("human", "Fix the flaky alembic test please")
        ]

    def test_system_reminder_is_stripped_from_prompt(self) -> None:
        payload = claude_user(
            [
                {"type": "text", "text": "<system-reminder>ctx</system-reminder>"},
                {"type": "text", "text": "Why does the build fail?"},
            ]
        )
        assert extract_units("user_message", payload, CLAUDE) == [
            ("human", "Why does the build fail?")
        ]

    def test_tool_result_and_tool_use_result_dropped(self) -> None:
        payload = claude_user(
            [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok " * 100}],
            toolUseResult={"stdout": "huge duplicate of the result"},
        )
        assert extract_units("user_message", payload, CLAUDE) == []

    @pytest.mark.parametrize(
        "text",
        [
            "<local-command-stdout>done</local-command-stdout>",
            "<task-notification>agent finished</task-notification>",
            "Caveat: The messages below were generated by the user while running local commands",
            "Another Claude session sent a message: hi",
            "[Request interrupted by user]",
            "Base directory for this skill: /x",
        ],
    )
    def test_injected_context_dropped(self, text: str) -> None:
        assert extract_units("user_message", claude_user(text), CLAUDE) == []

    def test_meta_line_dropped(self) -> None:
        assert extract_units("user_message", claude_user("x", isMeta=True), CLAUDE) == []

    def test_queued_human_prompt_is_kept(self) -> None:
        """Review round 3: a prompt typed mid-turn exists only as an attachment."""
        payload = claude_queued("base your branch off of staging please", origin=HUMAN)
        assert extract_units("attachment", payload, CLAUDE) == [
            ("human", "base your branch off of staging please")
        ]

    def test_queued_prompt_blocks_are_joined(self) -> None:
        payload = claude_queued(
            [{"type": "text", "text": "first"}, {"type": "image"}, {"type": "text", "text": "two"}],
            origin=HUMAN,
        )
        assert extract_units("attachment", payload, CLAUDE) == [("human", "first\n\ntwo")]

    def test_queued_slash_command(self) -> None:
        text = "<command-name>/review</command-name><command-args>the diff</command-args>"
        payload = claude_queued(text, origin=HUMAN)
        assert extract_units("attachment", payload, CLAUDE) == [("human", "/review the diff")]

    def test_queued_prompt_is_redacted(self) -> None:
        units = project_event("attachment", claude_queued(f"push with {GHP}", origin=HUMAN), CLAUDE)
        assert [(u.speaker, u.text, u.redaction_hits) for u in units] == [
            ("human", "push with [REDACTED:github_token]", 1)
        ]

    @pytest.mark.parametrize(
        "payload",
        [
            claude_queued("<task-notification>done</task-notification>", mode="task-notification"),
            claude_queued(
                "<task-notification>done</task-notification>",
                mode="task-notification",
                origin={"kind": "task-notification", "producer": "session-task"},
            ),
            claude_queued("hello from a peer", origin={"kind": "peer"}),
            claude_queued("no origin recorded"),
            claude_queued("<system-reminder>ctx</system-reminder>", origin=HUMAN),
            claude_queued("   ", origin=HUMAN),
            {"type": "attachment", "attachment": {"type": "hook_success", "stdout": "ok"}},
        ],
    )
    def test_other_attachments_dropped(self, payload: dict) -> None:
        assert extract_units("attachment", payload, CLAUDE) == []

    def test_queued_prompt_in_a_child_session_dropped(self) -> None:
        payload = claude_queued("keep going", origin=HUMAN)
        assert extract_units("attachment", payload, CLAUDE_CHILD) == []

    def test_non_external_user_type_dropped(self) -> None:
        payload = claude_user("hook output")
        payload["userType"] = "internal"
        assert extract_units("user_message", payload, CLAUDE) == []

    def test_slash_command_with_args_kept_as_text(self) -> None:
        payload = claude_user(
            "<command-name>/review</command-name>\n<command-message>review</command-message>\n"
            "<command-args>check auth in PR 374</command-args>"
        )
        assert extract_units("user_message", payload, CLAUDE) == [
            ("human", "/review check auth in PR 374")
        ]

    def test_bare_slash_command_dropped(self) -> None:
        payload = claude_user("<command-name>/clear</command-name><command-args></command-args>")
        assert extract_units("user_message", payload, CLAUDE) == []

    def test_compact_summary_is_compaction(self) -> None:
        payload = claude_user(
            "This session is being continued from a previous conversation. Summary: did X",
            isCompactSummary=True,
        )
        assert extract_units("user_message", payload, CLAUDE) == [
            (
                "compaction",
                "This session is being continued from a previous conversation. Summary: did X",
            )
        ]

    def test_assistant_text_and_readable_thinking(self) -> None:
        payload = claude_assistant(
            {
                "type": "thinking",
                "thinking": "The root cause is the epoch start.",
                "signature": "s",
            },
            {"type": "text", "text": "Fixed because started_at was epoch."},
            {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "ls"}},
        )
        assert extract_units("assistant_message", payload, CLAUDE) == [
            ("reasoning", "The root cause is the epoch start."),
            ("assistant", "Fixed because started_at was epoch."),
        ]

    def test_encrypted_thinking_and_tool_only_dropped(self) -> None:
        payload = claude_assistant(
            {"type": "thinking", "thinking": "", "signature": "CAQS2AgKEAgSGAI4"},
            {"type": "redacted_thinking", "data": "abc"},
            {"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {}},
        )
        assert extract_units("assistant_message", payload, CLAUDE) == []

    def test_api_error_and_synthetic_dropped(self) -> None:
        err = claude_assistant({"type": "text", "text": "API Error: 529"}, isApiErrorMessage=True)
        synthetic = claude_assistant({"type": "text", "text": "No response requested."})
        synthetic["message"]["model"] = "<synthetic>"
        assert extract_units("assistant_message", err, CLAUDE) == []
        assert extract_units("assistant_message", synthetic, CLAUDE) == []

    def test_sidechain_echo_in_parent_dropped(self) -> None:
        payload = claude_assistant({"type": "text", "text": "subagent says"}, isSidechain=True)
        assert extract_units("assistant_message", payload, CLAUDE) == []

    def test_subagent_brief_is_parent_agent(self) -> None:
        payload = claude_user(
            "You are a code reviewer. Review PR 12 for auth bugs.",
            isSidechain=True,
            agentId="a1b2c3",
        )
        assert extract_units("user_message", payload, CLAUDE_CHILD) == [
            ("parent_agent", "You are a code reviewer. Review PR 12 for auth bugs.")
        ]

    @pytest.mark.parametrize("ctx", [CLAUDE_CHILD, CLAUDE], ids=["child", "root"])
    def test_workflow_harness_brief_is_parent_agent(self, ctx: SessionContext) -> None:
        payload = {
            "type": "user",
            "message": {"role": "user", "content": WORKFLOW_BRIEF},
        }
        units = project_event("user_message", payload, ctx)
        assert [(u.speaker, u.text) for u in units] == [("parent_agent", WORKFLOW_BRIEF)]

    def test_teammate_brief_unwrapped(self) -> None:
        payload = claude_user(
            '<teammate-message teammate_id="team-lead" summary="Build v13">\n'
            "Build procedures-v13 with amount grounding.\n</teammate-message>",
            isSidechain=True,
        )
        assert extract_units("user_message", payload, CLAUDE_CHILD) == [
            ("parent_agent", "Build procedures-v13 with amount grounding.")
        ]

    def test_subagent_assistant_text_kept_in_child(self) -> None:
        payload = claude_assistant({"type": "text", "text": "Baseline is green."}, isSidechain=True)
        assert extract_units("assistant_message", payload, CLAUDE_CHILD) == [
            ("assistant", "Baseline is green.")
        ]

    def test_child_injected_reminder_still_dropped(self) -> None:
        payload = claude_user("<system-reminder>env</system-reminder>", isSidechain=True)
        assert extract_units("user_message", payload, CLAUDE_CHILD) == []

    def test_other_event_types_ignored(self) -> None:
        assert extract_units("system_message", {"type": "system", "content": "x"}, CLAUDE) == []
        assert extract_units("hook_event", {"type": "attachment"}, CLAUDE) == []


class TestClaudeQueuedPrompt:
    """Review round 3: prompts typed while Claude is busy exist only as attachments."""

    def test_human_queued_prompt_is_human(self) -> None:
        payload = claude_queued("use subagents", origin={"kind": "human"})
        assert extract_units("attachment", payload, CLAUDE) == [("human", "use subagents")]

    def test_block_list_prompt_without_origin(self) -> None:
        """Older Claude Code writes the prompt as blocks and no origin."""
        payload = claude_queued(
            [{"type": "text", "text": "use opus for all subagents from here on please"}]
        )
        assert extract_units("attachment", payload, CLAUDE) == [
            ("human", "use opus for all subagents from here on please")
        ]

    def test_queued_prompt_is_redacted(self) -> None:
        payload = claude_queued(f"rotate it, the new one is {GHP}", origin={"kind": "human"})
        (unit,) = project_event("attachment", payload, CLAUDE)
        assert unit.speaker == "human" and GHP not in unit.text and unit.redaction_hits == 1

    @pytest.mark.parametrize(
        "payload",
        [
            claude_queued(
                '<agent-message from="evidence-877">\nPR #877 preview env is gone',
                origin={"kind": "peer"},
            ),
            claude_queued(
                "<task-notification>agent finished</task-notification>",
                origin={"kind": "task-notification"},
                mode="task-notification",
            ),
            claude_queued('<agent-message from="x">hi</agent-message>'),
            claude_queued("<system-reminder>env</system-reminder>", origin={"kind": "human"}),
            claude_queued("ls -la", origin={"kind": "human"}, mode="bash"),
            claude_queued("   ", origin={"kind": "human"}),
            {"type": "attachment", "attachment": {"type": "hook_success", "content": "ok"}},
        ],
    )
    def test_non_human_attachments_dropped(self, payload: dict) -> None:
        assert extract_units("attachment", payload, CLAUDE) == []

    def test_sidechain_echo_dropped_in_parent(self) -> None:
        payload = claude_queued("use subagents", origin={"kind": "human"}, isSidechain=True)
        assert extract_units("attachment", payload, CLAUDE) == []

    def test_bare_slash_command_dropped(self) -> None:
        envelope = "<command-name>/clear</command-name><command-args></command-args>"
        payload = claude_queued(envelope, origin={"kind": "human"})
        assert extract_units("attachment", payload, CLAUDE) == []

    def test_attachment_lines_reach_the_projection(self) -> None:
        assert "attachment" in TEXT_EVENT_TYPES
        assert "queued_command" in TEXT_EVENT_FILTER_SQL


# ---------------------------------------------------------------- Codex


class TestCodex:
    def test_user_prompt_from_response_item(self) -> None:
        payload = codex_message("user", "can you check the alembic heads?")
        assert extract_units("user_message", payload, CODEX) == [
            ("human", "can you check the alembic heads?")
        ]

    def test_event_msg_duplicates_dropped(self) -> None:
        user = codex_line("event_msg", {"type": "user_message", "message": "same prompt"})
        agent = codex_line("event_msg", {"type": "agent_message", "message": "same answer"})
        done = codex_line(
            "event_msg",
            {"type": "item_completed", "item": {"type": "AgentMessage", "content": []}},
        )
        assert extract_units("user_message", user, CODEX) == []
        assert extract_units("assistant_message", agent, CODEX) == []
        assert extract_units("event_msg", done, CODEX) == []

    def test_compacted_replacement_history_dropped(self) -> None:
        payload = codex_line(
            "compacted",
            {"message": "", "replacement_history": [{"type": "message", "role": "user"}]},
        )
        assert extract_units("raw_event", payload, CODEX) == []

    @pytest.mark.parametrize(
        "text",
        [
            "# AGENTS.md instructions for /home/x\n\n<INSTRUCTIONS>...",
            "<environment_context>\n  <cwd>/x</cwd>",
            "<recommended_plugins>\nHere is",
            '<external_codex_apps_open_page>{"page_id":null}</external_codex_apps_open_page>',
            "<user_instructions>be terse</user_instructions>",
            "The following is the Codex agent history whose request action you are assessing.",
        ],
    )
    def test_injected_user_messages_dropped(self, text: str) -> None:
        payload = codex_message("user", text)
        assert extract_units("user_message", payload, CODEX) == []
        assert extract_units("user_message", payload, CODEX_EXEC) == []

    def test_developer_messages_dropped(self) -> None:
        payload = codex_message("developer", "<permissions instructions>x")
        assert extract_units("response_item", payload, CODEX) == []

    def test_assistant_output_text(self) -> None:
        payload = codex_message("assistant", "Inventory first, then the flow.", block="output_text")
        assert extract_units("assistant_message", payload, CODEX) == [
            ("assistant", "Inventory first, then the flow.")
        ]

    def test_readable_reasoning_summary_kept_encrypted_skipped(self) -> None:
        readable = codex_line(
            "response_item",
            {
                "type": "reasoning",
                "summary": [{"type": "summary_text", "text": "**Checking migrations**"}],
                "encrypted_content": "gAAAAABqv4Rj1sYC7rd2",
            },
        )
        encrypted = codex_line(
            "response_item",
            {"type": "reasoning", "summary": [], "encrypted_content": "gAAAAABqv4Rj1sYC7rd2"},
        )
        assert extract_units("reasoning", readable, CODEX) == [
            ("reasoning", "**Checking migrations**")
        ]
        assert extract_units("reasoning", encrypted, CODEX) == []

    def test_tool_calls_and_outputs_dropped(self) -> None:
        call = codex_line(
            "response_item",
            {"type": "function_call", "name": "exec_command", "arguments": "{}"},
        )
        out = codex_line(
            "response_item",
            {"type": "function_call_output", "call_id": "c", "output": "secret stuff"},
        )
        agent_msg = codex_line(
            "response_item",
            {
                "type": "agent_message",
                "content": [{"type": "encrypted_content", "encrypted_content": "gAAA"}],
            },
        )
        assert extract_units("tool_call", call, CODEX) == []
        assert extract_units("tool_result", out, CODEX) == []
        assert extract_units("response_item", agent_msg, CODEX) == []

    def test_exec_prompt_is_parent_agent(self) -> None:
        payload = codex_message("user", "You are an adversarial reviewer. Review the diff.")
        assert extract_units("user_message", payload, CODEX_EXEC) == [
            ("parent_agent", "You are an adversarial reviewer. Review the diff.")
        ]

    def test_child_prompt_is_parent_agent(self) -> None:
        payload = codex_message("user", "Review the code changes against origin/main.")
        assert extract_units("user_message", payload, CODEX_CHILD) == [
            ("parent_agent", "Review the code changes against origin/main.")
        ]

    @pytest.mark.parametrize("ctx", [CODEX_CHILD, CODEX], ids=["child", "root"])
    def test_workflow_harness_brief_is_parent_agent(self, ctx: SessionContext) -> None:
        assert extract_units("user_message", codex_message("user", WORKFLOW_BRIEF), ctx) == [
            ("parent_agent", WORKFLOW_BRIEF)
        ]

    def test_delegation_envelope_in_root_is_parent_agent(self) -> None:
        text = "<codex_delegation><source_thread_id>abc</source_thread_id><input>do X</input>"
        assert extract_units("user_message", codex_message("user", text), CODEX) == [
            ("parent_agent", text)
        ]


# ---------------------------------------------------------------- Grok


class TestGrok:
    def test_user_query_extracted(self) -> None:
        payload = {
            "type": "user",
            "content": [
                {
                    "type": "text",
                    "text": "<user_query>\nrepobox PR -- how much of Phase B is left?\n"
                    "</user_query>",
                }
            ],
        }
        assert extract_units("user_message", payload, GROK) == [
            ("human", "repobox PR -- how much of Phase B is left?")
        ]

    def test_user_info_envelope_and_reminders_dropped(self) -> None:
        info = {
            "type": "user",
            "synthetic_reason": "compaction_meta",
            "content": [{"type": "text", "text": "<user_info>\nOS Version: linux\n</user_info>"}],
        }
        reminder = {
            "type": "user",
            "synthetic_reason": "system_reminder",
            "content": [{"type": "text", "text": "<system-reminder>skills</system-reminder>"}],
        }
        no_query = {"type": "user", "content": "plain text without the marker"}
        assert extract_units("user_message", info, GROK) == []
        assert extract_units("user_message", reminder, GROK) == []
        assert extract_units("user_message", no_query, GROK) == []

    def test_compaction_summary(self) -> None:
        payload = {
            "type": "user",
            "synthetic_reason": "compaction_meta",
            "content": [
                {"type": "text", "text": "This session is being continued from a previous one."}
            ],
        }
        assert extract_units("user_message", payload, GROK) == [
            ("compaction", "This session is being continued from a previous one.")
        ]

    def test_assistant_and_reasoning(self) -> None:
        assistant = {
            "type": "assistant",
            "content": "Phase B product work is done.",
            "tool_calls": [{"name": "todo_write", "arguments": "{}"}],
        }
        reasoning = {
            "type": "reasoning",
            "summary": [{"type": "summary_text", "text": "User wants to continue."}],
            "encrypted_content": "cmvTtrAB",
        }
        acp = {"method": "session/update", "params": {"update": {"content": "dup"}}}
        assert extract_units("assistant_message", assistant, GROK) == [
            ("assistant", "Phase B product work is done.")
        ]
        assert extract_units("raw_event", reasoning, GROK) == [
            ("reasoning", "User wants to continue.")
        ]
        assert extract_units("raw_event", acp, GROK) == []
        assert extract_units("tool_result", {"type": "tool_result", "content": "x"}, GROK) == []

    def test_child_brief(self) -> None:
        payload = {"type": "user", "content": "Explore the repo for auth code."}
        assert extract_units("user_message", payload, GROK_CHILD) == [
            ("parent_agent", "Explore the repo for auth code.")
        ]


# ---------------------------------------------------------------- context / helpers


class TestContext:
    def test_claude_subagent_with_human_root_kind_is_child(self) -> None:
        ctx = session_context(
            tool="claude", kind="human_root", parent_external_id="abc", originator=None
        )
        assert ctx.is_child and ctx.agent_driven

    def test_tail_context_keeps_forks_and_uuid_claude_sessions_human(self) -> None:
        """The unprojected tail must use the projection's parent rule.

        A raw parent id marks a Codex fork and a UUID-named Claude session
        as a child, so speaker=human would drop prompts L1 stores as human.
        """
        from neura.db.repositories.telemetry_session_text_repo import tail_speaker_context

        claude_uuid = "11111111-1111-4111-8111-111111111111"
        codex_prompt = codex_message("user", "keep going")
        claude_prompt = claude_user("keep going")
        cases = (
            (
                {
                    "tool": "codex",
                    "external_session_id": "rollout-1",
                    "kind": "human_root",
                    "parent_external_id": "rollout-0",
                },
                codex_prompt,
            ),
            (
                {
                    "tool": "claude",
                    "external_session_id": claude_uuid,
                    "kind": "human_root",
                    "parent_external_id": "22222222-2222-4222-8222-222222222222",
                },
                claude_prompt,
            ),
        )
        for row, prompt in cases:
            ctx = tail_speaker_context(row)
            assert not ctx.is_child
            assert extract_units("user_message", prompt, ctx) == [("human", "keep going")]

        child = tail_speaker_context(
            {
                "tool": "claude",
                "external_session_id": "agent-brief",
                "kind": "human_root",
                "parent_external_id": "parent-session",
            }
        )
        assert child.is_child
        assert extract_units("user_message", claude_prompt, child) == [
            ("parent_agent", "keep going")
        ]

    def test_kinds(self) -> None:
        assert session_context(
            tool="codex", kind="spawned_subagent", parent_external_id=None, originator=None
        ).is_child
        assert not session_context(
            tool="codex", kind="human_root", parent_external_id=None, originator="Codex Desktop"
        ).agent_driven
        assert session_context(
            tool="codex", kind="human_root", parent_external_id=None, originator="codex_exec"
        ).automated

    def test_unknown_tool_yields_nothing(self) -> None:
        ctx = SessionContext(tool="cursor")
        assert extract_units("user_message", {"content": "hi"}, ctx) == []

    def test_harness_text(self) -> None:
        assert is_harness_text("<system-reminder>x")
        assert is_harness_text("You are Grok 4.6 released by xAI")
        assert not is_harness_text("You are a code reviewer")
        assert not is_harness_text("Fix the bug")

    def test_slash_command_text(self) -> None:
        assert slash_command_text("plain") == "plain"
        assert slash_command_text("<command-name>/x</command-name>") is None
        assert (
            slash_command_text("<command-name>/x</command-name><command-args>y</command-args>")
            == "/x y"
        )

    def test_slash_command_text_unclosed_name_is_linear(self) -> None:
        text = "<command-name>" + " " * 20000 + "x"
        start = time.perf_counter()
        assert slash_command_text(text) == text
        assert time.perf_counter() - start < 0.5

    @pytest.mark.parametrize(
        "run",
        [
            # Review round 3: unclosed openers once scanned to the end per opener.
            lambda n: slash_command_text("<command-name>/x</command-name>" + "<command-args>" * n),
            lambda n: project_event(
                "user_message",
                {"type": "user", "content": [{"type": "text", "text": "<user_query>" * n}]},
                GROK,
            ),
        ],
        ids=["command_args", "user_query"],
    )
    def test_unclosed_openers_are_linear(self, run: Any) -> None:
        """Doubling the openers at most about doubles the time (a ratio, not a wall clock)."""

        def best_of_3(n: int) -> float:
            runs = []
            for _ in range(3):
                started = time.perf_counter()
                run(n)
                runs.append(time.perf_counter() - started)
            return min(runs)

        half = best_of_3(3000)
        full = best_of_3(6000)
        assert full < 2.0
        assert full < max(3 * half, 0.05), (half, full)


class TestProjectEvent:
    def test_redacts_and_counts(self) -> None:
        payload = claude_user(f"use this token {GHP} to push")
        units = project_event("user_message", payload, CLAUDE)
        assert len(units) == 1
        assert units[0].text == "use this token [REDACTED:github_token] to push"
        assert units[0].redaction_hits == 1
        assert units[0].speaker == "human"
        assert GHP not in units[0].text

    def test_unit_indexes_across_blocks(self) -> None:
        payload = claude_assistant(
            {"type": "thinking", "thinking": "think"},
            {"type": "text", "text": "answer"},
        )
        units = project_event("assistant_message", payload, CLAUDE)
        assert [(u.unit_index, u.speaker) for u in units] == [(0, "reasoning"), (1, "assistant")]

    def test_long_text_split_with_hits_on_first_chunk(self) -> None:
        body = ("word " * (MAX_UNIT_CHARS // 5)) + f"tail {GHP} " + ("more " * 4000)
        units = project_event("user_message", claude_user(body), CLAUDE)
        assert len(units) >= 2
        assert all(len(u.text) <= MAX_UNIT_CHARS for u in units)
        assert [u.unit_index for u in units] == list(range(len(units)))
        assert sum(u.redaction_hits for u in units) == 1
        assert units[0].redaction_hits == 1
        assert all(GHP not in u.text for u in units)

    def test_split_text(self) -> None:
        assert split_text("short") == ["short"]
        assert split_text("") == []
        parts = split_text("a" * 25, limit=10)
        assert parts == ["a" * 10, "a" * 10, "a" * 5]
        assert split_text("aaaa bbbb cccc", limit=10) == ["aaaa bbbb", "cccc"]

    def test_split_text_prefers_a_paragraph_break(self) -> None:
        first = "alpha beta gamma delta\n\nepsilon zeta"
        text = first + " eta theta iota kappa lambda"
        parts = split_text(text, limit=40)
        assert parts[0] == "alpha beta gamma delta"
        assert parts[1].startswith("epsilon zeta")

    def test_split_text_line_break_before_space(self) -> None:
        parts = split_text("aaaa bbbb cccc\ndddd eeee ffff gggg", limit=25)
        assert parts[0] == "aaaa bbbb cccc"

    def test_split_text_ignores_breaks_in_the_front_half(self) -> None:
        parts = split_text("ab\n\ncdefghij klmnopqrst uvwxyz", limit=20)
        assert parts[0] == "ab\n\ncdefghij"


class TestRuleVersion:
    def test_rule_version_covers_extraction_and_redaction(self) -> None:
        expected = f"{EXTRACTION_VERSION}+r{REDACTION_VERSION}"
        assert expected == RULE_VERSION

    def test_extraction_fingerprint_is_pinned_to_the_version(self) -> None:
        """Changed what L1 keeps or who it says said it? Bump EXTRACTION_VERSION.

        The fingerprint covers this module and the shared classifier rules it
        reuses (``prompt_classifier.classify_message`` / ``extract_user_text``
        and its prefix sets, ``chat_network.INJECT_PREFIXES`` /
        ``looks_like_system_prompt``), plus the SQL prefilter and copy / child
        rules the projection applies (``TEXT_EVENT_FILTER_SQL``,
        ``CODEX_COPY_TYPES``, ``CHILD_KINDS``). An edit there for another
        feature still changes stored attribution, so it must re-project
        stored sessions.
        """
        assert (EXTRACTION_VERSION, extraction_fingerprint()) == ("7", "3958d8474255792f")

    def test_speakers_match_the_migration_check(self) -> None:
        root = Path(__file__).resolve().parents[1]
        path = root / "src/neura/db/migrations_telemetry/versions/024_session_text.py"
        spec = importlib.util.spec_from_file_location("migration_024_session_text", path)
        assert spec is not None and spec.loader is not None
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        assert tuple(migration.SPEAKERS) == SPEAKERS
