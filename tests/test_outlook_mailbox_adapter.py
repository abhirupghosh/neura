"""Tests for the Microsoft Outlook mailbox ingest adapter."""

from __future__ import annotations

from neura.ingest.models import IngestEventDraft
from neura.server.adapters.outlook_mailbox import (
    build_outlook_mailbox_ingest_event,
    parse_outlook_mailbox_notification,
    record_outlook_mailbox_ingest_event,
)


class RecordingIngestRepository:
    def __init__(self) -> None:
        self.rows: list[IngestEventDraft] = []

    async def enqueue_event(self, event: IngestEventDraft) -> IngestEventDraft:
        self.rows.append(event)
        return event


def _message_resource_data() -> dict:
    return {
        "@odata.type": "#Microsoft.Graph.Message",
        "id": "message-1",
        "conversationId": "conversation-1",
        "internetMessageId": "<internet-message-1@example.test>",
        "receivedDateTime": "2026-05-10T12:00:00Z",
        "sentDateTime": "2026-05-10T11:59:00Z",
        "subject": "Launch plan",
        "webLink": "https://outlook.office.com/mail/message-1",
        "from": {"emailAddress": {"address": "Lead@Example.com", "name": "Lead"}},
        "sender": {"emailAddress": {"address": "assistant@example.com"}},
        "toRecipients": [{"emailAddress": {"address": "owner@example.com"}}],
        "ccRecipients": [{"emailAddress": {"address": "reviewer@example.com"}}],
        "bccRecipients": [{"emailAddress": {"address": "archive@example.com"}}],
        "flag": {"flagStatus": "flagged"},
    }


def test_parse_message_notification_keeps_mailbox_restricted_visibility() -> None:
    notification = {
        "subscriptionId": "sub-1",
        "changeType": "created",
        "tenantId": "ms-tenant-1",
        "resource": "users('mailbox-user-1')/messages('message-1')",
        "resourceData": _message_resource_data(),
        "mailboxAddress": "Owner@Example.com",
    }

    event = parse_outlook_mailbox_notification(notification)

    assert event.source == "outlook_mailbox"
    assert event.event_type == "message"
    assert event.action == "created"
    assert event.repo_owner == "ms-tenant-1"
    assert event.repo_name == "mailbox/mailbox-user-1"
    assert event.sender == "assistant@example.com"
    assert event.payload["message_id"] == "message-1"
    assert event.payload["conversation_id"] == "conversation-1"
    assert event.payload["received_at"] == "2026-05-10T12:00:00Z"
    assert event.payload["sent_at"] == "2026-05-10T11:59:00Z"
    assert event.payload["participants"] == {
        "from": ["lead@example.com"],
        "sender": ["assistant@example.com"],
        "to": ["owner@example.com"],
        "cc": ["reviewer@example.com"],
        "bcc": ["archive@example.com"],
        "all": [
            "archive@example.com",
            "assistant@example.com",
            "lead@example.com",
            "owner@example.com",
            "reviewer@example.com",
        ],
    }
    assert event.payload["visibility_scope"] == {
        "scope": "outlook_mailbox",
        "source": "outlook_mailbox",
        "mailbox_user_id": "mailbox-user-1",
        "mailbox_address": "owner@example.com",
        "participant_addresses": [
            "archive@example.com",
            "assistant@example.com",
            "lead@example.com",
            "owner@example.com",
            "reviewer@example.com",
        ],
        "restricted": True,
    }
    assert event.payload["visibility_scope"]["scope"] != "workspace"


def test_build_outlook_mailbox_ingest_event_wraps_normalized_event_and_provenance() -> None:
    notification = {
        "subscriptionId": "sub-1",
        "changeType": "updated",
        "resource": "users/mailbox-user-1/messages/message-1",
        "resourceData": _message_resource_data(),
    }

    row = build_outlook_mailbox_ingest_event(notification)

    assert row.tenant_id == "platform"
    assert row.source == "outlook_mailbox"
    assert row.event_type == "message"
    assert row.source_event_id == (
        "outlook_mailbox:sub-1:updated:users/mailbox-user-1/messages/message-1:message-1"
    )
    assert row.payload["normalized_event"]["source"] == "outlook_mailbox"
    assert row.payload["raw_event"] is notification
    assert row.provenance["adapter"] == "outlook_mailbox"
    assert row.provenance["visibility_scope"]["scope"] == "outlook_mailbox"
    assert row.provenance["visibility_scope"]["restricted"] is True


async def test_record_outlook_mailbox_ingest_event_uses_repository() -> None:
    repo = RecordingIngestRepository()
    notification = {
        "subscriptionId": "sub-1",
        "changeType": "created",
        "resource": "me/messages/message-1",
        "resourceData": {"id": "message-1", "@odata.type": "#Microsoft.Graph.Message"},
    }

    await record_outlook_mailbox_ingest_event(notification, repo, tenant_id="tenant-1")

    assert len(repo.rows) == 1
    assert repo.rows[0].tenant_id == "tenant-1"
    assert repo.rows[0].source == "outlook_mailbox"
