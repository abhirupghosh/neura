"""Feature-flagged Neura command control over Slack."""

from __future__ import annotations

import asyncio
import inspect
import time
from dataclasses import dataclass
from typing import Any, Literal, cast

import structlog

from neura.config import Settings, get_settings
from neura.events.normalized import NormalizedEvent
from neura.flows.base import FlowDefinition, FlowResult
from neura.intelligence.activity import build_activity_snapshot
from neura.intelligence.automation_control import (
    AutomationControlRequest,
    AutomationControlResult,
    execute_automation_control,
)
from neura.intelligence.brief_activity import build_brief_activity_snapshot
from neura.intelligence.conversation_activity import (
    build_conversation_activity_snapshot,
)
from neura.intelligence.knowledge_store import build_knowledge_store_snapshot
from neura.intelligence.memory_credentials import (
    get_memory_credential_status,
    memory_credential_policy_requirements,
    memory_credential_policy_summary,
    revoke_memory_credential,
)
from neura.intelligence.memory_query import (
    MEMORY_QUERY_TIMEOUT_SECONDS,
    MemoryQueryError,
    MemoryQueryRequest,
    sanitize_memory_query_result,
    unavailable_memory_result,
)
from neura.intelligence.reasoning_activity import build_reasoning_activity_snapshot
from neura.intelligence.review_queue import build_review_queue_snapshot
from neura.intelligence.schedule_adoption import (
    ScheduleAdoptionRequest,
    ScheduleAdoptionResult,
    execute_schedule_adoption,
)
from neura.intelligence.schedule_handoff import (
    ScheduleHandoffRequest,
    ScheduleHandoffResult,
    execute_schedule_handoff,
)
from neura.intelligence.schedule_reconciliation import build_schedule_reconciliation
from neura.intelligence.slack_control import (
    parse_admin_controls,
    parse_control_command,
    parse_memory_credential_action,
    parse_memory_query,
    parse_review_action,
    parse_schedule_action,
    parse_source_refresh,
    parse_source_refresh_all,
    render_activity_response,
    render_admin_controls_response,
    render_brief_activity_response,
    render_control_response,
    render_conversation_activity_response,
    render_knowledge_store_response,
    render_memory_credential_response,
    render_memory_query_response,
    render_reasoning_activity_response,
    render_review_action_response,
    render_review_queue_response,
    render_schedule_action_response,
    render_schedule_adoption_response,
    render_schedule_handoff_response,
    render_schedule_reconciliation_response,
    render_source_refresh_all_response,
    render_source_refresh_response,
    render_sources_response,
)
from neura.intelligence.source_control import (
    SOURCE_REFRESH_KEYS,
    SourceRefreshAllRequest,
    SourceRefreshKey,
    SourceRefreshRequest,
    execute_all_source_refreshes,
    execute_source_refresh,
)
from neura.intelligence.source_health import build_source_health_snapshot
from neura.intelligence.status import build_intelligence_status

logger = structlog.get_logger(__name__)


def _warn_slack_control_failure(event_name: str) -> None:
    """Emit a fixed Slack-control warning without exception/provider details."""
    logger.warning(event_name)


SlackControlIntent = Literal[
    "help",
    "status",
    "sources",
    "knowledge",
    "activity",
    "data",
    "conversations",
    "reasoning",
    "briefs",
    "memory",
    "memory_credentials",
    "admin_controls",
    "review",
    "review_action",
    "automations",
    "schedules",
    "schedule_adoption",
    "schedule_handoff",
    "memory_query",
    "schedule_action",
    "source_refresh",
    "source_refresh_all",
]


@dataclass(frozen=True)
class SlackControlCommand:
    """A strict Slack command parsed before the free-form chat harness."""

    intent: SlackControlIntent
    raw_text: str
    question: str | None = None
    action: str | None = None
    schedule_key: str | None = None
    source_key: str | None = None
    review_item_id: str | None = None


def parse_slack_control_command(text: str) -> SlackControlCommand | None:
    """Parse the small Neura-native Slack command grammar.

    The parser is intentionally strict. Free-form asks should continue into the
    existing Slack chat flow instead of being misclassified as control input.
    """
    raw_text = text.strip()
    memory_query = parse_memory_query(raw_text)
    if memory_query is not None:
        return SlackControlCommand("memory_query", raw_text, memory_query.question)
    schedule_action = parse_schedule_action(raw_text)
    if schedule_action is not None:
        if schedule_action.action == "adopt":
            return SlackControlCommand(
                "schedule_adoption",
                raw_text,
                action=schedule_action.action,
                schedule_key=schedule_action.schedule_key,
            )
        if schedule_action.action == "handoff":
            return SlackControlCommand(
                "schedule_handoff",
                raw_text,
                action=schedule_action.action,
                schedule_key=schedule_action.schedule_key,
            )
        return SlackControlCommand(
            "schedule_action",
            raw_text,
            action=schedule_action.action,
            schedule_key=schedule_action.schedule_key,
        )
    source_refresh = parse_source_refresh(raw_text)
    if source_refresh is not None:
        return SlackControlCommand(
            "source_refresh",
            raw_text,
            action=source_refresh.action,
            source_key=source_refresh.source_key,
        )
    source_refresh_all = parse_source_refresh_all(raw_text)
    if source_refresh_all is not None:
        return SlackControlCommand(
            "source_refresh_all",
            raw_text,
            action=source_refresh_all.action,
        )
    memory_credential_action = parse_memory_credential_action(raw_text)
    if memory_credential_action is not None:
        return SlackControlCommand(
            "memory_credentials",
            raw_text,
            action=memory_credential_action.action,
        )
    review_action = parse_review_action(raw_text)
    if review_action is not None:
        return SlackControlCommand(
            "review_action",
            raw_text,
            action=review_action.action,
            review_item_id=review_action.review_item_id,
        )
    admin_controls = parse_admin_controls(raw_text)
    if admin_controls is not None:
        return SlackControlCommand("admin_controls", raw_text)
    intent = parse_control_command(raw_text)
    return SlackControlCommand(intent, raw_text) if intent is not None else None


class SlackControlFlow(FlowDefinition):
    """Handles explicit Neura command-control messages in Slack."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    def _resolve_settings(self) -> Settings:
        return self._settings or get_settings()

    @property
    def name(self) -> str:
        return "slack-control"

    @property
    def description(self) -> str:
        return "Handles feature-flagged Neura control commands in Slack"

    def matches(self, event: NormalizedEvent) -> bool:
        settings = self._resolve_settings()
        if not (settings.NEURA_INTELLIGENCE_ENABLED and settings.NEURA_SLACK_CONTROL_ENABLED):
            return False
        if event.source != "slack":
            return False
        if event.event_type not in {"app_mention", "message", "slash_command"}:
            return False
        if event.payload.get("is_slash_command"):
            return True
        return parse_slack_control_command(str(event.payload.get("text") or "")) is not None

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        start = time.monotonic()
        settings = self._resolve_settings()
        if not (settings.NEURA_INTELLIGENCE_ENABLED and settings.NEURA_SLACK_CONTROL_ENABLED):
            return FlowResult(False, "", time.monotonic() - start, "Slack control disabled")

        payload = event.payload
        command = parse_slack_control_command(str(payload.get("text") or ""))
        if command is None and payload.get("is_slash_command"):
            command = SlackControlCommand("help", str(payload.get("text") or ""))
        if command is None:
            return FlowResult(False, "", time.monotonic() - start, "No control command")

        slack_client = context.get("slack_client")
        slack_respond = context.get("slack_respond")
        channel = str(payload.get("channel") or "")
        thread_ts = str(payload.get("thread_ts") or payload.get("ts") or "")
        can_post_message = bool(slack_client and channel and thread_ts)
        can_respond = callable(slack_respond)
        if not (can_post_message or can_respond):
            return FlowResult(
                False,
                "",
                time.monotonic() - start,
                "Slack client/channel/thread unavailable",
            )

        async def post_control_response(
            response: str,
            *,
            actor_user_id: str | None,
            status: str = "responded",
        ) -> None:
            delivered = True
            if payload.get("is_slash_command") and can_respond:
                delivered = await _send_slash_command_response(slack_respond, response)
            else:
                await slack_client.post_message(channel=channel, thread_ts=thread_ts, text=response)
            await _record_slack_control_event(
                context=context,
                command=command,
                actor_user_id=actor_user_id,
                status=status if delivered else "failed",
            )

        authorized_user = await _resolve_authorized_user(
            str(payload.get("user") or ""),
            context=context,
            settings=settings,
        )
        if authorized_user is None:
            response = "I can only run Neura control commands for connected Neura users."
            await post_control_response(response, actor_user_id=None, status="denied")
            return FlowResult(False, response, time.monotonic() - start, "Unauthorized")

        if command.intent == "admin_controls":
            response = _run_admin_controls_command(
                authorized_user=authorized_user,
                settings=settings,
            )
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.admin_controls_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "memory_query":
            response = await _run_memory_query_command(
                command,
                authorized_user=authorized_user,
                context=context,
                settings=settings,
            )
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.memory_query_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "memory_credentials":
            response = await _run_memory_credentials_command(
                command,
                authorized_user=authorized_user,
                context=context,
                settings=settings,
            )
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.memory_credentials_executed",
                channel=channel,
                slack_user=payload.get("user"),
                action=command.action,
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "review_action":
            response = await _run_review_action_command(
                command,
                authorized_user=authorized_user,
                context=context,
                settings=settings,
            )
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.review_action_executed",
                channel=channel,
                slack_user=payload.get("user"),
                action=command.action,
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "activity":
            snapshot = await build_activity_snapshot(
                context=context,
                settings=settings,
                owner_user_id=authorized_user.user_id,
            )
            response = render_activity_response(snapshot)
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.activity_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "sources":
            status = build_intelligence_status(settings=settings, context=context)
            snapshot = await build_source_health_snapshot(context=context)
            response = render_sources_response(status, snapshot)
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.sources_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "knowledge":
            snapshot = await build_knowledge_store_snapshot(context=context)
            response = render_knowledge_store_response(snapshot)
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.knowledge_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "conversations":
            snapshot = await build_conversation_activity_snapshot(
                context=context,
                owner_user_id=authorized_user.user_id,
                owner_email=authorized_user.email,
            )
            response = render_conversation_activity_response(snapshot)
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.conversations_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "reasoning":
            snapshot = await build_reasoning_activity_snapshot(
                context=context,
                owner_user_id=authorized_user.user_id,
            )
            response = render_reasoning_activity_response(snapshot)
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.reasoning_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "briefs":
            snapshot = await build_brief_activity_snapshot(
                context=context,
                owner_user_id=authorized_user.user_id,
            )
            response = render_brief_activity_response(snapshot)
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.briefs_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "review":
            snapshot = await build_review_queue_snapshot(
                context=context,
                owner_user_id=authorized_user.user_id,
            )
            status = build_intelligence_status(settings=settings, context=context)
            response = render_review_queue_response(
                snapshot,
                status,
                review_control_enabled=settings.NEURA_SLACK_REVIEW_CONTROL_ENABLED,
            )
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.review_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "schedules":
            snapshot = await build_schedule_reconciliation(
                settings=settings,
                context=context,
            )
            response = render_schedule_reconciliation_response(snapshot)
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.schedules_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "schedule_action":
            response = await _run_schedule_action_command(
                command,
                authorized_user=authorized_user,
                context=context,
                settings=settings,
            )
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.schedule_action_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "schedule_adoption":
            response = await _run_schedule_adoption_command(
                command,
                authorized_user=authorized_user,
                context=context,
                settings=settings,
            )
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.schedule_adoption_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "schedule_handoff":
            response, event_status = await _run_schedule_handoff_command(
                command,
                authorized_user=authorized_user,
                context=context,
                settings=settings,
            )
            await post_control_response(
                response,
                actor_user_id=authorized_user.user_id,
                status=event_status,
            )
            logger.info(
                "slack_control.schedule_handoff_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "source_refresh":
            response = await _run_source_refresh_command(
                command,
                authorized_user=authorized_user,
                context=context,
                settings=settings,
            )
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.source_refresh_executed",
                channel=channel,
                slack_user=payload.get("user"),
                source_key=command.source_key,
            )
            return FlowResult(True, response, time.monotonic() - start)

        if command.intent == "source_refresh_all":
            response = await _run_all_source_refresh_command(
                command,
                authorized_user=authorized_user,
                context=context,
                settings=settings,
            )
            await post_control_response(response, actor_user_id=authorized_user.user_id)
            logger.info(
                "slack_control.source_refresh_all_executed",
                channel=channel,
                slack_user=payload.get("user"),
            )
            return FlowResult(True, response, time.monotonic() - start)

        status = build_intelligence_status(settings=settings, context=context)
        response = render_control_response(command.intent, status)
        await post_control_response(response, actor_user_id=authorized_user.user_id)
        logger.info(
            "slack_control.executed",
            intent=command.intent,
            channel=channel,
            slack_user=payload.get("user"),
        )
        return FlowResult(True, response, time.monotonic() - start)


@dataclass(frozen=True)
class AuthorizedSlackUser:
    email: str
    user_id: str
    role: str | None = None


async def _resolve_authorized_user(
    slack_user_id: str,
    *,
    context: dict[str, Any],
    settings: Settings,
) -> AuthorizedSlackUser | None:
    email = await _resolve_slack_user_email(slack_user_id)
    if not _email_allowed(email, settings):
        return None
    user_repo = context.get("user_repo")
    if user_repo is None:
        return None
    try:
        user = await user_repo.get_by_email(email)
    except Exception:
        _warn_slack_control_failure("slack_control.neura_user_lookup_failed")
        return None
    if user is None or not _user_is_active(user):
        return None
    user_id = _user_id(user)
    if user_id is None:
        return None
    return AuthorizedSlackUser(email=email or "", user_id=user_id, role=_user_role(user))


async def _run_memory_query_command(
    command: SlackControlCommand,
    *,
    authorized_user: AuthorizedSlackUser,
    context: dict[str, Any],
    settings: Settings,
) -> str:
    if not settings.NEURA_MEMORY_QUERY_ENABLED:
        return "Memory answers are not enabled in this environment."
    service = context.get("memory_query_service")
    if service is None:
        return "Memory answers are not configured yet."
    query = MemoryQueryRequest(
        question=command.question or "",
        scope="user",
        owner_user_id=authorized_user.user_id,
        actor_user_id=authorized_user.user_id,
        limit=5,
    )
    try:
        result = await asyncio.wait_for(
            service.query(query),
            timeout=MEMORY_QUERY_TIMEOUT_SECONDS,
        )
    except (MemoryQueryError, TimeoutError):
        result = unavailable_memory_result("user")
    except Exception:
        result = unavailable_memory_result("user")
    return render_memory_query_response(sanitize_memory_query_result(result))


async def _run_review_action_command(
    command: SlackControlCommand,
    *,
    authorized_user: AuthorizedSlackUser,
    context: dict[str, Any],
    settings: Settings,
) -> str:
    if not settings.NEURA_SLACK_REVIEW_CONTROL_ENABLED:
        return render_review_action_response(status="disabled")
    repo = context.get("todo_repo")
    if repo is None:
        return render_review_action_response(status="not_configured")
    review_item_id = command.review_item_id or ""
    try:
        if command.action == "complete":
            row = await repo.complete(
                review_item_id,
                owner_user_id=authorized_user.user_id,
                actor="user",
                actor_user_id=authorized_user.user_id,
            )
            status = "completed"
        elif command.action == "dismiss":
            row = await repo.dismiss(
                review_item_id,
                owner_user_id=authorized_user.user_id,
                actor="user",
                actor_user_id=authorized_user.user_id,
            )
            status = "dismissed"
        else:
            return render_review_action_response(status="unavailable")
    except Exception:
        _warn_slack_control_failure("slack_control.review_action_failed")
        return render_review_action_response(status="unavailable")
    if row is None:
        return render_review_action_response(status="not_found")
    return render_review_action_response(status=status)


def _run_admin_controls_command(
    *,
    authorized_user: AuthorizedSlackUser,
    settings: Settings,
) -> str:
    if authorized_user.role != "admin":
        return "You are not authorized to view admin controls."
    automation_control_enabled = (
        settings.AUTOMATIONS_ENABLED and settings.NEURA_SLACK_AUTOMATION_CONTROL_ENABLED
    )
    return render_admin_controls_response(
        source_refresh_enabled=(
            settings.AUTOMATIONS_ENABLED and settings.NEURA_SLACK_SOURCE_REFRESH_ENABLED
        ),
        automation_control_enabled=automation_control_enabled,
        schedule_control_enabled=(
            automation_control_enabled and settings.NEURA_SCHEDULE_RECONCILIATION_ENABLED
        ),
        schedule_adoption_enabled=(
            settings.AUTOMATIONS_ENABLED
            and settings.NEURA_SCHEDULE_RECONCILIATION_ENABLED
            and settings.NEURA_SCHEDULE_ADOPTION_ENABLED
        ),
        schedule_handoff_enabled=(
            settings.AUTOMATIONS_ENABLED
            and settings.NEURA_SCHEDULE_RECONCILIATION_ENABLED
            and settings.NEURA_SCHEDULE_HANDOFF_ENABLED
        ),
        memory_credentials_enabled=settings.NEURA_MEMORY_CREDENTIALS_ENABLED,
    )


async def _run_memory_credentials_command(
    command: SlackControlCommand,
    *,
    authorized_user: AuthorizedSlackUser,
    context: dict[str, Any],
    settings: Settings,
) -> str:
    if not settings.NEURA_MEMORY_CREDENTIALS_ENABLED:
        return "Memory credential controls are not enabled in this environment."
    if authorized_user.role != "admin":
        return "You are not authorized to manage memory credentials."
    repo = context.get("memory_mcp_credentials_repo")
    if repo is None:
        return "Memory credential store is unavailable."
    if command.action not in {"status", "revoke"}:
        return "Memory credential command was not recognized."
    try:
        if command.action == "revoke":
            status = await revoke_memory_credential(
                repo,
                updated_by_user_id=authorized_user.user_id,
            )
        else:
            status = await get_memory_credential_status(repo)
    except Exception:
        _warn_slack_control_failure("slack_control.memory_credentials_failed")
        return "Memory credential metadata is temporarily unavailable."
    policy_requirements = memory_credential_policy_requirements(
        status,
        audit_metadata_available=callable(
            getattr(context.get("slack_control_event_repo"), "record_event", None)
        ),
    )
    status = {
        **status,
        "policy_requirements": list(policy_requirements),
        "policy_summary": memory_credential_policy_summary(policy_requirements),
    }
    return render_memory_credential_response(
        action=cast(Literal["status", "revoke"], command.action),
        status=status,
    )


async def _run_schedule_action_command(
    command: SlackControlCommand,
    *,
    authorized_user: AuthorizedSlackUser,
    context: dict[str, Any],
    settings: Settings,
) -> str:
    if not (
        settings.AUTOMATIONS_ENABLED
        and settings.NEURA_SLACK_AUTOMATION_CONTROL_ENABLED
        and settings.NEURA_SCHEDULE_RECONCILIATION_ENABLED
    ):
        return "Schedule controls are not enabled in this environment."
    if command.action not in {"run", "pause", "resume"} or not command.schedule_key:
        return "Schedule command was not recognized."
    snapshot = await build_schedule_reconciliation(settings=settings, context=context)
    automation_id = _automation_id_for_schedule_key(snapshot, command.schedule_key)
    if automation_id is None:
        return render_schedule_action_response(
            AutomationControlResult(
                status="not_found",
                action=cast(Literal["run", "pause", "resume"], command.action),
                automation_id="",
            )
        )
    result = await execute_automation_control(
        context=context,
        request=AutomationControlRequest(
            action=cast(Literal["run", "pause", "resume"], command.action),
            automation_id=automation_id,
            actor_user_id=authorized_user.user_id,
            actor_role=authorized_user.role,
        ),
    )
    return render_schedule_action_response(result)


async def _run_schedule_adoption_command(
    command: SlackControlCommand,
    *,
    authorized_user: AuthorizedSlackUser,
    context: dict[str, Any],
    settings: Settings,
) -> str:
    if not (
        settings.AUTOMATIONS_ENABLED
        and settings.NEURA_SCHEDULE_RECONCILIATION_ENABLED
        and settings.NEURA_SCHEDULE_ADOPTION_ENABLED
    ):
        return render_schedule_adoption_response(
            ScheduleAdoptionResult(
                status="not_enabled",
                control_key=str(command.schedule_key or ""),
            )
        )
    if command.action != "adopt" or not command.schedule_key:
        return "Schedule adoption command was not recognized."
    result = await execute_schedule_adoption(
        settings=settings,
        context=context,
        request=ScheduleAdoptionRequest(
            schedule_key=command.schedule_key,
            actor_user_id=authorized_user.user_id,
            actor_role=authorized_user.role,
        ),
    )
    return render_schedule_adoption_response(result)


async def _run_schedule_handoff_command(
    command: SlackControlCommand,
    *,
    authorized_user: AuthorizedSlackUser,
    context: dict[str, Any],
    settings: Settings,
) -> tuple[str, Literal["responded", "denied", "failed", "unavailable"]]:
    if not (
        settings.AUTOMATIONS_ENABLED
        and settings.NEURA_SCHEDULE_RECONCILIATION_ENABLED
        and settings.NEURA_SCHEDULE_HANDOFF_ENABLED
    ):
        result = ScheduleHandoffResult(
            status="not_enabled",
            control_key=str(command.schedule_key or ""),
        )
        return render_schedule_handoff_response(result), _control_event_status_for_result(
            result.status,
        )
    if command.action != "handoff" or not command.schedule_key:
        return "Schedule handoff command was not recognized.", "failed"
    result = await execute_schedule_handoff(
        settings=settings,
        context=context,
        request=ScheduleHandoffRequest(
            schedule_key=command.schedule_key,
            actor_user_id=authorized_user.user_id,
            actor_role=authorized_user.role,
        ),
    )
    return render_schedule_handoff_response(result), _control_event_status_for_result(
        result.status,
    )


async def _run_source_refresh_command(
    command: SlackControlCommand,
    *,
    authorized_user: AuthorizedSlackUser,
    context: dict[str, Any],
    settings: Settings,
) -> str:
    if not (settings.AUTOMATIONS_ENABLED and settings.NEURA_SLACK_SOURCE_REFRESH_ENABLED):
        return "Source refresh controls are not enabled in this environment."
    if command.source_key not in SOURCE_REFRESH_KEYS:
        return "Source refresh command was not recognized."
    result = await execute_source_refresh(
        context=context,
        request=SourceRefreshRequest(
            source_key=cast(SourceRefreshKey, command.source_key),
            actor_user_id=authorized_user.user_id,
            actor_role=authorized_user.role,
        ),
    )
    return render_source_refresh_response(result)


async def _run_all_source_refresh_command(
    command: SlackControlCommand,
    *,
    authorized_user: AuthorizedSlackUser,
    context: dict[str, Any],
    settings: Settings,
) -> str:
    if not (settings.AUTOMATIONS_ENABLED and settings.NEURA_SLACK_SOURCE_REFRESH_ENABLED):
        return "Source refresh controls are not enabled in this environment."
    if command.action not in {"refresh", "sync"}:
        return "Source refresh command was not recognized."
    results = await execute_all_source_refreshes(
        context=context,
        request=SourceRefreshAllRequest(
            actor_user_id=authorized_user.user_id,
            actor_role=authorized_user.role,
        ),
    )
    return render_source_refresh_all_response(results)


async def _record_slack_control_event(
    *,
    context: dict[str, Any],
    command: SlackControlCommand,
    actor_user_id: str | None,
    status: str,
) -> None:
    repo = context.get("slack_control_event_repo")
    record = getattr(repo, "record_event", None)
    if record is None:
        return
    target_kind, target_ref = _control_event_target(command)
    try:
        await record(
            actor_user_id=actor_user_id,
            intent=command.intent,
            action=command.action,
            target_kind=target_kind,
            target_ref=target_ref,
            status=cast(Literal["responded", "denied", "failed", "unavailable"], status),
        )
    except Exception:
        _warn_slack_control_failure("slack_control.event_record_failed")


async def _send_slash_command_response(respond: Any, response: str) -> bool:
    try:
        result = respond(text=response, response_type="ephemeral")
        if inspect.isawaitable(result):
            await result
    except Exception:
        logger.warning("slack_control.slash_response_failed")
        return False
    return True


def _control_event_target(command: SlackControlCommand) -> tuple[str | None, str | None]:
    if command.intent in {"schedule_action", "schedule_adoption", "schedule_handoff"}:
        return "schedule", command.schedule_key
    if command.intent == "source_refresh":
        return "source", command.source_key
    if command.intent == "source_refresh_all":
        return "source_set", "all"
    if command.intent == "review_action":
        return "review_item", command.review_item_id
    if command.intent == "memory_credentials":
        return "memory_credentials", None
    if command.intent == "memory_query":
        return "memory_answer", None
    return None, None


def _control_event_status_for_result(
    result_status: str,
) -> Literal["responded", "denied", "failed", "unavailable"]:
    if result_status == "not_authorized":
        return "denied"
    if result_status in {"not_configured", "unavailable"}:
        return "unavailable"
    return "responded"


async def _resolve_slack_user_email(slack_user_id: str) -> str | None:
    if not slack_user_id:
        return None
    try:
        from neura.slack.thread_store import resolve_slack_user

        return await resolve_slack_user(slack_user_id)
    except Exception:
        _warn_slack_control_failure("slack_control.user_resolution_failed")
        return None


def _email_allowed(email: str | None, settings: Settings) -> bool:
    if not email or "@" not in email:
        return False
    domain = email.rsplit("@", 1)[1].strip().lower()
    allowed = {
        item.strip().lower()
        for item in settings.NEURA_SLACK_CONTROL_ALLOWED_EMAIL_DOMAINS.split(",")
        if item.strip()
    }
    return domain in allowed


def _automation_id_for_schedule_key(snapshot: Any, schedule_key: str) -> str | None:
    normalized_key = str(schedule_key or "").strip().lower()
    matches = tuple(
        item
        for item in getattr(snapshot, "items", ()) or ()
        if str(getattr(item, "key", "")).lower() == normalized_key
    )
    if len(matches) != 1:
        return None
    item = matches[0]
    if getattr(item, "control_status", "") != "controllable":
        return None
    automation_ids = tuple(getattr(item, "neura_automation_ids", ()) or ())
    if len(automation_ids) != 1:
        return None
    automation_id = str(automation_ids[0] or "")
    return automation_id or None


def _user_is_active(user: Any) -> bool:
    if isinstance(user, dict):
        return bool(user.get("is_active", True))
    return bool(getattr(user, "is_active", True))


def _user_id(user: Any) -> str | None:
    value = user.get("id") if isinstance(user, dict) else getattr(user, "id", None)
    return str(value) if value else None


def _user_role(user: Any) -> str | None:
    value = user.get("role") if isinstance(user, dict) else getattr(user, "role", None)
    return str(value) if value else None
