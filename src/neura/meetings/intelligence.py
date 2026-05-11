"""Deterministic Meeting Intelligence service for Phase 3."""

from __future__ import annotations

import uuid
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any

from neura.meetings.slack_templates import (
    build_pre_meeting_brief_blocks,
    pre_meeting_brief_fallback_text,
)


class MeetingIntelligenceService:
    """In-process Phase 3 service with production-shaped seams.

    The service owns deterministic meeting fixtures until the live Notion,
    Slack canvas, Outlook, and Linear adapters are connected to DB-backed
    repositories. It deliberately exposes the same methods consumed by the
    admin cron and meeting proxy routes.
    """

    def __init__(self, *, slack_client: Any | None = None) -> None:
        self._slack_client = slack_client
        self._meetings: dict[str, dict[str, Any]] = {}
        self._opted_out_user_ids: set[str] = set()

    async def seed_test_data(
        self,
        *,
        scenario: str | None = None,
        args: dict[str, Any] | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        """Seed deterministic meeting data for E2E and local dogfood."""
        args = args or {}
        meeting_id = str(args.get("meeting_id") or "phase3-identity-resolver")
        meeting = self._ensure_meeting(meeting_id)
        if scenario in {"phase-3-opt-out", "pre-meeting-brief-opt-out"}:
            user_id = str(args.get("user_id") or "user-opted-out")
            self._opted_out_user_ids.add(user_id)
        return {
            "seed_id": meeting_id,
            "created": {"meetings": 1, "action_items": len(meeting["action_items"])},
            "meeting_id": meeting_id,
            "result": {"meeting": deepcopy(meeting)},
        }

    async def run_now(
        self,
        *,
        name: str,
        tenant_id: str,
        args: dict[str, Any] | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        """Run one Phase 3 cron by name through the admin orchestration seam."""
        args = args or {}
        if name == "meeting-ingest":
            return await self._run_meeting_ingest(tenant_id=tenant_id, args=args)
        if name == "pre-meeting-brief":
            return await self._run_pre_meeting_brief(tenant_id=tenant_id, args=args)
        return {
            "run_id": f"cron-{uuid.uuid4()}",
            "status": "skipped",
            "cron": name,
            "reason": "unsupported_meeting_intelligence_cron",
        }

    async def get_meeting(self, *, meeting_id: str, **_: Any) -> dict[str, Any]:
        """Return a caller-scoped meeting page payload."""
        return deepcopy(self._ensure_meeting(meeting_id))

    async def approve_action_item(
        self,
        *,
        meeting_id: str,
        action_item_id: str,
        **_: Any,
    ) -> dict[str, Any]:
        """Approve a draft action item and return the Linear draft payload."""
        meeting = self._ensure_meeting(meeting_id)
        action = self._find_action(meeting, action_item_id)
        action["status"] = "approved"
        action["linear_issue"] = {
            "id": f"linear-draft-{action_item_id}",
            "identifier": "NEURA-DRAFT-1",
            "title": action["title"],
            "url": f"https://linear.app/platform/issue/NEURA-DRAFT-1/{action_item_id}",
            "labels": ["from-neura"],
            "state": "draft",
        }
        return {"meeting_id": meeting_id, "action_item": deepcopy(action)}

    async def discard_action_item(
        self,
        *,
        meeting_id: str,
        action_item_id: str,
        **_: Any,
    ) -> dict[str, Any]:
        """Discard a draft action item."""
        meeting = self._ensure_meeting(meeting_id)
        action = self._find_action(meeting, action_item_id)
        action["status"] = "discarded"
        return {"meeting_id": meeting_id, "action_item": deepcopy(action)}

    async def _run_meeting_ingest(
        self,
        *,
        tenant_id: str,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        meeting_id = str(args.get("meeting_id") or "phase3-identity-resolver")
        meeting = self._ensure_meeting(meeting_id)
        meeting["tenant_id"] = tenant_id
        meeting["source"] = {
            "notion_page_id": args.get("notion_page_id") or "notion-phase3-meeting",
            "slack_canvas_id": args.get("slack_canvas_id") or "canvas-phase3-meeting",
        }
        if args.get("minutes"):
            meeting["minutes"] = str(args["minutes"])
        if args.get("action_text"):
            meeting["action_items"][0]["title"] = str(args["action_text"])
        return {
            "run_id": f"meeting-ingest-{uuid.uuid4()}",
            "status": "completed",
            "cron": "meeting-ingest",
            "processed": 1,
            "meetings": [deepcopy(meeting)],
        }

    async def _run_pre_meeting_brief(
        self,
        *,
        tenant_id: str,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        meeting_id = str(args.get("meeting_id") or "phase3-identity-resolver")
        user_id = str(args.get("user_id") or "user-phase3-attendee")
        if user_id in self._opted_out_user_ids or user_id in set(args.get("opt_out_user_ids", [])):
            return {
                "run_id": f"pre-meeting-brief-{uuid.uuid4()}",
                "status": "completed",
                "cron": "pre-meeting-brief",
                "delivered": 0,
                "suppressed": 1,
                "reason": "user_opted_out",
            }

        meeting = self._ensure_meeting(meeting_id)
        low_data = bool(args.get("low_data"))
        brief = self._brief_payload(meeting, user_id=user_id, low_data=low_data)
        slack_response: dict[str, Any] | None = None
        channel = args.get("slack_channel")
        if channel and self._slack_client is not None:
            blocks = build_pre_meeting_brief_blocks(brief)
            text = pre_meeting_brief_fallback_text(brief)
            post_blocks = getattr(self._slack_client, "post_blocks", None)
            if post_blocks is not None:
                slack_response = await post_blocks(channel=str(channel), text=text, blocks=blocks)

        return {
            "run_id": f"pre-meeting-brief-{uuid.uuid4()}",
            "status": "completed",
            "cron": "pre-meeting-brief",
            "tenant_id": tenant_id,
            "delivered": 1,
            "suppressed": 0,
            "brief": brief,
            "blocks": build_pre_meeting_brief_blocks(brief),
            "slack_response": slack_response,
        }

    def _ensure_meeting(self, meeting_id: str) -> dict[str, Any]:
        meeting = self._meetings.get(meeting_id)
        if meeting is not None:
            return meeting

        starts_at = (datetime.now(UTC) + timedelta(minutes=6)).isoformat()
        meeting = {
            "id": meeting_id,
            "tenant_id": "platform",
            "title": "Identity resolver ship review",
            "starts_at": starts_at,
            "duration_minutes": 30,
            "location": "Zoom",
            "attendees": [
                {"id": "person-sapna-g", "name": "Sapna G", "role": "owner"},
                {"id": "person-priya-acme", "name": "Priya from Acme", "role": "guest"},
            ],
            "minutes": "TODO: Sapna to ship identity resolver by Friday.",
            "decisions": [
                {
                    "id": "decision-meeting-action-loop",
                    "title": "Linear drafts require approval before write-back",
                    "status": "accepted",
                }
            ],
            "action_items": [
                {
                    "id": "action-identity-resolver",
                    "title": "Sapna to ship identity resolver by Friday",
                    "assignee": "Sapna G",
                    "due": "Friday",
                    "status": "draft",
                    "source": "notion",
                    "linear_issue": None,
                }
            ],
            "brief": {
                "opener": "Quick follow-up on the identity resolver ship path?",
                "bullets": [
                    "Sapna owns the identity resolver follow-through",
                    "The open ask is a Friday ship checkpoint",
                    "Linear write-back stays draft until approved",
                ],
            },
            "source_links": [
                {
                    "label": "Notion meeting notes",
                    "url": "https://notion.so/platform/phase3-identity-resolver",
                    "source_system": "notion",
                },
                {
                    "label": "Slack canvas",
                    "url": "https://neura.slack.com/docs/phase3-identity-resolver",
                    "source_system": "slack",
                },
            ],
            "preferences": {"briefs_enabled": True},
        }
        self._meetings[meeting_id] = meeting
        return meeting

    def _brief_payload(
        self,
        meeting: dict[str, Any],
        *,
        user_id: str,
        low_data: bool,
    ) -> dict[str, Any]:
        if low_data:
            bullets = [
                "We're still learning about Priya",
                "Use the meeting notes to confirm context live",
            ]
        else:
            bullets = list(meeting["brief"]["bullets"])
        return {
            "meeting_id": meeting["id"],
            "user_id": user_id,
            "title": f"{meeting['title']} starts soon",
            "context": f":calendar: {meeting['duration_minutes']} min - {meeting['location']}",
            "opener": meeting["brief"]["opener"],
            "bullets": bullets[:3],
            "source_links": ":page_facing_up: Notion notes - :speech_balloon: Slack canvas",
            "meeting_url": f"https://neura.abhirupghosh.com/meetings/{meeting['id']}",
            "low_data": low_data,
        }

    @staticmethod
    def _find_action(meeting: dict[str, Any], action_item_id: str) -> dict[str, Any]:
        for action in meeting["action_items"]:
            if action["id"] == action_item_id:
                return action
        raise KeyError(f"Unknown action item: {action_item_id}")
