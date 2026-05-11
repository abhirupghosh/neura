"""Backfill seam for Microsoft Teams ingest."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.ingest.models import IngestEventDraft
from neura.server.adapters.teams import build_teams_backfill_ingest_event

_GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"


@dataclass(frozen=True)
class TeamsBackfillPartition:
    """A single Teams message collection to backfill."""

    chat_id: str | None = None
    team_id: str | None = None
    channel_id: str | None = None

    @property
    def label(self) -> str:
        if self.chat_id:
            return f"chat:{self.chat_id}"
        return f"team:{self.team_id}:channel:{self.channel_id}"

    def validate(self) -> None:
        if self.chat_id:
            return
        if self.team_id and self.channel_id:
            return
        raise ValueError("Teams backfill requires chat_id or team_id plus channel_id")


@dataclass(frozen=True)
class TeamsBackfillSummary:
    """Summary returned by a Teams backfill run."""

    source: str = "teams"
    dry_run: bool = True
    partitions: int = 0
    fetched_events: int = 0
    enqueued_events: int = 0
    event_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "dry_run": self.dry_run,
            "partitions": self.partitions,
            "fetched_events": self.fetched_events,
            "enqueued_events": self.enqueued_events,
            "event_ids": self.event_ids,
        }


class TeamsBackfillClient(Protocol):
    """Client contract consumed by :class:`TeamsBackfillRunner`."""

    async def fetch_messages(
        self,
        partition: TeamsBackfillPartition,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        pass

    async def aclose(self) -> None:
        pass


class TeamsGraphBackfillClient:
    """Small Microsoft Graph client for Teams message backfill partitions."""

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
        partition: TeamsBackfillPartition,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        partition.validate()
        remaining = max(limit, 0)
        if remaining == 0:
            return []

        url = self._messages_url(partition)
        messages: list[dict[str, Any]] = []
        while url and remaining > 0:
            response = await self._client.get(url, params={"$top": min(remaining, 50)})
            response.raise_for_status()
            payload = response.json()
            batch = payload.get("value", [])
            if not isinstance(batch, list):
                break
            messages.extend(item for item in batch if isinstance(item, dict))
            remaining = limit - len(messages)
            next_link = payload.get("@odata.nextLink")
            url = str(next_link) if next_link and remaining > 0 else ""
        return messages[:limit]

    async def aclose(self) -> None:
        await self._client.aclose()

    def _messages_url(self, partition: TeamsBackfillPartition) -> str:
        if partition.chat_id:
            return f"{self._base_url}/chats/{partition.chat_id}/messages"
        return (
            f"{self._base_url}/teams/{partition.team_id}/channels/{partition.channel_id}/messages"
        )


class TeamsBackfillRunner:
    """Fetch Teams messages and optionally enqueue them as ingest events."""

    def __init__(
        self,
        client: TeamsBackfillClient,
        repository: Any | None = None,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> None:
        self._client = client
        self._repository = repository
        self._tenant_id = tenant_id

    async def run(
        self,
        partitions: Sequence[TeamsBackfillPartition],
        *,
        dry_run: bool = True,
        limit: int = 100,
    ) -> TeamsBackfillSummary:
        if not dry_run and self._repository is None:
            raise ValueError("repository is required when dry_run is false")

        drafts: list[IngestEventDraft] = []
        for partition in partitions:
            partition.validate()
            messages = await self._client.fetch_messages(partition, limit=limit)
            drafts.extend(
                build_teams_backfill_ingest_event(
                    message,
                    chat_id=partition.chat_id,
                    team_id=partition.team_id,
                    channel_id=partition.channel_id,
                    tenant_id=self._tenant_id,
                )
                for message in messages
            )

        enqueued = 0
        if not dry_run and self._repository is not None:
            for draft in drafts:
                await self._repository.enqueue_event(draft)
                enqueued += 1

        return TeamsBackfillSummary(
            dry_run=dry_run,
            partitions=len(partitions),
            fetched_events=len(drafts),
            enqueued_events=enqueued,
            event_ids=[draft.source_event_id for draft in drafts],
        )
