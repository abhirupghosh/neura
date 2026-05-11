"""Microsoft Outlook mailbox webhook and backfill event adapter."""

from __future__ import annotations

import re
from typing import Any

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.events.normalized import NormalizedEvent
from neura.ingest.models import IngestEventDraft, payload_fingerprint, stable_event_id

_SOURCE = "outlook_mailbox"

_MESSAGE_RESOURCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"users\('(?P<mailbox_user_id>[^']+)'\)(?:/mailFolders\('(?P<folder_id>[^']+)'\))?"
        r"/messages\('(?P<message_id>[^']+)'\)",
        re.IGNORECASE,
    ),
    re.compile(
        r"users/(?P<mailbox_user_id>[^/]+)(?:/mailFolders/(?P<folder_id>[^/]+))?"
        r"/messages/(?P<message_id>[^/?]+)",
        re.IGNORECASE,
    ),
    re.compile(
        r"me(?:/mailFolders/(?P<folder_id>[^/]+))?/messages/(?P<message_id>[^/?]+)",
        re.IGNORECASE,
    ),
)


def parse_outlook_mailbox_notification(notification: dict[str, Any]) -> NormalizedEvent:
    """Parse a Microsoft Graph Outlook message change notification."""
    resource_data = _resource_data(notification)
    ids = _extract_resource_ids(notification)
    tenant_id = str(notification.get("tenantId") or "")
    action = str(notification.get("changeType") or notification.get("lifecycleEvent") or "unknown")
    mailbox_address = _mailbox_address(notification, resource_data)
    participants = _participant_addresses(resource_data)
    visibility_scope = _outlook_mailbox_visibility_scope(
        mailbox_user_id=ids.get("mailbox_user_id", ""),
        mailbox_address=mailbox_address,
        participants=participants,
    )

    payload = {
        "subscription_id": notification.get("subscriptionId", ""),
        "tenant_id": tenant_id,
        "change_type": notification.get("changeType", ""),
        "lifecycle_event": notification.get("lifecycleEvent", ""),
        "resource": notification.get("resource", ""),
        "resource_data": resource_data,
        "mailbox_user_id": ids.get("mailbox_user_id", ""),
        "mailbox_address": mailbox_address,
        "folder_id": ids.get("folder_id", ""),
        "message_id": ids.get("message_id") or str(resource_data.get("id") or ""),
        "conversation_id": str(resource_data.get("conversationId") or ""),
        "internet_message_id": str(resource_data.get("internetMessageId") or ""),
        "received_at": str(resource_data.get("receivedDateTime") or ""),
        "sent_at": str(resource_data.get("sentDateTime") or ""),
        "web_link": str(resource_data.get("webLink") or ""),
        "subject": str(resource_data.get("subject") or ""),
        "is_flagged": _is_flagged(resource_data),
        "participants": participants,
        "visibility_scope": visibility_scope,
    }

    return NormalizedEvent(
        source=_SOURCE,
        event_type=_outlook_mailbox_event_type(notification, resource_data),
        action=action,
        repo_owner=tenant_id,
        repo_name=_mailbox_partition_name(ids.get("mailbox_user_id", ""), mailbox_address),
        sender=_first_sender_address(participants),
        payload=payload,
    )


def build_outlook_mailbox_ingest_event(
    notification: dict[str, Any],
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = DEFAULT_TENANT_ID,
) -> IngestEventDraft:
    """Build the org-brain ingest queue row for an Outlook mailbox notification."""
    normalized = normalized or parse_outlook_mailbox_notification(notification)
    source_event_id = _outlook_mailbox_source_event_id(notification, normalized)
    source_ref = str(notification.get("resource") or source_event_id)
    visibility_scope = normalized.payload.get("visibility_scope", {})
    return IngestEventDraft(
        tenant_id=tenant_id,
        source=_SOURCE,
        source_event_id=source_event_id,
        source_ref=source_ref,
        event_type=normalized.event_type,
        payload={
            "normalized_event": normalized.model_dump(mode="json"),
            "raw_event": notification,
        },
        provenance={
            "adapter": _SOURCE,
            "source_event_id": source_event_id,
            "source_ref": source_ref,
            "subscription_id": notification.get("subscriptionId", ""),
            "tenant_id": notification.get("tenantId", ""),
            "visibility_scope": visibility_scope,
        },
    )


def build_outlook_mailbox_backfill_ingest_event(
    message: dict[str, Any],
    *,
    mailbox_user_id: str,
    mailbox_address: str = "",
    tenant_id: str = DEFAULT_TENANT_ID,
) -> IngestEventDraft:
    """Build an ingest queue row for an Outlook message found during backfill."""
    participants = _participant_addresses(message)
    visibility_scope = _outlook_mailbox_visibility_scope(
        mailbox_user_id=mailbox_user_id,
        mailbox_address=mailbox_address,
        participants=participants,
    )
    message_id = str(message.get("id") or "")
    normalized = NormalizedEvent(
        source=_SOURCE,
        event_type="message",
        action="backfill",
        repo_name=_mailbox_partition_name(mailbox_user_id, mailbox_address),
        sender=_first_sender_address(participants),
        payload={
            "change_type": "backfill",
            "resource": _outlook_mailbox_message_resource(mailbox_user_id, message_id),
            "resource_data": message,
            "mailbox_user_id": mailbox_user_id,
            "mailbox_address": mailbox_address,
            "message_id": message_id,
            "conversation_id": str(message.get("conversationId") or ""),
            "internet_message_id": str(message.get("internetMessageId") or ""),
            "received_at": str(message.get("receivedDateTime") or ""),
            "sent_at": str(message.get("sentDateTime") or ""),
            "web_link": str(message.get("webLink") or ""),
            "subject": str(message.get("subject") or ""),
            "is_flagged": _is_flagged(message),
            "participants": participants,
            "visibility_scope": visibility_scope,
        },
    )
    source_event_id = stable_event_id(_SOURCE, "backfill", mailbox_user_id, message_id)
    source_ref = _outlook_mailbox_message_resource(mailbox_user_id, message_id)
    return IngestEventDraft(
        tenant_id=tenant_id,
        source=_SOURCE,
        source_event_id=source_event_id,
        source_ref=source_ref,
        event_type=normalized.event_type,
        payload={
            "normalized_event": normalized.model_dump(mode="json"),
            "raw_event": message,
        },
        provenance={
            "adapter": "outlook_mailbox_backfill",
            "source_event_id": source_event_id,
            "source_ref": source_ref,
            "visibility_scope": visibility_scope,
        },
    )


async def record_outlook_mailbox_ingest_event(
    notification: dict[str, Any],
    repository: Any,
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = DEFAULT_TENANT_ID,
) -> Any:
    """Write an Outlook mailbox notification to ``ingest_events``."""
    return await repository.enqueue_event(
        build_outlook_mailbox_ingest_event(
            notification,
            normalized=normalized,
            tenant_id=tenant_id,
        )
    )


def _resource_data(payload: dict[str, Any]) -> dict[str, Any]:
    resource_data = payload.get("resourceData")
    return resource_data if isinstance(resource_data, dict) else payload


def _outlook_mailbox_event_type(
    notification: dict[str, Any],
    resource_data: dict[str, Any],
) -> str:
    if notification.get("lifecycleEvent"):
        return "subscription_lifecycle"
    odata_type = str(resource_data.get("@odata.type") or "").lower()
    if "message" in odata_type:
        return "message"
    return "message" if "messages" in str(notification.get("resource", "")).lower() else "unknown"


def _outlook_mailbox_source_event_id(
    notification: dict[str, Any],
    normalized: NormalizedEvent,
) -> str:
    resource_data = _resource_data(notification)
    explicit_id = notification.get("id")
    if explicit_id:
        return str(explicit_id)
    source_id = stable_event_id(
        _SOURCE,
        notification.get("subscriptionId", ""),
        normalized.action,
        notification.get("resource", ""),
        resource_data.get("id", ""),
    )
    if source_id != f"{_SOURCE}:unknown":
        return source_id
    return payload_fingerprint(_SOURCE, notification)


def _extract_resource_ids(notification: dict[str, Any]) -> dict[str, str]:
    resource = str(notification.get("resource") or "")
    for pattern in _MESSAGE_RESOURCE_PATTERNS:
        match = pattern.search(resource)
        if match:
            return {key: value for key, value in match.groupdict(default="").items() if value}

    resource_data = _resource_data(notification)
    return {
        key: str(value)
        for key, value in {
            "mailbox_user_id": notification.get("userId") or resource_data.get("userId"),
            "message_id": resource_data.get("id"),
            "folder_id": resource_data.get("parentFolderId"),
        }.items()
        if value
    }


def _mailbox_address(notification: dict[str, Any], resource_data: dict[str, Any]) -> str:
    for source in (notification, resource_data):
        for key in ("mailboxAddress", "userPrincipalName"):
            value = source.get(key)
            if value:
                return _normalize_email(str(value))
    return ""


def _participant_addresses(message: dict[str, Any]) -> dict[str, list[str]]:
    participants = {
        "from": _single_email(message.get("from")),
        "sender": _single_email(message.get("sender")),
        "to": _recipient_emails(message.get("toRecipients")),
        "cc": _recipient_emails(message.get("ccRecipients")),
        "bcc": _recipient_emails(message.get("bccRecipients")),
    }
    all_addresses = sorted(
        {address for addresses in participants.values() for address in addresses if address}
    )
    return {**participants, "all": all_addresses}


def _single_email(value: Any) -> list[str]:
    if not isinstance(value, dict):
        return []
    email = _email_address(value)
    return [email] if email else []


def _recipient_emails(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    addresses: list[str] = []
    for recipient in value:
        if not isinstance(recipient, dict):
            continue
        email = _email_address(recipient)
        if email:
            addresses.append(email)
    return addresses


def _email_address(value: dict[str, Any]) -> str:
    email_address = value.get("emailAddress")
    if isinstance(email_address, dict):
        return _normalize_email(str(email_address.get("address") or ""))
    return _normalize_email(str(value.get("address") or ""))


def _normalize_email(value: str) -> str:
    return value.strip().lower()


def _is_flagged(message: dict[str, Any]) -> bool:
    flag = message.get("flag")
    if not isinstance(flag, dict):
        return False
    return str(flag.get("flagStatus") or "").lower() == "flagged"


def _outlook_mailbox_visibility_scope(
    *,
    mailbox_user_id: str,
    mailbox_address: str,
    participants: dict[str, list[str]],
) -> dict[str, Any]:
    return {
        "scope": "outlook_mailbox",
        "source": _SOURCE,
        "mailbox_user_id": mailbox_user_id,
        "mailbox_address": mailbox_address,
        "participant_addresses": participants.get("all", []),
        "restricted": True,
    }


def _mailbox_partition_name(mailbox_user_id: str, mailbox_address: str) -> str:
    mailbox = mailbox_user_id or mailbox_address
    return f"mailbox/{mailbox}" if mailbox else "mailbox/unknown"


def _outlook_mailbox_message_resource(mailbox_user_id: str, message_id: str) -> str:
    if mailbox_user_id:
        return f"users/{mailbox_user_id}/messages/{message_id}"
    return stable_event_id(_SOURCE, message_id)


def _first_sender_address(participants: dict[str, list[str]]) -> str:
    for key in ("sender", "from"):
        addresses = participants.get(key, [])
        if addresses:
            return addresses[0]
    return ""
