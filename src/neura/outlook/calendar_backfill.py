"""Backfill seam for Outlook Calendar ingest."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.server.adapters.outlook_calendar import build_outlook_calendar_backfill_ingest_event

_GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"


@dataclass(frozen=True)
class OutlookCalendarBackfillWindow:
    """Calendar backfill window; defaults to the last 90 days unless full opt-in is set."""

    user_id: str = "me"
    window_days: int = 90
    full_history: bool = False
    start_at: datetime | None = None
    end_at: datetime | None = None
    now: datetime | None = None

    def resolved_start_at(self) -> datetime | None:
        if self.full_history:
            return None
        if self.start_at is not None:
            return self.start_at
        now = self.now or datetime.now(UTC)
        return now - timedelta(days=self.window_days)

    def resolved_end_at(self) -> datetime | None:
        if self.full_history:
            return None
        if self.end_at is not None:
            return self.end_at
        return self.now or datetime.now(UTC)

    def validate(self) -> None:
        if not self.user_id:
            raise ValueError("Outlook Calendar backfill requires a user_id or me")
        if self.window_days <= 0:
            raise ValueError("window_days must be positive")
        start_at = self.resolved_start_at()
        end_at = self.resolved_end_at()
        if start_at is not None and end_at is not None and start_at >= end_at:
            raise ValueError("backfill start_at must be before end_at")


@dataclass(frozen=True)
class OutlookCalendarBackfillSummary:
    """Summary returned by an Outlook Calendar backfill run."""

    source: str = "outlook_calendar"
    dry_run: bool = True
    user_id: str = "me"
    full_history: bool = False
    window_start: str | None = None
    window_end: str | None = None
    fetched_events: int = 0
    enqueued_events: int = 0
    event_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "dry_run": self.dry_run,
            "user_id": self.user_id,
            "full_history": self.full_history,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "fetched_events": self.fetched_events,
            "enqueued_events": self.enqueued_events,
            "event_ids": self.event_ids,
        }


class OutlookCalendarBackfillClient(Protocol):
    """Client contract consumed by :class:`OutlookCalendarBackfillRunner`."""

    async def fetch_events(
        self,
        window: OutlookCalendarBackfillWindow,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        pass

    async def aclose(self) -> None:
        pass


class OutlookCalendarGraphBackfillClient:
    """Small Microsoft Graph client for Outlook Calendar backfill."""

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

    async def fetch_events(
        self,
        window: OutlookCalendarBackfillWindow,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        window.validate()
        remaining = max(limit, 0)
        if remaining == 0:
            return []

        url = self._events_url(window)
        params = self._events_params(window, remaining)
        events: list[dict[str, Any]] = []
        while url and remaining > 0:
            response = await self._client.get(url, params=params)
            response.raise_for_status()
            payload = response.json()
            batch = payload.get("value", [])
            if not isinstance(batch, list):
                break
            events.extend(item for item in batch if isinstance(item, dict))
            remaining = limit - len(events)
            next_link = payload.get("@odata.nextLink")
            url = str(next_link) if next_link and remaining > 0 else ""
            params = None
        return events[:limit]

    async def aclose(self) -> None:
        await self._client.aclose()

    def _events_url(self, window: OutlookCalendarBackfillWindow) -> str:
        user_prefix = "me" if window.user_id == "me" else f"users/{window.user_id}"
        collection = "events" if window.full_history else "calendarView"
        return f"{self._base_url}/{user_prefix}/{collection}"

    def _events_params(
        self,
        window: OutlookCalendarBackfillWindow,
        remaining: int,
    ) -> dict[str, str | int]:
        params: dict[str, str | int] = {
            "$top": min(remaining, 50),
            "$select": (
                "id,subject,bodyPreview,organizer,attendees,start,end,"
                "createdDateTime,lastModifiedDateTime,changeKey,webLink,isCancelled"
            ),
        }
        start_at = window.resolved_start_at()
        end_at = window.resolved_end_at()
        if start_at is not None and end_at is not None:
            params["startDateTime"] = _format_graph_datetime(start_at)
            params["endDateTime"] = _format_graph_datetime(end_at)
        return params


class OutlookCalendarBackfillRunner:
    """Fetch Outlook Calendar events and optionally enqueue them as ingest events."""

    def __init__(
        self,
        client: OutlookCalendarBackfillClient,
        repository: Any | None = None,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> None:
        self._client = client
        self._repository = repository
        self._tenant_id = tenant_id

    async def run(
        self,
        window: OutlookCalendarBackfillWindow,
        *,
        dry_run: bool = True,
        limit: int = 100,
    ) -> OutlookCalendarBackfillSummary:
        if not dry_run and self._repository is None:
            raise ValueError("repository is required when dry_run is false")

        window.validate()
        events = await self._client.fetch_events(window, limit=limit)
        drafts = [
            build_outlook_calendar_backfill_ingest_event(
                event,
                user_id=window.user_id,
                tenant_id=self._tenant_id,
                full_history=window.full_history,
            )
            for event in events
        ]

        enqueued = 0
        if not dry_run and self._repository is not None:
            for draft in drafts:
                await self._repository.enqueue_event(draft)
                enqueued += 1

        start_at = window.resolved_start_at()
        end_at = window.resolved_end_at()
        return OutlookCalendarBackfillSummary(
            dry_run=dry_run,
            user_id=window.user_id,
            full_history=window.full_history,
            window_start=_format_graph_datetime(start_at) if start_at else None,
            window_end=_format_graph_datetime(end_at) if end_at else None,
            fetched_events=len(drafts),
            enqueued_events=enqueued,
            event_ids=[draft.source_event_id for draft in drafts],
        )


def _format_graph_datetime(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
