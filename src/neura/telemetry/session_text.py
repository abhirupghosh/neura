"""L1 session text: the natural language in one raw telemetry event.

``telemetry_events`` holds every JSONL line a coding agent wrote; under 3% of
its bytes are natural language. This module turns one event into the units the
``telemetry_session_text`` table stores (migration 024): who said it
(:data:`Speaker`) and the redacted text. It is pure — the DB driver is
:mod:`neura.telemetry.session_text_derivation`.

Kept, per tool:

* **Claude Code** — human prompts (``user`` lines the productivity classifier
  calls ``human`` / ``slash``), the parent's brief in a subagent transcript
  (and a workflow harness's ``[Workflow harness …]`` brief in any transcript),
  assistant ``text`` blocks, non-empty ``thinking`` blocks, the
  ``isCompactSummary`` line (a readable digest of the compacted history), and
  prompts typed while a turn was running (``queued_command`` attachments with
  a human origin — no user line is written for those).
* **Codex** — ``response_item`` messages only: role ``user`` prompts (human in
  an interactive root, the parent's brief in a child or headless run, or
  whenever it is a delegation / workflow harness envelope),
  role ``assistant`` ``output_text``, and readable reasoning
  (``summary_text`` / ``reasoning_text``).
* **Grok** — the ``<user_query>`` of a human prompt, the parent's brief in a
  child, assistant ``content``, readable reasoning summaries, and the
  compaction summary (``synthetic_reason = compaction_meta``).

Dropped: tool calls and results (Claude ``tool_result`` lines and the
``toolUseResult`` copy riding on them), harness metadata, injected context
(system reminders, ``AGENTS.md`` / environment envelopes, hook output, skill
bodies, task notifications), and the duplicate streams — Codex
``event_msg`` (``user_message`` / ``agent_message`` / ``item_completed`` copies
of the ``response_item`` lines), Codex ``compacted.replacement_history``, Grok
ACP ``session/update`` lines — plus encrypted reasoning and Claude subagent
lines echoed into the parent transcript (the subagent's own transcript is a
session of its own).

Which user line is a human prompt reuses
:func:`neura.telemetry.prompt_classifier.classify_message`, the rule set the
productivity facts count. Two deliberate differences: Codex prompts come from
the ``response_item`` copy (newer Codex no longer writes the ``event_msg`` one
the productivity rule keys on), and in a session another agent drives
(:attr:`SessionContext.is_child` / :attr:`SessionContext.automated`) the
prompt *is* the brief — ``You are a reviewer…`` — so the human-prompt rule's
``you are`` / ``your task is`` exclusions do not apply there.

Every unit is redacted with :func:`neura.telemetry.redaction.redact` before it
leaves this module, then split into chunks of at most :data:`MAX_UNIT_CHARS`
so a pasted log never exceeds what ``to_tsvector`` indexes well.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, get_args

from neura.telemetry import chat_network, prompt_classifier
from neura.telemetry.chat_network import INJECT_PREFIXES, looks_like_system_prompt
from neura.telemetry.prompt_classifier import (
    AUTOMATED_ORIGINATORS,
    GROK_HUMAN_MARKER,
    HUMAN_CLASSES,
    NONHUMAN_PREFIXES,
    classify_message,
    extract_user_text,
)
from neura.telemetry.redaction import REDACTION_VERSION, redact
from neura.telemetry.rule_fingerprint import fingerprint

#: Bump when extraction (what is kept, and as which speaker) changes — here or
#: in the shared classifier rules this module reuses. ``tests`` pin
#: :func:`extraction_fingerprint` to it, so an edit to either fails CI first.
EXTRACTION_VERSION = "7"
#: What a session's stored rows were produced by: extraction plus redaction
#: rules. A session whose state carries another value is re-projected from
#: scratch — on its next pass, or by the hourly job's bounded stale sweep
#: (:data:`neura.telemetry.session_text_derivation.MAX_STALE_PER_RUN`).
RULE_VERSION = f"{EXTRACTION_VERSION}+r{REDACTION_VERSION}"

Speaker = Literal["human", "parent_agent", "assistant", "compaction", "reasoning"]
SPEAKERS: tuple[Speaker, ...] = get_args(Speaker)

#: Event types that can carry natural language (Grok reasoning arrives as
#: ``raw_event``; a Claude prompt typed while a turn runs as an ``attachment``).
TEXT_EVENT_TYPES = ("user_message", "assistant_message", "reasoning", "raw_event", "attachment")

#: The SQL prefilter over ``telemetry_events e`` (on top of
#: :data:`TEXT_EVENT_TYPES`) that leaves lines which cannot yield a unit in
#: the database: Codex ``event_msg`` copies, ``raw_event`` lines other than Grok
#: reasoning, attachments other than a queued prompt, Claude ``tool_result``
#: user lines and assistant lines with no ``text`` / ``thinking`` block. It is
#: part of what L1 keeps, so it lives here, under :func:`extraction_fingerprint`.
TEXT_EVENT_FILTER_SQL = """
  coalesce(e.payload->>'type', '') <> 'event_msg'
  AND (e.type <> 'raw_event' OR e.payload->>'type' = 'reasoning')
  AND (e.type <> 'attachment' OR e.payload->'attachment'->>'type' = 'queued_command')
  AND (e.type <> 'user_message' OR (jsonb_typeof(e.payload->'message'->'content') = 'array'
       AND e.payload->'message'->'content'->0->>'type' = 'tool_result') IS NOT TRUE)
  AND (e.type <> 'assistant_message' OR (jsonb_typeof(e.payload->'message'->'content') = 'array'
       AND NOT (e.payload->'message'->'content' @> '[{"type": "text"}]'
                OR e.payload->'message'->'content' @> '[{"type": "thinking"}]')) IS NOT TRUE)
"""

#: Event types a forked Codex session replays from its parent (dropped as copies).
CODEX_COPY_TYPES = ("user_message", "assistant_message", "reasoning")

#: Session kinds that are always spawned by something: a family-root walk that
#: tops out at one with no parent link yet is provisional, not a root.
CHILD_KINDS = ("spawned_subagent", "workflow_agent", "workflow_run")

#: Longest stored unit; longer text is split on whitespace into several units.
MAX_UNIT_CHARS = 20_000

#: How a workflow script's brief to the agent it spawns starts. The workflow
#: harness relays it as a user line, in root and child transcripts alike.
WORKFLOW_BRIEF_PREFIX = "[workflow harness"

# Prefixes that mark the harness talking, in any session. The human-prompt
# list minus what a parent agent's brief legitimately starts with.
_BRIEF_MARKERS = (
    "you are ",
    "your task is",
    "<teammate-message",
    "<subagent",
    "<codex_delegation",
    WORKFLOW_BRIEF_PREFIX,
)
_EXTRA_INJECTED = (
    "<external_",
    "<send_user_message",
    "<user_action",
    "<codex_apps",
    "<subagent_notification",
)
_HARNESS_PREFIXES: tuple[str, ...] = tuple(
    sorted(
        {p for p in NONHUMAN_PREFIXES if p not in _BRIEF_MARKERS}
        | {p.lower() for p in INJECT_PREFIXES}
        | set(_EXTRA_INJECTED)
    )
)

_COMMAND_NAME_RE = re.compile(r"<command-name>([^<]*)</command-name>")
# A body stops at the next opener, so a run of unclosed openers is scanned
# once, not once per opener.
_COMMAND_ARGS_RE = re.compile(r"<command-args>((?:(?!<command-args>).)*?)</command-args>", re.S)
_TEAMMATE_RE = re.compile(r"^\s*<teammate-message\b[^>]*>(.*?)(?:</teammate-message>\s*)?$", re.S)
_USER_QUERY_RE = re.compile(r"<user_query>((?:(?!<user_query>).)*?)</user_query>", re.S | re.I)
_COMPACTION_PREFIX = "this session is being continued"
#: How a message another agent sent into a Claude session starts.
_PEER_PREFIX = "<agent-message"


@dataclass(frozen=True)
class SessionContext:
    """What a session is, as far as speaker attribution needs."""

    tool: str
    #: Spawned by another agent: a subagent / workflow transcript. Claude
    #: subagent sessions count even though their ``kind`` says ``human_root``.
    is_child: bool = False
    #: Started by a program (``codex exec``, Codex launched by Claude Code).
    automated: bool = False

    @property
    def agent_driven(self) -> bool:
        """Its prompts are another agent's (or a script's), not a person's."""
        return self.is_child or self.automated


def session_context(
    *,
    tool: str,
    kind: str | None,
    parent_external_id: str | None,
    originator: str | None,
) -> SessionContext:
    is_child = bool(parent_external_id) or (kind is not None and kind != "human_root")
    return SessionContext(
        tool=tool, is_child=is_child, automated=originator in AUTOMATED_ORIGINATORS
    )


@dataclass(frozen=True)
class TextUnit:
    """One stored row's worth of text for one event."""

    unit_index: int
    speaker: Speaker
    text: str
    redaction_hits: int = 0


# ---------------------------------------------------------------- helpers


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _inner(payload: Mapping[str, Any]) -> dict[str, Any]:
    return _as_dict(payload.get("payload"))


def _block_texts(content: Any, kinds: frozenset[str]) -> list[str]:
    if isinstance(content, str):
        return [content] if "text" in kinds else []
    out: list[str] = []
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") in kinds:
                text = block.get("text")
                if isinstance(text, str):
                    out.append(text)
    return out


def _join(parts: list[str]) -> str:
    return "\n\n".join(p.strip() for p in parts if p and p.strip())


def is_harness_text(text: str) -> bool:
    """True when ``text`` is injected context, whoever's session it is in."""
    lowered = text.lstrip().lower()
    return lowered.startswith(_HARNESS_PREFIXES) or looks_like_system_prompt(text)


def slash_command_text(text: str) -> str | None:
    """``<command-name>/x</command-name><command-args>y</command-args>`` -> ``/x y``.

    ``None`` for a command without arguments (``/clear``): nothing to search.
    Text that is not a command envelope comes back unchanged.
    """
    name = _COMMAND_NAME_RE.search(text)
    if name is None:
        return text
    args = _COMMAND_ARGS_RE.search(text)
    arg_text = args.group(1).strip() if args else ""
    if not arg_text:
        return None
    return f"{name.group(1).strip()} {arg_text}".strip()


def _unwrap_teammate(text: str) -> str:
    m = _TEAMMATE_RE.match(text)
    return m.group(1).strip() if m else text


def is_workflow_brief(text: str) -> bool:
    """A workflow harness relaying a script's brief (``[Workflow harness — …]``)."""
    return text.lstrip().lower().startswith(WORKFLOW_BRIEF_PREFIX)


def _brief(text: str) -> str | None:
    """A prompt in an agent-driven session: the brief, minus envelopes."""
    text = _unwrap_teammate(text).strip()
    if not text or is_harness_text(text):
        return None
    return text


# ---------------------------------------------------------------- Claude


def _queued_prompt(payload: Mapping[str, Any]) -> list[tuple[Speaker, str]]:
    """A prompt the user typed while a turn was running.

    Claude Code stores it only as an ``attachment`` line (``attachment.type =
    queued_command``) — no user line follows. Only a person's prompt counts:
    ``commandMode = prompt`` and ``origin.kind = human``. Older versions
    write the prompt as a block list and no origin, so that legacy shape
    counts without one; a plain-string prompt with no origin does not.
    Messages another agent sent (``origin.kind = peer``, ``<agent-message …>``)
    and task notifications are dropped.
    """
    att = _as_dict(payload.get("attachment"))
    if att.get("type") != "queued_command" or att.get("commandMode") != "prompt":
        return []
    origin = att.get("origin")
    prompt = att.get("prompt")
    if origin is None and not isinstance(prompt, list):
        return []
    if origin is not None and _as_dict(origin).get("kind") != "human":
        return []
    text = _join(_block_texts(prompt, frozenset({"text"})))
    if not text or text.lower().startswith(_PEER_PREFIX):
        return []
    # A queued slash command is unwrapped first: its envelope is harness text.
    command = slash_command_text(text)
    return [("human", command)] if command and not is_harness_text(command) else []


def _claude_units(
    event_type: str, payload: Mapping[str, Any], ctx: SessionContext
) -> list[tuple[Speaker, str]]:
    # A subagent's lines echoed into the parent transcript belong to the
    # subagent's own session.
    if not ctx.is_child and (payload.get("isSidechain") is True or payload.get("agentId")):
        return []
    if event_type == "attachment":
        # A queued prompt in an agent-driven session is not a person's.
        return [] if ctx.agent_driven else _queued_prompt(payload)
    if event_type == "user_message":
        text, is_tool_result = extract_user_text(payload)
        if is_tool_result or not text.strip():
            return []
        if payload.get("isCompactSummary") is True:
            return [("compaction", text)]
        if payload.get("isMeta") or payload.get("synthetic_reason"):
            return []
        if ctx.agent_driven or is_workflow_brief(text):
            brief = _brief(text)
            return [("parent_agent", brief)] if brief else []
        if classify_message(tool="claude", text=text, payload=payload) not in HUMAN_CLASSES:
            return []
        prompt = slash_command_text(text.strip())
        return [("human", prompt)] if prompt else []
    if event_type == "assistant_message":
        if payload.get("isApiErrorMessage"):
            return []
        message = _as_dict(payload.get("message"))
        if message.get("model") == "<synthetic>":
            return []
        content = message.get("content")
        out: list[tuple[Speaker, str]] = []
        if isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                kind = block.get("type")
                if kind == "thinking":
                    thought = block.get("thinking")
                    if isinstance(thought, str) and thought.strip():
                        out.append(("reasoning", thought))
                elif kind == "text":
                    text = block.get("text")
                    if isinstance(text, str) and text.strip():
                        out.append(("assistant", text))
        elif isinstance(content, str) and content.strip():
            out.append(("assistant", content))
        return out
    return []


# ---------------------------------------------------------------- Codex


def _codex_units(
    event_type: str, payload: Mapping[str, Any], ctx: SessionContext
) -> list[tuple[Speaker, str]]:
    # ``event_msg`` copies (user_message / agent_message / item_completed) and
    # ``compacted`` history duplicate the response_item stream.
    if payload.get("type") != "response_item":
        return []
    inner = _inner(payload)
    kind = inner.get("type")
    if kind == "reasoning" or event_type == "reasoning":
        text = _join(
            _block_texts(inner.get("summary"), frozenset({"summary_text"}))
            + _block_texts(inner.get("content"), frozenset({"reasoning_text", "text"}))
        )
        return [("reasoning", text)] if text else []
    if kind != "message":
        return []
    role = inner.get("role")
    if role == "assistant":
        text = _join(_block_texts(inner.get("content"), frozenset({"output_text", "text"})))
        return [("assistant", text)] if text else []
    if role != "user":
        return []
    text, _ = extract_user_text(payload)
    text = text.strip()
    if not text:
        return []
    if (
        ctx.agent_driven
        or is_workflow_brief(text)
        or "<codex_delegation>" in text
        or "<source_thread_id>" in text
    ):
        brief = _brief(text)
        return [("parent_agent", brief)] if brief else []
    # The productivity rule's Codex branch keys on the event_msg copy; the
    # remaining rules (prefixes, meta, slash) apply to the response_item one.
    if classify_message(tool="", text=text, payload=payload) not in HUMAN_CLASSES:
        return []
    return [] if is_harness_text(text) else [("human", text)]


# ---------------------------------------------------------------- Grok


def _grok_units(
    event_type: str, payload: Mapping[str, Any], ctx: SessionContext
) -> list[tuple[Speaker, str]]:
    if event_type == "reasoning" or (
        event_type == "raw_event" and payload.get("type") == "reasoning"
    ):
        text = _join(_block_texts(payload.get("summary"), frozenset({"summary_text"})))
        return [("reasoning", text)] if text else []
    if event_type == "assistant_message":
        content = payload.get("content")
        text = _join(_block_texts(content, frozenset({"text", "output_text"})))
        return [("assistant", text)] if text else []
    if event_type != "user_message":
        return []
    text = extract_user_text(payload)[0].strip()
    if not text:
        return []
    synthetic = payload.get("synthetic_reason")
    if synthetic:
        if synthetic == "compaction_meta" and text.lower().startswith(_COMPACTION_PREFIX):
            return [("compaction", text)]
        return []
    queries = [q.strip() for q in _USER_QUERY_RE.findall(text) if q.strip()]
    if ctx.agent_driven:
        brief = _brief("\n\n".join(queries) if queries else text)
        return [("parent_agent", brief)] if brief else []
    if GROK_HUMAN_MARKER not in text.lower() or not queries:
        return []
    return [("human", "\n\n".join(queries))]


# ---------------------------------------------------------------- driver

_EXTRACTORS = {"claude": _claude_units, "codex": _codex_units, "grok": _grok_units}


def extract_units(
    event_type: str, payload: Mapping[str, Any], ctx: SessionContext
) -> list[tuple[Speaker, str]]:
    """``(speaker, raw_text)`` pairs one event contributes, before redaction."""
    extractor = _EXTRACTORS.get(ctx.tool)
    if extractor is None or not isinstance(payload, Mapping):
        return []
    return [(speaker, text.strip()) for speaker, text in extractor(event_type, payload, ctx)]


#: Break points :func:`split_text` prefers, best first.
_SPLIT_SEPARATORS = ("\n\n", "\n", " ")


def split_text(text: str, limit: int = MAX_UNIT_CHARS) -> list[str]:
    """Split ``text`` into chunks of at most ``limit`` characters.

    Each chunk ends at the last paragraph break in the back half of the
    window, else the last line break there, else the last space, else
    mid-word at ``limit``.
    """
    chunks: list[str] = []
    rest = text
    while len(rest) > limit:
        window = rest[:limit]
        cut = limit
        for sep in _SPLIT_SEPARATORS:
            at = window.rfind(sep)
            if at >= limit // 2:
                cut = at
                break
        chunks.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        chunks.append(rest)
    return [c for c in chunks if c]


def project_event(
    event_type: str, payload: Mapping[str, Any], ctx: SessionContext
) -> list[TextUnit]:
    """The redacted units one event contributes, numbered from 0.

    A unit is redacted whole before it is split, so a secret can never
    straddle a chunk boundary; its hit count is carried on the first chunk.
    """
    out: list[TextUnit] = []
    for speaker, raw in extract_units(event_type, payload, ctx):
        if not raw:
            continue
        red = redact(raw)
        for i, chunk in enumerate(split_text(red.text)):
            out.append(TextUnit(len(out), speaker, chunk, red.hits if i == 0 else 0))
    return out


def extraction_fingerprint() -> str:
    """A short hash of every rule that decides what L1 keeps and who said it.

    Covers this module's code and the shared rules it reuses from
    :mod:`~neura.telemetry.prompt_classifier` (``classify_message``,
    ``extract_user_text``, the prefix / class / originator sets) and
    :mod:`~neura.telemetry.chat_network` (``INJECT_PREFIXES`` and
    ``looks_like_system_prompt`` with its patterns). Those modules change for
    other features; an edit there that moves stored attribution must bump
    :data:`EXTRACTION_VERSION` so stored sessions are re-projected.
    Docstrings, comments and formatting do not count.
    """
    return fingerprint(
        sys.modules[__name__],
        prompt_classifier.extract_user_text,
        prompt_classifier.classify_message,
        prompt_classifier._SYSTEM_REMINDER_RE,
        NONHUMAN_PREFIXES,
        HUMAN_CLASSES,
        AUTOMATED_ORIGINATORS,
        GROK_HUMAN_MARKER,
        INJECT_PREFIXES,
        chat_network.looks_like_system_prompt,
        chat_network._MODE_TAG_RE,
        chat_network._VENDOR_SYSTEM_RE,
    )
