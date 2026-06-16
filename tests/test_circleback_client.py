"""Tests for the bounded Circleback source-refresh client."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from neura.circleback.client import (
    CirclebackMCPClient,
    CirclebackRefreshRunner,
    CirclebackRefreshWindow,
)


class _FakeRepository:
    def __init__(self) -> None:
        self.events: list[Any] = []

    async def enqueue_event(self, event: Any) -> object:
        self.events.append(event)
        return object()


async def test_circleback_mcp_client_parses_sse_meeting_search() -> None:
    requests: list[dict[str, Any]] = []
    headers: list[httpx.Headers] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode())
        requests.append(payload)
        headers.append(request.headers)
        body = {
            "jsonrpc": "2.0",
            "id": payload["id"],
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            [
                                {
                                    "id": 123,
                                    "name": "Product sync",
                                    "createdAt": "2026-06-16T10:00:00Z",
                                    "notes": "Raw notes must not persist.",
                                }
                            ]
                        ),
                    }
                ]
            },
        }
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=f"data:{json.dumps(body)}\n\n",
        )

    client = CirclebackMCPClient(
        access_token="test-token",
        transport=httpx.MockTransport(handler),
    )

    meetings = await client.fetch_recent_meetings(
        CirclebackRefreshWindow(
            window_days=3,
            now=datetime(2026, 6, 16, tzinfo=UTC),
        ),
        limit=1,
    )
    await client.aclose()

    assert headers[0]["MCP-Protocol-Version"] == "2024-11-05"
    assert meetings == [
        {
            "id": 123,
            "name": "Product sync",
            "createdAt": "2026-06-16T10:00:00Z",
            "notes": "Raw notes must not persist.",
        }
    ]
    assert requests[0]["method"] == "tools/call"
    assert requests[0]["params"] == {
        "name": "SearchMeetings",
        "arguments": {
            "intent": "Listing recent meetings.",
            "pageIndex": 0,
            "startDate": "2026-06-13",
        },
    }


async def test_circleback_runner_enqueues_sanitized_meeting_metadata() -> None:
    class FakeClient:
        async def fetch_recent_meetings(
            self,
            _window: CirclebackRefreshWindow,
            *,
            limit: int,
        ) -> list[dict[str, Any]]:
            assert limit == 10
            return [
                {
                    "id": 123,
                    "name": "Product sync",
                    "url": "https://meetings.example/123",
                    "createdAt": "2026-06-16T10:00:00Z",
                    "notes": "Raw notes must not persist.",
                    "transcript": "Raw transcript must not persist.",
                    "attendees": [{"name": "Alice", "email": "alice@abhirupghosh.com"}],
                }
            ]

        async def aclose(self) -> None:
            pass

    repo = _FakeRepository()
    runner = CirclebackRefreshRunner(FakeClient(), repo)

    summary = await runner.run(
        CirclebackRefreshWindow(
            window_days=3,
            now=datetime(2026, 6, 16, tzinfo=UTC),
        ),
        dry_run=False,
        limit=10,
    )

    assert summary.fetched_meetings == 1
    assert summary.enqueued_meetings == 1
    assert len(repo.events) == 1
    event = repo.events[0]
    assert event.source == "circleback"
    normalized = event.payload["normalized_event"]["payload"]
    assert normalized["title"] == "Product sync"
    assert normalized["content"] == {
        "has_transcript": True,
        "transcript_length": len("Raw transcript must not persist."),
        "has_summary": True,
        "summary_length": len("Raw notes must not persist."),
        "action_item_count": 0,
        "decision_count": 0,
    }
    assert "Raw notes must not persist." not in json.dumps(event.payload)
    assert "Raw transcript must not persist." not in json.dumps(event.payload)


async def test_circleback_runner_filters_meetings_by_participant_domain() -> None:
    class FakeClient:
        async def fetch_recent_meetings(
            self,
            _window: CirclebackRefreshWindow,
            *,
            limit: int,
        ) -> list[dict[str, Any]]:
            assert limit == 50
            return [
                {
                    "id": "internal-attendee",
                    "name": "Internal attendee sync",
                    "attendees": [{"email": "alice@abhirupghosh.com"}],
                },
                {
                    "id": "internal-subdomain-organizer",
                    "name": "Internal organizer sync",
                    "organizer": {"email": "owner@team.abhirupghosh.com"},
                },
                {
                    "id": "external",
                    "name": "External sync",
                    "attendees": [{"email": "bob@example.com"}],
                },
            ]

        async def aclose(self) -> None:
            pass

    repo = _FakeRepository()
    runner = CirclebackRefreshRunner(FakeClient(), repo)

    summary = await runner.run(
        CirclebackRefreshWindow(
            window_days=3,
            now=datetime(2026, 6, 16, tzinfo=UTC),
        ),
        dry_run=False,
        limit=10,
        meeting_participant_domains=("abhirupghosh.com",),
    )

    assert summary.fetched_meetings == 2
    assert summary.enqueued_meetings == 2
    assert [event.source_event_id for event in repo.events] == [
        "circleback:internal-attendee",
        "circleback:internal-subdomain-organizer",
    ]
    assert "External sync" not in json.dumps([event.payload for event in repo.events])


async def test_circleback_runner_scans_past_external_meetings_for_domain_scope() -> None:
    class FakeClient:
        async def fetch_recent_meetings(
            self,
            _window: CirclebackRefreshWindow,
            *,
            limit: int,
        ) -> list[dict[str, Any]]:
            assert limit == 10
            return [
                {
                    "id": "external-1",
                    "name": "External one",
                    "attendees": [{"email": "one@example.com"}],
                },
                {
                    "id": "external-2",
                    "name": "External two",
                    "attendees": [{"email": "two@example.com"}],
                },
                {
                    "id": "external-3",
                    "name": "External three",
                    "attendees": [{"email": "three@example.com"}],
                },
                {
                    "id": "internal-1",
                    "name": "Internal one",
                    "attendees": [{"email": "one@abhirupghosh.com"}],
                },
                {
                    "id": "internal-2",
                    "name": "Internal two",
                    "attendees": [{"email": "two@abhirupghosh.com"}],
                },
            ]

        async def aclose(self) -> None:
            pass

    repo = _FakeRepository()
    runner = CirclebackRefreshRunner(FakeClient(), repo)

    summary = await runner.run(
        CirclebackRefreshWindow(
            window_days=3,
            now=datetime(2026, 6, 16, tzinfo=UTC),
        ),
        dry_run=False,
        limit=2,
        meeting_participant_domains=("abhirupghosh.com",),
    )

    assert summary.fetched_meetings == 2
    assert summary.enqueued_meetings == 2
    assert [event.source_event_id for event in repo.events] == [
        "circleback:internal-1",
        "circleback:internal-2",
    ]
    assert "External one" not in json.dumps([event.payload for event in repo.events])


async def test_circleback_runner_rejects_invalid_participant_domain_before_fetch() -> None:
    class FakeClient:
        def __init__(self) -> None:
            self.calls = 0

        async def fetch_recent_meetings(
            self,
            _window: CirclebackRefreshWindow,
            *,
            limit: int,
        ) -> list[dict[str, Any]]:
            self.calls += 1
            return []

        async def aclose(self) -> None:
            pass

    client = FakeClient()
    runner = CirclebackRefreshRunner(client)

    with pytest.raises(ValueError, match="safe domains"):
        await runner.run(
            CirclebackRefreshWindow(
                window_days=3,
                now=datetime(2026, 6, 16, tzinfo=UTC),
            ),
            dry_run=True,
            limit=10,
            meeting_participant_domains=("/home/abhirup/private",),
        )

    assert client.calls == 0


async def test_circleback_runner_caps_participant_domain_count_before_fetch() -> None:
    class FakeClient:
        def __init__(self) -> None:
            self.calls = 0

        async def fetch_recent_meetings(
            self,
            _window: CirclebackRefreshWindow,
            *,
            limit: int,
        ) -> list[dict[str, Any]]:
            self.calls += 1
            return []

        async def aclose(self) -> None:
            pass

    client = FakeClient()
    runner = CirclebackRefreshRunner(client)

    with pytest.raises(ValueError, match="at most 10 domains"):
        await runner.run(
            CirclebackRefreshWindow(
                window_days=3,
                now=datetime(2026, 6, 16, tzinfo=UTC),
            ),
            dry_run=True,
            limit=10,
            meeting_participant_domains=tuple(f"team-{index}.abhirupghosh.com" for index in range(11)),
        )

    assert client.calls == 0
