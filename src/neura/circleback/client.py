"""Bounded Circleback MCP client and ingest runner."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.server.adapters.circleback import build_circleback_ingest_event, parse_circleback_meeting

_CIRCLEBACK_MCP_URL = "https://circleback.ai/api/mcp"
_MCP_PROTOCOL_VERSION = "2024-11-05"
_EMAIL_DOMAIN_RE = re.compile(r"@(?P<domain>[A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_MAX_MEETING_PARTICIPANT_DOMAINS = 10
_MAX_SCOPED_MEETING_SCAN_LIMIT = 100
_SCOPED_MEETING_SCAN_MULTIPLIER = 5
_SAFE_MEETING_PARTICIPANT_DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)


class CirclebackRefreshError(RuntimeError):
    """Raised when a Circleback refresh cannot complete safely."""


@dataclass(frozen=True)
class CirclebackRefreshWindow:
    """Bounded recent-meeting refresh window."""

    window_days: int = 7
    now: datetime | None = None

    def resolved_start_date(self) -> str:
        now = self.now or datetime.now(UTC)
        return (now.astimezone(UTC).date() - timedelta(days=self.window_days)).isoformat()

    def validate(self) -> None:
        if self.window_days < 1 or self.window_days > 30:
            raise ValueError("window_days must be between 1 and 30")


@dataclass(frozen=True)
class CirclebackRefreshSummary:
    """Summary returned by a bounded Circleback refresh run."""

    source: str = "circleback"
    dry_run: bool = True
    window_days: int = 7
    window_start: str | None = None
    fetched_meetings: int = 0
    enqueued_meetings: int = 0
    meeting_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "dry_run": self.dry_run,
            "window_days": self.window_days,
            "window_start": self.window_start,
            "fetched_meetings": self.fetched_meetings,
            "enqueued_meetings": self.enqueued_meetings,
            "meeting_ids": self.meeting_ids,
        }


class CirclebackClient(Protocol):
    """Client contract consumed by :class:`CirclebackRefreshRunner`."""

    async def fetch_recent_meetings(
        self,
        window: CirclebackRefreshWindow,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        pass

    async def aclose(self) -> None:
        pass


class CirclebackMCPClient:
    """Small HTTP client for Circleback's MCP JSON-RPC endpoint."""

    def __init__(
        self,
        *,
        access_token: str,
        base_url: str = _CIRCLEBACK_MCP_URL,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._request_id = 0
        self._client = httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "MCP-Protocol-Version": _MCP_PROTOCOL_VERSION,
            },
        )

    async def fetch_recent_meetings(
        self,
        window: CirclebackRefreshWindow,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        window.validate()
        remaining = max(limit, 0)
        if remaining == 0:
            return []

        meetings: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        page_index = 0
        while len(meetings) < limit:
            batch = await self._call_tool(
                "SearchMeetings",
                {
                    "intent": "Listing recent meetings.",
                    "pageIndex": page_index,
                    "startDate": window.resolved_start_date(),
                },
            )
            if not isinstance(batch, list) or not batch:
                break
            new_count = 0
            for item in batch:
                if not isinstance(item, dict):
                    continue
                meeting_id = _meeting_identity(item)
                if meeting_id in seen_ids:
                    continue
                seen_ids.add(meeting_id)
                meetings.append(item)
                new_count += 1
                if len(meetings) >= limit:
                    break
            if new_count == 0 or len(meetings) >= limit:
                break
            page_index += 1
        return meetings[:limit]

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        self._request_id += 1
        response = await self._client.post(
            self._base_url,
            json={
                "jsonrpc": "2.0",
                "id": self._request_id,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            },
        )
        if response.status_code >= 400:
            raise CirclebackRefreshError(
                f"Circleback MCP request failed with status {response.status_code}"
            )
        text = _text_content_from_response(response)
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise CirclebackRefreshError("Circleback MCP response was not JSON") from exc


class CirclebackRefreshRunner:
    """Fetch recent Circleback meetings and enqueue sanitized ingest events."""

    def __init__(
        self,
        client: CirclebackClient,
        repository: Any | None = None,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> None:
        self._client = client
        self._repository = repository
        self._tenant_id = tenant_id

    async def run(
        self,
        window: CirclebackRefreshWindow,
        *,
        dry_run: bool = True,
        limit: int = 25,
        meeting_participant_domains: tuple[str, ...] | list[str] = (),
    ) -> CirclebackRefreshSummary:
        if not dry_run and self._repository is None:
            raise ValueError("repository is required when dry_run is false")

        window.validate()
        enqueue_limit = max(limit, 0)
        allowed_domains = _normalized_allowed_domains(meeting_participant_domains)
        fetch_limit = _meeting_fetch_limit(enqueue_limit, scoped=bool(allowed_domains))
        meetings = await self._client.fetch_recent_meetings(window, limit=fetch_limit)
        normalized_meetings = [(meeting, parse_circleback_meeting(meeting)) for meeting in meetings]
        if allowed_domains:
            normalized_meetings = [
                (meeting, normalized)
                for meeting, normalized in normalized_meetings
                if _normalized_meeting_matches_domains(normalized.payload, allowed_domains)
            ]
        normalized_meetings = normalized_meetings[:enqueue_limit]
        drafts = [
            build_circleback_ingest_event(
                meeting,
                normalized=normalized,
                tenant_id=self._tenant_id,
            )
            for meeting, normalized in normalized_meetings
        ]

        enqueued = 0
        if not dry_run and self._repository is not None:
            for draft in drafts:
                await self._repository.enqueue_event(draft)
                enqueued += 1

        return CirclebackRefreshSummary(
            dry_run=dry_run,
            window_days=window.window_days,
            window_start=window.resolved_start_date(),
            fetched_meetings=len(drafts),
            enqueued_meetings=enqueued,
            meeting_ids=[draft.source_event_id for draft in drafts],
        )


def _text_content_from_response(response: httpx.Response) -> str:
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        return _text_content_from_sse(response.text)
    body = response.json()
    if not isinstance(body, dict):
        raise CirclebackRefreshError("Circleback MCP response was invalid")
    return _text_content_from_jsonrpc(body)


def _text_content_from_sse(text: str) -> str:
    results: list[str] = []
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        payload = line.removeprefix("data:").strip()
        if not payload:
            continue
        try:
            body = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if not isinstance(body, dict):
            continue
        results.append(_text_content_from_jsonrpc(body))
    if not results:
        raise CirclebackRefreshError("Circleback MCP SSE response had no text content")
    return "".join(results)


def _text_content_from_jsonrpc(body: dict[str, Any]) -> str:
    error = body.get("error")
    if isinstance(error, dict):
        message = error.get("message")
        raise CirclebackRefreshError(
            str(message) if isinstance(message, str) and message else "Circleback MCP error"
        )
    result = body.get("result")
    if not isinstance(result, dict):
        raise CirclebackRefreshError("Circleback MCP response had no result")
    content = result.get("content")
    if not isinstance(content, list):
        raise CirclebackRefreshError("Circleback MCP response had no content")
    for item in content:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "text" and isinstance(item.get("text"), str):
            return item["text"]
    raise CirclebackRefreshError("Circleback MCP response had no text content")


def _meeting_identity(item: dict[str, Any]) -> str:
    for key in ("id", "meeting_id", "linkId", "link_id"):
        value = item.get(key)
        if value not in ("", None):
            return str(value)
    return json.dumps(item, sort_keys=True, default=str)


def _normalized_allowed_domains(
    meeting_participant_domains: tuple[str, ...] | list[str],
) -> tuple[str, ...]:
    if len(meeting_participant_domains) > _MAX_MEETING_PARTICIPANT_DOMAINS:
        raise ValueError("meeting_participant_domains must contain at most 10 domains")
    domains: list[str] = []
    for raw_domain in meeting_participant_domains:
        if not isinstance(raw_domain, str):
            raise ValueError("meeting_participant_domains must contain safe domains")
        domain = raw_domain.strip().lower()
        if (
            not domain
            or len(domain) > 253
            or not _SAFE_MEETING_PARTICIPANT_DOMAIN_RE.fullmatch(domain)
        ):
            raise ValueError("meeting_participant_domains must contain safe domains")
        domains.append(domain)
    return tuple(dict.fromkeys(domains))


def _meeting_fetch_limit(enqueue_limit: int, *, scoped: bool) -> int:
    if enqueue_limit <= 0:
        return 0
    if not scoped:
        return enqueue_limit
    return min(
        enqueue_limit * _SCOPED_MEETING_SCAN_MULTIPLIER,
        _MAX_SCOPED_MEETING_SCAN_LIMIT,
    )


def _normalized_meeting_matches_domains(
    payload: dict[str, Any],
    allowed_domains: tuple[str, ...],
) -> bool:
    for domain in _normalized_meeting_participant_domains(payload):
        if any(domain == allowed or domain.endswith(f".{allowed}") for allowed in allowed_domains):
            return True
    return False


def _normalized_meeting_participant_domains(payload: dict[str, Any]) -> set[str]:
    domains: set[str] = set()
    participants = payload.get("participants")
    if isinstance(participants, list):
        for participant in participants:
            if isinstance(participant, dict):
                domains.update(_participant_domains(participant))
    organizer = payload.get("organizer")
    if isinstance(organizer, dict):
        domains.update(_participant_domains(organizer))
    return domains


def _participant_domains(participant: dict[str, Any]) -> set[str]:
    domains: set[str] = set()
    for key in ("email", "email_address", "address"):
        value = participant.get(key)
        if isinstance(value, str):
            domain = _domain_from_emailish(value)
            if domain:
                domains.add(domain)
    return domains


def _domain_from_emailish(value: str) -> str | None:
    match = _EMAIL_DOMAIN_RE.search(value.strip())
    if match is None:
        return None
    return match.group("domain").lower().rstrip(".")
