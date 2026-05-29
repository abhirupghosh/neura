"""CodingSessionFlow — dispatch a Linear ticket to the background coding harness.

Project 015 (Background Coding Harness), P1 DISPATCH (NEURA-636 / NEURA-638).

This flow is the *trigger* seam between Neura's existing webhook ingest and the
Modal sandbox data plane. It matches a Linear ``Issue`` event that hands work to
the agent — either by **assigning** the issue to the configured agent identity
(``CODING_AGENT_LINEAR_USER_ID``) or by tagging it with the explicit
**trigger label** (``CODING_AGENT_TRIGGER_LABEL``). On a match it creates a
``code_sessions`` row (``status='pending'``) and enqueues the arq job
``process_coding_session`` with the new session id. The arq job (see
``neura.queue.jobs.coding_session``) owns the rest of the lifecycle: claim →
run sandbox → PR → In Review.

Conservative by design: the flow only matches when ``CODING_HARNESS_ENABLED`` is
set *and* at least one of the two trigger signals is configured, so a bare
deploy can never spuriously fire sandboxes. See spec §Scope (dispatch row) and
ADR-0022 §3.
"""

from __future__ import annotations

import time
from typing import Any

import structlog

from neura.config import Settings, get_settings
from neura.events.normalized import NormalizedEvent
from neura.flows.base import FlowDefinition, FlowResult

logger = structlog.get_logger(__name__)

# Linear issue actions that can hand work to the agent. "create" covers an issue
# created already-assigned / already-labelled; "update" covers a later assign or
# label add.
_TRIGGER_ACTIONS = frozenset({"create", "update"})


class CodingSessionFlow(FlowDefinition):
    """Flow that dispatches an assigned/labelled Linear issue to a Modal sandbox."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    @property
    def name(self) -> str:
        return "coding-session"

    @property
    def description(self) -> str:
        return "Dispatches a Linear issue assigned/labelled for the agent to a coding sandbox"

    def _resolve_settings(self) -> Settings:
        return self._settings or get_settings()

    # ------------------------------------------------------------------
    # Matching
    # ------------------------------------------------------------------

    def matches(self, event: NormalizedEvent) -> bool:
        """Match a Linear Issue create/update that assigns or @-labels the agent.

        Returns ``True`` only when *all* of:

        * ``CODING_HARNESS_ENABLED`` is set;
        * the event is a Linear ``Issue`` create/update;
        * the issue is assigned to ``CODING_AGENT_LINEAR_USER_ID`` **or** carries
          the ``CODING_AGENT_TRIGGER_LABEL`` label.

        With neither agent id nor (a non-empty) trigger label configured the
        flow never matches — the gate stays closed by default.
        """
        settings = self._resolve_settings()
        if not settings.CODING_HARNESS_ENABLED:
            return False
        if event.source != "linear" or event.event_type != "issue":
            return False
        if event.action not in _TRIGGER_ACTIONS:
            return False
        return self._assigned_to_agent(event, settings) or self._has_trigger_label(event, settings)

    @staticmethod
    def _assigned_to_agent(event: NormalizedEvent, settings: Settings) -> bool:
        """True when the issue assignee matches the configured agent user id."""
        agent_id = settings.CODING_AGENT_LINEAR_USER_ID.strip()
        if not agent_id:
            return False
        assignee = event.payload.get("assignee") or {}
        if not isinstance(assignee, dict):
            return False
        assignee_id = str(assignee.get("id") or "").strip()
        return bool(assignee_id) and assignee_id == agent_id

    @staticmethod
    def _has_trigger_label(event: NormalizedEvent, settings: Settings) -> bool:
        """True when the issue carries the configured trigger label (by name)."""
        target = settings.CODING_AGENT_TRIGGER_LABEL.strip().lower()
        if not target:
            return False
        for label in event.payload.get("labels") or []:
            name = ""
            if isinstance(label, dict):
                name = str(label.get("name") or "")
            elif isinstance(label, str):
                name = label
            if name.strip().lower() == target:
                return True
        return False

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        """Create a pending ``code_sessions`` row and enqueue ``process_coding_session``.

        Required ``context`` entries:

        * ``code_session_repo`` — a :class:`CodeSessionRepository`.
        * ``queue_manager`` — a :class:`QueueManager` (or any object exposing an
          ``enqueue_job(job_name, **kwargs)`` coroutine).

        The session is persisted before the job is enqueued so the worker always
        loads a real row; the row is the durable record even if the enqueue
        races a worker restart.
        """
        start = time.monotonic()
        settings = self._resolve_settings()

        code_session_repo = context.get("code_session_repo")
        queue_manager = context.get("queue_manager")
        if code_session_repo is None or queue_manager is None:
            return FlowResult(
                success=False,
                output="",
                duration_seconds=time.monotonic() - start,
                error="code_session_repo or queue_manager not available in flow context",
            )

        linear_issue_id = str(event.payload.get("id") or event.issue_id or "").strip() or None
        actor_user_id = self._resolve_actor_user_id(event, settings)
        repo_full_name = settings.CODING_HARNESS_DEFAULT_REPO
        prompt = self._build_prompt(event)

        logger.info(
            "coding_session.dispatch.start",
            linear_issue_id=linear_issue_id,
            actor_user_id=actor_user_id,
            repo=repo_full_name,
        )

        # Dedup: a Linear issue emits a webhook on every edit while it stays
        # assigned/labelled. Don't spawn a second session (and a doomed
        # claim-conflict job) while one is already in flight for this issue.
        if linear_issue_id:
            existing = await code_session_repo.get_by_linear_issue(linear_issue_id)
            if existing and existing.get("status") not in ("failed", "released"):
                logger.info(
                    "coding_session.dispatch.deduped",
                    linear_issue_id=linear_issue_id,
                    existing_id=existing.get("id"),
                    status=existing.get("status"),
                )
                return FlowResult(
                    success=True,
                    output=(
                        f"Coding session already active for {linear_issue_id} "
                        f"(status={existing.get('status')}) — skipping re-dispatch"
                    ),
                    duration_seconds=time.monotonic() - start,
                )

        try:
            session = await code_session_repo.create_session(
                actor_user_id=actor_user_id,
                trigger_source="linear",
                repo_full_name=repo_full_name,
                linear_issue_id=linear_issue_id,
                status="pending",
                model_config={"prompt": prompt, "issue_url": event.payload.get("url", "")},
            )
        except Exception as exc:  # pragma: no cover - defensive, surfaced as FlowResult
            logger.error("coding_session.dispatch.create_failed", error=str(exc))
            return FlowResult(
                success=False,
                output="",
                duration_seconds=time.monotonic() - start,
                error=f"Failed to create code_session: {exc}",
            )

        session_id = session.get("id", "")
        if not session_id:
            return FlowResult(
                success=False,
                output="",
                duration_seconds=time.monotonic() - start,
                error="create_session returned no id",
            )

        await queue_manager.enqueue_job(
            "process_coding_session",
            code_session_id=session_id,
        )

        elapsed = time.monotonic() - start
        logger.info(
            "coding_session.dispatch.enqueued",
            code_session_id=session_id,
            linear_issue_id=linear_issue_id,
            duration=elapsed,
        )
        issue_ref = linear_issue_id or "unknown issue"
        return FlowResult(
            success=True,
            output=f"Dispatched coding session {session_id} for {issue_ref}",
            duration_seconds=elapsed,
        )

    @staticmethod
    def _resolve_actor_user_id(event: NormalizedEvent, settings: Settings) -> str:
        """Resolve the Neura actor for the session.

        P1: actor identity is best-effort. We prefer the issue assignee id, then
        the issue creator id, then the configured agent identity as a fallback.
        P2 wires per-user Codex auth keyed on this id (spec §Per-user Codex
        credentials).
        """
        assignee = event.payload.get("assignee") or {}
        if isinstance(assignee, dict):
            assignee_id = str(assignee.get("id") or "").strip()
            if assignee_id:
                return assignee_id
        creator_id = str(event.payload.get("creator_id") or "").strip()
        if creator_id:
            return creator_id
        return settings.CODING_AGENT_LINEAR_USER_ID.strip() or "unknown"

    @staticmethod
    def _build_prompt(event: NormalizedEvent) -> str:
        """Build the natural-language task prompt from the Linear issue."""
        title = str(event.payload.get("title") or "").strip()
        description = str(event.payload.get("description") or "").strip()
        parts = []
        if title:
            parts.append(f"# {title}")
        if description:
            parts.append(description)
        return "\n\n".join(parts) if parts else "Work the assigned Linear issue."
