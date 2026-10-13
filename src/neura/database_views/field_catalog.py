"""Field catalog and validation for Neura database views.

The catalog is the shared contract between saved-view persistence,
server-side query execution, and the frontend table primitive. It is
intentionally static for v1: source fields are known ahead of time and
annotation fields are merged in by the route/repository layer.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

RESOURCE_FAMILIES = frozenset(
    {
        "telemetry_session",
        "telemetry_event",
        "telemetry_fact",
        "code_session",
        "code_session_event",
        "agent_session",
        "agent_action",
        "browser_run",
    }
)

TOP_LEVEL_ANNOTATION_FAMILIES = frozenset(
    {"telemetry_session", "code_session", "agent_session", "browser_run"}
)

VALUE_TYPES = frozenset(
    {
        "text",
        "number",
        "bool",
        "datetime",
        "enum",
        "json",
        "relation",
        "url",
        "duration",
        "currency",
        "artifact_list",
    }
)

EDIT_POLICIES = frozenset({"readonly", "annotation", "source_writeback"})
#: Most sort levels a view may stack (each level's value rides in the cursor).
MAX_SORT_LEVELS = 5
#: Filter ops whose value is a list of scalars; every other op takes a scalar.
_LIST_VALUE_OPS = frozenset({"in", "not_in"})
_VALUELESS_OPS = frozenset({"is_empty", "is_not_empty"})
ANNOTATION_FIELD_PREFIX = "annotation:"

COMMON_FILTER_OPS = {
    "text": ("eq", "neq", "contains", "is_empty", "is_not_empty", "in"),
    "number": ("eq", "neq", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty"),
    "bool": ("eq", "neq"),
    "datetime": ("eq", "neq", "before", "after", "on_or_before", "on_or_after", "is_empty"),
    "enum": ("eq", "neq", "in", "not_in", "is_empty", "is_not_empty"),
    "json": ("is_empty", "is_not_empty", "contains"),
    "relation": ("eq", "neq", "in", "is_empty", "is_not_empty"),
    "url": ("eq", "neq", "contains", "is_empty", "is_not_empty"),
    "duration": ("eq", "neq", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty"),
    "currency": ("eq", "neq", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty"),
    "artifact_list": ("is_empty", "is_not_empty", "contains"),
}


class FieldValidationError(ValueError):
    """Raised when saved-view config references invalid field catalog entries."""


@dataclass(frozen=True)
class FieldDefinition:
    """One field available to a Neura database view."""

    slug: str
    label: str
    resource_family: str
    value_type: str
    source_path: str
    filter_ops: tuple[str, ...]
    sort_allowed: bool
    group_allowed: bool
    display_default: bool
    edit_policy: Literal["readonly", "annotation", "source_writeback"]
    project_scope_required: bool = False
    computed: bool = False

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["filter_ops"] = list(self.filter_ops)
        return out


def _ops(value_type: str) -> tuple[str, ...]:
    return COMMON_FILTER_OPS[value_type]


def _field(
    slug: str,
    label: str,
    resource_family: str,
    value_type: str,
    source_path: str,
    *,
    sort: bool = True,
    group: bool = False,
    default: bool = False,
    edit_policy: Literal["readonly", "annotation", "source_writeback"] = "readonly",
    project_scope_required: bool = False,
    computed: bool = False,
    filterable: bool = True,
) -> FieldDefinition:
    return FieldDefinition(
        slug=slug,
        label=label,
        resource_family=resource_family,
        value_type=value_type,
        source_path=source_path,
        filter_ops=_ops(value_type) if filterable else (),
        sort_allowed=sort,
        group_allowed=group,
        display_default=default,
        edit_policy=edit_policy,
        project_scope_required=project_scope_required,
        computed=computed,
    )


COMMON_FIELDS: tuple[FieldDefinition, ...] = (
    _field(
        "resource", "Resource", "common", "enum", "normalized.resource", group=True, default=True
    ),
    _field("name_or_id", "Name or ID", "common", "text", "normalized.name_or_id", default=True),
    _field(
        "project",
        "Project",
        "common",
        "relation",
        "normalized.project_id",
        group=True,
        default=True,
        project_scope_required=True,
    ),
    _field("repo", "Repo", "common", "text", "normalized.repo", group=True, default=True),
    _field(
        "tool_or_runtime",
        "Tool or Runtime",
        "common",
        "enum",
        "normalized.tool_or_runtime",
        group=True,
        default=True,
    ),
    _field("status", "Status", "common", "enum", "normalized.status", group=True, default=True),
    _field(
        "started_or_created_at",
        "Started or Created",
        "common",
        "datetime",
        "normalized.started_or_created_at",
        default=True,
    ),
    _field(
        "finished_or_last_event_at",
        "Finished or Last Event",
        "common",
        "datetime",
        "normalized.finished_or_last_event_at",
        default=True,
    ),
    _field("duration_ms", "Duration", "common", "duration", "normalized.duration_ms", default=True),
    _field("cost_usd", "Cost", "common", "currency", "normalized.cost_usd"),
    _field("tokens", "Tokens", "common", "number", "normalized.tokens", computed=True),
    _field("error", "Error", "common", "json", "normalized.error", sort=False, default=True),
    _field(
        "evidence_links",
        "Evidence",
        "common",
        "artifact_list",
        "normalized.evidence_links",
        sort=False,
        default=True,
        computed=True,
    ),
)


RESOURCE_FIELDS: dict[str, tuple[FieldDefinition, ...]] = {
    "telemetry_session": (
        _field(
            "tool",
            "Tool",
            "telemetry_session",
            "enum",
            "telemetry_sessions.tool",
            group=True,
            default=True,
        ),
        _field(
            "external_session_id",
            "External Session",
            "telemetry_session",
            "text",
            "telemetry_sessions.external_session_id",
            default=True,
        ),
        _field("cwd", "Working Directory", "telemetry_session", "text", "telemetry_sessions.cwd"),
        _field(
            "repo_owner", "Repo Owner", "telemetry_session", "text", "telemetry_sessions.repo_owner"
        ),
        _field(
            "repo_name",
            "Repo Name",
            "telemetry_session",
            "text",
            "telemetry_sessions.repo_name",
            default=True,
        ),
        _field(
            "branch",
            "Branch",
            "telemetry_session",
            "text",
            "telemetry_sessions.branch",
            default=True,
        ),
        _field(
            "base_commit",
            "Base Commit",
            "telemetry_session",
            "text",
            "telemetry_sessions.base_commit",
            default=True,
        ),
        _field(
            "started_at",
            "Started",
            "telemetry_session",
            "datetime",
            "telemetry_sessions.started_at",
            default=True,
        ),
        _field(
            "last_event_at",
            "Last Event",
            "telemetry_session",
            "datetime",
            "telemetry_sessions.last_event_at",
            default=True,
        ),
        _field(
            "event_count",
            "Events",
            "telemetry_session",
            "number",
            "computed.telemetry_session.event_count",
            default=True,
            computed=True,
        ),
        _field(
            "last_event_type",
            "Last Event Type",
            "telemetry_session",
            "enum",
            "computed.telemetry_session.last_event_type",
            group=True,
            default=True,
            computed=True,
        ),
        # Where the session sits in its spawn tree (neura.telemetry.session_lineage):
        # "root" (a person started it) or "orphan" (an agent or program launched
        # it and the launcher was never captured). Rows are roots unless a view
        # filters on this field or orphan_reason; an agent run whose launcher
        # was captured is never a row (it is on its parent's page).
        _field(
            "lineage",
            "Lineage",
            "telemetry_session",
            "enum",
            "computed.telemetry_session.lineage",
            group=True,
            computed=True,
        ),
        _field(
            "orphan_reason",
            "Orphan Reason",
            "telemetry_session",
            "enum",
            "computed.telemetry_session.orphan_reason",
            group=True,
            computed=True,
        ),
        # Agent runs this session launched (direct lineage children), each
        # reached from this session's page. Computed for the returned page
        # only, so it is neither filterable nor sortable.
        _field(
            "child_runs",
            "Child Runs",
            "telemetry_session",
            "number",
            "computed.telemetry_session.child_runs",
            sort=False,
            default=True,
            computed=True,
            filterable=False,
        ),
    ),
    "telemetry_event": (
        _field("seq", "Seq", "telemetry_event", "number", "telemetry_events.seq", default=True),
        _field(
            "type",
            "Type",
            "telemetry_event",
            "enum",
            "telemetry_events.type",
            group=True,
            default=True,
        ),
        _field(
            "occurred_at",
            "Occurred",
            "telemetry_event",
            "datetime",
            "telemetry_events.occurred_at",
            default=True,
        ),
        # The session whose page shows the event: its family root, so an
        # agent run's events point at the page that hosts the run.
        _field(
            "session_id",
            "Session",
            "telemetry_event",
            "relation",
            "computed.telemetry_event.root_session_id",
            default=True,
            computed=True,
        ),
        # Redacted and computed for the returned page only
        # (neura.database_views.telemetry_redaction): never filtered, sorted or
        # faceted, so no query reads raw payload text.
        _field(
            "payload_summary",
            "Payload",
            "telemetry_event",
            "text",
            "computed.telemetry_event.payload_summary",
            sort=False,
            default=True,
            computed=True,
            filterable=False,
        ),
        _field(
            "payload_mode",
            "Payload Mode",
            "telemetry_event",
            "enum",
            "computed.telemetry_event.payload_mode",
            group=True,
            default=True,
            computed=True,
        ),
    ),
    "telemetry_fact": (
        _field(
            "bucket",
            "Bucket",
            "telemetry_fact",
            "datetime",
            "telemetry_fact.bucket",
            group=True,
            default=True,
        ),
        _field(
            "metric",
            "Metric",
            "telemetry_fact",
            "enum",
            "telemetry_fact.metric",
            group=True,
            default=True,
        ),
        _field("value", "Value", "telemetry_fact", "number", "telemetry_fact.value", default=True),
    ),
    "code_session": (
        _field(
            "repo_full_name",
            "Repo",
            "code_session",
            "text",
            "code_sessions.repo_full_name",
            group=True,
            default=True,
        ),
        _field(
            "ticket_id",
            "Linear Issue",
            "code_session",
            "relation",
            "code_sessions.ticket_id",
            default=True,
        ),
        _field(
            "runtime",
            "Runtime",
            "code_session",
            "enum",
            "code_sessions.runtime",
            group=True,
            default=True,
        ),
        _field(
            "status",
            "Status",
            "code_session",
            "enum",
            "code_sessions.status",
            group=True,
            default=True,
        ),
        _field(
            "branch",
            "Branch",
            "code_session",
            "text",
            "code_sessions.branch",
            group=True,
            default=True,
        ),
        _field(
            "created_at",
            "Created",
            "code_session",
            "datetime",
            "code_sessions.created_at",
            default=True,
        ),
        _field(
            "started_at",
            "Started",
            "code_session",
            "datetime",
            "code_sessions.started_at",
            default=True,
        ),
        _field(
            "finished_at",
            "Finished",
            "code_session",
            "datetime",
            "code_sessions.finished_at",
            default=True,
        ),
        _field(
            "cost_usd", "Cost", "code_session", "currency", "code_sessions.cost_usd", default=True
        ),
        _field("pr_url", "PR", "code_session", "url", "code_sessions.pr_url", default=True),
        _field(
            "error",
            "Error",
            "code_session",
            "json",
            "code_sessions.error",
            sort=False,
            default=True,
        ),
    ),
    "code_session_event": (
        _field(
            "seq", "Seq", "code_session_event", "number", "code_session_events.seq", default=True
        ),
        _field(
            "type",
            "Type",
            "code_session_event",
            "enum",
            "code_session_events.type",
            group=True,
            default=True,
        ),
        _field(
            "ts",
            "Timestamp",
            "code_session_event",
            "datetime",
            "code_session_events.ts",
            default=True,
        ),
        _field(
            "payload_summary",
            "Payload",
            "code_session_event",
            "text",
            "computed.code_session_event.payload_summary",
            sort=False,
            default=True,
            computed=True,
        ),
        _field(
            "session_id",
            "Session",
            "code_session_event",
            "relation",
            "code_session_events.session_id",
            default=True,
        ),
    ),
    "agent_session": (
        _field(
            "agent_session_id",
            "Agent Session",
            "agent_session",
            "text",
            "agent_sessions.agent_session_id",
            default=True,
        ),
        _field(
            "tool", "Tool", "agent_session", "enum", "agent_sessions.tool", group=True, default=True
        ),
        _field(
            "status",
            "Status",
            "agent_session",
            "enum",
            "agent_sessions.status",
            group=True,
            default=True,
        ),
        _field(
            "repo",
            "Repo",
            "agent_session",
            "text",
            "computed.agent_session.repo",
            group=True,
            default=True,
            computed=True,
        ),
        _field(
            "branch_name",
            "Branch",
            "agent_session",
            "text",
            "agent_sessions.branch_name",
            group=True,
            default=True,
        ),
        _field(
            "base_commit",
            "Base Commit",
            "agent_session",
            "text",
            "agent_sessions.base_commit",
            default=True,
        ),
        _field(
            "created_at",
            "Created",
            "agent_session",
            "datetime",
            "agent_sessions.created_at",
            default=True,
        ),
        _field(
            "duration_ms",
            "Duration",
            "agent_session",
            "duration",
            "agent_sessions.duration_ms",
            default=True,
        ),
        _field(
            "total_cost_usd",
            "Cost",
            "agent_session",
            "currency",
            "agent_sessions.total_cost_usd",
            default=True,
        ),
        _field(
            "exit_code",
            "Exit Code",
            "agent_session",
            "number",
            "agent_sessions.exit_code",
            default=True,
        ),
    ),
    "agent_action": (
        _field(
            "action_type",
            "Action Type",
            "agent_action",
            "enum",
            "agent_actions.action_type",
            group=True,
            default=True,
        ),
        _field(
            "tool_name",
            "Tool",
            "agent_action",
            "text",
            "agent_actions.tool_name",
            group=True,
            default=True,
        ),
        _field(
            "created_at",
            "Created",
            "agent_action",
            "datetime",
            "agent_actions.created_at",
            default=True,
        ),
        _field(
            "duration_ms",
            "Duration",
            "agent_action",
            "duration",
            "agent_actions.duration_ms",
            default=True,
        ),
        _field(
            "tokens_in",
            "Tokens In",
            "agent_action",
            "number",
            "agent_actions.tokens_in",
            default=True,
        ),
        _field(
            "tokens_out",
            "Tokens Out",
            "agent_action",
            "number",
            "agent_actions.tokens_out",
            default=True,
        ),
        _field(
            "error",
            "Error",
            "agent_action",
            "text",
            "agent_actions.error",
            sort=False,
            default=True,
        ),
    ),
    "browser_run": (
        _field(
            "test_id", "Test", "browser_run", "relation", "browser_test_runs.test_id", default=True
        ),
        _field(
            "status",
            "Status",
            "browser_run",
            "enum",
            "browser_test_runs.status",
            group=True,
            default=True,
        ),
        _field(
            "trigger",
            "Trigger",
            "browser_run",
            "enum",
            "browser_test_runs.trigger",
            group=True,
            default=True,
        ),
        _field(
            "trigger_source",
            "Trigger Source",
            "browser_run",
            "text",
            "browser_test_runs.trigger_source",
            default=True,
        ),
        _field(
            "created_at",
            "Created",
            "browser_run",
            "datetime",
            "browser_test_runs.created_at",
            default=True,
        ),
        _field(
            "started_at",
            "Started",
            "browser_run",
            "datetime",
            "browser_test_runs.started_at",
            default=True,
        ),
        _field(
            "completed_at",
            "Completed",
            "browser_run",
            "datetime",
            "browser_test_runs.completed_at",
            default=True,
        ),
        _field(
            "duration_ms",
            "Duration",
            "browser_run",
            "duration",
            "browser_test_runs.duration_ms",
            default=True,
        ),
        _field(
            "error_message",
            "Error",
            "browser_run",
            "text",
            "browser_test_runs.error_message",
            sort=False,
            default=True,
        ),
        _field(
            "video_path",
            "Video",
            "browser_run",
            "url",
            "browser_test_runs.video_path",
            sort=False,
            default=True,
        ),
        _field(
            "screenshots",
            "Screenshots",
            "browser_run",
            "artifact_list",
            "browser_test_runs.screenshots_json",
            sort=False,
            default=True,
        ),
    ),
}

CATALOG_BY_SLUG: dict[str, FieldDefinition] = {
    field.slug: field
    for field in (*COMMON_FIELDS, *[f for fields in RESOURCE_FIELDS.values() for f in fields])
}


def annotation_field_slug(field_id: str) -> str:
    """Return the saved-view field slug for one Neura annotation field."""
    return f"{ANNOTATION_FIELD_PREFIX}{field_id}"


def annotation_field_catalog(
    annotation_fields: list[dict[str, Any]] | None,
) -> list[FieldDefinition]:
    """Convert persisted annotation fields into dynamic catalog entries."""
    fields: list[FieldDefinition] = []
    for row in annotation_fields or []:
        field_id = str(row.get("id") or "")
        value_type = str(row.get("value_type") or "")
        if not field_id or value_type not in VALUE_TYPES:
            continue
        fields.append(
            _field(
                annotation_field_slug(field_id),
                str(row.get("label") or row.get("slug") or field_id),
                str(row.get("resource_family") or "common"),
                value_type,
                f"database_annotation_values.{field_id}",
                sort=value_type not in {"json", "artifact_list"},
                group=value_type in {"text", "enum", "bool", "relation"},
                default=False,
                edit_policy="annotation",
            )
        )
    return fields


def get_field_catalog(
    resource_families: list[str] | tuple[str, ...] | set[str] | None = None,
    *,
    include_common: bool = True,
    annotation_fields: list[dict[str, Any]] | None = None,
) -> list[FieldDefinition]:
    """Return field definitions valid for the selected resource families."""
    families = _validate_resource_families(
        resource_families or sorted(TOP_LEVEL_ANNOTATION_FAMILIES)
    )
    fields: list[FieldDefinition] = []
    if include_common:
        fields.extend(COMMON_FIELDS)
    for family in families:
        fields.extend(RESOURCE_FIELDS.get(family, ()))
    fields.extend(annotation_field_catalog(annotation_fields))
    return fields


def catalog_map(
    resource_families: list[str] | tuple[str, ...] | set[str] | None = None,
    *,
    annotation_fields: list[dict[str, Any]] | None = None,
) -> dict[str, FieldDefinition]:
    return {
        field.slug: field
        for field in get_field_catalog(resource_families, annotation_fields=annotation_fields)
    }


def validate_view_config(
    *,
    resource_families: list[str] | tuple[str, ...] | set[str],
    filters: dict[str, Any] | None = None,
    sorts: list[dict[str, Any]] | None = None,
    grouping: dict[str, Any] | None = None,
    display: dict[str, Any] | None = None,
    annotation_fields: list[dict[str, Any]] | None = None,
) -> None:
    """Reject invalid saved-view query/display config."""
    fields = catalog_map(resource_families, annotation_fields=annotation_fields)
    _validate_filter_tree(filters or {}, fields)
    _validate_sort_stack(sorts or [], fields)
    _validate_grouping(grouping or {}, fields)
    _validate_display(display or {}, fields)


def validate_annotation_write(
    *,
    resource_family: str,
    value_type: str,
    value: Any,
    validation: dict[str, Any] | None = None,
) -> None:
    """Validate one annotation value without allowing source-field writes."""
    if resource_family not in TOP_LEVEL_ANNOTATION_FAMILIES:
        raise FieldValidationError(f"Annotations are not enabled for {resource_family!r} in v1")
    if value_type not in VALUE_TYPES - {"artifact_list"}:
        raise FieldValidationError(f"Unsupported annotation value type: {value_type!r}")
    _validate_value_type(value_type, value, validation or {})


def _validate_resource_families(
    resource_families: list[str] | tuple[str, ...] | set[str],
) -> list[str]:
    families = [str(family) for family in resource_families]
    if not families:
        raise FieldValidationError("At least one resource family is required")
    unknown = sorted(set(families) - RESOURCE_FAMILIES)
    if unknown:
        raise FieldValidationError(f"Unknown resource family: {unknown}")
    return families


def _validate_filter_tree(node: dict[str, Any], fields: dict[str, FieldDefinition]) -> None:
    if not node:
        return
    if "and" in node or "or" in node:
        for key in ("and", "or"):
            children = node.get(key)
            if children is None:
                continue
            if not isinstance(children, list):
                raise FieldValidationError(f"Filter group {key!r} must be a list")
            for child in children:
                if not isinstance(child, dict):
                    raise FieldValidationError("Filter child must be an object")
                _validate_filter_tree(child, fields)
        return

    field_slug = str(node.get("field", ""))
    op = str(node.get("op", ""))
    field = fields.get(field_slug)
    if field is None:
        raise FieldValidationError(f"Filter field is not allowed: {field_slug!r}")
    if op not in field.filter_ops:
        raise FieldValidationError(f"Filter op {op!r} is not allowed for field {field_slug!r}")
    if op in _VALUELESS_OPS:
        return
    value = node.get("value")
    if op in _LIST_VALUE_OPS:
        if isinstance(value, list) and not all(_is_scalar(item) for item in value):
            raise FieldValidationError(f"Filter values for {field_slug!r} must be scalars")
    elif not _is_scalar(value):
        raise FieldValidationError(f"Filter value for {field_slug!r} must be a scalar")
    elif field.value_type == "datetime" and value is not None and not _is_iso_datetime(value):
        # Postgres also reads ``epoch``, ``today`` or ``infinity``; the bounds a
        # view pushes down for event and fact rows cannot, so they are refused.
        raise FieldValidationError(f"Filter value for {field_slug!r} must be an ISO date or time")


def _is_iso_datetime(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _is_scalar(value: Any) -> bool:
    return value is None or isinstance(value, str | int | float | bool)


def _validate_sort_stack(sorts: list[dict[str, Any]], fields: dict[str, FieldDefinition]) -> None:
    if not isinstance(sorts, list):
        raise FieldValidationError("Sort stack must be a list")
    if len(sorts) > MAX_SORT_LEVELS:
        raise FieldValidationError(f"At most {MAX_SORT_LEVELS} sort levels are allowed")
    for item in sorts:
        if not isinstance(item, dict):
            raise FieldValidationError("Sort item must be an object")
        field_slug = str(item.get("field", ""))
        field = fields.get(field_slug)
        if field is None:
            raise FieldValidationError(f"Sort field is not allowed: {field_slug!r}")
        if not field.sort_allowed:
            raise FieldValidationError(f"Field is not sortable: {field_slug!r}")
        direction = item.get("direction", "asc")
        if direction not in {"asc", "desc"}:
            raise FieldValidationError("Sort direction must be 'asc' or 'desc'")


def _validate_grouping(grouping: dict[str, Any], fields: dict[str, FieldDefinition]) -> None:
    if not grouping:
        return
    for key in ("field", "subfield"):
        field_slug = grouping.get(key)
        if not field_slug:
            continue
        field = fields.get(str(field_slug))
        if field is None:
            raise FieldValidationError(f"Group field is not allowed: {field_slug!r}")
        if not field.group_allowed:
            raise FieldValidationError(f"Field is not groupable: {field_slug!r}")


def _validate_display(display: dict[str, Any], fields: dict[str, FieldDefinition]) -> None:
    if not display:
        return
    visible = display.get("visible_fields", [])
    order = display.get("field_order", [])
    widths = display.get("field_widths", {})
    for collection in (visible, order):
        if collection is None:
            continue
        if not isinstance(collection, list):
            raise FieldValidationError("Display field collections must be lists")
        for field_slug in collection:
            if str(field_slug) not in fields:
                raise FieldValidationError(f"Display field is not allowed: {field_slug!r}")
    if widths is not None:
        if not isinstance(widths, dict):
            raise FieldValidationError("Display field_widths must be an object")
        for field_slug, width in widths.items():
            if str(field_slug) not in fields:
                raise FieldValidationError(f"Display width field is not allowed: {field_slug!r}")
            if not isinstance(width, int | float) or width <= 0:
                raise FieldValidationError("Display widths must be positive numbers")


def _validate_value_type(value_type: str, value: Any, validation: dict[str, Any]) -> None:
    if value is None:
        if validation.get("required"):
            raise FieldValidationError("Annotation value is required")
        return
    if value_type in {"text", "url", "enum", "relation"} and not isinstance(value, str):
        raise FieldValidationError(f"Annotation value for {value_type!r} must be a string")
    if value_type in {"number", "duration", "currency"} and not isinstance(
        value, int | float | Decimal
    ):
        raise FieldValidationError(f"Annotation value for {value_type!r} must be numeric")
    if value_type == "bool" and not isinstance(value, bool):
        raise FieldValidationError("Annotation value for 'bool' must be boolean")
    if value_type == "datetime" and not isinstance(value, str | datetime):
        raise FieldValidationError("Annotation value for 'datetime' must be an ISO string")
    if value_type == "json" and not isinstance(value, dict | list | str | int | float | bool):
        raise FieldValidationError("Annotation value for 'json' is not JSON-compatible")
    if value_type == "enum":
        options = validation.get("options")
        if isinstance(options, list) and options and value not in options:
            raise FieldValidationError("Annotation enum value is not in the allowed options")
