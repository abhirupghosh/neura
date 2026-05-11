"""Deterministic Meeting Intelligence service for Phase 3."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from neura.config import get_settings
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.meetings.repository import MeetingPreferenceRepository, MeetingRepository
from neura.meetings.slack_templates import (
    build_pre_meeting_brief_blocks,
    pre_meeting_brief_fallback_text,
)

_DEFAULT_FRONTEND_URL = "https://neura.abhirupghosh.com"


class MeetingNotFoundError(LookupError):
    """Raised when a meeting is missing or hidden from the caller."""


class LinearWritebackUnavailableError(RuntimeError):
    """Raised when configured Linear write-back cannot create the issue."""


class ActionItemStateConflictError(ValueError):
    """Raised when a requested action item transition would desync source state."""


class MeetingIntelligenceService:
    """In-process Phase 3 service with production-shaped seams.

    The service owns deterministic meeting fixtures until the live Notion,
    Slack canvas, Outlook, and Linear adapters are connected to DB-backed
    repositories. It deliberately exposes the same methods consumed by the
    admin cron and meeting proxy routes.
    """

    def __init__(
        self,
        *,
        slack_client: Any | None = None,
        db_pool: Any | None = None,
        meeting_repository: Any | None = None,
        meeting_preferences_repository: Any | None = None,
        linear_oauth_config_repo: Any | None = None,
        linear_client_factory: Callable[[str], Any] | None = None,
        default_linear_team_id: str = "",
        default_linear_label_name: str = "from-neura",
    ) -> None:
        self._slack_client = slack_client
        self._repository = meeting_repository or (
            MeetingRepository(db_pool) if db_pool is not None else None
        )
        self._preferences_repository = meeting_preferences_repository or (
            MeetingPreferenceRepository(db_pool) if db_pool is not None else None
        )
        self._linear_oauth_config_repo = linear_oauth_config_repo
        self._linear_client_factory = linear_client_factory
        self._default_linear_team_id = default_linear_team_id
        self._default_linear_label_name = default_linear_label_name
        self._meetings: dict[tuple[str, str], dict[str, Any]] = {}
        self._opted_out_user_ids: set[tuple[str, str]] = set()
        self._delivered_brief_keys: set[tuple[str, str, str, str]] = set()

    async def seed_test_data(
        self,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
        scenario: str | None = None,
        args: dict[str, Any] | None = None,
        user: Any | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        """Seed deterministic meeting data for E2E and local dogfood."""
        args = args or {}
        meeting_id = str(args.get("meeting_id") or "phase3-identity-resolver")
        meeting = await self._load_or_ensure_meeting(
            tenant_id=tenant_id,
            meeting_id=meeting_id,
            create_if_missing=True,
        )
        if scenario in {
            "phase-3-calendar-event",
            "pre-meeting-brief-calendar-event",
            "outlook-calendar-event",
        }:
            starts_at = args.get("starts_at") or (datetime.now(UTC) + timedelta(minutes=6))
            meeting["starts_at"] = (
                starts_at.isoformat() if isinstance(starts_at, datetime) else str(starts_at)
            )
            meeting["tenant_id"] = tenant_id
            meeting["calendar_event_id"] = str(args.get("calendar_event_id") or meeting_id)
            if isinstance(args.get("attendees"), list):
                meeting["attendees"] = list(args["attendees"])
            else:
                meeting["attendees"] = [
                    {"id": "person-sapna-g", "name": "Sapna G", "role": "owner"},
                    {
                        "id": str(args.get("user_id") or "person-priya-acme"),
                        "user_id": str(args.get("user_id") or "person-priya-acme"),
                        "name": str(args.get("attendee_name") or "Priya from Acme"),
                        "role": "guest",
                        "slack_channel": str(args.get("slack_channel") or "D123"),
                    },
                ]
        if scenario in {"phase-3-opt-out", "pre-meeting-brief-opt-out"}:
            user_id = str(args.get("user_id") or "user-opted-out")
            self._opted_out_user_ids.add(_tenant_user_key(tenant_id, user_id))
            await self._set_briefs_enabled(tenant_id=tenant_id, user_id=user_id, enabled=False)
        _set_meeting_participant_visibility(meeting, user=user)
        await self._persist_meeting(tenant_id=tenant_id, meeting=meeting)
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
        user: Any | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        """Run one Phase 3 cron by name through the admin orchestration seam."""
        args = args or {}
        if name == "meeting-ingest":
            return await self._run_meeting_ingest(tenant_id=tenant_id, args=args, user=user)
        if name == "pre-meeting-brief":
            return await self._run_pre_meeting_brief(tenant_id=tenant_id, args=args)
        return {
            "run_id": f"cron-{uuid.uuid4()}",
            "status": "skipped",
            "cron": name,
            "reason": "unsupported_meeting_intelligence_cron",
        }

    async def get_meeting(
        self,
        *,
        meeting_id: str,
        tenant_id: str = DEFAULT_TENANT_ID,
        user: Any | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        """Return a caller-scoped meeting page payload."""
        meeting = await self._load_or_ensure_meeting(
            tenant_id=tenant_id,
            meeting_id=meeting_id,
            asker_user_id=_user_value(user, "id"),
        )
        payload = deepcopy(meeting)
        user_id = _user_value(user, "id")
        if user_id:
            payload.setdefault("preferences", {})["briefs_enabled"] = await self._briefs_enabled(
                tenant_id=tenant_id,
                user_id=str(user_id),
            )
        return payload

    async def approve_action_item(
        self,
        *,
        meeting_id: str,
        action_item_id: str,
        tenant_id: str = DEFAULT_TENANT_ID,
        linear_team_id: str | None = None,
        linear_project_id: str | None = None,
        linear_label_ids: list[str] | None = None,
        description: str | None = None,
        user: Any | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        """Approve a draft action item and return the Linear draft payload."""
        meeting = await self._load_or_ensure_meeting(
            tenant_id=tenant_id,
            meeting_id=meeting_id,
            asker_user_id=_user_value(user, "id"),
        )
        action = self._find_action(meeting, action_item_id)
        if action.get("status") == "discarded":
            raise ActionItemStateConflictError("Discarded action items cannot be approved in Neura")
        existing_issue = action.get("linear_issue")
        if isinstance(existing_issue, dict) and existing_issue:
            action["status"] = "approved"
            await self._persist_meeting(tenant_id=tenant_id, meeting=meeting)
            return {"meeting_id": meeting_id, "action_item": deepcopy(action)}

        linear_issue = await self._create_linear_issue(
            meeting=meeting,
            action=action,
            linear_team_id=linear_team_id,
            linear_project_id=linear_project_id,
            linear_label_ids=linear_label_ids,
            description=description,
        )
        if linear_issue is None and self._linear_writeback_required(linear_team_id):
            raise LinearWritebackUnavailableError("Linear write-back is not configured")
        action["status"] = "approved"
        action["linear_issue"] = linear_issue or self._local_linear_draft(action)
        await self._persist_meeting(tenant_id=tenant_id, meeting=meeting)
        return {"meeting_id": meeting_id, "action_item": deepcopy(action)}

    async def discard_action_item(
        self,
        *,
        meeting_id: str,
        action_item_id: str,
        tenant_id: str = DEFAULT_TENANT_ID,
        user: Any | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        """Discard a draft action item."""
        meeting = await self._load_or_ensure_meeting(
            tenant_id=tenant_id,
            meeting_id=meeting_id,
            asker_user_id=_user_value(user, "id"),
        )
        action = self._find_action(meeting, action_item_id)
        if action.get("status") == "approved" or action.get("linear_issue"):
            raise ActionItemStateConflictError(
                "Approved action items are managed in Linear and cannot be discarded in Neura"
            )
        action["status"] = "discarded"
        await self._persist_meeting(tenant_id=tenant_id, meeting=meeting)
        return {"meeting_id": meeting_id, "action_item": deepcopy(action)}

    async def set_brief_preference(
        self,
        *,
        meeting_id: str,
        enabled: bool,
        tenant_id: str = DEFAULT_TENANT_ID,
        user: Any | None = None,
        user_id: str | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        """Persist the caller's pre-meeting brief preference."""
        resolved_user_id = user_id or _user_value(user, "id")
        if not resolved_user_id:
            raise ValueError("user_id is required to update meeting brief preferences")
        meeting = await self.get_meeting(
            tenant_id=tenant_id,
            meeting_id=meeting_id,
            user={"id": str(resolved_user_id)},
        )
        if enabled:
            self._opted_out_user_ids.discard(_tenant_user_key(tenant_id, str(resolved_user_id)))
        else:
            self._opted_out_user_ids.add(_tenant_user_key(tenant_id, str(resolved_user_id)))
        await self._set_briefs_enabled(
            tenant_id=tenant_id,
            user_id=str(resolved_user_id),
            enabled=enabled,
        )
        preferences = deepcopy(meeting.get("preferences") or {})
        preferences["briefs_enabled"] = enabled
        return {
            "meeting_id": meeting_id,
            "preferences": preferences,
        }

    async def _upcoming_brief_targets(
        self,
        *,
        tenant_id: str,
        args: dict[str, Any],
    ) -> list[dict[str, str | None]]:
        now = _parse_datetime(args.get("now")) or datetime.now(UTC)
        window_minutes = int(args.get("window_minutes") or 30)
        window_end = now + timedelta(minutes=window_minutes)
        targets: list[dict[str, str | None]] = []
        meetings_by_id = {
            meeting_id: meeting
            for (stored_tenant_id, meeting_id), meeting in self._meetings.items()
            if stored_tenant_id == tenant_id
        }
        list_meetings = (
            getattr(self._repository, "list_meetings_for_brief_delivery", None)
            if self._repository is not None
            else None
        )
        if not callable(list_meetings):
            list_meetings = (
                getattr(self._repository, "list_meetings_starting_between", None)
                if self._repository is not None
                else None
            )
        if callable(list_meetings):
            for meeting in await list_meetings(
                tenant_id=tenant_id,
                starts_after=now,
                starts_before=window_end,
            ):
                meetings_by_id.setdefault(str(meeting.get("id")), meeting)
        for meeting in meetings_by_id.values():
            if str(meeting.get("tenant_id") or tenant_id) != tenant_id:
                continue
            starts_at = _parse_datetime(meeting.get("starts_at"))
            if starts_at is None or starts_at < now or starts_at > window_end:
                continue
            for attendee in meeting.get("attendees") or []:
                if not isinstance(attendee, dict):
                    continue
                user_id = await self._brief_user_id_for_attendee(tenant_id, attendee)
                if not user_id:
                    continue
                slack_channel = await self._slack_channel_for_attendee(attendee, args=args)
                if not slack_channel:
                    continue
                targets.append(
                    {
                        "meeting_id": str(meeting["id"]),
                        "user_id": str(user_id),
                        "slack_channel": slack_channel,
                    }
                )
        return targets

    async def _run_meeting_ingest(
        self,
        *,
        tenant_id: str,
        args: dict[str, Any],
        user: Any | None = None,
    ) -> dict[str, Any]:
        meeting_id = str(args.get("meeting_id") or "phase3-identity-resolver")
        meeting = await self._load_or_ensure_meeting(
            tenant_id=tenant_id,
            meeting_id=meeting_id,
            create_if_missing=True,
        )
        meeting["tenant_id"] = tenant_id
        if args.get("title"):
            meeting["title"] = str(args["title"])
        if args.get("starts_at"):
            meeting["starts_at"] = str(args["starts_at"])
        if args.get("duration_minutes"):
            meeting["duration_minutes"] = int(args["duration_minutes"])
        if args.get("location"):
            meeting["location"] = str(args["location"])
        if isinstance(args.get("attendees"), list):
            meeting["attendees"] = list(args["attendees"])
        if isinstance(args.get("decisions"), list):
            meeting["decisions"] = list(args["decisions"])
        if isinstance(args.get("action_items"), list):
            meeting["action_items"] = list(args["action_items"])
        if isinstance(args.get("source_links"), list):
            meeting["source_links"] = list(args["source_links"])
        meeting["source"] = {
            "notion_page_id": args.get("notion_page_id") or "notion-phase3-meeting",
            "slack_canvas_id": args.get("slack_canvas_id") or "canvas-phase3-meeting",
        }
        if args.get("minutes"):
            meeting["minutes"] = str(args["minutes"])
        if args.get("action_text") and meeting.get("action_items"):
            meeting["action_items"][0]["title"] = str(args["action_text"])
        if not isinstance(args.get("action_items"), list):
            extracted_actions = self._extract_action_items_from_minutes(
                str(meeting.get("minutes") or ""),
                existing_actions=meeting.get("action_items") or [],
            )
            if extracted_actions:
                meeting["action_items"] = extracted_actions
        _set_meeting_participant_visibility(meeting, user=user)
        await self._persist_meeting(tenant_id=tenant_id, meeting=meeting)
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
        if not args.get("meeting_id") and not args.get("user_id"):
            results = []
            for target in await self._upcoming_brief_targets(tenant_id=tenant_id, args=args):
                target_args = {
                    **args,
                    "meeting_id": target["meeting_id"],
                    "user_id": target["user_id"],
                    "slack_channel": target.get("slack_channel"),
                }
                results.append(
                    await self._run_pre_meeting_brief(tenant_id=tenant_id, args=target_args)
                )
            delivered = sum(int(result.get("delivered") or 0) for result in results)
            suppressed = sum(int(result.get("suppressed") or 0) for result in results)
            first_result = results[0] if results else {}
            return {
                "run_id": f"pre-meeting-brief-{uuid.uuid4()}",
                "status": "completed",
                "cron": "pre-meeting-brief",
                "tenant_id": tenant_id,
                "delivered": delivered,
                "suppressed": suppressed,
                "delivery_status": "delivered" if delivered else "no_upcoming_meetings",
                "results": results,
                "brief": first_result.get("brief"),
                "blocks": first_result.get("blocks") or [],
            }

        meeting_id = str(args.get("meeting_id") or "phase3-identity-resolver")
        user_id = str(args.get("user_id") or "user-phase3-attendee")
        run_opt_out_user_ids = set(args.get("opt_out_user_ids") or [])
        briefs_enabled = await self._briefs_enabled(tenant_id=tenant_id, user_id=user_id)
        if not briefs_enabled or user_id in run_opt_out_user_ids:
            return {
                "run_id": f"pre-meeting-brief-{uuid.uuid4()}",
                "status": "completed",
                "cron": "pre-meeting-brief",
                "delivered": 0,
                "suppressed": 1,
                "reason": "user_opted_out",
            }

        meeting = await self._load_or_ensure_meeting(
            tenant_id=tenant_id,
            meeting_id=meeting_id,
            asker_user_id=user_id,
        )
        low_data = bool(args.get("low_data"))
        brief = self._brief_payload(meeting, user_id=user_id, low_data=low_data)
        blocks = build_pre_meeting_brief_blocks(brief)
        slack_response: dict[str, Any] | None = None
        delivered = 0
        delivery_status = "missing_slack_channel"
        channel = args.get("slack_channel")
        delivery_key = (
            tenant_id,
            str(meeting.get("id") or meeting_id),
            user_id,
            str(meeting.get("starts_at") or ""),
        )
        if channel:
            delivery_status = "missing_slack_client"
        if channel and self._slack_client is not None:
            text = pre_meeting_brief_fallback_text(brief)
            post_blocks = getattr(self._slack_client, "post_blocks", None)
            if post_blocks is not None:
                claimed_delivery = False
                if not args.get("force"):
                    already_delivered = delivery_key in self._delivered_brief_keys
                    if not already_delivered:
                        claimed_delivery = await self._claim_brief_delivery(delivery_key)
                        already_delivered = not claimed_delivery
                    if already_delivered:
                        return {
                            "run_id": f"pre-meeting-brief-{uuid.uuid4()}",
                            "status": "completed",
                            "cron": "pre-meeting-brief",
                            "tenant_id": tenant_id,
                            "delivered": 0,
                            "suppressed": 1,
                            "delivery_status": "already_delivered",
                            "brief": brief,
                            "blocks": blocks,
                            "slack_response": None,
                        }
                try:
                    slack_response = await post_blocks(
                        channel=str(channel),
                        text=text,
                        blocks=blocks,
                    )
                except Exception:
                    if claimed_delivery:
                        await self._release_brief_delivery_claim(delivery_key)
                    raise
                delivered = 1 if slack_response.get("ok") is not False else 0
                delivery_status = "delivered" if delivered else "failed"
                if delivered:
                    self._delivered_brief_keys.add(delivery_key)
                elif claimed_delivery:
                    await self._release_brief_delivery_claim(delivery_key)

        return {
            "run_id": f"pre-meeting-brief-{uuid.uuid4()}",
            "status": "completed",
            "cron": "pre-meeting-brief",
            "tenant_id": tenant_id,
            "delivered": delivered,
            "suppressed": 0,
            "delivery_status": delivery_status,
            "brief": brief,
            "blocks": blocks,
            "slack_response": slack_response,
        }

    async def _load_or_ensure_meeting(
        self,
        *,
        tenant_id: str,
        meeting_id: str,
        asker_user_id: str | None = None,
        create_if_missing: bool = False,
    ) -> dict[str, Any]:
        if self._repository is not None:
            meeting = await self._repository.get_meeting(
                tenant_id=tenant_id,
                meeting_id=meeting_id,
                asker_user_id=asker_user_id,
            )
            if meeting is not None:
                return meeting
            if not create_if_missing:
                raise MeetingNotFoundError(f"Meeting not found: {meeting_id}")
        if self._repository is not None and create_if_missing:
            return self._ensure_meeting(meeting_id, tenant_id=tenant_id)
        return self._ensure_meeting(meeting_id, tenant_id=tenant_id)

    async def _slack_channel_for_attendee(
        self,
        attendee: dict[str, Any],
        *,
        args: dict[str, Any],
    ) -> str | None:
        explicit_channel = _optional_str(
            attendee.get("slack_channel")
            or attendee.get("slack_dm_channel")
            or (
                args.get("slack_channel")
                if args.get("meeting_id") and args.get("user_id")
                else None
            )
        )
        if explicit_channel:
            return explicit_channel
        if self._slack_client is None:
            return None

        slack_user_id = _optional_str(
            attendee.get("slack_user_id") or attendee.get("slack_id") or attendee.get("slack_user")
        )
        if not slack_user_id and attendee.get("email"):
            lookup = getattr(self._slack_client, "lookup_user_by_email", None)
            if callable(lookup):
                slack_user_id = await lookup(str(attendee["email"]))
        if not slack_user_id:
            return None
        open_dm = getattr(self._slack_client, "open_dm", None)
        if not callable(open_dm):
            return None
        return await open_dm(slack_user_id)

    async def _brief_user_id_for_attendee(
        self,
        tenant_id: str,
        attendee: dict[str, Any],
    ) -> str | None:
        explicit_user_id = _optional_str(attendee.get("user_id"))
        if explicit_user_id:
            return explicit_user_id
        email = _optional_str(attendee.get("email"))
        if email:
            resolved = await self._resolve_user_id_for_email(tenant_id=tenant_id, email=email)
            if resolved:
                return resolved
        return None

    async def _resolve_user_id_for_email(self, *, tenant_id: str, email: str) -> str | None:
        repo = self._preferences_repository
        resolver = getattr(repo, "resolve_user_id_for_email", None) if repo else None
        if callable(resolver):
            return await resolver(tenant_id=tenant_id, email=email)
        return None

    async def _claim_brief_delivery(self, delivery_key: tuple[str, str, str, str]) -> bool:
        repo = self._preferences_repository
        claim = getattr(repo, "try_claim_brief_delivery", None) if repo else None
        if callable(claim):
            return await claim(
                tenant_id=delivery_key[0],
                meeting_id=delivery_key[1],
                user_id=delivery_key[2],
                starts_at=delivery_key[3],
            )
        return delivery_key not in self._delivered_brief_keys

    async def _release_brief_delivery_claim(self, delivery_key: tuple[str, str, str, str]) -> None:
        repo = self._preferences_repository
        release = getattr(repo, "release_brief_delivery_claim", None) if repo else None
        if callable(release):
            await release(
                tenant_id=delivery_key[0],
                meeting_id=delivery_key[1],
                user_id=delivery_key[2],
                starts_at=delivery_key[3],
            )

    async def _persist_meeting(self, *, tenant_id: str, meeting: dict[str, Any]) -> None:
        if self._repository is not None:
            await self._repository.upsert_meeting(tenant_id=tenant_id, meeting=meeting)

    async def _briefs_enabled(self, *, tenant_id: str, user_id: str) -> bool:
        if _tenant_user_key(tenant_id, user_id) in self._opted_out_user_ids:
            return False
        repo = self._preferences_repository
        get_briefs_enabled = getattr(repo, "get_briefs_enabled", None) if repo else None
        if callable(get_briefs_enabled):
            enabled = await get_briefs_enabled(tenant_id=tenant_id, user_id=user_id)
            if enabled is not None:
                return bool(enabled)
        return True

    async def _set_briefs_enabled(self, *, tenant_id: str, user_id: str, enabled: bool) -> None:
        repo = self._preferences_repository
        set_briefs_enabled = getattr(repo, "set_briefs_enabled", None) if repo else None
        if callable(set_briefs_enabled):
            await set_briefs_enabled(tenant_id=tenant_id, user_id=user_id, enabled=enabled)

    def _ensure_meeting(
        self,
        meeting_id: str,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any]:
        cache_key = (tenant_id, meeting_id)
        meeting = self._meetings.get(cache_key)
        if meeting is not None:
            return meeting

        starts_at = (datetime.now(UTC) + timedelta(minutes=6)).isoformat()
        meeting = {
            "id": meeting_id,
            "tenant_id": tenant_id,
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
        self._meetings[cache_key] = meeting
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
            brief = meeting.get("brief") if isinstance(meeting.get("brief"), dict) else {}
            raw_bullets = brief.get("bullets") if isinstance(brief, dict) else None
            bullets = [str(item) for item in raw_bullets or [] if item]
            if not bullets:
                bullets = _fallback_brief_bullets(meeting)
        brief = meeting.get("brief") if isinstance(meeting.get("brief"), dict) else {}
        opener = str(
            brief.get("opener")
            or _fallback_opener(meeting)
            or "Start by confirming the latest open ask."
        )
        return {
            "meeting_id": meeting["id"],
            "user_id": user_id,
            "title": f"{meeting['title']} starts soon",
            "context": (
                f":calendar: {meeting.get('duration_minutes') or 30} min - "
                f"{meeting.get('location') or 'Location TBD'}"
            ),
            "opener": opener,
            "bullets": bullets[:3],
            "source_links": _format_source_links(meeting),
            "meeting_url": self._meeting_url(str(meeting["id"])),
            "low_data": low_data,
        }

    @staticmethod
    def _meeting_url(meeting_id: str) -> str:
        frontend_url = get_settings().FRONTEND_URL.strip().rstrip("/") or _DEFAULT_FRONTEND_URL
        return f"{frontend_url}/meetings/{quote(meeting_id, safe='')}"

    @staticmethod
    def _find_action(meeting: dict[str, Any], action_item_id: str) -> dict[str, Any]:
        action_items = meeting.get("action_items") or []
        if not isinstance(action_items, list):
            action_items = []
        for action in action_items:
            if isinstance(action, dict) and action.get("id") == action_item_id:
                return action
        raise KeyError(f"Unknown action item: {action_item_id}")

    @staticmethod
    def _extract_action_items_from_minutes(
        minutes: str,
        *,
        existing_actions: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        existing_by_title = {
            _normalize_action_title(str(action.get("title") or "")): action
            for action in existing_actions
            if action.get("title")
        }
        actions: list[dict[str, Any]] = []
        seen_titles: set[str] = set()
        for line in minutes.splitlines():
            match = re.search(r"\b(?:TODO|Action item):\s*(?P<title>.+)", line, re.IGNORECASE)
            if not match:
                continue
            title = match.group("title").strip().rstrip(".")
            normalized = _normalize_action_title(title)
            if not title or normalized in seen_titles:
                continue
            seen_titles.add(normalized)
            existing = existing_by_title.get(normalized)
            if existing is not None:
                action = deepcopy(existing)
                action["title"] = title
            else:
                action = {
                    "id": f"action-{_slugify_action_title(title)}",
                    "title": title,
                    "assignee": _infer_action_assignee(title),
                    "due": _infer_action_due(title),
                    "status": "draft",
                    "source": "notion",
                    "linear_issue": None,
                }
            actions.append(action)
        return actions

    async def _create_linear_issue(
        self,
        *,
        meeting: dict[str, Any],
        action: dict[str, Any],
        linear_team_id: str | None,
        linear_project_id: str | None,
        linear_label_ids: list[str] | None,
        description: str | None,
    ) -> dict[str, Any] | None:
        resolved_team_id = linear_team_id or self._default_linear_team_id
        if not resolved_team_id:
            return None
        token = await self._linear_access_token()
        if not token:
            return None

        client_factory = self._linear_client_factory
        if client_factory is None:
            from neura.linear.client import LinearGraphQLClient

            client = LinearGraphQLClient(token, authorization_scheme="raw")
        else:
            client = client_factory(token)
        enter = getattr(client, "__aenter__", None)
        if callable(enter):
            async with client as linear_client:
                result = await self._create_linear_issue_with_client(
                    linear_client=linear_client,
                    team_id=resolved_team_id,
                    meeting=meeting,
                    action=action,
                    linear_project_id=linear_project_id,
                    linear_label_ids=linear_label_ids,
                    description=description,
                )
        else:
            result = await self._create_linear_issue_with_client(
                linear_client=client,
                team_id=resolved_team_id,
                meeting=meeting,
                action=action,
                linear_project_id=linear_project_id,
                linear_label_ids=linear_label_ids,
                description=description,
            )

        issue = result.get("issue") if isinstance(result, dict) else {}
        issue = issue if isinstance(issue, dict) else {}
        labels = issue.get("labels") if isinstance(issue.get("labels"), dict) else {}
        label_nodes = labels.get("nodes") if isinstance(labels, dict) else []
        state = issue.get("state") if isinstance(issue.get("state"), dict) else {}
        draft_identifier = f"NEURA-DRAFT-{action['id']}"
        return {
            "id": str(issue.get("id") or f"linear-draft-{action['id']}"),
            "identifier": str(issue.get("identifier") or draft_identifier),
            "title": str(issue.get("title") or action["title"]),
            "url": issue.get("url"),
            "labels": [str(label.get("name")) for label in label_nodes if isinstance(label, dict)],
            "state": str(state.get("name") or state.get("type") or "created"),
        }

    async def _create_linear_issue_with_client(
        self,
        *,
        linear_client: Any,
        team_id: str,
        meeting: dict[str, Any],
        action: dict[str, Any],
        linear_project_id: str | None,
        linear_label_ids: list[str] | None,
        description: str | None,
    ) -> dict[str, Any]:
        label_ids = list(linear_label_ids or [])
        if not label_ids:
            resolved_label_id = await self._default_linear_label_id(
                linear_client=linear_client,
                team_id=team_id,
            )
            if resolved_label_id:
                label_ids.append(resolved_label_id)

        input_data: dict[str, Any] = {
            "teamId": team_id,
            "title": str(action["title"]),
            "description": description or self._linear_issue_description(meeting, action),
        }
        if linear_project_id:
            input_data["projectId"] = linear_project_id
        if label_ids:
            input_data["labelIds"] = label_ids
        return await linear_client.create_issue(input_data)

    async def _default_linear_label_id(self, *, linear_client: Any, team_id: str) -> str | None:
        label_name = self._default_linear_label_name.strip().lower()
        if not label_name:
            return None
        get_labels = getattr(linear_client, "get_labels", None)
        if not callable(get_labels):
            return None
        labels = await get_labels(team_id)
        for label in labels or []:
            if not isinstance(label, dict):
                continue
            if str(label.get("name") or "").strip().lower() == label_name and label.get("id"):
                return str(label["id"])
        return None

    def _linear_writeback_required(self, linear_team_id: str | None) -> bool:
        return bool(linear_team_id or self._default_linear_team_id)

    def _local_linear_draft(self, action: dict[str, Any]) -> dict[str, Any]:
        draft_identifier = f"NEURA-DRAFT-{action['id']}"
        return {
            "id": f"linear-draft-{action['id']}",
            "identifier": draft_identifier,
            "title": action["title"],
            "url": None,
            "labels": ["from-neura"],
            "state": "draft",
        }

    async def _linear_access_token(self) -> str | None:
        repo = self._linear_oauth_config_repo
        get_workspace_api_key = getattr(repo, "get_workspace_api_key", None) if repo else None
        token = await get_workspace_api_key() if callable(get_workspace_api_key) else None
        if not token:
            from neura.config import get_settings

            token = get_settings().LINEAR_API_KEY
        return str(token) if token else None

    @staticmethod
    def _linear_issue_description(meeting: dict[str, Any], action: dict[str, Any]) -> str:
        return (
            f"Created from Neura Meeting Action Loop for {meeting['title']}.\n\n"
            f"Assignee: {action.get('assignee') or 'Unassigned'}\n"
            f"Due: {action.get('due') or 'Unspecified'}\n\n"
            f"Minutes excerpt:\n{meeting.get('minutes') or ''}"
        )


def _user_value(user: Any | None, key: str) -> Any:
    if user is None:
        return None
    if isinstance(user, dict):
        return user.get(key)
    return getattr(user, key, None)


def _set_meeting_participant_visibility(meeting: dict[str, Any], *, user: Any | None) -> None:
    if meeting.get("visibility_scope"):
        return
    user_ids = _meeting_participant_user_ids(meeting, user=user)
    if not user_ids:
        return
    meeting["visibility_scope"] = {
        "scope": "calendar_participants",
        "participant_user_ids": user_ids,
    }


def _meeting_participant_user_ids(meeting: dict[str, Any], *, user: Any | None) -> list[str]:
    user_ids: list[str] = []
    caller_user_id = _optional_str(_user_value(user, "id"))
    if caller_user_id:
        user_ids.append(caller_user_id)
    for attendee in meeting.get("attendees") or []:
        if not isinstance(attendee, dict):
            continue
        for key in ("user_id", "id"):
            attendee_user_id = _optional_str(attendee.get(key))
            if attendee_user_id:
                user_ids.append(attendee_user_id)
    return sorted(set(user_ids))


def _tenant_user_key(tenant_id: str, user_id: str) -> tuple[str, str]:
    return (tenant_id, user_id)


def _normalize_action_title(title: str) -> str:
    return re.sub(r"\s+", " ", title.strip().lower().rstrip("."))


def _slugify_action_title(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug[:80] or "meeting-action"


def _infer_action_assignee(title: str) -> str | None:
    match = re.match(r"(?P<assignee>[A-Z][A-Za-z]*(?:\s+[A-Z][A-Za-z]*)?)\s+to\b", title)
    return match.group("assignee") if match else None


def _infer_action_due(title: str) -> str | None:
    match = re.search(r"\bby\s+(?P<due>[A-Za-z][A-Za-z0-9 -]*)$", title)
    return match.group("due") if match else None


def _fallback_brief_bullets(meeting: dict[str, Any]) -> list[str]:
    bullets: list[str] = []
    for action in meeting.get("action_items") or []:
        if isinstance(action, dict) and action.get("title"):
            bullets.append(str(action["title"]))
    for decision in meeting.get("decisions") or []:
        if len(bullets) >= 3:
            break
        if isinstance(decision, dict) and decision.get("title"):
            bullets.append(str(decision["title"]))
    if meeting.get("minutes") and len(bullets) < 3:
        bullets.append("Review the latest meeting notes before opening")
    while len(bullets) < 3:
        bullets.append("Confirm attendees, desired outcome, and open asks")
    return bullets[:3]


def _fallback_opener(meeting: dict[str, Any]) -> str:
    action_items = meeting.get("action_items") or []
    for action in action_items:
        if isinstance(action, dict) and action.get("title"):
            return f"Can we start with {str(action['title']).rstrip('.')}?"
    return "What outcome should we make sure this meeting drives?"


def _format_source_links(meeting: dict[str, Any]) -> str:
    source_links = meeting.get("source_links")
    if not isinstance(source_links, list) or not source_links:
        return "Sources: calendar and meeting notes"
    labels = [
        str(source.get("label") or source.get("source_system") or "source")
        for source in source_links
        if isinstance(source, dict)
    ]
    return " - ".join(labels[:3]) or "Sources: calendar and meeting notes"


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _optional_str(value: Any) -> str | None:
    return str(value) if value else None
