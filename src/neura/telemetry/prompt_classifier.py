"""Human-prompt vs agent-traffic classification for the productivity views.

Telemetry records every ``user``-role line a coding agent writes, but most of
them were not typed by a person. The productivity dashboard needs "prompts a
human actually sent", so this module separates:

* **Session classes.** A session is one of ``interactive`` (a person could be
  steering it), ``subagent_session`` (Codex spawned subagent),
  ``claude_subagent_transcript`` (a Claude subagent file stored as its own
  session), ``headless_agent`` (``codex exec``, Codex launched by Claude Code,
  the agent orchestrator), ``grok_agent`` (Grok background calls with no
  ``<user_query>``) or ``guardian_review`` (Codex auto-approval reviewer).
* **Message classes** inside interactive sessions: ``human``, ``slash``
  (a typed slash command, counted as human), ``subagent``, ``injected``
  (hooks, task notifications, compaction resumes, cross-session messages,
  skill bodies, ...), ``dup`` (Codex writes each prompt twice) and ``empty``.

The rules were validated by hand against three users' 92-day history
(2026-09-24). Notable traps: "Another Claude session sent a message" lines
carry ``userType=external`` and look human; Grok wraps real prompts in
``<user_query>``; Codex logs every prompt as both an ``event_msg`` and a
``response_item``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any, Literal

SessionClass = Literal[
    "interactive",
    "subagent_session",
    "claude_subagent_transcript",
    "headless_agent",
    "grok_agent",
    "guardian_review",
]
MessageClass = Literal["human", "slash", "subagent", "injected", "dup", "empty"]

HUMAN_CLASSES: frozenset[str] = frozenset({"human", "slash"})

NONHUMAN_PREFIXES: tuple[str, ...] = (
    "<system-reminder",
    "<local-command",
    "<task-notification",
    "caveat:",
    "this session is being continued",
    "[request interrupted",
    "<bash-",
    "[workflow harness",
    "<teammate-message",
    "<user-prompt-submit-hook",
    "base directory for this skill",
    "<environment_context",
    "<user_instructions",
    "# agents.md",
    "<permissions",
    "<turn_aborted",
    "<subagent",
    "<codex_delegation",
    "the following is the codex agent history",
    "<user_shell_command",
    "warmup",
    "<command-message",
    "<skill",
    "stop hook feedback",
    "pretooluse:",
    "posttooluse:",
    "<new-diagnostics",
    "your task is",
    "you are ",
    "<post-tool",
    "[system notification",
    "another claude session sent a message",
    "continue from where you left off",
    "# workflow authoring reference",
)
AUTOMATED_ORIGINATORS: frozenset[str] = frozenset(
    {"codex_exec", "Claude Code", "agent-orchestrator"}
)
GUARDIAN_PREFIX = "the following is the codex agent history"
GROK_HUMAN_MARKER = "<user_query>"

_SYSTEM_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)


def extract_user_text(payload: Mapping[str, Any]) -> tuple[str, bool]:
    """Return ``(text, is_tool_result)`` for a raw ``user_message`` payload.

    Joins every text block, strips ``<system-reminder>`` spans (Claude and
    Grok prepend them to real prompts) and falls back to the unstripped text
    when nothing else is left, so a reminder-only line still classifies as
    injected rather than empty.
    """
    inner = payload.get("payload") if isinstance(payload.get("payload"), dict) else {}
    for candidate in (
        payload.get("message"),
        inner.get("message"),
        inner.get("content"),
        payload.get("content"),
    ):
        if isinstance(candidate, dict):
            candidate = candidate.get("content")
        if isinstance(candidate, str) and candidate.strip():
            stripped = _SYSTEM_REMINDER_RE.sub("", candidate).strip()
            return stripped or candidate, False
        if isinstance(candidate, list):
            parts: list[str] = []
            for block in candidate:
                if isinstance(block, dict):
                    if block.get("type") == "tool_result":
                        return "", True
                    if block.get("text"):
                        parts.append(str(block["text"]))
                elif isinstance(block, str) and block.strip():
                    parts.append(block)
            if parts:
                full = "\n".join(parts)
                stripped = _SYSTEM_REMINDER_RE.sub("", full).strip()
                return stripped or full, False
    return "", False


def classify_message(
    *,
    tool: str,
    text: str,
    payload: Mapping[str, Any],
) -> MessageClass:
    """Classify one user-role line of an interactive session."""
    inner = payload.get("payload") if isinstance(payload.get("payload"), dict) else {}
    stripped = (text or "").lstrip()
    lowered = stripped.lower()
    if not stripped:
        return "empty"
    if tool == "codex" and not (
        payload.get("type") == "event_msg" and inner.get("type") == "user_message"
    ):
        return "dup"
    if payload.get("isSidechain") or payload.get("agentId"):
        return "subagent"
    if payload.get("isMeta") or payload.get("synthetic_reason") or inner.get("synthetic_reason"):
        return "injected"
    if tool == "grok":
        return "human" if GROK_HUMAN_MARKER in lowered else "injected"
    if lowered.startswith("<command-name>") or lowered.startswith("/"):
        return "slash"
    if lowered.startswith(NONHUMAN_PREFIXES):
        return "injected"
    if tool == "claude" and str(payload.get("userType") or "").lower() not in ("external", "human"):
        return "injected"
    return "human"


def classify_session(
    *,
    tool: str,
    kind: str | None,
    originator: str | None,
    messages: Iterable[tuple[str, Mapping[str, Any]]],
) -> SessionClass:
    """Classify a session from its identity fields and its ``(text, payload)`` user lines."""
    msgs = list(messages)
    first = next((t for t, _ in msgs if t), None)
    # Before the kind: a Codex guardian review is stored as a spawned session
    # (Codex starts it), and it stays a guardian review here.
    if first and first.lstrip().lower().startswith(GUARDIAN_PREFIX):
        return "guardian_review"
    if kind == "spawned_subagent":
        return "subagent_session"
    if originator in AUTOMATED_ORIGINATORS:
        return "headless_agent"
    if tool == "grok" and not any(GROK_HUMAN_MARKER in (t or "").lower() for t, _ in msgs):
        return "grok_agent"
    if msgs and all(p.get("agentId") or p.get("isSidechain") for _, p in msgs):
        return "claude_subagent_transcript"
    return "interactive"
