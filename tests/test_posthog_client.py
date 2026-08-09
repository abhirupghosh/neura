"""Tests for the PostHog query-API client (project 030).

Uses ``respx`` (already a dev dependency and the house tool for httpx
mocking) with fixture-shaped ``/query/`` responses.

The cases that matter are the ones encoding PostHog's sharp edges:
keyset pagination instead of ``OFFSET`` (personal API keys reject it),
the mandatory query ``name``, HogQL placeholders instead of string
interpolation, the explicit ``date_from`` on recording lookups (the
API defaults to ``-3d`` and silently hides older sessions), and bounded
429 backoff on a team-shared key.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from neura.integrations.posthog.client import (
    DEFAULT_RECORDING_DATE_FROM,
    PostHogAuthError,
    PostHogClient,
    PostHogError,
    PostHogRateLimitError,
    is_safe_posthog_token,
)

_HOST = "https://us.posthog.com"
_PROJECT = "12345"
_QUERY_URL = f"{_HOST}/api/projects/{_PROJECT}/query/"
_RECORDINGS_URL = f"{_HOST}/api/projects/{_PROJECT}/session_recordings/"

_DISTINCT_ID = "0198c0de-aaaa-7bbb-8ccc-dddddddddddd"
_SESSION_ID = "0198c0de-eeee-7fff-8000-111111111111"


def _client(**kwargs: object) -> PostHogClient:
    return PostHogClient("phx_test_key", project_id=_PROJECT, api_host=_HOST, **kwargs)


def _event_row(index: int, timestamp: str) -> list[str]:
    return [
        f"uuid-{index}",
        "$pageview",
        timestamp,
        f"https://www.abhirupghosh.com/p{index}",
        f"/p{index}",
        _SESSION_ID,
    ]


def _query_response(rows: list[list[str]]) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "results": rows,
            "columns": ["uuid", "event", "timestamp", "url", "pathname", "session_id"],
        },
    )


class TestTokenValidation:
    @pytest.mark.parametrize(
        "value",
        [_DISTINCT_ID, "user_123", "ada@example.com", "abc.def:ghi", "A1"],
    )
    def test_accepts_opaque_tokens(self, value: str) -> None:
        assert is_safe_posthog_token(value)

    @pytest.mark.parametrize(
        "value",
        [
            "",
            None,
            123,
            "has space",
            "quote'injection",
            "{placeholder}",
            "a" * 201,
            "-leading-dash",
            "new\nline",
        ],
    )
    def test_rejects_unsafe_values(self, value: object) -> None:
        assert not is_safe_posthog_token(value)

    @pytest.mark.asyncio
    async def test_fetch_rejects_unsafe_distinct_id_before_any_request(self) -> None:
        """The gate fires before the token can reach a query."""
        client = _client()
        with respx.mock(assert_all_called=False) as mock:
            route = mock.post(_QUERY_URL)
            with pytest.raises(ValueError):
                await client.fetch_person_events("'; select 1 --")
            assert not route.called
        await client.close()


class TestQueryShape:
    @pytest.mark.asyncio
    @respx.mock
    async def test_query_carries_a_name_and_placeholders(self) -> None:
        route = respx.post(_QUERY_URL).mock(return_value=_query_response([]))
        client = _client()
        await client.fetch_person_events(_DISTINCT_ID)
        await client.close()

        body = route.calls[0].request.read()
        import json as _json

        payload = _json.loads(body)["query"]
        assert payload["kind"] == "HogQLQuery"
        assert payload["name"] == "neura.website_inquiry.person_events", (
            "every query must be named — PostHog surfaces it in query_log, "
            "the only way to attribute a shared personal API key's spend"
        )
        assert payload["values"]["distinct_id"] == _DISTINCT_ID
        assert "{distinct_id}" in payload["query"], (
            "the id must be bound as a HogQL placeholder, never interpolated"
        )
        assert _DISTINCT_ID not in payload["query"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_never_uses_offset(self) -> None:
        """Personal API keys reject OFFSET — pagination is keyset."""
        route = respx.post(_QUERY_URL).mock(
            side_effect=[
                _query_response([_event_row(i, f"2026-08-09T12:00:0{i}Z") for i in range(2)]),
                _query_response([]),
            ]
        )
        client = _client()
        await client.fetch_person_events(_DISTINCT_ID, page_size=2, max_events=4)
        await client.close()

        import json as _json

        for call in route.calls:
            query = _json.loads(call.request.read())["query"]["query"]
            assert "OFFSET" not in query.upper()

    @pytest.mark.asyncio
    @respx.mock
    async def test_keyset_paginates_on_timestamp(self) -> None:
        first_page = [_event_row(1, "2026-08-09T12:00:02Z"), _event_row(2, "2026-08-09T12:00:01Z")]
        second_page = [_event_row(3, "2026-08-09T12:00:00Z")]
        route = respx.post(_QUERY_URL).mock(
            side_effect=[_query_response(first_page), _query_response(second_page)]
        )
        client = _client()
        events = await client.fetch_person_events(_DISTINCT_ID, page_size=2, max_events=10)
        await client.close()

        assert len(events) == 3
        assert [e["pathname"] for e in events] == ["/p1", "/p2", "/p3"]

        import json as _json

        second_request = _json.loads(route.calls[1].request.read())["query"]
        assert second_request["values"]["before"] == "2026-08-09T12:00:01Z", (
            "the next page must start from the previous page's last timestamp"
        )
        assert "{before}" in second_request["query"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_stops_when_page_is_short(self) -> None:
        route = respx.post(_QUERY_URL).mock(
            return_value=_query_response([_event_row(1, "2026-08-09T12:00:00Z")])
        )
        client = _client()
        events = await client.fetch_person_events(_DISTINCT_ID, page_size=5, max_events=100)
        await client.close()
        assert len(events) == 1
        assert route.call_count == 1

    @pytest.mark.asyncio
    @respx.mock
    async def test_respects_max_events(self) -> None:
        respx.post(_QUERY_URL).mock(
            side_effect=[
                _query_response([_event_row(i, f"2026-08-09T12:00:0{i}Z") for i in range(2)]),
                _query_response([_event_row(i, f"2026-08-09T11:00:0{i}Z") for i in range(1)]),
            ]
        )
        client = _client()
        events = await client.fetch_person_events(_DISTINCT_ID, page_size=2, max_events=3)
        await client.close()
        assert len(events) == 3

    @pytest.mark.asyncio
    @respx.mock
    async def test_session_events_are_oldest_first(self) -> None:
        route = respx.post(_QUERY_URL).mock(
            return_value=_query_response([_event_row(1, "2026-08-09T12:00:00Z")])
        )
        client = _client()
        events = await client.fetch_session_events(_SESSION_ID, page_size=5)
        await client.close()

        import json as _json

        query = _json.loads(route.calls[0].request.read())["query"]
        assert "ORDER BY timestamp ASC" in query["query"]
        assert query["name"] == "neura.website_inquiry.session_events"
        assert query["values"]["session_id"] == _SESSION_ID
        assert events[0]["session_id"] == _SESSION_ID

    @pytest.mark.asyncio
    @respx.mock
    async def test_dict_rows_are_tolerated(self) -> None:
        respx.post(_QUERY_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "uuid": "u1",
                            "event": "$pageview",
                            "timestamp": "2026-08-09T12:00:00Z",
                            "url": "https://x/",
                            "pathname": "/",
                            "session_id": _SESSION_ID,
                            "extra": "dropped",
                        }
                    ]
                },
            )
        )
        client = _client()
        events = await client.fetch_person_events(_DISTINCT_ID, page_size=5)
        await client.close()
        assert events[0]["event"] == "$pageview"
        assert "extra" not in events[0]


class TestSessionRecordings:
    @pytest.mark.asyncio
    @respx.mock
    async def test_sends_explicit_date_from(self) -> None:
        """The API default is -3d, which hides older sessions silently."""
        route = respx.get(_RECORDINGS_URL).mock(
            return_value=httpx.Response(200, json={"results": [{"id": _SESSION_ID}]})
        )
        client = _client()
        assert await client.session_recording_exists(_SESSION_ID) is True
        await client.close()

        params = route.calls[0].request.url.params
        assert params["date_from"] == DEFAULT_RECORDING_DATE_FROM == "-90d"
        assert params["session_ids"] == f'["{_SESSION_ID}"]'

    @pytest.mark.asyncio
    @respx.mock
    async def test_empty_results_means_no_recording(self) -> None:
        respx.get(_RECORDINGS_URL).mock(return_value=httpx.Response(200, json={"results": []}))
        client = _client()
        assert await client.session_recording_exists(_SESSION_ID) is False
        await client.close()


class TestErrorHandling:
    @pytest.mark.asyncio
    @respx.mock
    async def test_429_backs_off_then_succeeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        slept: list[float] = []

        async def _fake_sleep(seconds: float) -> None:
            slept.append(seconds)

        monkeypatch.setattr("neura.integrations.posthog.client.asyncio.sleep", _fake_sleep)

        route = respx.post(_QUERY_URL).mock(
            side_effect=[
                httpx.Response(429, headers={"Retry-After": "2"}, json={"detail": "slow down"}),
                _query_response([]),
            ]
        )
        client = _client()
        result = await client.run_hogql("SELECT 1", name="test.query")
        await client.close()

        assert result["results"] == []
        assert route.call_count == 2
        assert slept == [2.0], "backoff must honour Retry-After"

    @pytest.mark.asyncio
    @respx.mock
    async def test_429_raises_after_bounded_retries(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def _fake_sleep(seconds: float) -> None:
            return None

        monkeypatch.setattr("neura.integrations.posthog.client.asyncio.sleep", _fake_sleep)

        route = respx.post(_QUERY_URL).mock(
            return_value=httpx.Response(429, headers={"Retry-After": "1"})
        )
        client = _client()
        with pytest.raises(PostHogRateLimitError) as exc:
            await client.run_hogql("SELECT 1", name="test.query")
        await client.close()

        assert exc.value.retry_after == 1.0
        assert route.call_count == 3, "retries must be bounded, not unlimited"

    @pytest.mark.asyncio
    @respx.mock
    async def test_long_retry_after_is_not_slept_through(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A multi-minute Retry-After raises instead of blocking the worker."""
        slept: list[float] = []

        async def _fake_sleep(seconds: float) -> None:
            slept.append(seconds)

        monkeypatch.setattr("neura.integrations.posthog.client.asyncio.sleep", _fake_sleep)

        respx.post(_QUERY_URL).mock(
            return_value=httpx.Response(429, headers={"Retry-After": "600"})
        )
        client = _client()
        with pytest.raises(PostHogRateLimitError):
            await client.run_hogql("SELECT 1", name="test.query")
        await client.close()
        assert slept == []

    @pytest.mark.asyncio
    @respx.mock
    async def test_401_raises_auth_error(self) -> None:
        respx.post(_QUERY_URL).mock(return_value=httpx.Response(401, json={"detail": "nope"}))
        client = _client()
        with pytest.raises(PostHogAuthError):
            await client.run_hogql("SELECT 1", name="test.query")
        await client.close()

    @pytest.mark.asyncio
    @respx.mock
    async def test_400_raises_posthog_error_with_status(self) -> None:
        respx.post(_QUERY_URL).mock(
            return_value=httpx.Response(400, json={"detail": "OFFSET is not allowed"})
        )
        client = _client()
        with pytest.raises(PostHogError) as exc:
            await client.run_hogql("SELECT 1", name="test.query")
        await client.close()
        assert exc.value.status_code == 400

    def test_requires_api_key_and_project(self) -> None:
        with pytest.raises(ValueError):
            PostHogClient("", project_id=_PROJECT)
        with pytest.raises(ValueError):
            PostHogClient("key", project_id="")
