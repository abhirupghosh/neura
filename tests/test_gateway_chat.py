"""Gateway chat client for session digests (``neura.telemetry.gateway_chat``)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
import respx

from neura.telemetry import gateway_chat
from neura.telemetry.gateway_chat import (
    CAUSE_EXHAUSTED,
    CAUSE_LOST,
    CAUSE_REJECTED,
    CAUSE_UNUSABLE,
    CHAT_URL,
    DEFAULT_ATTEMPTS,
    DEFAULT_TIMEOUT,
    UNAVAILABLE_ERROR_TYPES,
    GatewayChatClient,
    GatewayChatError,
    backoff,
    digest_client_from_settings,
    worst_call_seconds,
)
from neura.telemetry.jev import ALLOWED_ERROR_TYPES, safe_error

SECRET_PROMPT = "transcript text that must never be echoed"


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _skip(_seconds: float) -> None:
        return None

    monkeypatch.setattr(gateway_chat.asyncio, "sleep", _skip)


def ok(content: object = '{"title": "x"}', **extra: object) -> httpx.Response:
    body = {
        "model": "moonshotai/kimi-k3",
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 1200, "completion_tokens": 300},
        **extra,
    }
    return httpx.Response(200, json=body, headers={"x-request-id": "req_1"})


async def call(client: GatewayChatClient) -> object:
    return await client.complete_json(
        system="sys",
        user=SECRET_PROMPT,
        schema={"type": "object"},
        schema_name="d",
        max_output_tokens=500,
    )


@respx.mock
async def test_request_asks_for_zero_retention_and_json() -> None:
    route = respx.post(CHAT_URL).mock(return_value=ok())
    client = GatewayChatClient("key", model="moonshotai/kimi-k3")
    result = await call(client)
    body = json.loads(route.calls[0].request.content)
    assert body["providerOptions"] == {"gateway": {"zeroDataRetention": True}}
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is False
    assert body["max_tokens"] == 500 and body["stream"] is False
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert route.calls[0].request.headers["authorization"] == "Bearer key"
    assert result.content == '{"title": "x"}'
    assert (result.input_tokens, result.output_tokens) == (1200, 300)
    assert result.model == "moonshotai/kimi-k3"


@respx.mock
async def test_content_parts_are_joined() -> None:
    respx.post(CHAT_URL).mock(return_value=ok([{"type": "text", "text": "{"}, {"text": "}"}]))
    result = await call(GatewayChatClient("key", model="m"))
    assert result.content == "{}"


@respx.mock
async def test_transient_errors_are_retried() -> None:
    route = respx.post(CHAT_URL).mock(
        side_effect=[httpx.Response(503), httpx.ConnectError("boom"), ok()]
    )
    result = await call(GatewayChatClient("key", model="m", max_attempts=3))
    assert route.call_count == 3 and result.input_tokens == 1200


@respx.mock
async def test_only_attempts_that_may_have_been_processed_are_counted_as_billed() -> None:
    route = respx.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(502),
            httpx.Response(429),
            httpx.ConnectError("boom"),
            httpx.Response(500),
            ok(),
        ]
    )
    result = await call(GatewayChatClient("key", model="m", max_attempts=5))
    # The two 5xx may have been processed; a 429 and an unsent request were not.
    assert route.call_count == 5 and result.maybe_billed_attempts == 2


@respx.mock
@pytest.mark.parametrize("exc", [httpx.ReadTimeout("slow"), httpx.RemoteProtocolError("drop")])
async def test_a_failure_after_the_request_was_sent_is_not_retried(exc: Exception) -> None:
    route = respx.post(CHAT_URL).mock(side_effect=[exc, ok()])
    with pytest.raises(GatewayChatError) as err:
        await call(GatewayChatClient("key", model="m", max_attempts=3))
    assert route.call_count == 1
    assert err.value.maybe_billed_attempts == 1
    # Lost after sending: the caller decides from its other calls whose it is.
    assert err.value.gateway_unavailable is False and err.value.cause == CAUSE_LOST
    assert safe_error(err.value) == f"chat transport {type(exc).__name__}"


@respx.mock
async def test_exhausted_retries_say_so_without_blaming_the_gateway() -> None:
    """One prompt can draw a 5xx every time: running out of retries alone says
    nothing about the gateway (the caller compares it with its other calls)."""
    respx.post(CHAT_URL).mock(return_value=httpx.Response(503))
    with pytest.raises(GatewayChatError) as err:
        await call(GatewayChatClient("key", model="m", max_attempts=3))
    assert err.value.gateway_unavailable is False and err.value.transient is True
    assert err.value.cause == CAUSE_EXHAUSTED and err.value.status == 503
    assert err.value.maybe_billed_attempts == 3 and err.value.attempts == 3


@respx.mock
async def test_an_attempt_past_its_wall_clock_cap_is_lost_not_retried() -> None:
    """A response that keeps dripping bytes never trips httpx's read timeout;
    the per-attempt cap ends it, and it may have been billed."""
    hang = asyncio.Event()
    started: list[int] = []

    async def slow(_request: httpx.Request) -> httpx.Response:
        started.append(1)
        await hang.wait()
        raise AssertionError("unreachable")

    respx.post(CHAT_URL).mock(side_effect=slow)
    with pytest.raises(GatewayChatError) as err:
        await call(GatewayChatClient("key", model="m", timeout=0.05))
    assert len(started) == 1
    assert err.value.cause == CAUSE_LOST and err.value.maybe_billed_attempts == 1


def test_the_client_bounds_connect_and_pool_waits_separately() -> None:
    client = GatewayChatClient("key", model="m")
    timeout = client._client.timeout
    assert timeout.read == DEFAULT_TIMEOUT
    assert timeout.connect is not None and timeout.connect <= 10
    assert timeout.pool is not None and timeout.pool <= 10


def test_worst_call_bound() -> None:
    assert worst_call_seconds() == DEFAULT_TIMEOUT * (DEFAULT_ATTEMPTS + 1) + sum(
        backoff(i) for i in range(DEFAULT_ATTEMPTS - 1)
    )


@respx.mock
async def test_the_schemaless_retry_gets_only_the_attempts_left() -> None:
    """Two slow 5xx then a schema rejection: one more attempt, not a fresh round."""
    route = respx.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(503),
            httpx.Response(400),
            httpx.Response(503),
            ok(),
        ]
    )
    with pytest.raises(GatewayChatError) as err:
        await call(GatewayChatClient("key", model="m", max_attempts=3))
    assert route.call_count == 4
    assert err.value.cause == CAUSE_EXHAUSTED
    # The 5xx of both rounds may have been billed.
    assert err.value.maybe_billed_attempts == 3


@respx.mock
async def test_an_early_schema_rejection_leaves_the_rest_of_the_round() -> None:
    route = respx.post(CHAT_URL).mock(side_effect=[httpx.Response(400), httpx.Response(503), ok()])
    result = await call(GatewayChatClient("key", model="m", max_attempts=3))
    assert route.call_count == 3 and result.maybe_billed_attempts == 1


@respx.mock
@pytest.mark.parametrize(
    ("responses", "unavailable"),
    [
        ([httpx.Response(401)], True),
        ([httpx.Response(402)], True),
        ([httpx.Response(403)], True),
        ([httpx.Response(404)], True),
        ([httpx.Response(400, json={"error": {"type": "model_not_found"}})] * 2, True),
        ([httpx.Response(400, json={"error": {"type": "invalid_request_error"}})] * 2, False),
        ([httpx.Response(400, json={"error": {"code": "context_length_exceeded"}})] * 2, False),
    ],
)
async def test_key_and_model_rejections_mark_the_gateway_unavailable(
    responses: list[httpx.Response], unavailable: bool
) -> None:
    respx.post(CHAT_URL).mock(side_effect=responses)
    with pytest.raises(GatewayChatError) as err:
        await call(GatewayChatClient("key", model="m"))
    assert err.value.gateway_unavailable is unavailable
    assert err.value.cause == CAUSE_REJECTED
    assert err.value.maybe_billed_attempts == 0


def test_outage_error_types_survive_the_jev_allowlist() -> None:
    """Anything not allowlisted reaches gateway_chat as ``"other"``: an outage
    type missing from jev's list would silently never match."""
    assert UNAVAILABLE_ERROR_TYPES <= ALLOWED_ERROR_TYPES


def test_error_fields_are_set_at_construction() -> None:
    err = GatewayChatError(
        "chat answer has no text",
        status=200,
        cause=CAUSE_UNUSABLE,
        input_tokens=10,
        output_tokens=2,
        maybe_billed_attempts=1,
    )
    assert (err.input_tokens, err.output_tokens, err.maybe_billed_attempts) == (10, 2, 1)
    assert err.gateway_unavailable is False and err.cause == CAUSE_UNUSABLE
    assert safe_error(err) == "chat answer has no text status=200"
    bare = GatewayChatError("x")
    assert (bare.input_tokens, bare.maybe_billed_attempts, bare.cause) == (0, 0, "")


@respx.mock
async def test_billed_attempts_carry_across_the_schemaless_retry() -> None:
    respx.post(CHAT_URL).mock(side_effect=[httpx.Response(500), httpx.Response(400), ok()])
    result = await call(GatewayChatClient("key", model="m", max_attempts=3))
    assert result.maybe_billed_attempts == 1


@respx.mock
async def test_an_unreadable_success_counts_as_possibly_billed() -> None:
    respx.post(CHAT_URL).mock(return_value=httpx.Response(200, text="nope"))
    with pytest.raises(GatewayChatError) as err:
        await call(GatewayChatClient("key", model="m"))
    assert err.value.maybe_billed_attempts == 1 and err.value.gateway_unavailable is False


@respx.mock
async def test_retries_run_out_with_a_safe_message() -> None:
    respx.post(CHAT_URL).mock(return_value=httpx.Response(429, json={"error": SECRET_PROMPT}))
    with pytest.raises(GatewayChatError) as exc:
        await call(GatewayChatClient("key", model="m", max_attempts=2))
    assert SECRET_PROMPT not in safe_error(exc.value)
    assert exc.value.transient is True


@respx.mock
async def test_a_rejected_schema_is_retried_once_without_it() -> None:
    route = respx.post(CHAT_URL).mock(side_effect=[httpx.Response(400), ok()])
    result = await call(GatewayChatClient("key", model="m"))
    first, second = (json.loads(c.request.content) for c in route.calls)
    assert "response_format" in first and "response_format" not in second
    assert second["providerOptions"] == {"gateway": {"zeroDataRetention": True}}
    assert result.input_tokens == 1200


@respx.mock
async def test_auth_failures_are_not_retried_without_the_schema() -> None:
    route = respx.post(CHAT_URL).mock(return_value=httpx.Response(401))
    with pytest.raises(GatewayChatError):
        await call(GatewayChatClient("key", model="m"))
    assert route.call_count == 1


@respx.mock
async def test_rejected_request_never_echoes_the_body() -> None:
    respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            400,
            json={"error": {"type": "invalid_request_error", "message": SECRET_PROMPT}},
            headers={"x-request-id": "req_9"},
        )
    )
    with pytest.raises(GatewayChatError) as exc:
        await call(GatewayChatClient("key", model="m"))
    assert safe_error(exc.value) == (
        "chat request rejected status=400 type=invalid_request_error request_id=req_9"
    )


@respx.mock
async def test_cut_off_answer_reports_its_usage() -> None:
    body = ok().json()
    body["choices"][0]["finish_reason"] = "length"
    respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=body))
    with pytest.raises(GatewayChatError) as exc:
        await call(GatewayChatClient("key", model="m"))
    assert "cut off" in str(exc.value)
    assert (exc.value.input_tokens, exc.value.output_tokens) == (1200, 300)


@respx.mock
async def test_empty_or_malformed_answers_raise() -> None:
    respx.post(CHAT_URL).mock(side_effect=[ok(None), httpx.Response(200, text="nope")])
    client = GatewayChatClient("key", model="m")
    with pytest.raises(GatewayChatError, match="no text"):
        await call(client)
    with pytest.raises(GatewayChatError, match="not JSON"):
        await call(client)


def test_client_needs_a_key_and_a_model() -> None:
    with pytest.raises(ValueError):
        GatewayChatClient("", model="m")
    with pytest.raises(ValueError):
        GatewayChatClient("k", model="")


async def test_settings_gate_the_digest_client() -> None:
    def settings(**kw: object) -> SimpleNamespace:
        base = {
            "TELEMETRY_DIGESTS_ENABLED": True,
            "AI_GATEWAY_API_KEY": "k",
            "TELEMETRY_DIGEST_MODEL": "m",
        }
        return SimpleNamespace(**{**base, **kw})

    assert digest_client_from_settings(settings(TELEMETRY_DIGESTS_ENABLED=False)) is None
    assert digest_client_from_settings(settings(AI_GATEWAY_API_KEY="")) is None
    assert digest_client_from_settings(settings(TELEMETRY_DIGEST_MODEL="")) is None
    client = digest_client_from_settings(settings())
    assert client is not None and client.model == "m"
    await client.aclose()


@respx.mock
@pytest.mark.parametrize(
    "usage",
    [None, {}, {"prompt_tokens": None}, {"prompt_tokens": "lots"}, {"prompt_tokens": 0}],
)
async def test_an_answer_without_usage_counts_as_maybe_billed(usage: object) -> None:
    """Answered means billed: an answer that reports no usage is not free."""
    body = ok().json()
    if usage is None:
        del body["usage"]
    else:
        body["usage"] = usage
    respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=body))
    result = await call(GatewayChatClient("key", model="m"))
    assert (result.input_tokens, result.maybe_billed_attempts) == (0, 1)


@respx.mock
async def test_an_unusable_answer_without_usage_counts_as_maybe_billed() -> None:
    body = ok().json()
    del body["usage"]
    body["choices"][0]["finish_reason"] = "length"
    respx.post(CHAT_URL).mock(side_effect=[httpx.Response(503), httpx.Response(200, json=body)])
    with pytest.raises(GatewayChatError) as exc:
        await call(GatewayChatClient("key", model="m"))
    # The 5xx before it, and the answer itself.
    assert exc.value.maybe_billed_attempts == 2


@respx.mock
async def test_input_and_output_token_names_are_read_too() -> None:
    body = ok().json()
    body["usage"] = {"input_tokens": 900, "output_tokens": 120}
    respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=body))
    result = await call(GatewayChatClient("key", model="m"))
    assert (result.input_tokens, result.output_tokens) == (900, 120)
    assert result.maybe_billed_attempts == 0
