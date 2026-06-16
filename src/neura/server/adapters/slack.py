"""Slack event adapter.

Parses raw Slack event payloads (from Bolt) into a NormalizedEvent
for downstream flow processing.  Also provides slash-command helpers
for ``/neura`` commands (NEURA-364).
"""

from __future__ import annotations

import re
from typing import Any

from neura.events.normalized import NormalizedEvent
from neura.ingest.models import IngestEventDraft, payload_fingerprint, stable_event_id


def parse_slack_event(
    event: dict[str, Any],
    *,
    is_dm: bool = False,
    is_group_chat: bool = False,
) -> NormalizedEvent:
    """Parse a Slack app_mention (or message) event into a NormalizedEvent.

    Args:
        event: The Slack event dict (the inner ``event`` object from the
               Events API envelope, as provided by Bolt's event handler).
        is_dm: Whether this event is a direct message to the bot.

    Returns:
        A NormalizedEvent with source="slack".
    """
    event_type = event.get("type", "unknown")
    text = event.get("text", "")

    # Strip the @mention tag (e.g. "<@U12345>") to get the clean user message
    clean_text = re.sub(r"<@[A-Z0-9]+>\s*", "", text).strip()

    ts = event.get("ts", "")
    thread_ts = event.get("thread_ts") or ts

    # Determine action based on context
    if is_dm:
        action = "direct_message"
        # For DMs, use app_mention event_type so existing flows match
        event_type = "app_mention"
    elif is_group_chat:
        action = "group_message"
    elif event_type == "message" and event.get("thread_ts") and event.get("thread_ts") != ts:
        action = "thread_reply"
    else:
        action = "mention"

    channel_type = event.get("channel_type", "")
    return NormalizedEvent(
        source="slack",
        event_type=event_type,
        action=action,
        payload={
            "channel": event.get("channel", ""),
            "channel_type": channel_type,
            "user": event.get("user", ""),
            "text": clean_text,
            "ts": ts,
            "thread_ts": thread_ts,
            "team": event.get("team", ""),
            "raw_text": text,
            "is_dm": is_dm,
            "is_group_chat": is_group_chat,
        },
    )


def build_slack_ingest_event(
    event: dict[str, Any],
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> IngestEventDraft:
    """Build the org-brain ingest queue row for a Slack signal."""
    normalized = normalized or parse_slack_event(event)
    source_event_id = _slack_source_event_id(event, normalized)
    team = event.get("team") or normalized.payload.get("team", "")
    channel = event.get("channel") or normalized.payload.get("channel", "")
    ts = event.get("ts") or normalized.payload.get("ts", "")
    source_ref = stable_event_id("slack", team, channel, ts)
    return IngestEventDraft(
        tenant_id=tenant_id,
        source="slack",
        source_event_id=source_event_id,
        source_ref=source_ref,
        event_type=normalized.event_type,
        payload={
            "normalized_event": normalized.model_dump(mode="json"),
            "raw_event": event,
        },
        provenance={
            "adapter": "slack",
            "source_event_id": source_event_id,
            "source_ref": source_ref,
            "team": team,
            "channel": channel,
            "channel_type": normalized.payload.get("channel_type", event.get("channel_type", "")),
            "ts": ts,
            "visibility_scope": _slack_visibility_scope(normalized),
        },
    )


async def record_slack_ingest_event(
    event: dict[str, Any],
    repository: Any,
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> Any:
    """Write a Slack signal to ``ingest_events`` using the supplied repository."""
    return await repository.enqueue_event(
        build_slack_ingest_event(event, normalized=normalized, tenant_id=tenant_id)
    )


def _slack_source_event_id(event: dict[str, Any], normalized: NormalizedEvent) -> str:
    explicit_id = event.get("event_id") or event.get("client_msg_id")
    if explicit_id:
        return str(explicit_id)
    team = event.get("team") or normalized.payload.get("team", "")
    channel = event.get("channel") or normalized.payload.get("channel", "")
    ts = event.get("ts") or normalized.payload.get("ts", "")
    if channel or ts:
        return stable_event_id("slack", team, channel, ts)
    return payload_fingerprint("slack", event)


def _slack_visibility_scope(normalized: NormalizedEvent) -> dict[str, Any]:
    payload = normalized.payload
    channel = str(payload.get("channel") or "")
    channel_type = str(payload.get("channel_type") or "")
    user = str(payload.get("user") or "")
    if payload.get("is_dm"):
        return {
            "scope": "slack_dm",
            "channel": channel,
            "slack_user_ids": [user] if user else [],
            "restricted": True,
        }
    if payload.get("is_group_chat") or channel_type == "mpim":
        return {
            "scope": "slack_group_chat",
            "channel": channel,
            "restricted": True,
        }
    if channel:
        return {"scope": "slack_channel", "channel": channel}
    return {"scope": "source_acl_unavailable", "source": "slack", "restricted": True}


# ---------------------------------------------------------------------------
# Slash-command helpers (NEURA-364)
# ---------------------------------------------------------------------------


def parse_slash_command(payload: dict[str, Any]) -> tuple[str, list[str]]:
    """Parse ``/neura <subcommand> [args...]`` from a slash command payload.

    Args:
        payload: The Slack slash-command payload dict.

    Returns:
        A tuple of ``(command, args)`` where *command* is the first word
        after ``/neura`` and *args* contains the remaining text (if any)
        as a single-element list.
    """
    text = payload.get("text", "").strip()
    parts = text.split(maxsplit=1)
    command = parts[0] if parts else ""
    args = [parts[1]] if len(parts) > 1 else []
    return command, args


def parse_neura_slash_command(payload: dict[str, Any]) -> NormalizedEvent:
    """Parse a Slack ``/neura`` command into the unified Slack control event."""

    text = str(payload.get("text") or "").strip()
    channel = str(payload.get("channel_id") or payload.get("channel") or "")
    user = str(payload.get("user_id") or payload.get("user") or "")
    team = str(payload.get("team_id") or payload.get("team") or "")
    command = str(payload.get("command") or "/neura")
    return NormalizedEvent(
        source="slack",
        event_type="slash_command",
        action="slash_command",
        payload={
            "channel": channel,
            "channel_name": str(payload.get("channel_name") or ""),
            "user": user,
            "user_name": str(payload.get("user_name") or ""),
            "team": team,
            "team_domain": str(payload.get("team_domain") or ""),
            "command": command,
            "text": text,
            "raw_text": text,
            "is_slash_command": True,
        },
    )


async def handle_neura_command(
    payload: dict[str, Any],
    orchestrator: Any,
) -> dict[str, str]:
    """Handle ``/neura`` slash commands.

    Commands::

        /neura stop [session-name]               Stop a running session
        /neura resume [session-name] [prompt]     Resume a stopped session
        /neura status                             List all active sessions

    Args:
        payload: The Slack slash-command payload dict.
        orchestrator: The agent orchestrator that manages sessions.

    Returns:
        A dict suitable for a Slack ephemeral response (``{"text": ...}``).
    """
    command, args = parse_slash_command(payload)

    if command == "stop":
        return await _handle_stop(args, orchestrator)

    if command == "resume":
        return await _handle_resume(args, orchestrator)

    if command == "status":
        return _handle_status(orchestrator)

    return {"text": "Unknown command. Available: stop, resume, status"}


# -- individual sub-command handlers ----------------------------------------


async def _handle_stop(args: list[str], orchestrator: Any) -> dict[str, str]:
    if not args:
        return {"text": "Usage: /neura stop <session-name>"}
    session_name = args[0]
    for sid, meta in orchestrator.sessions.items():
        if meta.name == session_name or sid == session_name:
            await orchestrator.stop_session(sid)
            return {"text": f"Session `{sid}` stopped."}
    return {"text": f"Session `{session_name}` not found."}


async def _handle_resume(args: list[str], orchestrator: Any) -> dict[str, str]:
    if not args:
        return {"text": "Usage: /neura resume <session-name> <prompt>"}
    parts = args[0].split(maxsplit=1)
    session_name = parts[0]
    prompt = parts[1] if len(parts) > 1 else "Continue"
    for sid, meta in orchestrator.sessions.items():
        if meta.name == session_name or sid == session_name:
            try:
                await orchestrator.resume_session(sid, prompt)
                return {"text": f"Session `{sid}` resumed."}
            except ValueError as e:
                return {"text": f"Cannot resume: {e}"}
    return {"text": f"Session `{session_name}` not found."}


def _handle_status(orchestrator: Any) -> dict[str, str]:
    if not orchestrator.sessions:
        return {"text": "No active sessions."}
    lines: list[str] = []
    for sid, meta in orchestrator.sessions.items():
        status = meta.status.value if hasattr(meta.status, "value") else str(meta.status)
        lines.append(f"\u2022 `{sid}` ({meta.tool}) \u2014 {meta.name} \u2014 {status}")
    return {"text": "\n".join(lines)}
