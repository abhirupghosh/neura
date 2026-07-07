"""Slack command handling for Neura-native knowledge and automation status."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, cast

from neura.intelligence.activity import ActivitySnapshot
from neura.intelligence.automation_control import AutomationControlResult
from neura.intelligence.brief_activity import BriefActivitySnapshot
from neura.intelligence.conversation_activity import ConversationActivitySnapshot
from neura.intelligence.knowledge_store import KnowledgeStoreBucket, KnowledgeStoreSnapshot
from neura.intelligence.memory_query import MemoryQueryResult
from neura.intelligence.reasoning_activity import ReasoningActivitySnapshot
from neura.intelligence.review_queue import ReviewQueueSnapshot
from neura.intelligence.schedule_adoption import ScheduleAdoptionResult
from neura.intelligence.schedule_handoff import ScheduleHandoffResult
from neura.intelligence.schedule_reconciliation import (
    ScheduleOwnershipItem,
    ScheduleReconciliationSnapshot,
)
from neura.intelligence.source_control import (
    SOURCE_REFRESH_KEYS,
    SourceRefreshKey,
    SourceRefreshResult,
)
from neura.intelligence.source_health import (
    SourceHealthItem,
    SourceHealthSnapshot,
    source_health_by_key,
)
from neura.intelligence.status import (
    DataSurface,
    IntelligenceCapability,
    IntelligenceStatus,
    ManagedAutomation,
    SourceCoverage,
)

ScheduleActionCommand = Literal["run", "pause", "resume", "adopt", "handoff"]
SourceRefreshActionCommand = Literal["refresh", "sync"]
MemoryCredentialActionCommand = Literal["status", "revoke"]
ReviewActionCommand = Literal["complete", "dismiss"]
ControlCommand = Literal[
    "status",
    "sources",
    "knowledge",
    "activity",
    "data",
    "conversations",
    "reasoning",
    "briefs",
    "memory",
    "review",
    "automations",
    "schedules",
    "help",
]

_MENTION_RE = re.compile(r"^<@[A-Z0-9]+>\s*")
_MEMORY_QUERY_RE = re.compile(r"^(?:ask\s+memory|memory)\s*:\s*(?P<question>.+)$", re.I | re.S)
_SCHEDULE_ACTION_RE = re.compile(
    r"^(?P<action>run|pause|resume|adopt|handoff)\s+schedule\s*:\s*"
    r"(?P<schedule_key>[A-Za-z0-9][A-Za-z0-9_-]{0,127})$",
    re.I,
)
_SOURCE_REFRESH_RE = re.compile(
    r"^(?P<action>refresh|sync)\s+source\s*:\s*"
    r"(?P<source_key>github|linear|notion|slack|calendar|circleback|briefs|knowledge|operations)$",
    re.I,
)
_SOURCE_REFRESH_ALL_RE = re.compile(
    r"^(?P<action>refresh|sync)\s+(?:all\s+)?sources$",
    re.I,
)
_REVIEW_ACTION_RE = re.compile(
    r"^(?P<action>complete|dismiss)\s+review\s*:\s*"
    r"(?P<review_item_id>[A-Za-z0-9][A-Za-z0-9:_-]{0,127})$",
    re.I,
)
_MEMORY_CREDENTIAL_STATUS_RE = re.compile(
    r"^memory\s+credentials$",
    re.I,
)
_MEMORY_CREDENTIAL_REVOKE_RE = re.compile(
    r"^revoke\s+memory\s+credentials$",
    re.I,
)
_ADMIN_CONTROLS_RE = re.compile(
    r"^admin\s+controls$",
    re.I,
)
_PUBLIC_HELP_HIDDEN_COMMANDS = frozenset(
    {
        "refresh source:<key>",
        "refresh sources",
        "run schedule:<key>",
        "pause schedule:<key>",
        "resume schedule:<key>",
        "adopt schedule:<key>",
        "handoff schedule:<key>",
        "complete review:<item-id>",
        "dismiss review:<item-id>",
    }
)
_COMMAND_ALIASES: dict[str, ControlCommand] = {
    "status": "status",
    "neura status": "status",
    "control status": "status",
    "knowledge status": "status",
    "sources": "sources",
    "source status": "sources",
    "integrations": "sources",
    "knowledge sources": "sources",
    "source map": "sources",
    "ingestion": "sources",
    "ingestion status": "sources",
    "knowledge": "knowledge",
    "knowledge store": "knowledge",
    "materialized knowledge": "knowledge",
    "store": "knowledge",
    "activity": "activity",
    "activity status": "activity",
    "recent activity": "activity",
    "audit trail": "activity",
    "data": "data",
    "data map": "data",
    "data status": "data",
    "data inventory": "data",
    "what data": "data",
    "conversations": "conversations",
    "conversation activity": "conversations",
    "chats": "conversations",
    "chat activity": "conversations",
    "slack chats": "conversations",
    "reasoning": "reasoning",
    "reasoning activity": "reasoning",
    "inference": "reasoning",
    "inference activity": "reasoning",
    "briefs": "briefs",
    "brief activity": "briefs",
    "daily briefs": "briefs",
    "brief status": "briefs",
    "memory": "memory",
    "memory status": "memory",
    "review": "review",
    "reviews": "review",
    "review status": "review",
    "review queue": "review",
    "review queue status": "review",
    "automations": "automations",
    "automation status": "automations",
    "scheduled work": "automations",
    "background work": "automations",
    "cron": "automations",
    "cron status": "automations",
    "schedules": "schedules",
    "schedule status": "schedules",
    "schedule ownership": "schedules",
    "managed schedules": "schedules",
    "help": "help",
    "commands": "help",
}


@dataclass(frozen=True)
class ParsedMemoryQuery:
    """A strict Slack memory question parsed before chat fallback."""

    question: str


@dataclass(frozen=True)
class ParsedScheduleAction:
    """A strict Slack schedule action parsed before chat fallback."""

    action: ScheduleActionCommand
    schedule_key: str


@dataclass(frozen=True)
class ParsedSourceRefresh:
    """A strict Slack source refresh command parsed before chat fallback."""

    action: SourceRefreshActionCommand
    source_key: SourceRefreshKey


@dataclass(frozen=True)
class ParsedSourceRefreshAll:
    """A strict Slack all-sources refresh command parsed before chat fallback."""

    action: SourceRefreshActionCommand


@dataclass(frozen=True)
class ParsedMemoryCredentialAction:
    """A strict memory credential command parsed before chat fallback."""

    action: MemoryCredentialActionCommand


@dataclass(frozen=True)
class ParsedReviewAction:
    """A strict review-item action parsed before chat fallback."""

    action: ReviewActionCommand
    review_item_id: str


@dataclass(frozen=True)
class ParsedAdminControls:
    """A strict hidden admin controls command parsed before chat fallback."""


def parse_control_command(text: str) -> ControlCommand | None:
    """Return a control command only for exact, low-ambiguity phrases."""
    cleaned = _clean_command_text(text)
    cleaned = re.sub(r"\s+", " ", cleaned).lower()
    if cleaned.startswith("/"):
        cleaned = cleaned[1:].strip()
    if cleaned.startswith("neura "):
        cleaned = cleaned.removeprefix("neura ").strip()
    return _COMMAND_ALIASES.get(cleaned)


def parse_memory_query(text: str) -> ParsedMemoryQuery | None:
    """Parse colon-prefixed memory questions without capturing free-form chat."""

    cleaned = _clean_command_text(text)
    if cleaned.startswith("/"):
        cleaned = cleaned[1:].strip()
    if cleaned.lower().startswith("neura "):
        cleaned = cleaned[6:].strip()
    match = _MEMORY_QUERY_RE.fullmatch(cleaned)
    if not match:
        return None
    question = re.sub(r"\s+", " ", match.group("question").strip())
    return ParsedMemoryQuery(question=question) if question else None


def parse_schedule_action(text: str) -> ParsedScheduleAction | None:
    """Parse exact schedule action commands without capturing free-form chat."""

    cleaned = _clean_command_text(text)
    if cleaned.startswith("/"):
        cleaned = cleaned[1:].strip()
        if not cleaned.lower().startswith("neura "):
            return None
        cleaned = cleaned[6:].strip()
    elif cleaned.lower().startswith("neura "):
        return None
    cleaned = re.sub(r"\s+", " ", cleaned)
    match = _SCHEDULE_ACTION_RE.fullmatch(cleaned)
    if not match:
        return None
    action = match.group("action").lower()
    if action not in {"run", "pause", "resume", "adopt", "handoff"}:
        return None
    return ParsedScheduleAction(
        action=cast(ScheduleActionCommand, action),
        schedule_key=match.group("schedule_key").lower(),
    )


def parse_source_refresh(text: str) -> ParsedSourceRefresh | None:
    """Parse exact source refresh commands without capturing free-form chat."""

    cleaned = _clean_command_text(text)
    if cleaned.startswith("/"):
        cleaned = cleaned[1:].strip()
    if cleaned.lower().startswith("neura "):
        cleaned = cleaned[6:].strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    match = _SOURCE_REFRESH_RE.fullmatch(cleaned)
    if not match:
        return None
    action = match.group("action").lower()
    source_key = match.group("source_key").lower()
    if action not in {"refresh", "sync"} or source_key not in SOURCE_REFRESH_KEYS:
        return None
    return ParsedSourceRefresh(
        action=cast(SourceRefreshActionCommand, action),
        source_key=cast(SourceRefreshKey, source_key),
    )


def parse_source_refresh_all(text: str) -> ParsedSourceRefreshAll | None:
    """Parse exact all-sources refresh commands without capturing free-form chat."""

    cleaned = _clean_command_text(text)
    if cleaned.startswith("/"):
        cleaned = cleaned[1:].strip()
    if cleaned.lower().startswith("neura "):
        cleaned = cleaned[6:].strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    match = _SOURCE_REFRESH_ALL_RE.fullmatch(cleaned)
    if not match:
        return None
    action = match.group("action").lower()
    if action not in {"refresh", "sync"}:
        return None
    return ParsedSourceRefreshAll(action=cast(SourceRefreshActionCommand, action))


def parse_memory_credential_action(text: str) -> ParsedMemoryCredentialAction | None:
    """Parse exact memory credential admin commands without accepting secrets."""

    cleaned = _clean_command_text(text)
    if cleaned.startswith("/"):
        cleaned = cleaned[1:].strip()
    if cleaned.lower().startswith("neura "):
        cleaned = cleaned[6:].strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if _MEMORY_CREDENTIAL_STATUS_RE.fullmatch(cleaned):
        return ParsedMemoryCredentialAction(action="status")
    if _MEMORY_CREDENTIAL_REVOKE_RE.fullmatch(cleaned):
        return ParsedMemoryCredentialAction(action="revoke")
    return None


def parse_review_action(text: str) -> ParsedReviewAction | None:
    """Parse exact owner-scoped review item action commands."""

    cleaned = _clean_command_text(text)
    slash_wrapped = False
    if cleaned.startswith("/"):
        slash_wrapped = True
        cleaned = cleaned[1:].strip()
        if not cleaned.lower().startswith("neura "):
            return None
    if slash_wrapped and cleaned.lower().startswith("neura "):
        cleaned = cleaned[6:].strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    match = _REVIEW_ACTION_RE.fullmatch(cleaned)
    if not match:
        return None
    action = match.group("action").lower()
    if action not in {"complete", "dismiss"}:
        return None
    return ParsedReviewAction(
        action=cast(ReviewActionCommand, action),
        review_item_id=match.group("review_item_id"),
    )


def parse_admin_controls(text: str) -> ParsedAdminControls | None:
    """Parse the hidden admin command inventory without accepting arguments."""

    cleaned = _clean_command_text(text)
    if cleaned.startswith("/"):
        cleaned = cleaned[1:].strip()
        if not cleaned.lower().startswith("neura "):
            return None
    if cleaned.lower().startswith("neura "):
        cleaned = cleaned[6:].strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if _ADMIN_CONTROLS_RE.fullmatch(cleaned):
        return ParsedAdminControls()
    return None


def render_control_response(command: ControlCommand, status: IntelligenceStatus) -> str:
    if command == "sources":
        return render_sources_response(status)
    if command == "knowledge":
        return _render_knowledge_status(status)
    if command == "data":
        return _render_data(status)
    if command == "conversations":
        return _render_conversations_status(status)
    if command == "reasoning":
        return _render_reasoning_status(status)
    if command == "briefs":
        return _render_briefs_status(status)
    if command == "memory":
        return _render_memory(status)
    if command == "review":
        return _render_review(status)
    if command == "automations":
        return _render_automations(status)
    if command == "schedules":
        return _render_schedules_status(status)
    if command == "help":
        return _render_help(status)
    return _render_status(status)


def render_sources_response(
    status: IntelligenceStatus,
    snapshot: SourceHealthSnapshot | None = None,
) -> str:
    lines = [
        "*Neura sources*",
        *_capability_lines(
            status,
            {"slack_conversations", "source_bindings", "ingestion_queue", "knowledge_graph"},
        ),
        "",
        "*Source coverage*",
        *[_format_source_coverage(source) for source in status.source_coverage],
    ]
    if snapshot is not None:
        lines.extend(
            [
                "",
                f"*Recent source activity (last {snapshot.activity_window_days} days)*",
                *_source_activity_lines(status, snapshot),
            ]
        )
    lines.extend(
        [
            "",
            "*Managed schedule coverage*",
            *_source_schedule_coverage_lines(status),
            "",
            "*Organization scope*",
            "- Shared source bindings, source events, and knowledge entities.",
            "- Data moves through webhooks, polling jobs, manual resyncs, "
            "and scheduled automation runs.",
        ]
    )
    return "\n".join(lines)


def render_knowledge_store_response(snapshot: KnowledgeStoreSnapshot) -> str:
    lines = [
        "*Neura knowledge store*",
        f"- Entities: {snapshot.total_entities}",
        f"- Relationships: {snapshot.total_relationships}",
        f"- Facts: {snapshot.total_facts}",
        f"- Needs refresh: {snapshot.dirty_entities}",
    ]
    if snapshot.latest_entity_at:
        lines.append(f"- Last materialized: {snapshot.latest_entity_at}")
    if snapshot.entity_types:
        lines.extend(
            ["", "*Entity inventory*", *_knowledge_bucket_lines(snapshot.entity_types[:8])]
        )
    if snapshot.sources:
        lines.extend(["", "*Source inventory*", *_knowledge_bucket_lines(snapshot.sources[:8])])
    if snapshot.unavailable:
        labels = ", ".join(_knowledge_store_label(store) for store in snapshot.unavailable)
        lines.extend(["", f"- Unavailable: {labels}."])
    lines.extend(
        [
            "",
            "- Output is aggregate metadata only; entity contents, source identifiers, "
            "facts, relationship details, personal rows, runtime details, and secrets "
            "stay hidden.",
        ]
    )
    return "\n".join(lines)


def render_activity_response(snapshot: ActivitySnapshot) -> str:
    lines = ["*Neura activity*"]
    if snapshot.items:
        for item in snapshot.items[:10]:
            when = f" at {item.occurred_at}" if item.occurred_at else ""
            lines.append(
                f"- {item.label}: {_status_label(item.status)}{when} ({item.scope}; {item.detail})"
            )
    else:
        lines.append("- No recent activity is visible from Neura's metadata stores.")
    if snapshot.unavailable:
        labels = ", ".join(_activity_store_label(store) for store in snapshot.unavailable)
        lines.extend(["", f"- Unavailable: {labels}."])
    lines.extend(
        [
            "",
            "- Activity output is metadata-only; source contents, prompts, commands, "
            "paths, and secrets stay hidden.",
        ]
    )
    return "\n".join(lines)


def render_conversation_activity_response(snapshot: ConversationActivitySnapshot) -> str:
    lines = ["*Neura conversations*"]
    if snapshot.items:
        for item in snapshot.items[:10]:
            when = f" at {item.last_activity_at}" if item.last_activity_at else ""
            lines.append(
                f"- {item.label}: {_status_label(item.status)}{when} "
                f"({item.scope}; {item.message_count} messages; {item.detail})"
            )
    else:
        lines.append("- No conversation metadata is visible for your Neura user.")
    if snapshot.unavailable:
        labels = ", ".join(_conversation_store_label(store) for store in snapshot.unavailable)
        lines.extend(["", f"- Unavailable: {labels}."])
    lines.extend(
        [
            "",
            "- Output is metadata-only; transcripts, prompts, Slack message text, "
            "thread ids, channel names, paths, and secrets stay hidden.",
        ]
    )
    return "\n".join(lines)


def render_reasoning_activity_response(snapshot: ReasoningActivitySnapshot) -> str:
    lines = ["*Neura reasoning activity*"]
    if snapshot.items:
        for item in snapshot.items[:10]:
            when = f" at {item.occurred_at}" if item.occurred_at else ""
            lines.append(
                f"- {item.label}: {_status_label(item.status)}{when} "
                f"({item.scope}; {item.total_tokens} tokens; "
                f"{item.reasoning_tokens} reasoning tokens; {item.detail})"
            )
    else:
        lines.append("- No reasoning metadata is visible for your Neura user.")
    if snapshot.unavailable:
        labels = ", ".join(_reasoning_store_label(store) for store in snapshot.unavailable)
        lines.extend(["", f"- Unavailable: {labels}."])
    lines.extend(
        [
            "",
            "- Output is metadata-only; prompts, internal request details, "
            "sensitive runtime details, paths, and secrets stay hidden.",
        ]
    )
    return "\n".join(lines)


def render_brief_activity_response(snapshot: BriefActivitySnapshot) -> str:
    lines = ["*Neura briefs*"]
    if snapshot.items:
        for item in snapshot.items[:10]:
            when = f" at {item.occurred_at}" if item.occurred_at else ""
            lines.append(
                f"- {item.label}: {_status_label(item.status)}{when} ({item.scope}; {item.detail})"
            )
    else:
        lines.append("- No brief metadata is visible for your Neura user.")
    if snapshot.unavailable:
        labels = ", ".join(_brief_store_label(store) for store in snapshot.unavailable)
        lines.extend(["", f"- Unavailable: {labels}."])
    lines.extend(
        [
            "",
            "- Output is metadata-only; brief contents, meeting titles, run details, "
            "prompts, paths, and secrets stay hidden.",
        ]
    )
    return "\n".join(lines)


def render_review_queue_response(
    snapshot: ReviewQueueSnapshot,
    status: IntelligenceStatus,
    *,
    review_control_enabled: bool = False,
) -> str:
    lines = ["*Neura review queue*", *_capability_lines(status, {"review_queue"})]
    lines.extend(["", "*Owned review metadata*"])
    if snapshot.status == "ready":
        if snapshot.open_count:
            lines.append(f"- Open review items: {snapshot.open_count}")
            lines.append(f"- Suggested: {snapshot.suggested_count}")
            lines.append(f"- Active: {snapshot.active_count}")
            lines.append(f"- Snoozed: {snapshot.snoozed_count}")
            if snapshot.other_count:
                lines.append(f"- Other open states: {snapshot.other_count}")
            lines.append(f"- Overdue: {snapshot.overdue_count}")
            lines.append(f"- Due soon: {snapshot.due_soon_count}")
            if snapshot.latest_item_at:
                lines.append(f"- Latest item metadata update: {snapshot.latest_item_at}")
        else:
            lines.append("- No open review items are visible for your Neura user.")
    elif snapshot.status == "not_configured":
        lines.append("- Review item storage is not configured in this environment.")
    else:
        lines.append("- Review item metadata is temporarily unavailable.")

    if snapshot.unavailable:
        labels = ", ".join(_review_store_label(store) for store in snapshot.unavailable)
        lines.extend(["", f"- Unavailable: {labels}."])
    lines.extend(["", "*Review controls*"])
    if review_control_enabled:
        lines.extend(
            [
                "- Review item controls: on",
                "- `complete review:<item-id>`",
                "- `dismiss review:<item-id>`",
            ]
        )
    else:
        lines.append("- Review item controls: off")
    lines.extend(
        [
            "",
            "*User scope*",
            "- Captured commitments, brief actions, and review decisions stay user-scoped.",
            "",
            "*Organization inputs*",
            "- Automation review gates can add review work, but they do not change item ownership.",
            "- Review output is metadata-only; item titles, notes, source contents, prompts, "
            "commands, paths, and secrets stay hidden.",
        ]
    )
    return "\n".join(lines)


def render_review_action_response(*, status: str) -> str:
    lines = ["*Neura review control*"]
    if status == "disabled":
        lines.append("- Review item controls are not enabled in this environment.")
    elif status == "not_configured":
        lines.append("- Review item storage is not configured in this environment.")
    elif status == "not_found":
        lines.append("- Review item was not found for your Neura user.")
    elif status == "unavailable":
        lines.append("- Review item control is temporarily unavailable.")
    elif status == "completed":
        lines.append("- Review item completed.")
    elif status == "dismissed":
        lines.append("- Review item dismissed.")
    else:
        lines.append("- Review item control state is unavailable.")
    lines.extend(
        [
            "",
            "- Output is control metadata only; item titles, notes, source contents, "
            "prompts, paths, and secrets stay hidden.",
        ]
    )
    return "\n".join(lines)


def render_schedule_action_response(result: AutomationControlResult) -> str:
    lines = ["*Neura schedule control*"]
    if result.status == "queued":
        run_state = "queued" if result.enqueued else "created but not queued"
        lines.append(f"- Schedule run {run_state}.")
    elif result.status == "updated":
        action = "paused" if result.action == "pause" else "resumed"
        lines.append(f"- Schedule {action}.")
    elif result.status == "not_configured":
        lines.append("- Schedule controls are not configured in this environment.")
    elif result.status == "not_found":
        lines.append("- Schedule not found or not controllable in Neura.")
    elif result.status == "not_authorized":
        lines.append("- You are not authorized to control that schedule.")
    else:
        lines.append("- Schedule control is temporarily unavailable.")
    lines.extend(
        [
            "",
            "- Output is control metadata only; schedule internals, inputs, prompts, "
            "commands, paths, and secrets stay hidden.",
        ]
    )
    return "\n".join(lines)


def render_schedule_adoption_response(result: ScheduleAdoptionResult) -> str:
    lines = ["*Neura schedule adoption*"]
    if result.status == "adopted":
        lines.append("- Schedule adoption recorded in Neura.")
        lines.append("- Execution handoff is pending; the adopted row stays paused.")
    elif result.status == "already_adopted":
        lines.append("- Schedule is already represented by Neura.")
    elif result.status == "not_enabled":
        lines.append("- Schedule adoption controls are not enabled in this environment.")
    elif result.status == "not_configured":
        lines.append("- Schedule adoption controls are not configured in this environment.")
    elif result.status == "not_found":
        lines.append("- Schedule was not found in the current ownership map.")
    elif result.status == "not_authorized":
        lines.append("- You are not authorized to adopt organization schedules.")
    elif result.status == "not_adoption_candidate":
        lines.append("- Schedule is not an adoption candidate.")
    elif result.status == "ambiguous":
        lines.append("- Schedule key is ambiguous; review schedule ownership before retrying.")
    elif result.status == "unsupported_schedule":
        lines.append("- Schedule timing is not yet supported for Neura adoption.")
    else:
        lines.append("- Schedule adoption is temporarily unavailable.")
    lines.extend(
        [
            "",
            "- Output is control metadata only; schedule internals, inputs, prompts, "
            "commands, paths, automation ids, and secrets stay hidden.",
        ]
    )
    return "\n".join(lines)


def render_schedule_handoff_response(result: ScheduleHandoffResult) -> str:
    lines = ["*Neura schedule handoff*"]
    if result.status == "configured":
        lines.append("- Schedule handoff is configured in Neura.")
        lines.append("- Schedule control will target the validated execution row.")
    elif result.status == "already_configured":
        lines.append("- Schedule handoff is already configured in Neura.")
    elif result.status == "not_enabled":
        lines.append("- Schedule handoff controls are not enabled in this environment.")
    elif result.status == "not_configured":
        lines.append("- Schedule handoff controls are not configured in this environment.")
    elif result.status == "not_found":
        lines.append("- Adopted schedule record was not found.")
    elif result.status == "not_authorized":
        lines.append("- You are not authorized to configure schedule handoff.")
    elif result.status == "target_not_found":
        lines.append("- Matching Neura execution row was not found.")
    elif result.status == "ambiguous":
        lines.append(
            "- Schedule key matched multiple rows; review schedule ownership before retrying."
        )
    else:
        lines.append("- Schedule handoff is temporarily unavailable.")
    lines.extend(
        [
            "",
            "- Output is control metadata only; schedule internals, inputs, prompts, "
            "commands, paths, automation ids, and secrets stay hidden.",
        ]
    )
    return "\n".join(lines)


def render_source_refresh_response(result: SourceRefreshResult) -> str:
    lines = ["*Neura source refresh*"]
    source_label = _source_key_label(result.source_key)
    if result.status == "queued":
        refresh_state = "queued" if result.enqueued else "created but not queued"
        lines.append(f"- {source_label} refresh {refresh_state}.")
    elif result.status == "not_configured":
        lines.append("- Source refresh controls are not configured in this environment.")
    elif result.status == "not_found":
        lines.append(f"- No configured {source_label} refresh automation was found.")
    elif result.status == "not_authorized":
        lines.append("- You are not authorized to refresh organization sources.")
    elif result.status == "ambiguous":
        lines.append(
            f"- More than one {source_label} refresh automation matched; "
            "tighten the Neura schedule/source mapping before retrying."
        )
    elif result.status == "needs_review":
        lines.append(
            f"- {source_label} refresh needs bounded configuration review before it can run."
        )
    else:
        lines.append("- Source refresh is temporarily unavailable.")
    lines.extend(
        [
            "",
            "- Output is control metadata only; source contents, prompts, commands, "
            "paths, and secrets stay hidden.",
        ]
    )
    return "\n".join(lines)


def render_source_refresh_all_response(results: tuple[SourceRefreshResult, ...]) -> str:
    lines = ["*Neura source refresh*"]
    if results:
        lines.append("*Sources*")
        for result in results:
            lines.append(
                f"- {_source_key_label(result.source_key)}: "
                f"{_source_refresh_result_summary(result)}."
            )
    else:
        lines.append("- No source refresh results are available.")
    lines.extend(
        [
            "",
            "- Output is control metadata only; source contents, prompts, commands, "
            "paths, run ids, automation ids, and secrets stay hidden.",
        ]
    )
    return "\n".join(lines)


def render_schedule_reconciliation_response(snapshot: ScheduleReconciliationSnapshot) -> str:
    lines = ["*Neura schedule ownership*"]
    if snapshot.status == "disabled":
        lines.append("- Schedule ownership is not enabled in this environment.")
    elif snapshot.status == "not_configured":
        lines.append(
            "- Schedule ownership can see managed schedules, "
            "but schedule controls are not configured."
        )
    elif snapshot.status == "unavailable":
        lines.append("- Schedule ownership metadata is temporarily unavailable.")

    if snapshot.items:
        lines.extend(["", "*Decision summary*", _format_schedule_summary(snapshot)])
        lines.extend(["", "*Ownership map*"])
        for item in snapshot.items[:8]:
            lines.append(_format_schedule_ownership_item(item))
        if len(snapshot.items) > 8:
            lines.append(f"- plus {len(snapshot.items) - 8} more")
    elif snapshot.status == "ready":
        lines.append("- No schedules are visible from Neura metadata.")

    if snapshot.unavailable:
        labels = ", ".join(_schedule_store_label(store) for store in snapshot.unavailable)
        lines.extend(["", f"- Unavailable: {labels}."])
    lines.extend(
        [
            "",
            "- Output is schedule metadata only; source contents and sensitive "
            "operational details stay hidden.",
        ]
    )
    return "\n".join(lines)


def _render_status(status: IntelligenceStatus) -> str:
    capability_lines = [
        f"- {_cap.label}: {_status_label(_cap.status)}" for _cap in status.capabilities
    ]
    return "\n".join(
        [
            "*Neura status*",
            f"- Intelligence: {_flag_label(status.flags['intelligence'])}",
            f"- Slack control: {_flag_label(status.flags['slack_control'])}",
            f"- Automation controls: {_flag_label(status.flags['automation_control'])}",
            f"- Source refresh controls: {_flag_label(status.flags['source_refresh'])}",
            f"- Schedule ownership: {_flag_label(status.flags['schedule_reconciliation'])}",
            f"- Memory answers: {_flag_label(status.flags['memory_query'])}",
            "",
            "*Capabilities*",
            *capability_lines,
            "",
            "Use `sources`, `knowledge`, `activity`, `data`, `memory`, `review`, "
            "`reasoning`, `briefs`, `automations`, `conversations`, `schedules`, "
            "or `help` for more detail.",
        ]
    )


def _render_sources(status: IntelligenceStatus) -> str:
    return render_sources_response(status)


def _render_knowledge_status(status: IntelligenceStatus) -> str:
    keys = {"knowledge_store", "knowledge_graph", "ingestion_queue", "source_bindings"}
    return "\n".join(
        [
            "*Neura knowledge store*",
            *_capability_lines(status, keys),
            "",
            "*Organization scope*",
            "- Materialized knowledge inventory is visible as aggregate counts.",
            "- Entity contents, source identifiers, facts, relationship details, and "
            "personal rows stay hidden.",
        ]
    )


def _render_memory(status: IntelligenceStatus) -> str:
    keys = {"conversation_memory", "memory_answers", "knowledge_graph"}
    memory_capability = _capability_by_key(status, "memory_answers")
    return "\n".join(
        [
            "*Neura memory*",
            *_capability_lines(status, keys),
            *(
                ["", "*Readiness*", f"- {memory_capability.detail}"]
                if memory_capability is not None
                else []
            ),
            "",
            "*User scope*",
            "- Conversation memory, preferences, and identity links.",
            "- Slack mentions, DMs, and chat turns stay user-scoped.",
        ]
    )


def _render_conversations_status(status: IntelligenceStatus) -> str:
    keys = {"conversation_memory", "slack_conversations"}
    return "\n".join(
        [
            "*Neura conversations*",
            *_capability_lines(status, keys),
            "",
            "*User scope*",
            "- Chat and Slack thread metadata stays keyed to your Neura identity.",
            "- Use `conversations` from Slack or the Intelligence page for recent metadata.",
        ]
    )


def _render_reasoning_status(status: IntelligenceStatus) -> str:
    keys = {"reasoning_activity", "reasoning_tools", "memory_answers"}
    return "\n".join(
        [
            "*Neura reasoning*",
            *_capability_lines(status, keys),
            "",
            "*User scope*",
            "- Recent inference metadata stays keyed to your Neura identity.",
            "- Prompts, internal request details, sensitive runtime details, paths, "
            "and secrets stay hidden.",
        ]
    )


def _render_briefs_status(status: IntelligenceStatus) -> str:
    keys = {"brief_activity", "review_queue", "automations"}
    return "\n".join(
        [
            "*Neura briefs*",
            *_capability_lines(status, keys),
            "",
            "*Scope*",
            "- Meeting brief delivery metadata stays owner-scoped.",
            "- Organization-visible brief automation metadata stays marked with item-level scope.",
            "- Meeting titles, source excerpts, prompts, paths, and secrets stay hidden.",
        ]
    )


def _render_review(status: IntelligenceStatus) -> str:
    keys = {"review_queue", "automations", "conversation_memory"}
    return "\n".join(
        [
            "*Neura review queue*",
            *_capability_lines(status, keys),
            "",
            "*User scope*",
            "- Captured commitments, brief actions, and review decisions stay user-scoped.",
            "",
            "*Organization inputs*",
            "- Automation review gates can add review work, but they do not change item ownership.",
            "- Review output is metadata-only; source contents, prompts, commands, "
            "paths, and secrets stay hidden.",
        ]
    )


def _render_data(status: IntelligenceStatus) -> str:
    lines = ["*Neura data map*"]
    for surface in status.data_surfaces:
        lines.extend(
            [
                _format_data_surface(surface),
                f"  - records: {', '.join(surface.records)}",
                f"  - receives: {', '.join(surface.receives)}",
                f"  - controls: {', '.join(surface.controls)}",
            ]
        )
    lines.extend(
        [
            "",
            "*Slack control paths*",
            *_data_control_lines(status),
            "",
            "*Boundaries*",
            "- Product surfaces show Neura-owned labels and scoped status only.",
            "- Secrets, prompts, commands, local paths, and provider internals stay hidden.",
        ]
    )
    return "\n".join(lines)


def _data_control_lines(status: IntelligenceStatus) -> list[str]:
    automations_enabled = bool(status.flags.get("automations"))
    source_refresh = _flag_label(automations_enabled and bool(status.flags.get("source_refresh")))
    automation_control = _flag_label(
        automations_enabled and bool(status.flags.get("automation_control"))
    )
    schedule_map = _flag_label(bool(status.flags.get("schedule_reconciliation")))
    memory_capability = _capability_by_key(status, "memory_answers")
    memory_answers = (
        _status_label(memory_capability.status)
        if memory_capability is not None
        else _flag_label(bool(status.flags.get("memory_query")))
    )
    memory_credentials = _flag_label(bool(status.flags.get("memory_credentials")))
    return [
        "- Source events: inspect with `sources`; refresh control "
        f"{source_refresh} when enabled and authorized.",
        "- Knowledge entities: inspect with `knowledge`; updates follow source refreshes "
        "and scheduled materialization.",
        "- User memory: inspect with `memory`; memory answer readiness "
        f"{memory_answers}; credential metadata feature {memory_credentials} for admins "
        "when the store is configured.",
        "- Review queue: inspect with `review`; item completion and dismissal are "
        "separately gated owner controls.",
        "- Automation activity: inspect with `automations` and `schedules`; "
        f"automation control {automation_control}; schedule map {schedule_map}.",
        "- Control activity: inspect with `activity`; audit output remains metadata-only.",
    ]


def render_memory_query_response(result: MemoryQueryResult) -> str:
    """Render a memory query answer for Slack without provider implementation terms."""

    lines = ["*Neura memory answer*", result.answer]
    if result.citations:
        lines.extend(["", "*Citations*"])
        for citation in result.citations[:5]:
            lines.append(f"- {citation.title}: {citation.source} ({citation.scope})")
    if result.status != "ready":
        lines.extend(["", f"- Status: {_memory_query_status_label(result.status)}"])
    return "\n".join(lines)


def render_memory_credential_response(
    *,
    action: MemoryCredentialActionCommand,
    status: dict[str, object],
) -> str:
    """Render secrets-free memory credential status for Slack."""

    lines = ["*Neura memory credentials*"]
    configured = bool(status.get("configured"))
    revoked = bool(status.get("revoked"))
    if action == "revoke":
        lines.append(
            "- Stored memory credentials were revoked."
            if revoked
            else "- No active memory credentials were available to revoke."
        )
    elif configured:
        lines.append("- Stored memory credentials are configured.")
    elif revoked:
        lines.append("- Stored memory credentials are revoked.")
    else:
        lines.append("- Stored memory credentials are not configured.")

    lines.append(
        "- Token endpoint: "
        f"{'configured' if status.get('token_url_configured') else 'not configured'}."
    )
    lines.append(
        f"- Scope: {'configured' if status.get('scope_configured') else 'not configured'}."
    )
    client_suffix = status.get("client_id_suffix")
    if isinstance(client_suffix, str) and client_suffix:
        lines.append(f"- Client identifier suffix: ...{client_suffix}.")
    updated_at = status.get("updated_at")
    if updated_at is not None:
        lines.append(f"- Last metadata update: {_safe_metadata_time(updated_at)}.")
    revoked_at = status.get("revoked_at")
    if revoked_at is not None:
        lines.append(f"- Revoked metadata update: {_safe_metadata_time(revoked_at)}.")
    policy_lines = _memory_policy_lines(status)
    if policy_lines:
        lines.extend(["", "*Policy summary*", _memory_policy_summary_line(status)])
        lines.extend(["", "*Policy readiness*", *policy_lines])
    lines.extend(
        [
            "",
            "- Output is credential metadata only; token URLs, client ids, client "
            "secrets, scopes, provider internals, paths, and raw errors stay hidden.",
        ]
    )
    return "\n".join(lines)


def _memory_policy_lines(status: dict[str, object]) -> list[str]:
    raw_requirements = status.get("policy_requirements")
    if not isinstance(raw_requirements, list):
        return []
    lines: list[str] = []
    for requirement in raw_requirements:
        if not isinstance(requirement, dict):
            continue
        key = str(requirement.get("key") or "")
        requirement_status = str(requirement.get("status") or "")
        policy = _memory_policy_copy(key, requirement_status)
        if policy is None:
            continue
        label, status_label, detail = policy
        lines.append(f"- {label}: {status_label}; {detail}")
    return lines


def _memory_policy_summary_line(status: dict[str, object]) -> str:
    summary = _memory_policy_summary(status)
    return (
        f"- Ready: {summary['ready']}; needs setup: {summary['needs_setup']}; "
        f"needs review: {summary['needs_review']}. "
        f"Next review: {_memory_policy_next_review_label(summary['next_review'])}."
    )


def _memory_policy_summary(status: dict[str, object]) -> dict[str, int | str]:
    raw_summary = status.get("policy_summary")
    if isinstance(raw_summary, dict):
        return {
            "ready": _safe_count(raw_summary.get("ready")),
            "needs_setup": _safe_count(raw_summary.get("needs_setup")),
            "needs_review": _safe_count(raw_summary.get("needs_review")),
            "next_review": _safe_next_review(raw_summary.get("next_review")),
        }
    requirements = status.get("policy_requirements")
    if not isinstance(requirements, list):
        return {"ready": 0, "needs_setup": 0, "needs_review": 0, "next_review": "none"}
    ready = 0
    needs_setup = 0
    needs_review = 0
    statuses: dict[str, str] = {}
    for item in requirements:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "")
        item_status = str(item.get("status") or "")
        statuses[key] = item_status
        if item_status == "ready":
            ready += 1
        elif item_status == "needs_setup":
            needs_setup += 1
        elif item_status == "needs_review":
            needs_review += 1
    return {
        "ready": ready,
        "needs_setup": needs_setup,
        "needs_review": needs_review,
        "next_review": _memory_policy_next_review(statuses),
    }


def _memory_policy_next_review(statuses: dict[str, str]) -> str:
    if statuses.get("credential_provisioning") == "needs_setup":
        return "credential_setup"
    if statuses.get("audit_trail") == "needs_review":
        return "audit_review"
    if statuses.get("data_residency") == "needs_review":
        return "data_residency_review"
    if any(status == "needs_review" for status in statuses.values()):
        return "policy_review"
    return "none"


def _memory_policy_next_review_label(status: int | str) -> str:
    labels = {
        "none": "none",
        "credential_setup": "store approved access",
        "audit_review": "confirm audit metadata",
        "data_residency_review": "approve memory persistence boundary",
        "policy_review": "review policy readiness",
    }
    return labels.get(str(status), "review policy readiness")


def _safe_count(value: object) -> int:
    return value if isinstance(value, int) and value >= 0 else 0


def _safe_next_review(value: object) -> str:
    rendered = str(value or "")
    allowed = {
        "none",
        "credential_setup",
        "audit_review",
        "data_residency_review",
        "policy_review",
    }
    return rendered if rendered in allowed else "policy_review"


def _memory_policy_copy(key: str, status: str) -> tuple[str, str, str] | None:
    copies = {
        ("credential_provisioning", "ready"): (
            "Credential provisioning",
            "ready",
            "stored access is configured",
        ),
        ("credential_provisioning", "needs_setup"): (
            "Credential provisioning",
            "needs setup",
            "store approved access before enabling memory answers",
        ),
        ("timeout_posture", "ready"): (
            "Timeout posture",
            "ready",
            "memory answers use Neura request timeouts",
        ),
        ("audit_trail", "ready"): (
            "Audit trail",
            "ready",
            "control activity metadata is available",
        ),
        ("audit_trail", "needs_review"): (
            "Audit trail",
            "needs review",
            "control activity metadata is not visible",
        ),
        ("data_residency", "needs_review"): (
            "Data residency",
            "needs review",
            "allowed memory persistence still needs approval",
        ),
        ("data_residency", "ready"): (
            "Data residency",
            "ready",
            "approved Neura residency boundary is in effect",
        ),
    }
    return copies.get((key, status))


def render_admin_controls_response(
    *,
    source_refresh_enabled: bool,
    automation_control_enabled: bool,
    schedule_control_enabled: bool,
    schedule_adoption_enabled: bool,
    schedule_handoff_enabled: bool,
    memory_credentials_enabled: bool,
) -> str:
    """Render the admin-only Slack command inventory without runtime details."""

    lines = [
        "*Neura admin controls*",
        f"- Source refresh: {_flag_label(source_refresh_enabled)}",
        f"- Schedule control: {_flag_label(schedule_control_enabled)}",
        f"- Schedule adoption: {_flag_label(schedule_adoption_enabled)}",
        f"- Schedule handoff: {_flag_label(schedule_handoff_enabled)}",
        f"- Memory credential control: {_flag_label(memory_credentials_enabled)}",
        "",
        "*Commands*",
    ]
    if source_refresh_enabled:
        lines.extend(
            [
                "- `refresh source:github` / `refresh source:linear` / "
                "`refresh source:notion` / `refresh source:slack`",
                "- `refresh source:calendar` / `refresh source:circleback` / "
                "`refresh source:briefs` / `refresh source:knowledge` / "
                "`refresh source:operations`",
                "- `refresh sources`",
            ]
        )
    if schedule_control_enabled:
        lines.extend(
            [
                "- `schedules`",
                "- `run schedule:<schedule-key>`",
                "- `pause schedule:<schedule-key>` / `resume schedule:<schedule-key>`",
            ]
        )
    if schedule_adoption_enabled:
        lines.append("- `adopt schedule:<schedule-key>`")
    if schedule_handoff_enabled:
        lines.append("- `handoff schedule:<schedule-key>`")
    if memory_credentials_enabled:
        lines.extend(["- `memory credentials`", "- `revoke memory credentials`"])
    if len(lines) == 8:
        lines.append("- No admin control commands are enabled in this environment.")
    lines.extend(
        [
            "",
            "- Output is control metadata only; source contents, raw automation ids, "
            "run ids, prompts, runtime paths, and secrets stay hidden.",
        ]
    )
    return "\n".join(lines)


def _render_automations(status: IntelligenceStatus) -> str:
    keys = {"automations", "ingestion_queue", "reasoning_tools"}
    automation_lines = [
        (
            f"- {automation.name}: "
            f"{_automation_state(automation.enabled, automation.state, automation.last_status)}"
            f"{_automation_sources(automation)}"
            f"{_automation_timing(automation)}"
            f" ({automation.schedule or 'unscheduled'})"
        )
        for automation in status.managed_automations[:5]
    ]
    if len(status.managed_automations) > 5:
        automation_lines.append(f"- plus {len(status.managed_automations) - 5} more")
    if not automation_lines:
        automation_lines = ["- No managed schedules are visible from the local manifest."]
    return "\n".join(
        [
            "*Neura automations*",
            *_capability_lines(status, keys),
            "",
            "*Managed schedules*",
            *automation_lines,
            "",
            f"- Scheduled automations: {_flag_label(status.flags['automations'])}",
            f"- Automation controls: {_flag_label(status.flags['automation_control'])}",
            f"- Source refresh controls: {_flag_label(status.flags['source_refresh'])}",
            f"- Source polling: {_flag_label(status.flags['source_polling'])}",
            "- Secrets and tokens are never shown in Slack.",
        ]
    )


def _render_schedules_status(status: IntelligenceStatus) -> str:
    return "\n".join(
        [
            "*Neura schedule ownership*",
            f"- Schedule ownership: {_flag_label(status.flags['schedule_reconciliation'])}",
            f"- Scheduled automations: {_flag_label(status.flags['automations'])}",
            f"- Automation controls: {_flag_label(status.flags['automation_control'])}",
            "",
            "Use `schedules` when schedule ownership is enabled for the full map.",
        ]
    )


def _render_help(status: IntelligenceStatus) -> str:
    lines = [
        f"- `{command.name}`: {command.description}"
        for command in status.commands
        if command.name not in _PUBLIC_HELP_HIDDEN_COMMANDS
    ]
    return "\n".join(["*Neura commands*", *lines])


def _safe_metadata_time(value: object) -> str:
    rendered: object = None
    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat):
        try:
            rendered = isoformat()
        except Exception:
            rendered = None
    elif isinstance(value, str):
        rendered = value
    if isinstance(rendered, str) and re.fullmatch(r"[0-9T:Z+.\- ]{8,40}", rendered):
        return rendered
    return "available"


def _capability_lines(status: IntelligenceStatus, keys: set[str]) -> list[str]:
    by_key = {capability.key: capability for capability in status.capabilities}
    return [_format_capability(by_key[key]) for key in sorted(keys) if key in by_key]


def _capability_by_key(status: IntelligenceStatus, key: str) -> IntelligenceCapability | None:
    return next(
        (capability for capability in status.capabilities if capability.key == key),
        None,
    )


def _format_capability(capability: IntelligenceCapability) -> str:
    signals = ", ".join(capability.signals)
    return f"- {capability.label}: {_status_label(capability.status)} ({signals})"


def _format_source_coverage(source: SourceCoverage) -> str:
    signals = ", ".join(source.signals)
    return (
        f"- {source.label}: ingest {_status_label(source.ingest_status)}, "
        f"knowledge {_status_label(source.knowledge_status)} "
        f"({source.scope}; {signals})"
    )


def _source_schedule_coverage_lines(status: IntelligenceStatus) -> list[str]:
    if not status.managed_automations:
        return ["- No managed source schedules are visible from the local manifest."]
    lines: list[str] = []
    uncovered: list[str] = []
    for source in status.source_coverage:
        if source.managed_automation_names:
            visible_names = ", ".join(source.managed_automation_names[:3])
            overflow = (
                f", plus {len(source.managed_automation_names) - 3} more"
                if len(source.managed_automation_names) > 3
                else ""
            )
            lines.append(f"- {source.label}: {visible_names}{overflow}")
        else:
            uncovered.append(source.label)
    if uncovered:
        lines.append(f"- No managed schedule visible for: {', '.join(uncovered)}.")
    return lines


def _knowledge_bucket_lines(buckets: tuple[KnowledgeStoreBucket, ...]) -> list[str]:
    lines: list[str] = []
    for bucket in buckets:
        parts = [f"{bucket.total_entities} entities"]
        if bucket.dirty_entities:
            parts.append(f"{bucket.dirty_entities} need refresh")
        if bucket.latest_entity_at:
            parts.append(f"latest {bucket.latest_entity_at}")
        lines.append(f"- {bucket.label}: {', '.join(parts)}")
    return lines


def _source_activity_lines(
    status: IntelligenceStatus,
    snapshot: SourceHealthSnapshot,
) -> list[str]:
    if snapshot.unavailable:
        labels = ", ".join(_activity_store_label(store) for store in snapshot.unavailable)
        return [f"- Source activity metadata is unavailable: {labels}."]
    by_key = source_health_by_key(snapshot)
    lines: list[str] = []
    covered_keys: set[str] = set()
    for source in status.source_coverage:
        covered_keys.add(source.key)
        item = by_key.get(source.key)
        if item is None:
            lines.append(
                f"- {source.label}: no source activity visible "
                f"in the last {snapshot.activity_window_days} days."
            )
            continue
        lines.append(_format_source_activity(source.label, item))
    observed_items = sorted(
        (item for item in snapshot.items if item.key not in covered_keys),
        key=lambda item: item.label,
    )
    for item in observed_items:
        lines.append(_format_source_activity(item.label, item))
    return lines


def _format_source_activity(label: str, item: SourceHealthItem) -> str:
    parts = [
        f"{item.total_events} events",
        f"{item.processed_events} processed",
        f"{item.open_events} open",
        f"{item.failed_events} failed",
    ]
    if item.last_event_at:
        parts.append(f"last activity {item.last_event_at}")
    if item.last_processed_at:
        parts.append(f"last processed {item.last_processed_at}")
    return f"- {label}: {'; '.join(parts)}."


def _format_data_surface(surface: DataSurface) -> str:
    return f"- {surface.label}: {surface.scope} ({surface.detail})"


def _activity_store_label(store: str) -> str:
    labels = {
        "source_events": "source events",
        "automation_runs": "automation runs",
        "control_events": "control activity",
    }
    return labels.get(store, "activity store")


def _knowledge_store_label(store: str) -> str:
    labels = {
        "knowledge_entities": "knowledge entities",
    }
    return labels.get(store, "knowledge metadata")


def _conversation_store_label(store: str) -> str:
    labels = {
        "conversation_memory": "conversation memory",
    }
    return labels.get(store, "conversation metadata")


def _reasoning_store_label(store: str) -> str:
    labels = {
        "reasoning_activity": "reasoning activity",
    }
    return labels.get(store, "reasoning metadata")


def _brief_store_label(store: str) -> str:
    labels = {
        "brief_deliveries": "brief deliveries",
        "brief_runs": "brief runs",
    }
    return labels.get(store, "brief metadata")


def _review_store_label(store: str) -> str:
    labels = {
        "review_items": "review items",
    }
    return labels.get(store, "review store")


def _schedule_store_label(store: str) -> str:
    labels = {
        "automation_registry": "schedule control metadata",
    }
    return labels.get(store, "schedule metadata")


def _format_schedule_ownership_item(item: ScheduleOwnershipItem) -> str:
    sources = ", ".join(item.source_labels) if item.source_labels else "General"
    schedule = item.schedule or "unscheduled"
    return (
        f"- {item.name}: {_ownership_label(item.ownership_status)}; "
        f"{_authority_label(item.authority_status)}; {_control_label(item)}; "
        f"{sources}; {schedule}"
    )


def _format_schedule_summary(snapshot: ScheduleReconciliationSnapshot) -> str:
    summary = snapshot.summary
    return (
        f"- Controlled: {summary.neura_controlled}; "
        f"adoption candidates: {summary.adoption_candidates}; "
        f"needs review: {summary.needs_review}; "
        f"observed only: {summary.observed_only}. "
        f"Next review: {_schedule_next_review_label(summary.next_review)}."
    )


def _schedule_next_review_label(status: str) -> str:
    labels = {
        "none": "none",
        "adoption_candidates": "decide schedule adoption",
        "ambiguous_matches": "resolve duplicate matches",
        "configure_schedule_controls": "configure schedule controls",
        "metadata_unavailable": "restore schedule metadata",
        "controls_disabled": "enable controls if run actions are needed",
    }
    return labels.get(status, status)


def _ownership_label(status: str) -> str:
    labels = {
        "matched": "matched",
        "visible_only": "visible only",
        "neura_only": "Neura only",
        "ambiguous": "ambiguous",
    }
    return labels.get(status, status)


def _authority_label(status: str) -> str:
    labels = {
        "neura_controlled": "Neura controlled",
        "observed_only": "observed only",
        "adoption_candidate": "adoption candidate",
        "needs_review": "needs review",
    }
    return labels.get(status, status)


def _control_label(item: ScheduleOwnershipItem) -> str:
    if item.control_status == "controllable" and item.neura_automation_ids:
        return "controllable in Neura"
    labels = {
        "visible_only": "not controllable yet",
        "not_enabled": "controls off",
        "not_configured": "schedule controls not configured",
        "unavailable": "schedule metadata unavailable",
        "ambiguous": f"{len(item.neura_automation_ids)} automation matches",
    }
    return labels.get(item.control_status, item.control_status)


def _status_label(status: str) -> str:
    labels = {
        "ready": "ready",
        "available": "available",
        "disabled": "disabled",
        "not_configured": "not configured",
        "processed": "processed",
        "pending": "pending",
        "retry": "retry",
        "processing": "processing",
        "failed": "failed",
        "dead": "failed",
        "queued": "queued",
        "running": "running",
        "succeeded": "succeeded",
        "succeeded_with_truncation": "succeeded with truncation",
        "succeeded_with_fallback": "succeeded with fallback",
        "skipped": "skipped",
        "unknown": "unknown",
    }
    return labels.get(status, status)


def _flag_label(enabled: bool) -> str:
    return "on" if enabled else "off"


def _automation_state(enabled: bool, state: str, last_status: str | None) -> str:
    enabled_label = "enabled" if enabled else "paused"
    if last_status:
        return f"{enabled_label}, {state}, last {last_status}"
    return f"{enabled_label}, {state}"


def _automation_sources(automation: ManagedAutomation) -> str:
    if not automation.source_labels:
        return ""
    return f"; sources: {', '.join(automation.source_labels)}"


def _automation_timing(automation: ManagedAutomation) -> str:
    values: list[str] = []
    if automation.last_run_at:
        values.append(f"last run {automation.last_run_at}")
    if automation.next_run_at:
        values.append(f"next {automation.next_run_at}")
    if not values:
        return ""
    return f"; {'; '.join(values)}"


def _source_key_label(source_key: str) -> str:
    labels = {
        "github": "GitHub",
        "linear": "Linear",
        "notion": "Notion",
        "slack": "Slack",
        "calendar": "Calendar",
        "circleback": "Circleback",
        "briefs": "Briefs",
        "knowledge": "Knowledge",
        "operations": "Operations",
    }
    return labels.get(source_key, "Source")


def _source_refresh_result_summary(result: SourceRefreshResult) -> str:
    if result.status == "queued":
        return "refresh queued" if result.enqueued else "refresh created but not queued"
    labels = {
        "not_configured": "controls not configured",
        "not_found": "no configured refresh automation found",
        "not_authorized": "not authorized",
        "ambiguous": "multiple refresh automations matched",
        "needs_review": "bounded configuration review required",
        "unavailable": "temporarily unavailable",
    }
    return labels.get(result.status, "temporarily unavailable")


def _memory_query_status_label(status: str) -> str:
    labels = {
        "ready": "ready",
        "partial": "partial",
        "unavailable": "unavailable",
    }
    return labels.get(status, status)


def _clean_command_text(text: str) -> str:
    return _MENTION_RE.sub("", text.strip()).strip()
