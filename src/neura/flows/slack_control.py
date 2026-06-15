"""Feature-flagged Neura command control over Slack."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Literal

import structlog

from neura.config import Settings, get_settings
from neura.events.normalized import NormalizedEvent
from neura.flows.base import FlowDefinition, FlowResult
from neura.intelligence.slack_control import parse_control_command, render_control_response
from neura.intelligence.status import build_intelligence_status

logger = structlog.get_logger(__name__)

SlackControlIntent = Literal["help", "status", "sources", "memory", "automations"]


@dataclass(frozen=True)
class SlackControlCommand:
    """A strict Slack command parsed before the free-form chat harness."""

    intent: SlackControlIntent
    raw_text: str


def parse_slack_control_command(text: str) -> SlackControlCommand | None:
    """Parse the small Neura-native Slack command grammar.

    The parser is intentionally strict. Free-form asks should continue into the
    existing Slack chat flow instead of being misclassified as control input.
    """
    raw_text = text.strip()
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
        if event.event_type not in {"app_mention", "message"}:
            return False
        return parse_slack_control_command(str(event.payload.get("text") or "")) is not None

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        start = time.monotonic()
        settings = self._resolve_settings()
        if not (settings.NEURA_INTELLIGENCE_ENABLED and settings.NEURA_SLACK_CONTROL_ENABLED):
            return FlowResult(False, "", time.monotonic() - start, "Slack control disabled")

        payload = event.payload
        command = parse_slack_control_command(str(payload.get("text") or ""))
        if command is None:
            return FlowResult(False, "", time.monotonic() - start, "No control command")

        slack_client = context.get("slack_client")
        channel = str(payload.get("channel") or "")
        thread_ts = str(payload.get("thread_ts") or payload.get("ts") or "")
        if not (slack_client and channel and thread_ts):
            return FlowResult(
                False,
                "",
                time.monotonic() - start,
                "Slack client/channel/thread unavailable",
            )

        email = await _resolve_authorized_user_email(
            str(payload.get("user") or ""),
            context=context,
            settings=settings,
        )
        if email is None:
            response = "I can only run Neura control commands for connected Neura users."
            await slack_client.post_message(channel=channel, thread_ts=thread_ts, text=response)
            return FlowResult(False, response, time.monotonic() - start, "Unauthorized")

        status = build_intelligence_status(settings=settings, context=context)
        response = render_control_response(command.intent, status)
        await slack_client.post_message(channel=channel, thread_ts=thread_ts, text=response)
        logger.info(
            "slack_control.executed",
            intent=command.intent,
            channel=channel,
            slack_user=payload.get("user"),
        )
        return FlowResult(True, response, time.monotonic() - start)


async def _resolve_authorized_user_email(
    slack_user_id: str,
    *,
    context: dict[str, Any],
    settings: Settings,
) -> str | None:
    email = await _resolve_slack_user_email(slack_user_id)
    if not _email_allowed(email, settings):
        return None
    user_repo = context.get("user_repo")
    if user_repo is None:
        return None
    try:
        user = await user_repo.get_by_email(email)
    except Exception:
        logger.warning("slack_control.neura_user_lookup_failed", exc_info=True)
        return None
    if user is None or not _user_is_active(user):
        return None
    return email


async def _resolve_slack_user_email(slack_user_id: str) -> str | None:
    if not slack_user_id:
        return None
    try:
        from neura.slack.thread_store import resolve_slack_user

        return await resolve_slack_user(slack_user_id)
    except Exception:
        logger.warning("slack_control.user_resolution_failed", exc_info=True)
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


def _user_is_active(user: Any) -> bool:
    if isinstance(user, dict):
        return bool(user.get("is_active", True))
    return bool(getattr(user, "is_active", True))
