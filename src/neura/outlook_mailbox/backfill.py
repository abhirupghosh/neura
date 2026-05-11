"""Backfill seam for Outlook mailbox ingest."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.ingest.models import IngestEventDraft
from neura.server.adapters.outlook_mailbox import build_outlook_mailbox_backfill_ingest_event

_GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
_DEFAULT_LOOKBACK_DAYS = 90


@dataclass(frozen=True)
class OutlookMailboxBackfillPartition:
    """A single user mailbox to backfill."""

    mailbox_user_id: str
    mailbox_address: str = ""

    @property
    def label(self) -> str:
        return f"mailbox:{self.mailbox_user_id or self.mailbox_address}"

    def validate(self) -> None:
        if not self.mailbox_user_id:
            raise ValueError("Outlook mailbox backfill requires mailbox_user_id")


@dataclass(frozen=True)
class OutlookMailboxBackfillSummary:
    """Summary returned by an Outlook mailbox backfill run."""

    source: str = "outlook_mailbox"
    dry_run: bool = True
    full_mailbox: bool = False
    partitions: int = 0
    fetched_events: int = 0
    enqueued_events: int = 0
    received_since: str = ""
    event_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "dry_run": self.dry_run,
            "full_mailbox": self.full_mailbox,
            "partitions": self.partitions,
            "fetched_events": self.fetched_events,
            "enqueued_events": self.enqueued_events,
            "received_since": self.received_since,
            "event_ids": self.event_ids,
        }


class OutlookMailboxBackfillClient(Protocol):
    """Client contract consumed by :class:`OutlookMailboxBackfillRunner`."""

    async def fetch_messages(
        self,
        partition: OutlookMailboxBackfillPartition,
        *,
        limit: int,
        received_since: datetime,
        full_mailbox: bool,
    ) -> list[dict[str, Any]]:
        pass

    async def aclose(self) -> None:
        pass


class OutlookMailboxGraphBackfillClient:
    """Small Microsoft Graph client for Outlook mailbox backfill partitions."""

    def __init__(
        self,
        *,
        access_token: str,
        base_url: str = _GRAPH_BASE_URL,
        timeout: float = 30.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            timeout=timeout,
            headers={"Authorization": f"Bearer {access_token}"},
        )

    async def fetch_messages(
        self,
        partition: OutlookMailboxBackfillPartition,
        *,
        limit: int,
        received_since: datetime,
        full_mailbox: bool,
    ) -> list[dict[str, Any]]:
        partition.validate()
        remaining = max(limit, 0)
        if remaining == 0:
            return []

        messages: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for url, params in self._requests(partition, received_since, full_mailbox):
            if remaining <= 0:
                break
            fetched = await self._fetch_page_chain(url, params=params, limit=remaining)
            for message in fetched:
                message_id = str(message.get("id") or "")
                if message_id and message_id in seen_ids:
                    continue
                if message_id:
                    seen_ids.add(message_id)
                messages.append(message)
                remaining = limit - len(messages)
                if remaining <= 0:
                    break
        return messages[:limit]

    async def aclose(self) -> None:
        await self._client.aclose()

    def _requests(
        self,
        partition: OutlookMailboxBackfillPartition,
        received_since: datetime,
        full_mailbox: bool,
    ) -> list[tuple[str, dict[str, str]]]:
        mailbox_url = f"{self._base_url}/users/{partition.mailbox_user_id}"
        select = (
            "id,conversationId,internetMessageId,receivedDateTime,sentDateTime,"
            "from,sender,toRecipients,ccRecipients,bccRecipients,subject,webLink,flag"
        )
        common = {"$select": select, "$orderby": "receivedDateTime desc"}
        if full_mailbox:
            return [(f"{mailbox_url}/messages", common)]

        since = _graph_datetime(received_since)
        return [
            (f"{mailbox_url}/mailFolders/sentitems/messages", common),
            (
                f"{mailbox_url}/messages",
                {**common, "$filter": "flag/flagStatus eq 'flagged'"},
            ),
            (
                f"{mailbox_url}/messages",
                {**common, "$filter": f"receivedDateTime ge {since}"},
            ),
        ]

    async def _fetch_page_chain(
        self,
        url: str,
        *,
        params: dict[str, str],
        limit: int,
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        remaining = max(limit, 0)
        request_params: dict[str, str] | None = {**params, "$top": str(min(remaining, 50))}
        while url and remaining > 0:
            response = await self._client.get(url, params=request_params)
            response.raise_for_status()
            payload = response.json()
            batch = payload.get("value", [])
            if not isinstance(batch, list):
                break
            messages.extend(item for item in batch if isinstance(item, dict))
            remaining = limit - len(messages)
            next_link = payload.get("@odata.nextLink")
            url = str(next_link) if next_link and remaining > 0 else ""
            request_params = None
        return messages[:limit]


class OutlookMailboxBackfillRunner:
    """Fetch Outlook messages and optionally enqueue them as ingest events."""

    def __init__(
        self,
        client: OutlookMailboxBackfillClient,
        repository: Any | None = None,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._client = client
        self._repository = repository
        self._tenant_id = tenant_id
        self._now_fn = now_fn or (lambda: datetime.now(UTC))

    async def run(
        self,
        partitions: Sequence[OutlookMailboxBackfillPartition],
        *,
        dry_run: bool = True,
        limit: int = 100,
        full_mailbox: bool = False,
        received_since: datetime | None = None,
    ) -> OutlookMailboxBackfillSummary:
        if not dry_run and self._repository is None:
            raise ValueError("repository is required when dry_run is false")

        window_start = received_since or (self._now_fn() - timedelta(days=_DEFAULT_LOOKBACK_DAYS))
        drafts: list[IngestEventDraft] = []
        for partition in partitions:
            partition.validate()
            messages = await self._client.fetch_messages(
                partition,
                limit=limit,
                received_since=window_start,
                full_mailbox=full_mailbox,
            )
            drafts.extend(
                build_outlook_mailbox_backfill_ingest_event(
                    message,
                    mailbox_user_id=partition.mailbox_user_id,
                    mailbox_address=partition.mailbox_address,
                    tenant_id=self._tenant_id,
                )
                for message in messages
            )

        enqueued = 0
        if not dry_run and self._repository is not None:
            for draft in drafts:
                await self._repository.enqueue_event(draft)
                enqueued += 1

        return OutlookMailboxBackfillSummary(
            dry_run=dry_run,
            full_mailbox=full_mailbox,
            partitions=len(partitions),
            fetched_events=len(drafts),
            enqueued_events=enqueued,
            received_since=_graph_datetime(window_start),
            event_ids=[draft.source_event_id for draft in drafts],
        )


def _graph_datetime(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
