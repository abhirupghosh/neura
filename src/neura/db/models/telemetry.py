"""Telemetry-ingestion model dataclasses (NEURA-644).

Mirrors the row shape of the ``telemetry_devices`` / ``telemetry_sessions``
/ ``telemetry_events`` tables added by migration ``052_telemetry_ingestion``.

Dataclass conventions follow :mod:`neura.db.models.automation` and
:mod:`neura.db.models.code_session`:

* IDs are stringified UUIDs (codebase convention — the DB stores real
  ``UUID`` columns).
* JSONB columns surface as ``dict[str, Any]`` after the repo decode step.
* Enum-like fields use :class:`typing.Literal` mirrors of the DB-side
  ``CHECK`` constraints.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

TelemetryTool = Literal["claude", "codex", "grok", "cursor", "devin"]

TelemetryEventType = Literal[
    "user_message",
    "assistant_message",
    "system_message",
    "tool_call",
    "tool_result",
    "subagent_spawn",
    "permission_mode_change",
    "plan_update",
    "interruption",
    "agent_question",
    "hook_event",
    "tool_denial",
    "session_meta",
    "turn_context",
    "mcp_call",
    "attachment",
    "response_item",
    "event_msg",
    "exec_command_begin",
    "exec_command_end",
    "patch_apply",
    "reasoning",
    "token_usage",
    "raw_event",
    "workflow_started",
    "phase_changed",
    "permission_requested",
    "permission_resolved",
]


@dataclass
class TelemetryDevice:
    """One row in ``telemetry_devices`` — a (user, hostname) binding.

    Devices are mutable bindings. A user who swaps MBPs registers a new
    device row and keeps shipping; sessions previously stamped with the
    old ``device_id`` stay attributed via ``user_id``.
    """

    id: str
    user_id: str
    hostname: str
    os: str | None
    daemon_version: str | None
    first_seen_at: datetime
    last_seen_at: datetime


@dataclass
class TelemetrySession:
    """One row in ``telemetry_sessions`` — a Claude/Codex JSONL session.

    ``external_session_id`` is the session UUID surfaced by the tool
    itself (Claude Code's session uuid, Codex's session_meta id). The
    table's ``UNIQUE(user_id, tool, external_session_id)`` constraint
    lets the daemon retry registration / replay from byte-0 after a
    fresh install without creating duplicates.

    ``cwd`` + repo metadata are populated at ingest from session_meta
    / Claude cwd / Codex ``git.repository_url``. Graph columns attach
    each atomic chat to its family and parent (neura#340).
    """

    id: str
    user_id: str
    device_id: str | None
    tool: TelemetryTool
    external_session_id: str
    started_at: datetime | None
    last_event_at: datetime | None
    cwd: str | None
    repo_owner: str | None
    repo_name: str | None
    branch: str | None
    base_commit: str | None
    created_at: datetime
    kind: str | None = None
    family_id: str | None = None
    parent_external_id: str | None = None
    workflow_id: str | None = None
    nick: str | None = None
    agent_path: str | None = None
    originator: str | None = None
    github_issue: str | None = None
    first_speaker: str | None = None
    first_prompt_preview: str | None = None
    repo_source: str | None = None


@dataclass
class TelemetryEvent:
    """One row in ``telemetry_events`` — a parsed Claude/Codex event.

    ``seq`` is a monotonic 0-based counter scoped to ``session_id``,
    assigned inside a transaction by the repository.

    ``idempotency_key`` is a daemon-side SHA-256 over
    ``(external_session_id, type, occurred_at_rfc3339, intrinsic_id)``
    where ``intrinsic_id`` is Claude's event uuid or Codex's equivalent.
    The server-side ``UNIQUE`` constraint is the dedup backstop; batch
    upload uses ``ON CONFLICT DO NOTHING`` so 5-minute polls that
    re-ship overlapping windows return cleanly.
    """

    id: str
    session_id: str
    seq: int
    idempotency_key: str
    type: TelemetryEventType
    payload: dict[str, Any]
    occurred_at: datetime
    ingested_at: datetime


GitContextKind = Literal["cwd", "touched_path"]


@dataclass
class TelemetryGitContext:
    """One row in ``telemetry_git_contexts`` (telemetry migration 017).

    A git toplevel the ``code-telemetry`` daemon resolved on one host,
    keyed ``UNIQUE(user_id, hostname, md5(root_path))``. ``remote_url`` is
    stored with userinfo stripped; ``repo_owner`` / ``repo_name`` are the
    host-checked GitHub parse of it and stay ``None`` for a non-GitHub
    remote. ``observed_path`` is informational only — nothing keys on it.
    ``kind`` mirrors ``ck_telemetry_git_contexts_kind``.
    ``reattribution_pending`` is True until a sweep has settled every
    session under the root.
    """

    id: str
    user_id: str
    hostname: str
    root_path: str
    kind: GitContextKind
    observed_path: str | None = None
    remote_url: str | None = None
    repo_owner: str | None = None
    repo_name: str | None = None
    branch: str | None = None
    commit: str | None = None
    is_worktree: bool = False
    main_repo_path: str | None = None
    captured_at: datetime | None = None
    resolver_version: int | None = None
    reattribution_pending: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None
