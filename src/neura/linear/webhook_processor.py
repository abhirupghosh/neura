"""Process Linear webhook events and update the local cache."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import structlog

if TYPE_CHECKING:
    from neura.db.repositories.linear_issue_repo import LinearIssueRepository

logger = structlog.get_logger(__name__)


class LinearWebhookProcessor:
    """Process Linear webhook payloads and update cache tables."""

    def __init__(self, *, issue_repo: LinearIssueRepository) -> None:
        self._issue_repo = issue_repo

    async def process(self, payload: dict[str, Any]) -> None:
        """Dispatch a webhook payload by type and action.

        Args:
            payload: The raw webhook JSON payload from Linear.
        """
        event_type = payload.get("type", "")
        action = payload.get("action", "")
        data = payload.get("data", {})

        logger.info(
            "linear.webhook_process",
            event_type=event_type,
            action=action,
        )

        if event_type == "Issue":
            await self._handle_issue(action, data)
        elif event_type == "IssueLabel":
            # Label changes on issues — re-fetch issue if available
            issue_id = data.get("issueId", "")
            if issue_id:
                await self._handle_issue_label(issue_id, data)
        else:
            logger.debug("linear.webhook_unhandled", event_type=event_type, action=action)

    async def _handle_issue(self, action: str, data: dict[str, Any]) -> None:
        """Handle Issue create/update/remove events."""
        issue_id = data.get("id", "")
        if not issue_id:
            return

        if action in ("create", "update"):
            state = data.get("state", {}) or {}
            assignee = data.get("assignee", {}) or {}
            team = data.get("team", {}) or {}
            project = data.get("project", {}) or {}

            labels = data.get("labels", [])
            labels_json = json.dumps(
                [
                    {
                        "id": lb.get("id", ""),
                        "name": lb.get("name", ""),
                        "color": lb.get("color", ""),
                    }
                    for lb in (labels if isinstance(labels, list) else [])
                ]
            )

            parent_obj = data.get("parent") if isinstance(data.get("parent"), dict) else {}
            parent_id = parent_obj.get("id") or data.get("parentId") or ""
            await self._issue_repo.upsert(
                issue_id=issue_id,
                identifier=data.get("identifier", ""),
                title=data.get("title", ""),
                description=data.get("description"),
                state_id=state.get("id", data.get("stateId", "")),
                state_name=state.get("name", ""),
                state_type=state.get("type", ""),
                assignee_id=assignee.get("id", data.get("assigneeId", "")),
                assignee_name=assignee.get("name", ""),
                priority=data.get("priority", 0),
                project_id=project.get("id", data.get("projectId", "")),
                team_id=team.get("id", data.get("teamId", "")),
                labels_json=labels_json,
                url=data.get("url", ""),
                sort_order=data.get("sortOrder", 0),
                parent_id=parent_id,
            )
            logger.info("linear.webhook_issue_cached", issue_id=issue_id, action=action)

            # ADR-0017 §Decision 5 — terminal workflow states auto-release
            # any active orchestrator claim on this issue. The hook is a
            # no-op when the new state is non-terminal or when there's no
            # active claim. Fire-and-forget: webhook delivery must not
            # depend on the orchestrator pool being reachable.
            new_state_type = state.get("type", "")
            if new_state_type:
                from neura.agent_orchestrator.workflow_hook import (
                    on_workflow_state_transition,
                )

                try:
                    await on_workflow_state_transition(
                        linear_issue_id=issue_id,
                        new_state_type=new_state_type,
                    )
                except Exception as exc:  # noqa: BLE001 — never crash the webhook
                    logger.warning(
                        "linear.workflow_hook_failed",
                        issue_id=issue_id,
                        new_state_type=new_state_type,
                        error=f"{type(exc).__name__}: {exc}",
                    )

        elif action == "remove":
            await self._issue_repo.delete(issue_id)
            logger.info("linear.webhook_issue_removed", issue_id=issue_id)

    async def _handle_issue_label(self, issue_id: str, data: dict[str, Any]) -> None:
        """Handle label changes on issues.

        Note: IssueLabel webhook ``data`` is the label object itself, not the
        parent issue with a full labels list.  We cannot reliably rebuild the
        labels array from a single-label event, so we skip the cache update here.
        The full Issue webhook (create/update) already handles labels correctly.
        """
        logger.debug(
            "linear.webhook_issue_label_skipped",
            issue_id=issue_id,
            reason="IssueLabel payload lacks full label list; Issue webhook handles labels",
        )
