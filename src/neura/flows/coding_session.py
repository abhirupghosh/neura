"""CodingSessionFlow — dispatch a ticket to the background coding harness.

Project 015 (Background Coding Harness), P1 DISPATCH (NEURA-636 / NEURA-638),
extended in Phase C of the GitHub Issues cutover.

This flow is the *trigger* seam between Neura's existing webhook ingest and the
Modal sandbox data plane. It matches:

* **Linear** ``Issue`` create/update that assigns the agent
  (``CODING_AGENT_LINEAR_USER_ID``) or carries the trigger label
  (``CODING_AGENT_TRIGGER_LABEL``).
* **GitHub** ``issues`` events (assigned / labeled / opened / reopened)
  that assign ``CODING_AGENT_GITHUB_LOGIN`` or carry the same trigger
  label. Canonical ``ticket_id`` is ``owner/repo#number``.

On a match it creates a ``code_sessions`` row (``status='pending'``) and
enqueues the arq job ``process_coding_session``. The arq job owns the rest
of the lifecycle: claim → run sandbox → PR → In Review.

Conservative by design: the flow only matches when ``CODING_HARNESS_ENABLED``
is set *and* at least one of the trigger signals is configured.
"""

from __future__ import annotations

import time
from typing import Any

import structlog

from neura.agent_orchestrator.ticket_id import format_github_ticket_id
from neura.config import Settings, get_settings
from neura.events.normalized import NormalizedEvent
from neura.flows.base import FlowDefinition, FlowResult

logger = structlog.get_logger(__name__)

# Linear issue actions that can hand work to the agent.
_LINEAR_TRIGGER_ACTIONS = frozenset({"create", "update"})

# GitHub issues actions that can hand work to the agent.
_GITHUB_TRIGGER_ACTIONS = frozenset(
    {"opened", "reopened", "assigned", "labeled", "edited"}
)


class _AmbiguousRepoError(Exception):
    """Raised when a project links multiple repos and none was selected."""


class CodingSessionFlow(FlowDefinition):
    """Flow that dispatches an assigned/labelled ticket to a Modal sandbox."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    @property
    def name(self) -> str:
        return "coding-session"

    @property
    def description(self) -> str:
        return (
            "Dispatches a Linear or GitHub issue assigned/labelled for the "
            "agent to a coding sandbox"
        )

    def _resolve_settings(self) -> Settings:
        return self._settings or get_settings()

    # ------------------------------------------------------------------
    # Matching
    # ------------------------------------------------------------------

    def matches(self, event: NormalizedEvent) -> bool:
        """Match Linear Issue or GitHub issues assign/label triggers.

        Returns ``True`` only when ``CODING_HARNESS_ENABLED`` is set and
        the event is a configured assign/label hand-off.
        """
        settings = self._resolve_settings()
        if not settings.CODING_HARNESS_ENABLED:
            return False
        if event.source == "linear" and event.event_type == "issue":
            if event.action not in _LINEAR_TRIGGER_ACTIONS:
                return False
            return self._linear_assigned_to_agent(event, settings) or self._has_trigger_label(
                event, settings
            )
        if event.source == "github" and event.event_type == "issues":
            if event.action not in _GITHUB_TRIGGER_ACTIONS:
                return False
            # Never dispatch on PR-shaped issues.
            issue = event.payload.get("issue") or {}
            if isinstance(issue, dict) and isinstance(issue.get("pull_request"), dict):
                return False
            return self._github_assigned_to_agent(event, settings) or self._has_trigger_label(
                event, settings, labels_from_github=True
            )
        return False

    @staticmethod
    def _linear_assigned_to_agent(event: NormalizedEvent, settings: Settings) -> bool:
        agent_id = settings.CODING_AGENT_LINEAR_USER_ID.strip()
        if not agent_id:
            return False
        assignee = event.payload.get("assignee") or {}
        if not isinstance(assignee, dict):
            return False
        assignee_id = str(assignee.get("id") or "").strip()
        return bool(assignee_id) and assignee_id == agent_id

    @staticmethod
    def _github_assigned_to_agent(event: NormalizedEvent, settings: Settings) -> bool:
        """True when the issue is assigned to ``CODING_AGENT_GITHUB_LOGIN``."""
        target = settings.CODING_AGENT_GITHUB_LOGIN.strip().lower()
        if not target:
            return False
        issue = event.payload.get("issue") or {}
        if not isinstance(issue, dict):
            issue = {}
        # GitHub may send `assignee` (singular) and/or `assignees` (list).
        logins: list[str] = []
        assignee = issue.get("assignee") or event.payload.get("assignee")
        if isinstance(assignee, dict):
            login = str(assignee.get("login") or "").strip()
            if login:
                logins.append(login.lower())
        for a in issue.get("assignees") or []:
            if isinstance(a, dict):
                login = str(a.get("login") or "").strip()
                if login:
                    logins.append(login.lower())
        return target in logins

    @staticmethod
    def _has_trigger_label(
        event: NormalizedEvent,
        settings: Settings,
        *,
        labels_from_github: bool = False,
    ) -> bool:
        """True when the issue carries the configured trigger label (by name)."""
        target = settings.CODING_AGENT_TRIGGER_LABEL.strip().lower()
        if not target:
            return False
        labels: list[Any]
        if labels_from_github:
            issue = event.payload.get("issue") or {}
            labels = list(issue.get("labels") or []) if isinstance(issue, dict) else []
            # Also accept top-level label on `labeled` action.
            if event.payload.get("label"):
                labels.append(event.payload["label"])
        else:
            labels = list(event.payload.get("labels") or [])
        for label in labels:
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
        """Create a pending ``code_sessions`` row and enqueue the job."""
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

        ticket_id, trigger_source = self._resolve_ticket(event)
        actor_user_id = self._resolve_actor_user_id(event, settings)
        prompt = self._build_prompt(event)

        try:
            repo_full_name = await self._resolve_target_repo(event, context, settings)
        except _AmbiguousRepoError as exc:
            return FlowResult(
                success=False,
                output="",
                duration_seconds=time.monotonic() - start,
                error=str(exc),
            )

        logger.info(
            "coding_session.dispatch.start",
            ticket_id=ticket_id,
            trigger_source=trigger_source,
            actor_user_id=actor_user_id,
            repo=repo_full_name,
        )

        # Dedup: don't spawn a second session while one is in flight.
        if ticket_id:
            existing = await code_session_repo.get_by_ticket(ticket_id)
            if existing and existing.get("status") not in ("failed", "released"):
                logger.info(
                    "coding_session.dispatch.deduped",
                    ticket_id=ticket_id,
                    existing_id=existing.get("id"),
                    status=existing.get("status"),
                )
                return FlowResult(
                    success=True,
                    output=(
                        f"Coding session already active for {ticket_id} "
                        f"(status={existing.get('status')}) — skipping re-dispatch"
                    ),
                    duration_seconds=time.monotonic() - start,
                )

        issue_url = ""
        if event.source == "github":
            issue = event.payload.get("issue") or {}
            if isinstance(issue, dict):
                issue_url = str(issue.get("html_url") or "")
        else:
            issue_url = str(event.payload.get("url") or "")

        try:
            session = await code_session_repo.create_session(
                actor_user_id=actor_user_id,
                trigger_source=trigger_source,
                repo_full_name=repo_full_name,
                ticket_id=ticket_id,
                status="pending",
                model_config={"prompt": prompt, "issue_url": issue_url},
            )
        except Exception as exc:  # pragma: no cover - defensive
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
            ticket_id=ticket_id,
            duration=elapsed,
        )
        issue_ref = ticket_id or "unknown issue"
        return FlowResult(
            success=True,
            output=f"Dispatched coding session {session_id} for {issue_ref}",
            duration_seconds=elapsed,
        )

    def _resolve_ticket(self, event: NormalizedEvent) -> tuple[str | None, str]:
        """Return ``(ticket_id, trigger_source)`` for the event."""
        if event.source == "github":
            owner = event.repo_owner.strip()
            repo = event.repo_name.strip()
            issue = event.payload.get("issue") or {}
            number: int | str | None = None
            if isinstance(issue, dict) and issue.get("number") is not None:
                number = issue["number"]
            elif event.issue_id and str(event.issue_id).isdigit():
                number = event.issue_id
            if owner and repo and number is not None:
                try:
                    return format_github_ticket_id(owner, repo, number), "github"
                except ValueError:
                    pass
            return None, "github"

        # Linear
        tid = str(event.payload.get("id") or event.issue_id or "").strip() or None
        return tid, "linear"

    async def _resolve_target_repo(
        self,
        event: NormalizedEvent,
        context: dict[str, Any],
        settings: Settings,
    ) -> str:
        """Pick the GitHub repo to dispatch the session to.

        Resolution order:

        1. Explicit ``context["repo_full_name"]``.
        2. For GitHub events: the event's ``owner/repo``.
        3. Linear project bindings (0 → default, 1 → use, N → error).
        4. ``settings.CODING_HARNESS_DEFAULT_REPO``.
        """
        explicit = str(context.get("repo_full_name") or "").strip()
        if explicit:
            return explicit

        if event.source == "github" and event.repo_owner and event.repo_name:
            repo_full = f"{event.repo_owner}/{event.repo_name}"
            # Optionally resolve Neura project for multi-binding awareness.
            int_repo = context.get("project_integration_repo")
            if int_repo is not None:
                from neura.projects.integrations import list_projects_for_github_repo

                project_ids = await list_projects_for_github_repo(int_repo, repo_full)
                if len(project_ids) > 1:
                    # Multiple projects share the repo — still unambiguous as
                    # the coding target *is* this repo.
                    logger.info(
                        "coding_session.dispatch.multi_project_repo",
                        repo=repo_full,
                        projects=project_ids,
                    )
            return repo_full

        project_repo = context.get("project_repo")
        int_repo = context.get("project_integration_repo")
        linear_project_id = self._extract_linear_project_id(event)
        if project_repo is not None and int_repo is not None and linear_project_id:
            neura_project_id = await self._neura_project_for_linear(int_repo, linear_project_id)
            if neura_project_id:
                from neura.projects.integrations import list_github_integrations

                cfgs = await list_github_integrations(int_repo, neura_project_id)
                repos = [c.repo_full_name for c in cfgs if c.repo_full_name]
                if len(repos) == 1:
                    return repos[0]
                if len(repos) > 1:
                    raise _AmbiguousRepoError(
                        f"Project {neura_project_id} links {len(repos)} GitHub repos "
                        f"({', '.join(repos)}); none was selected for the coding "
                        "session. Specify repo_full_name to disambiguate."
                    )

        return settings.CODING_HARNESS_DEFAULT_REPO

    @staticmethod
    def _extract_linear_project_id(event: NormalizedEvent) -> str:
        project = event.payload.get("project") or {}
        if isinstance(project, dict):
            pid = str(project.get("id") or "").strip()
            if pid:
                return pid
        return str(event.payload.get("project_id") or "").strip()

    @staticmethod
    async def _neura_project_for_linear(int_repo: Any, linear_project_id: str) -> str | None:
        rows = await int_repo._execute(  # noqa: SLF001
            "SELECT project_id FROM project_integrations "
            "WHERE integration_type = %s AND config->>'linear_project_id' = %s "
            "ORDER BY created_at LIMIT 1",
            ("linear", linear_project_id),
        )
        return rows[0]["project_id"] if rows else None

    @staticmethod
    def _resolve_actor_user_id(event: NormalizedEvent, settings: Settings) -> str:
        if event.source == "github":
            sender = event.sender.strip()
            if sender:
                return sender
            issue = event.payload.get("issue") or {}
            if isinstance(issue, dict):
                user = issue.get("user") or {}
                if isinstance(user, dict):
                    login = str(user.get("login") or "").strip()
                    if login:
                        return login
            return settings.CODING_AGENT_GITHUB_LOGIN.strip() or "unknown"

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
        if event.source == "github":
            issue = event.payload.get("issue") or {}
            if not isinstance(issue, dict):
                issue = {}
            title = str(issue.get("title") or "").strip()
            description = str(issue.get("body") or "").strip()
            default = "Work the assigned GitHub issue."
        else:
            title = str(event.payload.get("title") or "").strip()
            description = str(event.payload.get("description") or "").strip()
            default = "Work the assigned Linear issue."
        parts = []
        if title:
            parts.append(f"# {title}")
        if description:
            parts.append(description)
        return "\n\n".join(parts) if parts else default
