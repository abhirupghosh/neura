"""Read-only Neura intelligence status and capability inventory."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from neura.config import Settings
from neura.intelligence.memory_runtime import (
    MemoryRuntimeStatus,
    normalize_memory_runtime_status,
)

CapabilityStatus = Literal["ready", "available", "disabled", "not_configured"]
CapabilityScope = Literal["organization", "user", "workspace"]


@dataclass(frozen=True)
class IntelligenceCapability:
    """One product-facing intelligence capability."""

    key: str
    label: str
    scope: CapabilityScope
    status: CapabilityStatus
    signals: tuple[str, ...]
    detail: str


@dataclass(frozen=True)
class ScopeSummary:
    """Where data lives and how it moves through Neura."""

    scope: CapabilityScope
    owns: tuple[str, ...]
    receives: tuple[str, ...]


@dataclass(frozen=True)
class IntelligenceCommand:
    """A Slack-visible read-only command exposed by the control plane."""

    name: str
    description: str


@dataclass(frozen=True)
class ManagedAutomation:
    """One external schedule visible through Neura's control plane."""

    key: str
    name: str
    category: str
    source_keys: tuple[str, ...]
    source_labels: tuple[str, ...]
    schedule: str
    enabled: bool
    state: str
    last_status: str | None
    last_run_at: str | None
    next_run_at: str | None
    output_artifact_count: int
    last_output_at: str | None


@dataclass(frozen=True)
class SourceCoverage:
    """One source connector visible through Neura's control plane."""

    key: str
    label: str
    scope: CapabilityScope
    ingest_status: CapabilityStatus
    knowledge_status: CapabilityStatus
    managed_automation_count: int
    managed_automation_names: tuple[str, ...]
    signals: tuple[str, ...]
    detail: str


@dataclass(frozen=True)
class DataSurface:
    """One Neura-owned data surface visible through the control plane."""

    key: str
    label: str
    scope: CapabilityScope
    records: tuple[str, ...]
    receives: tuple[str, ...]
    controls: tuple[str, ...]
    detail: str


@dataclass(frozen=True)
class IntelligenceStatus:
    """Snapshot of the unified Neura intelligence layer."""

    enabled: bool
    generated_at: datetime
    flags: dict[str, bool]
    capabilities: tuple[IntelligenceCapability, ...]
    scopes: tuple[ScopeSummary, ...]
    commands: tuple[IntelligenceCommand, ...]
    managed_automations: tuple[ManagedAutomation, ...]
    managed_automations_updated_at: str | None
    source_coverage: tuple[SourceCoverage, ...]
    data_surfaces: tuple[DataSurface, ...]


def build_intelligence_status(
    *,
    settings: Settings,
    context: Any | None = None,
) -> IntelligenceStatus:
    """Build a capability snapshot from settings and wired app context.

    The snapshot is intentionally metadata-only: it reports what Neura can
    access or run without reading source contents, secrets, or user data.
    """
    managed_automations, managed_automations_updated_at = _load_managed_automations(settings)
    capabilities = (
        IntelligenceCapability(
            key="slack_conversations",
            label="Slack conversations",
            scope="organization",
            status=_ready_if(_has(context, "slack_client") or bool(settings.SLACK_BOT_TOKEN)),
            signals=("event ingest", "thread chat", "brief delivery"),
            detail="Slack messages can enter Neura through the existing event path.",
        ),
        IntelligenceCapability(
            key="source_bindings",
            label="Source bindings",
            scope="organization",
            status=_ready_if(_has(context, "project_integration_repo")),
            signals=("Notion", "Linear", "GitHub", "Slack"),
            detail="Project integrations provide the shared source inventory.",
        ),
        IntelligenceCapability(
            key="ingestion_queue",
            label="Source ingestion",
            scope="organization",
            status=_ingestion_status(settings=settings, context=context),
            signals=("webhooks", "pollers", "manual resync"),
            detail="Neura queues and materializes source changes into its knowledge stores.",
        ),
        IntelligenceCapability(
            key="knowledge_graph",
            label="Knowledge graph",
            scope="organization",
            status=_ready_if(_has(context, "graph_grounding_service")),
            signals=("entity grounding", "source evidence", "retrieval context"),
            detail="Shared facts and evidence are retrieved through Neura's graph grounding layer.",
        ),
        IntelligenceCapability(
            key="knowledge_store",
            label="Knowledge store",
            scope="organization",
            status=_ready_if(_has(context, "entity_read_repo") or _has(context, "db_pool")),
            signals=("entity inventory", "source materialization", "refresh state"),
            detail=("Neura can show aggregate knowledge-store inventory without entity contents."),
        ),
        IntelligenceCapability(
            key="conversation_memory",
            label="Conversation memory",
            scope="user",
            status=_ready_if(_has(context, "conversation_repo")),
            signals=("chat history", "Slack threads", "model preferences"),
            detail="User-specific chat context stays keyed to the Neura user.",
        ),
        IntelligenceCapability(
            key="memory_answers",
            label="Memory answers",
            scope="user",
            status=_memory_query_status(settings=settings, context=context),
            signals=("personal context", "source citations", "scoped answers"),
            detail=_memory_query_detail(settings=settings, context=context),
        ),
        IntelligenceCapability(
            key="review_queue",
            label="Review queue",
            scope="user",
            status=_ready_if(_has(context, "todo_repo")),
            signals=("captured commitments", "daily briefs", "Slack actions"),
            detail="User-owned review items are available when the to-do repository is wired.",
        ),
        IntelligenceCapability(
            key="reasoning_activity",
            label="Reasoning activity",
            scope="user",
            status=_ready_if(_has(context, "llm_usage_repo")),
            signals=("chat completions", "Slack replies", "token metadata"),
            detail="Reasoning activity is visible as owner-scoped metadata.",
        ),
        IntelligenceCapability(
            key="brief_activity",
            label="Brief activity",
            scope="workspace",
            status=_ready_if(
                _has(context, "meeting_preferences_repo")
                or _has(context, "meeting_preferences_repository")
                or _has(context, "automation_run_repo")
            ),
            signals=("meeting briefs", "daily briefs", "delivery metadata"),
            detail=(
                "Brief delivery and run metadata is visible with item-level scope "
                "and without brief contents."
            ),
        ),
        IntelligenceCapability(
            key="automations",
            label="Automations",
            scope="organization",
            status=_automation_status(
                settings=settings,
                context=context,
                managed_automations=managed_automations,
            ),
            signals=(
                "scheduled automation run",
                "run history",
                "brief generation",
                "managed schedules",
            ),
            detail=_automation_detail(managed_automations),
        ),
        IntelligenceCapability(
            key="reasoning_tools",
            label="Reasoning tools",
            scope="workspace",
            status=_ready_if(_has(context, "mcp_manager")),
            signals=("retrieval tools", "reasoning tools", "tool budgets"),
            detail="Neura can delegate retrieval and tool work through configured tool clients.",
        ),
    )
    return IntelligenceStatus(
        enabled=settings.NEURA_INTELLIGENCE_ENABLED,
        generated_at=datetime.now(UTC),
        flags={
            "intelligence": settings.NEURA_INTELLIGENCE_ENABLED,
            "slack_control": settings.NEURA_SLACK_CONTROL_ENABLED,
            "automation_control": settings.NEURA_SLACK_AUTOMATION_CONTROL_ENABLED,
            "source_refresh": settings.NEURA_SLACK_SOURCE_REFRESH_ENABLED,
            "schedule_reconciliation": settings.NEURA_SCHEDULE_RECONCILIATION_ENABLED,
            "memory_query": settings.NEURA_MEMORY_QUERY_ENABLED,
            "memory_credentials": settings.NEURA_MEMORY_CREDENTIALS_ENABLED,
            "automations": settings.AUTOMATIONS_ENABLED,
            "source_polling": settings.PHASE1_POLLING_ENABLED,
        },
        capabilities=capabilities,
        scopes=_scope_summaries(),
        commands=_commands(),
        managed_automations=managed_automations,
        managed_automations_updated_at=managed_automations_updated_at,
        source_coverage=_source_coverage(
            settings=settings,
            context=context,
            managed_automations=managed_automations,
        ),
        data_surfaces=_data_surfaces(),
    )


def _has(context: Any | None, name: str) -> bool:
    if context is None:
        return False
    if isinstance(context, dict):
        return context.get(name) is not None
    return getattr(context, name, None) is not None


def _ready_if(condition: bool) -> CapabilityStatus:
    return "ready" if condition else "not_configured"


def _ingestion_status(*, settings: Settings, context: Any | None) -> CapabilityStatus:
    if _has(context, "ingest_event_repo") or _has(context, "project_integration_repo"):
        return "ready"
    if not settings.PHASE1_POLLING_ENABLED:
        return "disabled"
    return "available"


def _automation_status(
    *,
    settings: Settings,
    context: Any | None,
    managed_automations: tuple[ManagedAutomation, ...],
) -> CapabilityStatus:
    if _has(context, "automation_repo") or _has(context, "cron_orchestration_service"):
        return "ready"
    if managed_automations:
        return "ready"
    if not settings.AUTOMATIONS_ENABLED:
        return "disabled"
    return "available"


def _memory_query_status(*, settings: Settings, context: Any | None) -> CapabilityStatus:
    if not settings.NEURA_MEMORY_QUERY_ENABLED:
        return "disabled"
    runtime = _memory_runtime_status(context)
    if runtime is not None:
        return runtime.capability_status
    if _has(context, "memory_query_service"):
        return "ready"
    if _has(context, "mcp_manager") or _has(context, "memory_store"):
        return "available"
    return "not_configured"


def _memory_query_detail(*, settings: Settings, context: Any | None) -> str:
    if not settings.NEURA_MEMORY_QUERY_ENABLED:
        return "Memory answers are disabled."
    runtime = _memory_runtime_status(context)
    if runtime is not None:
        return runtime.detail
    return "Neura can answer scoped memory questions when memory answers are enabled."


def _memory_runtime_status(context: Any | None) -> MemoryRuntimeStatus | None:
    if context is None:
        return None
    if isinstance(context, dict):
        return normalize_memory_runtime_status(context.get("memory_runtime_status"))
    return normalize_memory_runtime_status(getattr(context, "memory_runtime_status", None))


def _automation_detail(managed_automations: tuple[ManagedAutomation, ...]) -> str:
    if not managed_automations:
        return "Scheduled work remains controlled by Neura's automation registry."
    count = len(managed_automations)
    suffix = "schedule" if count == 1 else "schedules"
    source_labels = _managed_automation_source_labels(managed_automations)
    if source_labels:
        visible = ", ".join(source_labels[:5])
        overflow = f", plus {len(source_labels) - 5} more" if len(source_labels) > 5 else ""
        return f"Neura can see {count} managed {suffix} covering {visible}{overflow}."
    return f"Neura can see {count} managed {suffix} from the automation inventory."


def _load_managed_automations(
    settings: Settings,
) -> tuple[tuple[ManagedAutomation, ...], str | None]:
    path_value = settings.NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH.strip()
    if not path_value:
        return (), None
    path = Path(path_value).expanduser()
    if not path.is_file():
        return (), None
    try:
        raw = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return (), None
    if not isinstance(raw, dict):
        return (), None
    jobs = raw.get("jobs")
    if not isinstance(jobs, list):
        return (), _safe_timestamp(raw.get("updated_at"))
    output_index = _managed_output_index(settings)
    automations: list[ManagedAutomation] = []
    for job in jobs:
        if not isinstance(job, dict):
            continue
        raw_name = _string_or_none(job.get("name"))
        name = _display_name_from_manifest(job.get("display_name"), raw_name)
        if not name:
            continue
        output_stats = _output_stats_for_job(job, output_index)
        category = _automation_category(raw_name, name)
        source_keys = _automation_source_keys(raw_name, name)
        key = _automation_key(name)
        automations.append(
            ManagedAutomation(
                key=key,
                name=name,
                category=category,
                source_keys=source_keys,
                source_labels=tuple(_SOURCE_KEY_LABELS[source] for source in source_keys),
                schedule=_schedule_display(job),
                enabled=bool(job.get("enabled", False)),
                state=_safe_status(job.get("state"), allowed=_ALLOWED_STATES),
                last_status=_safe_optional_status(
                    job.get("last_status"),
                    allowed=_ALLOWED_LAST_STATUSES,
                ),
                last_run_at=_safe_timestamp(job.get("last_run_at")),
                next_run_at=_safe_timestamp(job.get("next_run_at")),
                output_artifact_count=output_stats[0],
                last_output_at=output_stats[1],
            )
        )
    automations.sort(key=lambda item: item.name)
    return tuple(automations), _safe_timestamp(raw.get("updated_at"))


def _managed_output_index(settings: Settings) -> dict[str, tuple[int, str | None]]:
    if not settings.NEURA_MANAGED_AUTOMATION_OUTPUTS_ENABLED:
        return {}
    path_value = settings.NEURA_MANAGED_AUTOMATION_OUTPUTS_PATH.strip()
    if not path_value:
        return {}
    root = Path(path_value).expanduser()
    try:
        resolved_root = root.resolve(strict=True)
    except OSError:
        return {}
    if not resolved_root.is_dir():
        return {}

    index: dict[str, tuple[int, str | None]] = {}
    files_checked = 0
    try:
        job_dirs = resolved_root.iterdir()
    except OSError:
        return {}
    for job_index, job_dir in enumerate(job_dirs):
        if job_index >= _MAX_OUTPUT_JOB_DIRS:
            break
        if job_dir.is_symlink() or not job_dir.is_dir():
            continue
        job_id = job_dir.name
        if not _SAFE_JOB_ID_RE.fullmatch(job_id):
            continue
        count = 0
        last_output_at: str | None = None
        try:
            output_files = job_dir.iterdir()
        except OSError:
            continue
        for output_index, output_file in enumerate(output_files):
            if (
                output_index >= _MAX_OUTPUT_FILES_PER_JOB
                or files_checked >= _MAX_OUTPUT_FILES_TOTAL
            ):
                break
            files_checked += 1
            if (
                output_file.is_symlink()
                or not output_file.is_file()
                or not _SAFE_OUTPUT_FILE_RE.fullmatch(output_file.name)
            ):
                continue
            count += 1
            try:
                modified_at = datetime.fromtimestamp(output_file.stat().st_mtime, UTC).isoformat()
            except OSError:
                continue
            if last_output_at is None or modified_at > last_output_at:
                last_output_at = modified_at
        if count > 0:
            index[job_id] = (count, last_output_at)
        if files_checked >= _MAX_OUTPUT_FILES_TOTAL:
            break
    return index


def _output_stats_for_job(
    job: dict[str, Any],
    output_index: dict[str, tuple[int, str | None]],
) -> tuple[int, str | None]:
    job_id = _string_or_none(job.get("id"))
    if job_id is None or not _SAFE_JOB_ID_RE.fullmatch(job_id):
        return 0, None
    return output_index.get(job_id, (0, None))


def _source_coverage(
    *,
    settings: Settings,
    context: Any | None,
    managed_automations: tuple[ManagedAutomation, ...],
) -> tuple[SourceCoverage, ...]:
    pipeline_available = _has(context, "ingest_event_repo") or _has(
        context, "project_integration_repo"
    )
    coverage: list[SourceCoverage] = []
    for definition in _SOURCE_COVERAGE_DEFINITIONS:
        source_configured = _source_configured(
            definition["key"],
            settings=settings,
            context=context,
        )
        managed_names = _managed_automation_names_for_source(
            definition["key"],
            managed_automations,
        )
        coverage.append(
            SourceCoverage(
                key=definition["key"],
                label=definition["label"],
                scope=definition["scope"],
                ingest_status=_source_ingest_status(
                    settings=settings,
                    pipeline_available=pipeline_available,
                    source_configured=source_configured,
                ),
                knowledge_status=_source_knowledge_status(
                    settings=settings,
                    pipeline_available=pipeline_available,
                    source_configured=source_configured,
                ),
                managed_automation_count=len(managed_names),
                managed_automation_names=managed_names,
                signals=definition["signals"],
                detail=definition["detail"],
            )
        )
    return tuple(coverage)


def _managed_automation_names_for_source(
    source_key: str,
    managed_automations: tuple[ManagedAutomation, ...],
) -> tuple[str, ...]:
    return tuple(
        automation.name
        for automation in managed_automations
        if source_key in automation.source_keys
    )


def _source_ingest_status(
    *,
    settings: Settings,
    pipeline_available: bool,
    source_configured: bool,
) -> CapabilityStatus:
    if source_configured:
        return "ready"
    if pipeline_available or settings.PHASE1_POLLING_ENABLED:
        return "available"
    return "disabled"


def _source_knowledge_status(
    *,
    settings: Settings,
    pipeline_available: bool,
    source_configured: bool,
) -> CapabilityStatus:
    if source_configured and pipeline_available:
        return "ready"
    if source_configured or pipeline_available or settings.PHASE1_POLLING_ENABLED:
        return "available"
    return "disabled"


def _source_configured(
    key: str,
    *,
    settings: Settings,
    context: Any | None,
) -> bool:
    if key == "slack":
        return _has(context, "slack_client") or bool(settings.SLACK_BOT_TOKEN)
    if key == "notion":
        return bool(settings.NOTION_TOKEN)
    if key == "linear":
        return bool(
            settings.LINEAR_API_KEY
            or settings.LINEAR_WEBHOOK_SECRET
            or settings.LINEAR_OAUTH_CLIENT_ID
        )
    if key == "github":
        return bool(settings.GITHUB_APP_ID and settings.GITHUB_APP_PRIVATE_KEY)
    return False


def _schedule_display(job: dict[str, Any]) -> str:
    display = _safe_schedule(job.get("schedule_display"))
    if display:
        return display
    schedule = job.get("schedule")
    if isinstance(schedule, dict):
        return _safe_schedule(schedule.get("display")) or _safe_schedule(schedule.get("expr")) or ""
    return ""


_ALLOWED_STATES = frozenset({"scheduled", "running", "paused", "disabled", "unknown"})
_ALLOWED_LAST_STATUSES = frozenset({"ok", "failed", "warning", "skipped", "unknown"})
_AUTOMATION_KEY_RE = re.compile(r"[^a-z0-9]+")
_IMPLEMENTATION_COPY_RE = re.compile(
    r"(?i)\b(?:"
    r"hermes|gbrain|company[-_ ]brain|brain|mcp|openai|anthropic|claude|"
    r"codex|langfuse|modal|cursor|devin"
    r")\b"
)
_UNSAFE_MANIFEST_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:hermes|gbrain|company[-_ ]brain|brain|mcp|openai|anthropic|claude|"
    r"codex|langfuse|modal|cursor|devin|token|secret|password|passwd|"
    r"api[-_ ]?key|bearer|authorization|webhook|https?|slack[-_ ]?bot)\b|"
    r"xox[baprs]-|gh[pousr]_|sk-proj-|/home/"
    r")"
)
_SECRET_SHAPE_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:token|secret|password|passwd|api[-_ ]?key|bearer|authorization|webhook|"
    r"https?|slack[-_ ]?bot)\b|"
    r"xox[baprs]-|gh[pousr]_|sk-proj-|/home/"
    r")"
)
_EVERY_SCHEDULE_RE = re.compile(r"(?i)^every\s+(\d+)\s*([smhd])$")
_CRON_FIELD_RE = re.compile(r"^[\d*/,\-?]+$")
_SAFE_DISPLAY_TEXT_RE = re.compile(r"^[A-Za-z0-9 .,&()+:#-]+$")
_SAFE_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_SAFE_OUTPUT_FILE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,160}\.md$")
_TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
    r"(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$"
)
_MAX_OUTPUT_JOB_DIRS = 128
_MAX_OUTPUT_FILES_PER_JOB = 2_500
_MAX_OUTPUT_FILES_TOTAL = 25_000
_SOURCE_COVERAGE_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "key": "slack",
        "label": "Slack conversations",
        "scope": "organization",
        "signals": ("messages", "threads", "canvas meeting notes"),
        "detail": "Channel activity can become scoped Neura memory.",
    },
    {
        "key": "notion",
        "label": "Notion pages",
        "scope": "organization",
        "signals": ("pages", "meeting notes", "page lifecycle"),
        "detail": "Pages enter Neura as source metadata; meeting notes stay attendee-scoped.",
    },
    {
        "key": "linear",
        "label": "Linear issues",
        "scope": "organization",
        "signals": ("issues", "teams", "projects", "assignees"),
        "detail": "Issue metadata links work, teams, projects, and assignees.",
    },
    {
        "key": "github",
        "label": "GitHub pull requests",
        "scope": "organization",
        "signals": ("pull requests", "reviews", "comments", "decision references"),
        "detail": "Pull request activity links code review discussions to Neura knowledge.",
    },
    {
        "key": "circleback",
        "label": "Circleback",
        "scope": "organization",
        "signals": ("meeting imports", "participants", "source links"),
        "detail": "Meeting records can enter Neura as scoped source metadata.",
    },
    {
        "key": "calendar",
        "label": "Calendar events",
        "scope": "organization",
        "signals": ("events", "attendees", "meeting context"),
        "detail": "Calendar context can seed meeting and briefing workflows.",
    },
    {
        "key": "knowledge",
        "label": "Knowledge refreshes",
        "scope": "organization",
        "signals": ("daily sync", "reasoning cycle", "materialization"),
        "detail": "Scheduled knowledge refreshes keep Neura's shared memory current.",
    },
    {
        "key": "briefs",
        "label": "Briefs",
        "scope": "workspace",
        "signals": ("digests", "reports", "brief generation"),
        "detail": "Scheduled briefs and digests surface as metadata before content is shown.",
    },
    {
        "key": "operations",
        "label": "Operations",
        "scope": "organization",
        "signals": ("monitors", "alerts", "reports"),
        "detail": "Operational monitors can feed Neura activity and review workflows.",
    },
)


def _data_surfaces() -> tuple[DataSurface, ...]:
    return (
        DataSurface(
            key="source_events",
            label="Source events",
            scope="organization",
            records=("webhook deliveries", "polling snapshots", "manual resync requests"),
            receives=("source webhooks", "scheduled source pulls", "operator-triggered refreshes"),
            controls=("deduplication", "processing state", "materialization boundary"),
            detail="Raw source changes enter Neura here before becoming knowledge.",
        ),
        DataSurface(
            key="knowledge_entities",
            label="Knowledge entities",
            scope="organization",
            records=("entity counts", "type buckets", "source buckets"),
            receives=("materialized source events", "meeting notes", "review evidence"),
            controls=("source scope", "aggregate inventory", "content hidden by default"),
            detail=(
                "Shared knowledge is visible as aggregate metadata unless an explicit "
                "entity read is requested."
            ),
        ),
        DataSurface(
            key="user_memory",
            label="User memory",
            scope="user",
            records=("conversation turns", "preferences", "identity links"),
            receives=("chat turns", "Slack DMs", "memory answers"),
            controls=("owner user", "identity link", "memory answer scope"),
            detail="Personal context remains keyed to the authenticated Neura user.",
        ),
        DataSurface(
            key="conversation_activity",
            label="Conversation activity",
            scope="user",
            records=("chat metadata", "Slack thread metadata", "message counts"),
            receives=("chat turns", "Slack mentions", "Slack thread replies"),
            controls=("owner user", "identity link", "metadata-only output"),
            detail="Conversation activity is visible without exposing transcripts.",
        ),
        DataSurface(
            key="review_queue",
            label="Review queue",
            scope="user",
            records=("captured commitments", "brief actions", "review decisions"),
            receives=("Slack mentions", "brief actions", "automation review gates"),
            controls=("owner user", "item state", "source link"),
            detail="Human-reviewable work stays user-scoped before it affects Neura memory.",
        ),
        DataSurface(
            key="reasoning_activity",
            label="Reasoning activity",
            scope="user",
            records=("usage metadata", "token counts", "reasoning timestamps"),
            receives=("chat completions", "Slack replies", "scheduled reasoning"),
            controls=("owner user", "metadata-only output", "internal details hidden"),
            detail=(
                "Inference work is visible without exposing prompts or sensitive runtime details."
            ),
        ),
        DataSurface(
            key="brief_activity",
            label="Brief activity",
            scope="workspace",
            records=("delivery metadata", "brief run state", "brief timestamps"),
            receives=("meeting brief deliveries", "daily brief runs", "scheduled briefs"),
            controls=("owner user", "item-level scope", "brief contents hidden"),
            detail=(
                "Briefs are visible as scoped metadata without exposing generated brief bodies."
            ),
        ),
        DataSurface(
            key="automation_activity",
            label="Automation activity",
            scope="organization",
            records=("managed schedules", "run state", "brief coverage"),
            receives=("scheduled runs", "source refreshes", "review gates"),
            controls=(
                "visible schedule inventory",
                "last and next run status",
                "read-only posture",
            ),
            detail="Neura shows which scheduled work affects knowledge, sources, and briefs.",
        ),
        DataSurface(
            key="control_activity",
            label="Control activity",
            scope="user",
            records=("control class", "control status", "safe target fingerprint"),
            receives=("explicit control actions", "memory questions", "source refresh requests"),
            controls=("owner user", "metadata-only output", "raw command/request hidden"),
            detail="Neura control activity is visible without command text or target ids.",
        ),
        DataSurface(
            key="reasoning_context",
            label="Reasoning context",
            scope="workspace",
            records=("tool results", "retrieval context", "citations"),
            receives=("memory questions", "workspace tool calls", "source evidence"),
            controls=("tool configuration", "timeout posture", "sanitized answers"),
            detail="Delegated intelligence is scoped before it can affect Neura responses.",
        ),
    )


_SOURCE_KEY_LABELS: dict[str, str] = {
    "slack": "Slack",
    "notion": "Notion",
    "linear": "Linear",
    "github": "GitHub",
    "circleback": "Circleback",
    "calendar": "Calendar",
    "knowledge": "Knowledge",
    "briefs": "Briefs",
    "operations": "Operations",
}
_SOURCE_KEY_TERMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("slack", ("slack",)),
    ("notion", ("notion",)),
    ("linear", ("linear",)),
    ("github", ("github", "pr comment", "pull request")),
    ("circleback", ("circleback",)),
    ("calendar", ("calendar", "outlook calendar")),
    ("briefs", ("brief", "digest", "report", "what-did-we-get-done", "progress")),
    ("operations", ("order", "alert", "monitor")),
    ("knowledge", ("knowledge", "brain", "dream", "daily sync", "source refresh")),
)


def _automation_category(raw_name: str | None, display_name: str) -> str:
    haystack = _automation_haystack(raw_name, display_name)
    if any(term in haystack for term in ("approval", "review gate")):
        return "approval"
    if any(
        term in haystack
        for term in (
            "github",
            "notion",
            "linear",
            "slack",
            "circleback",
            "source refresh",
            "daily sync",
            "ingest",
            "import",
            "sync",
        )
    ):
        return "source_ingestion"
    if any(term in haystack for term in ("dream", "knowledge", "brain")):
        return "knowledge_refresh"
    if any(
        term in haystack
        for term in ("brief", "digest", "report", "what-did-we-get-done", "progress")
    ):
        return "brief"
    if any(term in haystack for term in ("alert", "monitor", "order")):
        return "workflow_monitoring"
    return "automation"


def _automation_source_keys(raw_name: str | None, display_name: str) -> tuple[str, ...]:
    haystack = _automation_haystack(raw_name, display_name)
    keys: list[str] = []
    for key, terms in _SOURCE_KEY_TERMS:
        if any(term in haystack for term in terms):
            keys.append(key)
    return tuple(dict.fromkeys(keys))


def _automation_haystack(raw_name: str | None, display_name: str) -> str:
    return " ".join(part for part in (raw_name, display_name) if part).lower()


def _managed_automation_source_labels(
    managed_automations: tuple[ManagedAutomation, ...],
) -> list[str]:
    labels: list[str] = []
    for automation in managed_automations:
        for label in automation.source_labels:
            if label not in labels:
                labels.append(label)
    return labels


def _display_name_from_manifest(display_name: Any, raw_name: str | None) -> str | None:
    rendered_display = _string_or_none(display_name)
    if rendered_display:
        if _UNSAFE_MANIFEST_RE.search(rendered_display):
            return _display_name_from_raw(raw_name)
        cleaned = _strip_provider_terms(rendered_display)
        if cleaned and _safe_manifest_text(cleaned):
            if cleaned == rendered_display:
                return cleaned
            return _humanize_words(cleaned)
    return _display_name_from_raw(raw_name)


def _display_name_from_raw(raw_name: str | None) -> str | None:
    if not raw_name:
        return None
    normalized = raw_name.lower()
    if "slack" in normalized and "approval" in normalized:
        return "Slack approval poll"
    if "nightly" in normalized and "dream" in normalized:
        return "Nightly knowledge refresh"
    if "daily" in normalized and "sync" in normalized:
        return "Daily Source Refresh"
    if "circleback" in normalized:
        return "Circleback incremental import"
    if "github" in normalized and "pr" in normalized:
        return "GitHub PR comment ingest"
    if "notion" in normalized and "meeting" in normalized:
        return "Notion meeting autofill"
    if "what-did-we-get-done" in normalized:
        return "Team progress digest"
    if _SECRET_SHAPE_RE.search(raw_name):
        return "Managed schedule"

    cleaned = _strip_provider_terms(raw_name)
    if _safe_manifest_text(cleaned):
        return _humanize_words(cleaned) or "Managed schedule"
    return "Managed schedule"


def _safe_manifest_text(value: str | None) -> str | None:
    rendered = _string_or_none(value)
    if rendered is None:
        return None
    if _UNSAFE_MANIFEST_RE.search(rendered):
        return None
    if not _SAFE_DISPLAY_TEXT_RE.fullmatch(rendered):
        return None
    if any(ord(char) < 32 for char in rendered):
        return None
    return rendered


def _safe_schedule(value: Any) -> str | None:
    rendered = _string_or_none(value)
    if rendered is None or _UNSAFE_MANIFEST_RE.search(rendered):
        return None
    if any(ord(char) < 32 for char in rendered):
        return None

    every_match = _EVERY_SCHEDULE_RE.fullmatch(rendered)
    if every_match:
        amount, unit = every_match.groups()
        return f"every {int(amount)}{unit.lower()}"

    fields = rendered.split()
    if 5 <= len(fields) <= 6 and all(_CRON_FIELD_RE.fullmatch(field) for field in fields):
        return " ".join(fields)
    return None


def _safe_timestamp(value: Any) -> str | None:
    rendered = _string_or_none(value)
    if rendered is None or _UNSAFE_MANIFEST_RE.search(rendered):
        return None
    if not _TIMESTAMP_RE.fullmatch(rendered):
        return None
    parseable = rendered.replace("Z", "+00:00")
    try:
        datetime.fromisoformat(parseable)
    except ValueError:
        return None
    return rendered


def _strip_provider_terms(value: str) -> str:
    redacted = _IMPLEMENTATION_COPY_RE.sub("", value)
    return " ".join(word for word in re.split(r"[-_\s]+", redacted) if word)


def _humanize_words(value: str) -> str | None:
    words = [word for word in re.split(r"[-_\s]+", value) if word]
    if not words:
        return None
    return " ".join(word.capitalize() for word in words)


def _automation_key(name: str) -> str:
    key = _AUTOMATION_KEY_RE.sub("-", name.strip().lower()).strip("-")
    return key or "automation"


def _safe_status(value: Any, *, allowed: frozenset[str]) -> str:
    status = _string_or_none(value)
    if status is None:
        return "unknown"
    normalized = status.lower()
    return normalized if normalized in allowed else "unknown"


def _safe_optional_status(value: Any, *, allowed: frozenset[str]) -> str | None:
    status = _string_or_none(value)
    if status is None:
        return None
    normalized = status.lower()
    return normalized if normalized in allowed else "unknown"


def _string_or_none(value: Any) -> str | None:
    if value is None:
        return None
    rendered = str(value).strip()
    return rendered or None


def _scope_summaries() -> tuple[ScopeSummary, ...]:
    return (
        ScopeSummary(
            scope="organization",
            owns=(
                "shared source bindings",
                "knowledge graph entities",
                "ingestion events",
                "automation schedules",
            ),
            receives=(
                "webhooks",
                "polling jobs",
                "manual resyncs",
                "scheduled automation runs",
            ),
        ),
        ScopeSummary(
            scope="user",
            owns=(
                "conversation memory",
                "model preferences",
                "review items",
                "identity links",
            ),
            receives=("Slack mentions", "DMs", "chat turns", "brief actions"),
        ),
        ScopeSummary(
            scope="workspace",
            owns=("configured reasoning tools", "retrieval connectors", "tool budgets"),
            receives=("tool calls", "tool results", "retrieval evidence"),
        ),
    )


def _commands() -> tuple[IntelligenceCommand, ...]:
    return (
        IntelligenceCommand(name="status", description="Show Neura capability status."),
        IntelligenceCommand(name="sources", description="Show source-ingestion coverage."),
        IntelligenceCommand(name="knowledge", description="Show knowledge-store inventory."),
        IntelligenceCommand(name="activity", description="Show recent Neura activity metadata."),
        IntelligenceCommand(name="data", description="Show Neura data scope and control map."),
        IntelligenceCommand(
            name="conversations",
            description="Show owner-scoped chat and Slack thread metadata.",
        ),
        IntelligenceCommand(
            name="reasoning",
            description="Show owner-scoped reasoning and inference metadata.",
        ),
        IntelligenceCommand(
            name="briefs",
            description="Show owner-scoped brief delivery and run metadata.",
        ),
        IntelligenceCommand(name="memory", description="Show memory answer coverage."),
        IntelligenceCommand(name="review", description="Show review-queue coverage."),
        IntelligenceCommand(name="automations", description="Show automation and brief coverage."),
        IntelligenceCommand(
            name="schedules",
            description="Show schedule ownership and Neura control coverage.",
        ),
        IntelligenceCommand(
            name="refresh source:<key>",
            description="Queue a configured source refresh when controls are enabled.",
        ),
        IntelligenceCommand(
            name="refresh sources",
            description="Queue all configured source refreshes when controls are enabled.",
        ),
        IntelligenceCommand(
            name="run automation:<id>",
            description="Queue a visible Neura automation now when controls are enabled.",
        ),
        IntelligenceCommand(
            name="run schedule:<key>",
            description="Queue a controllable Neura schedule by its safe schedule key.",
        ),
        IntelligenceCommand(
            name="pause schedule:<key>",
            description="Pause a controllable Neura schedule by its safe schedule key.",
        ),
        IntelligenceCommand(
            name="resume schedule:<key>",
            description="Resume a controllable Neura schedule by its safe schedule key.",
        ),
        IntelligenceCommand(
            name="pause automation:<id>",
            description="Pause a Neura automation you are allowed to edit.",
        ),
        IntelligenceCommand(
            name="resume automation:<id>",
            description="Resume a Neura automation you are allowed to edit.",
        ),
        IntelligenceCommand(name="help", description="Show available Neura control commands."),
    )
