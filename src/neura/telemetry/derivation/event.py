"""``EventDerivationService`` — pure projection from raw payload → fact row.

One :func:`derive` call per raw ``telemetry_events`` row produces one
:class:`FactEvent`. The output matches the ``telemetry_fact_events``
column contract from migration ``002_fact_events`` (everything except
the auto-defaulted ``event_id`` PK and ``ingested_at``, plus the
``is_error`` generated column the DB computes from ``error_type``).

Contract (ADR 0023 / Decision 3):

* **Pure.** No DB I/O, no network, no logging side effects. Walks the
  payload dict and returns a dataclass. Same input → same output.
* **Sync.** No coroutines; the synchronous derivation path inside
  ``TelemetryEventRepository._insert_session_batch`` calls
  :func:`derive` while holding the asyncpg transaction.
* **Total.** Never raises on a well-formed payload of any of the 12
  event types. Defensively handles partial / unexpected shapes by
  returning ``None`` for the affected fields. The caller (the
  repository) catches the catch-all exception, logs via structlog,
  and lets the raw insert proceed without a fact row — see ADR 0023
  Decision 3 for the failure-mode rationale.

Per-provider extractor split:

* :func:`_extract_claude` — Claude Code's JSONL shape.
  ``message.usage.*`` tokens, ``message.content[]`` tool_use blocks,
  ``parentUuid`` lineage, ``isSidechain``, ``gitBranch``.
* :func:`_extract_codex` — Codex CLI's nested-envelope shape.
  ``payload.payload.name`` / ``call_id`` / ``arguments`` (JSON string),
  ``payload.payload.type`` for tool_result error detection.

Both extractors mutate a single :class:`FactEvent` builder dict
in-place so the call site stays linear; the outer :func:`derive`
function freezes the dict into the dataclass at the end.

The core daemon event types come from the migration ``001_initial``
CHECK constraint and later widening migrations:

    user_message, assistant_message, system_message, tool_call,
    tool_result, subagent_spawn, permission_mode_change, plan_update,
    interruption, agent_question, hook_event, tool_denial,
    session_meta, turn_context, mcp_call, attachment, response_item,
    event_msg, exec_command_begin, exec_command_end, patch_apply,
    reasoning, token_usage.

Where the spec carries provider-only signal (Claude's ``hook_event``
attachment shape, Codex's ``response_item`` nesting), the extractor
opts in deliberately rather than branching on provider in every
function — keeps the dispatch table flat and grep-able.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from neura.telemetry.chat_network import classify_speaker, session_kind_from_payload

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

# Provider → ``gen_ai.system`` OTEL value. Codex CLI talks to OpenAI's
# Responses API; Claude Code talks to Anthropic's Messages API. If a
# third provider lands (Gemini CLI?), add the row here.
_GEN_AI_SYSTEM = {"claude": "anthropic", "codex": "openai", "grok": "xai"}

# Bash first-token classification (locked to the ADR-0023 bucket list).
# The first whitespace-delimited token of the command lands in one of
# these buckets; anything else falls to ``shell``. ``sudo`` peels off
# so ``sudo git pull`` classifies as ``git``, not ``shell``.
_BASH_CLASSES = frozenset({"git", "uv", "pytest", "gh", "docker"})

# Slash-command detector: a user message whose visible text starts
# with ``/<word>`` (and isn't an obvious path like ``/home/...``).
# The captured group is the command name (without the leading slash).
_SLASH_COMMAND_RE = re.compile(r"^/([a-z][a-z0-9_-]*)\b", re.IGNORECASE)

# Pattern Claude Code wraps user-typed slash commands in. Appears
# verbatim at the head of ``user_message`` content for the ``/<name>``
# the human hit Enter on — the LLM never sees this textually but it
# survives into our payload. Capturing here lets us mark
# ``slash_command`` even when other content follows.
_SLASH_COMMAND_TAG_RE = re.compile(
    r"<command-name>/([a-z][a-z0-9_-]*)</command-name>",
    re.IGNORECASE,
)

# Canonical tool names that carry a file path in their input. Sourced
# from the ADR-0023 spec — tools the migration-003 seed canonicalises
# to one of these names get their ``input.file_path`` lifted into the
# ``file_path`` column.
_FILE_PATH_CANONICALS = frozenset({"file_read", "file_edit", "file_write", "search"})

# UUID shape (8-4-4-4-12 hex). ``parent_event_id`` is typed UUID in
# the fact table; anything that doesn't match this pattern stays NULL
# so a malformed daemon payload can't push a junk string into the
# typed column. Case-insensitive on the hex digits.
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TaxonomyEntry:
    """One row from ``tool_taxonomy``: ``(canonical, category)``.

    Frozen so callers can pre-build the lookup once per batch and pass
    it through :func:`derive` without worrying about mid-batch
    mutation.
    """

    canonical: str
    category: str


@dataclass
class FactEvent:
    """Projection of one ``telemetry_events`` row into the fact schema.

    Mirrors every nullable column of ``telemetry_fact_events`` from
    migration ``002_fact_events`` except the DB-managed ones
    (``event_id`` PK, ``ingested_at``, ``is_error`` generated). The
    repository's INSERT statement lists columns in the same order as
    these attributes — keeping them parallel makes drift between the
    SQL and the dataclass loud on review.
    """

    # ----- identity / lineage -----
    session_id: str
    user_id: str
    occurred_at: datetime
    event_type: str
    provider: str
    source_event_id: str
    repo_name: str | None = None
    branch: str | None = None
    parent_event_id: str | None = None
    is_sidechain: bool = False
    # ----- OTEL gen_ai.* -----
    gen_ai_system: str | None = None
    gen_ai_operation_name: str | None = None
    gen_ai_request_model: str | None = None
    gen_ai_response_model: str | None = None
    #: Identity of the usage record, for de-duplication (project 035). Claude:
    #: ``message.id`` (Claude Code repeats one reply's usage on every content-block
    #: line). Codex: ``codex-total:<cumulative total_tokens>`` (a repeated
    #: ``token_count`` carries the same cumulative total). See :func:`dedupe_usage`.
    gen_ai_response_id: str | None = None
    # ----- tokens -----
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_create_tokens: int | None = None
    # ----- tool call -----
    tool_call_id: str | None = None
    tool_name_raw: str | None = None
    tool_name_canonical: str | None = None
    tool_call_input_hash: str | None = None
    # ----- skill -----
    skill_name: str | None = None
    skill_source: str | None = None
    # ----- error -----
    error_type: str | None = None
    # ----- file path + bash -----
    file_path: str | None = None
    bash_command_class: str | None = None
    # ----- subagent / slash / hook -----
    subagent_type: str | None = None
    slash_command: str | None = None
    hook_outcome: str | None = None
    denied_reason: str | None = None
    speaker: str | None = None
    # ----- internal scratch (not persisted) -----
    _tool_input: dict[str, Any] | None = field(default=None, repr=False)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def derive(
    *,
    event_id: str,
    session_id: str,
    user_id: str,
    repo_name: str | None,
    branch: str | None,
    occurred_at: datetime,
    event_type: str,
    provider: str,
    payload: dict[str, Any],
    taxonomy: dict[tuple[str, str], TaxonomyEntry],
) -> FactEvent:
    """Project one raw event into a :class:`FactEvent`.

    Parameters mirror the ``telemetry_events`` row + the parent session's
    ``repo_name`` / ``branch`` (which the fact row de-normalizes for
    cheap per-repo rollups). ``taxonomy`` is the pre-loaded
    ``(provider, raw_name) → TaxonomyEntry`` map; the repository builds
    it once per process at startup, the backfill script builds it once
    per run.

    Defensively tolerant of malformed payloads: any extractor that
    can't find what it's looking for returns ``None`` rather than
    raising, so a payload missing (e.g.) a ``message`` key still
    produces a fact row with the per-payload fields null and the
    identity / OTEL columns set.

    The repository wraps this call in ``try / except Exception`` and
    logs via structlog on failure — see ADR 0023 Decision 3. The "no
    raise" guarantee here is a contract for normal payload shapes; a
    flat-out malformed input (e.g. ``payload=None``) is allowed to
    raise. Callers must handle it.
    """
    fact = FactEvent(
        session_id=session_id,
        user_id=user_id,
        occurred_at=occurred_at,
        event_type=event_type,
        provider=provider,
        source_event_id=event_id,
        repo_name=repo_name,
        branch=branch,
        gen_ai_system=_GEN_AI_SYSTEM.get(provider),
    )

    if provider == "claude":
        _extract_claude(event_type, payload, fact, taxonomy)
    elif provider == "codex":
        _extract_codex(event_type, payload, fact, taxonomy)
    elif provider == "grok":
        _extract_grok(event_type, payload, fact, taxonomy)
    # Unknown provider: leave provider-specific columns null. The DB
    # CHECK constraint on ``provider`` will reject the row, surfacing
    # the issue at insert time rather than masquerading as a clean
    # fact row.

    if event_type == "user_message":
        fact.speaker = classify_speaker(payload, kind=session_kind_from_payload(payload))

    # Clear the scratch field before returning — we don't want callers
    # to depend on it leaking through.
    fact._tool_input = None
    return fact


# ---------------------------------------------------------------------------
# Claude extractor
# ---------------------------------------------------------------------------

# Claude hook ``attachment.type`` values that mean "the hook errored".
# They are copied verbatim onto ``FactEvent.hook_outcome``, so these
# literals *are* the storage vocabulary every downstream reader filters
# on — the failures CAGG (telemetry migration 013),
# ``scripts/backfill_fact_sessions.py`` and
# :mod:`neura.telemetry.session_shape`. Named here so a rename has one
# obvious starting point; ``tests/test_telemetry_hook_vocabulary.py``
# pins the migration side to these constants.
HOOK_OUTCOME_BLOCKING_ERROR = "hook_blocking_error"
HOOK_OUTCOME_NON_BLOCKING_ERROR = "hook_non_blocking_error"


def _extract_claude(
    event_type: str,
    payload: dict[str, Any],
    fact: FactEvent,
    taxonomy: dict[tuple[str, str], TaxonomyEntry],
) -> None:
    """Walk a Claude Code event payload and fill the fact in place.

    Claude's JSONL emits ``{type, uuid, parentUuid, isSidechain,
    sessionId, gitBranch, cwd, message, ...}`` at the top of every
    event. ``message`` carries the LLM I/O proper; the wrapper carries
    lineage.
    """
    # ----- lineage signals (present on every Claude event) -----
    parent = payload.get("parentUuid")
    if isinstance(parent, str) and _UUID_RE.match(parent):
        fact.parent_event_id = parent
    if payload.get("isSidechain") is True:
        fact.is_sidechain = True

    # ----- per-event-type branches -----
    if event_type == "assistant_message":
        _extract_claude_assistant(payload, fact, taxonomy)
    elif event_type == "user_message":
        _extract_claude_user(payload, fact)
    elif event_type == "tool_call":
        _extract_claude_tool_call(payload, fact, taxonomy)
    elif event_type == "system_message":
        _extract_claude_system(payload, fact)
    elif event_type == "hook_event":
        _extract_claude_hook(payload, fact)
    elif event_type == "plan_update":
        # Plan-mode todo list update — the body is in
        # ``attachment.content`` but we only mark the event-type at
        # the column level; ``tool_name_canonical=='plan_update'``
        # already captures the rollup signal via the TodoWrite path.
        pass
    elif event_type == "interruption":
        fact.error_type = "user_interrupt"
        fact.gen_ai_operation_name = "session.cancel"
    elif event_type == "agent_question":
        fact.gen_ai_operation_name = "assistant.question"
    elif event_type == "tool_denial":
        # Pre-permission "no" — capture the reason if the daemon
        # surfaces it. Claude's tool-denial payload format isn't
        # frozen yet, so we look in two well-known slots before
        # falling back to a sentinel string.
        denied: str | None = None
        for key in ("reason", "denied_reason"):
            value = payload.get(key)
            if isinstance(value, str):
                denied = value
                break
        if denied is None:
            message = payload.get("message")
            if isinstance(message, dict):
                value = message.get("reason")
                if isinstance(value, str):
                    denied = value
        fact.denied_reason = denied if denied is not None else "denied"
        fact.error_type = "tool_denied"
    elif event_type == "subagent_spawn":
        # Top-level subagent_spawn (codex shape really, but Claude
        # may emit it via Task-tool sidechains). Extract the agent
        # slug if present.
        sub_type = payload.get("subagent_type") or payload.get("agent_type")
        if isinstance(sub_type, str):
            fact.subagent_type = sub_type
    elif event_type == "permission_mode_change":
        # Daemon-only event; record the new mode in denied_reason as
        # a label-bearing column rather than carrying yet another
        # one-shot field. (Future schema-evolution candidate.)
        mode = payload.get("mode") or payload.get("permission_mode")
        if isinstance(mode, str):
            fact.denied_reason = f"mode={mode}"


def _extract_claude_assistant(
    payload: dict[str, Any],
    fact: FactEvent,
    taxonomy: dict[tuple[str, str], TaxonomyEntry],
) -> None:
    """Pull tokens, model, and tool_use blocks from an assistant message."""
    message = payload.get("message")
    if not isinstance(message, dict):
        return

    model = message.get("model")
    if isinstance(model, str):
        fact.gen_ai_request_model = model
        fact.gen_ai_response_model = model
    fact.gen_ai_operation_name = "chat"
    message_id = message.get("id")
    if isinstance(message_id, str) and message_id:
        fact.gen_ai_response_id = message_id

    usage = message.get("usage")
    if isinstance(usage, dict):
        fact.input_tokens = _safe_int(usage.get("input_tokens"))
        fact.output_tokens = _safe_int(usage.get("output_tokens"))
        fact.cache_read_tokens = _safe_int(usage.get("cache_read_input_tokens"))
        fact.cache_create_tokens = _safe_int(usage.get("cache_creation_input_tokens"))

    # First tool_use block (assistant messages can carry multiple
    # parallel tool calls; we keep the first, the rest land as their
    # own fact rows when those calls' tool_result events arrive).
    content = message.get("content")
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "tool_use":
                _apply_tool_use(fact, item, taxonomy, provider="claude")
                break


def _extract_claude_user(payload: dict[str, Any], fact: FactEvent) -> None:
    """Detect slash commands + tool_result errors in a user message.

    Claude wraps tool_result content blocks inside the *next* user
    message (the model sees them as tool output). When ``is_error``
    is True, that's the error signal we care about.
    """
    message = payload.get("message")
    if not isinstance(message, dict):
        return

    content = message.get("content")
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "tool_result":
                if item.get("is_error") is True:
                    fact.error_type = "tool_error"
                tool_use_id = item.get("tool_use_id")
                if isinstance(tool_use_id, str):
                    fact.tool_call_id = tool_use_id
            elif item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str):
                    _detect_slash_command(text, fact)
    elif isinstance(content, str):
        _detect_slash_command(content, fact)


def _extract_claude_tool_call(
    payload: dict[str, Any],
    fact: FactEvent,
    taxonomy: dict[tuple[str, str], TaxonomyEntry],
) -> None:
    """Flat ``{tool, args}`` shape — only ~1 row exists in prod today.

    Claude's main tool-call signal lives inside ``assistant_message``
    content blocks (handled by :func:`_extract_claude_assistant`).
    The bare ``tool_call`` event type is a fallback the daemon emits
    when it can't recover the assistant frame; we extract what we can.
    """
    name = payload.get("tool")
    args = payload.get("args")
    if isinstance(name, str):
        fact.tool_name_raw = name
        entry = taxonomy.get(("claude", name))
        if entry is not None:
            fact.tool_name_canonical = entry.canonical
        else:
            fact.tool_name_canonical = _fallback_canonical(name)
    if args is not None:
        fact.tool_call_input_hash = _hash_input(args)
        if isinstance(args, dict):
            fact._tool_input = args
            _apply_file_path_and_bash(fact)


def _extract_claude_system(payload: dict[str, Any], fact: FactEvent) -> None:
    """System message subtype routing.

    ``subtype == 'api_error'`` is the only one we treat as an error
    signal today. Other subtypes (``away_summary``, ``bridge_status``,
    ``compact_boundary``, …) are informational and ride the row with
    a null error column.
    """
    subtype = payload.get("subtype")
    if subtype == "api_error":
        fact.error_type = "api_error"
    fact.gen_ai_operation_name = "system.message"
    # Preload-skill detection: a system message whose content lists
    # the skill name (Claude Code emits this when a skill is preloaded
    # at session start).
    content = payload.get("content")
    if isinstance(content, str) and "Skill" in content and "::" in content:
        # Format: "Loading Skill::<name>" — best-effort capture.
        # If the format changes, the regex below silently no-ops.
        match = re.search(r"Skill::([a-z0-9_-]+)", content, re.IGNORECASE)
        if match:
            fact.skill_name = match.group(1)
            fact.skill_source = "preload"


def _extract_claude_hook(payload: dict[str, Any], fact: FactEvent) -> None:
    """Hook outcome + denied reason from a Claude hook event."""
    attachment = payload.get("attachment")
    if not isinstance(attachment, dict):
        return
    outcome = attachment.get("type")
    if isinstance(outcome, str):
        fact.hook_outcome = outcome
        if outcome in {HOOK_OUTCOME_BLOCKING_ERROR, HOOK_OUTCOME_NON_BLOCKING_ERROR}:
            fact.error_type = outcome
        if outcome == HOOK_OUTCOME_BLOCKING_ERROR:
            # The block reason is the hook's stdout / stderr text.
            reason = attachment.get("stderr") or attachment.get("stdout")
            if isinstance(reason, str) and reason.strip():
                # Truncate aggressively — the reason column is for
                # rollup grouping, not free-text storage.
                fact.denied_reason = reason.strip()[:200]


# ---------------------------------------------------------------------------
# Codex extractor
# ---------------------------------------------------------------------------


def _extract_codex(
    event_type: str,
    payload: dict[str, Any],
    fact: FactEvent,
    taxonomy: dict[tuple[str, str], TaxonomyEntry],
) -> None:
    """Walk a Codex CLI event payload and fill the fact in place.

    Codex wraps everything in ``{type: "response_item"|"event_msg",
    payload: {...}, timestamp: ...}``. The inner ``payload`` carries
    the LLM/tool I/O. Unwrap once at the top.
    """
    inner = payload.get("payload")
    if not isinstance(inner, dict):
        return

    fact.gen_ai_operation_name = "chat"

    if event_type == "tool_call":
        _extract_codex_tool_call(inner, fact, taxonomy)
    elif event_type == "tool_result":
        _extract_codex_tool_result(inner, fact)
    elif event_type == "assistant_message":
        # Codex assistant messages carry no usage; it arrives on the
        # ``token_usage`` events below.
        pass
    elif event_type == "token_usage":
        _extract_codex_token_usage(inner, fact)
    elif event_type in ("turn_context", "session_meta"):
        # The model is named here, never on the usage events; a model on
        # these facts is what lets the session's dominant model resolve.
        model = inner.get("model")
        if isinstance(model, str) and model:
            fact.gen_ai_request_model = model
    elif event_type == "user_message":
        text = _codex_message_text(inner)
        if text:
            _detect_slash_command(text, fact)
    elif event_type == "interruption":
        fact.error_type = "user_interrupt"
        fact.gen_ai_operation_name = "session.cancel"
    elif event_type == "tool_denial":
        fact.error_type = "tool_denied"
        reason = inner.get("reason") or inner.get("denied_reason")
        fact.denied_reason = reason if isinstance(reason, str) else "denied"
    elif event_type == "subagent_spawn":
        sub_type = inner.get("subagent_type") or inner.get("agent_type")
        if isinstance(sub_type, str):
            fact.subagent_type = sub_type
    elif event_type == "agent_question":
        fact.gen_ai_operation_name = "assistant.question"


def _extract_codex_token_usage(inner: dict[str, Any], fact: FactEvent) -> None:
    """Per-turn usage from an ``event_msg`` / ``token_count`` line.

    ``last_token_usage`` is the turn's delta; ``total_token_usage`` is the
    running total, used only as the dedupe identity (Codex re-emits the same
    ``token_count`` after rate-limit updates). ``input_tokens`` *includes*
    ``cached_input_tokens`` (OpenAI semantics) and is stored as reported;
    pricing subtracts the cached part (:mod:`neura.telemetry.agent_pricing`).
    A ``token_count`` with ``info: null`` (rate limits only) carries no usage.
    """
    info = inner.get("info")
    if not isinstance(info, dict):
        return
    last = info.get("last_token_usage")
    if not isinstance(last, dict):
        return
    fact.input_tokens = _safe_int(last.get("input_tokens"))
    fact.output_tokens = _safe_int(last.get("output_tokens"))
    fact.cache_read_tokens = _safe_int(last.get("cached_input_tokens"))
    fact.cache_create_tokens = _safe_int(last.get("cache_write_input_tokens"))
    total = info.get("total_token_usage")
    if isinstance(total, dict):
        cumulative = _safe_int(total.get("total_tokens"))
        if cumulative is not None:
            fact.gen_ai_response_id = f"codex-total:{cumulative}"


def _extract_codex_tool_call(
    inner: dict[str, Any],
    fact: FactEvent,
    taxonomy: dict[tuple[str, str], TaxonomyEntry],
) -> None:
    """Codex tool call: ``{name, call_id, arguments(JSON-string)}``."""
    name = inner.get("name")
    call_id = inner.get("call_id")
    arguments = inner.get("arguments")

    if isinstance(name, str):
        fact.tool_name_raw = name
        entry = taxonomy.get(("codex", name))
        if entry is not None:
            fact.tool_name_canonical = entry.canonical
        else:
            fact.tool_name_canonical = _fallback_canonical(name)

    if isinstance(call_id, str):
        fact.tool_call_id = call_id

    # ``arguments`` is a JSON-encoded string in Codex's shape. Hash
    # the parsed dict (sort_keys for stability) so identical-input
    # call detection works regardless of key ordering inside the
    # JSON. Skip the bash class lift if it doesn't parse — better
    # to drop the column than to mis-classify.
    parsed: dict[str, Any] | None = None
    if isinstance(arguments, str):
        try:
            decoded = json.loads(arguments)
            if isinstance(decoded, dict):
                parsed = decoded
                fact._tool_input = parsed
                fact.tool_call_input_hash = _hash_input(parsed)
        except (json.JSONDecodeError, ValueError):
            # Fall back to hashing the raw string — better than nothing.
            fact.tool_call_input_hash = _hash_input(arguments)
    elif isinstance(arguments, dict):
        parsed = arguments
        fact._tool_input = parsed
        fact.tool_call_input_hash = _hash_input(parsed)

    if parsed is not None:
        _apply_file_path_and_bash(fact)


def codex_output_error_type(output: Any) -> str | None:
    """``shell_nonzero_exit`` / ``tool_error`` / ``None`` for a Codex output.

    Public because the summary projection in ``neura.server.api_telemetry``
    needs the SAME verdict: Codex carries no structured ``is_error`` flag and
    no ``exit_code`` key on its ``function_call_output`` — the only thing that
    says a command failed is this signature inside ``output``. Two copies of
    that rule would drift, and the copy that drifted would be the one the
    reader sees (a failed shell call rendered as a success).

    Looks at the first 200 chars only — anything more elaborate belongs in a
    span-level analyser, not a per-event extractor.
    """
    if not isinstance(output, str):
        return None
    head = output[:200].lower()
    if "process exited with code" in head and "code 0" not in head:
        return "shell_nonzero_exit"
    if "error:" in head or "exception" in head or "traceback" in head:
        return "tool_error"
    return None


def _extract_codex_tool_result(inner: dict[str, Any], fact: FactEvent) -> None:
    """Codex tool result: error detection from inner output text."""
    error_type = codex_output_error_type(inner.get("output"))
    if error_type:
        fact.error_type = error_type


def _extract_grok(
    event_type: str,
    payload: dict[str, Any],
    fact: FactEvent,
    taxonomy: dict[tuple[str, str], TaxonomyEntry],
) -> None:
    """Grok chat_history / events.jsonl / hunk_records / summary.json."""
    fact.gen_ai_operation_name = "chat"
    name = payload.get("tool_name") or payload.get("name")
    if event_type == "tool_call" and isinstance(name, str):
        fact.tool_name_raw = name
        entry = taxonomy.get(("grok", name))
        fact.tool_name_canonical = entry.canonical if entry else _fallback_canonical(name)
        _apply_file_path_and_bash(fact)
        return
    if event_type == "assistant_message":
        for call in payload.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            raw_name = call.get("name")
            if not isinstance(raw_name, str):
                continue
            fact.tool_name_raw = raw_name
            entry = taxonomy.get(("grok", raw_name))
            fact.tool_name_canonical = entry.canonical if entry else _fallback_canonical(raw_name)
            args = call.get("arguments")
            parsed: dict[str, Any] | None = None
            if isinstance(args, dict):
                parsed = args
            elif isinstance(args, str):
                try:
                    decoded = json.loads(args)
                except (json.JSONDecodeError, ValueError):
                    decoded = None
                if isinstance(decoded, dict):
                    parsed = decoded
            if parsed:
                fact._tool_input = parsed
                _apply_file_path_and_bash(fact)
            break
        return
    if event_type == "patch_apply" and payload.get("filePath"):
        fact.file_path = str(payload["filePath"])
        fact.tool_name_canonical = "file_edit"


def _codex_message_text(inner: dict[str, Any]) -> str | None:
    """Extract the visible text from a Codex user/assistant message."""
    # ``inner.message`` for event_msg/user_message style payloads.
    msg = inner.get("message")
    if isinstance(msg, str):
        return msg
    content = inner.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    return text
    return None


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _apply_tool_use(
    fact: FactEvent,
    item: dict[str, Any],
    taxonomy: dict[tuple[str, str], TaxonomyEntry],
    *,
    provider: str,
) -> None:
    """Project an Anthropic-shape ``tool_use`` block into the fact.

    Used by Claude's assistant_message extractor; isolated so the
    skill / subagent / file-path projection lives in one place rather
    than duplicating across event types.
    """
    name = item.get("name")
    tool_id = item.get("id")
    tool_input = item.get("input")

    if isinstance(name, str):
        fact.tool_name_raw = name
        entry = taxonomy.get((provider, name))
        if entry is not None:
            fact.tool_name_canonical = entry.canonical
        else:
            fact.tool_name_canonical = _fallback_canonical(name)
    if isinstance(tool_id, str):
        fact.tool_call_id = tool_id
    if tool_input is not None:
        fact.tool_call_input_hash = _hash_input(tool_input)
        if isinstance(tool_input, dict):
            fact._tool_input = tool_input

    # Subagent_type: TaskCreate / Task / Agent's input.subagent_type.
    if isinstance(tool_input, dict):
        sub_type = tool_input.get("subagent_type")
        if isinstance(sub_type, str):
            fact.subagent_type = sub_type
        # Skill tool: input.skill / input.name carries the skill slug.
        if name == "Skill":
            skill_name = tool_input.get("skill") or tool_input.get("name")
            if isinstance(skill_name, str):
                fact.skill_name = skill_name
                fact.skill_source = "tool"

    _apply_file_path_and_bash(fact)


def _apply_file_path_and_bash(fact: FactEvent) -> None:
    """Lift ``file_path`` + ``bash_command_class`` from ``_tool_input``.

    Driven by the canonical tool name + the tool input dict captured
    earlier in :func:`_apply_tool_use` / the codex tool_call extractor.
    No-op if the canonical name isn't one we care about or the input
    didn't parse to a dict.
    """
    tool_input = fact._tool_input
    if not isinstance(tool_input, dict):
        return
    canonical = fact.tool_name_canonical

    if canonical in _FILE_PATH_CANONICALS:
        file_path = (
            tool_input.get("file_path")
            or tool_input.get("target_file")
            or tool_input.get("path")
            or tool_input.get("filename")
        )
        if isinstance(file_path, str) and file_path:
            fact.file_path = file_path

    if canonical == "shell":
        command = tool_input.get("command") or tool_input.get("cmd")
        if isinstance(command, str) and command.strip():
            fact.bash_command_class = _classify_bash_command(command)


def _classify_bash_command(command: str) -> str:
    """First-token bash classification.

    ``sudo`` peels off so ``sudo apt-get update`` doesn't masquerade
    as ``sudo`` (a bucket we don't track). Pipeline / subshell parsing
    is deliberately not handled — the first token of the *visible*
    command line is the dominant rollup signal.
    """
    stripped = command.strip()
    if not stripped:
        return "shell"
    # Drop leading env prefix `FOO=bar baz` — strip leading tokens
    # that contain `=` until we find one that doesn't.
    tokens = stripped.split()
    idx = 0
    while idx < len(tokens) and "=" in tokens[idx]:
        idx += 1
    if idx >= len(tokens):
        return "shell"
    head = tokens[idx]
    if head == "sudo" and idx + 1 < len(tokens):
        head = tokens[idx + 1]
    # Strip path: ``/usr/bin/git`` → ``git``.
    if "/" in head:
        head = head.rsplit("/", 1)[-1]
    if head in _BASH_CLASSES:
        return head
    return "shell"


def _hash_input(value: Any) -> str:
    """Stable 8-char MD5 hex over ``value`` for stuck-loop detection.

    ``sort_keys=True`` so two dicts with identical content but
    different key order hash the same. ``default=str`` to avoid
    raising on non-JSON-native types (datetimes, etc.) — the column
    is for equality matching across consecutive calls, not for
    cryptographic anything.
    """
    encoded = json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.md5(encoded.encode("utf-8")).hexdigest()[:8]


def _safe_int(value: Any) -> int | None:
    """Coerce to int; return None on anything else."""
    if isinstance(value, bool):
        # bool is a subclass of int in Python — explicit reject so
        # ``True``/``False`` don't smuggle 1/0 into the column.
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _detect_slash_command(text: str, fact: FactEvent) -> None:
    """Mark ``slash_command`` + skill (when source='slash') from text.

    Two slots:

    1. Claude Code's ``<command-name>/<name></command-name>`` tag —
       matches even when text precedes it.
    2. Plain ``/<name>`` at the start of the message (Codex, raw input).
    """
    head = text.lstrip()
    tag = _SLASH_COMMAND_TAG_RE.search(head[:500])
    name: str | None = None
    if tag:
        name = tag.group(1)
    else:
        match = _SLASH_COMMAND_RE.match(head)
        if match:
            candidate = match.group(1)
            # Reject obvious path-prefix false positives (``/home``,
            # ``/usr``, ``/etc``, ``/var``, ``/opt``). Slash commands
            # we ship are lowercase short identifiers; long-or-
            # path-shaped tokens get filtered out.
            if not _looks_like_path_prefix(candidate, head):
                name = candidate
    if name is None:
        return
    fact.slash_command = name
    # If the slash command names a known skill, surface it. The
    # repository's caller can decide what counts as a skill (a list
    # comes from ``~/.claude/skills/`` discovery on the daemon side).
    # Here we set ``skill_source='slash'`` for *every* slash command —
    # the rollup query filters on ``skill_name IS NOT NULL`` to drop
    # non-skill slashes, so flagging the source is the canonical
    # signal.
    fact.skill_name = name
    fact.skill_source = "slash"


def _looks_like_path_prefix(candidate: str, head: str) -> bool:
    """Reject ``/home/foo`` / ``/usr/bin`` style false positives.

    Heuristic: if the character after ``/<name>`` is ``/``, this is a
    filesystem path, not a command. (``/log-bug`` is a slash command;
    ``/home/foo`` is not.)
    """
    expected_len = len(candidate) + 1  # leading '/' + name
    return expected_len < len(head) and head[expected_len] == "/"


def _fallback_canonical(name: str) -> str:
    """Canonical name when the taxonomy table doesn't list ``name``.

    MCP server tools come in as ``mcp__<server>__<tool>`` — those land
    as canonical ``mcp_call`` so the per-server rollups still group.
    Anything else falls to ``other``; the discovery script in this
    PR walks the fact table for unseen names and proposes the next
    seed migration.
    """
    if name.startswith("mcp__"):
        return "mcp_call"
    return "other"


# ---------------------------------------------------------------------------
# Usage de-duplication
# ---------------------------------------------------------------------------


#: Token columns, in the order :func:`dedupe_usage` tracks them.
USAGE_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_create_tokens")
type UsageSeen = dict[str, tuple[int, int, int, int]]


def dedupe_usage(facts: list[FactEvent], seen: UsageSeen) -> int:
    """Count each usage record at its per-field maximum; returns facts reduced.

    Claude Code writes one transcript line per content block of a reply and
    repeats the reply's ``usage`` on each. Input and cache counts repeat
    exactly, but ``output_tokens`` grows across the lines (8, then 278), so
    neither "keep the first line" nor "sum every line" is right. Facts are
    walked in ``occurred_at`` order. ``seen`` maps a usage record's
    :attr:`FactEvent.gen_ai_response_id` to the per-field maximum already
    counted for the session. A repeat keeps only its increase over that
    maximum (``None`` where there is none), so summing every fact for the
    session gives the per-field maximum per reply, across upload batches.
    ``seen`` is updated in place.
    """
    reduced = 0
    for fact in sorted(facts, key=lambda f: f.occurred_at):
        rid = fact.gen_ai_response_id
        if rid is None:
            continue
        values = tuple(int(getattr(fact, f) or 0) for f in USAGE_FIELDS)
        prior = seen.get(rid)
        if prior is None:
            seen[rid] = values  # type: ignore[assignment]
            continue
        changed = False
        for name, now, before in zip(USAGE_FIELDS, values, prior, strict=True):
            delta = now - before
            new = delta if delta > 0 else None
            if new != getattr(fact, name):
                changed = True
            setattr(fact, name, new)
        reduced += changed
        seen[rid] = tuple(max(a, b) for a, b in zip(values, prior, strict=True))  # type: ignore[assignment]
    return reduced


#: Codex event types that name the model the following usage was produced by.
_CODEX_MODEL_EVENTS = ("turn_context", "session_meta")


def carry_usage_model(facts: list[FactEvent], last_model: str | None) -> str | None:
    """Give Codex usage facts the model of the turn they belong to; returns the last model.

    Codex reports usage on ``token_usage`` lines that name no model; the model is
    on the preceding ``turn_context`` (or ``session_meta``). Facts are walked in
    ``occurred_at`` order, and each usage fact without a model takes the latest
    model seen so far, starting from ``last_model`` (the session's latest stored
    one, for a turn split across upload batches). Other providers are untouched.
    """
    for fact in sorted(facts, key=lambda f: f.occurred_at):
        if fact.provider != "codex":
            continue
        model = fact.gen_ai_response_model or fact.gen_ai_request_model
        if fact.event_type in _CODEX_MODEL_EVENTS and model:
            last_model = model
        elif (
            fact.event_type == "token_usage"
            and model is None
            and last_model is not None
            and any(getattr(fact, f) is not None for f in USAGE_FIELDS)
        ):
            fact.gen_ai_request_model = last_model
    return last_model
