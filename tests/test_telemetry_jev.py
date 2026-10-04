from __future__ import annotations

import json

import httpx
import pytest
import respx

from neura.telemetry.jev import EVALUATE_URL, JevClient, JevError, QuestionSet, clip_state

QS = QuestionSet("t", 1, {"vague": {"type": "boolean", "instructions": "Is it vague?"}})


def _ok(provider: str = "typesafe-ai") -> dict:
    return {
        "answers": {"vague": {"type": "boolean", "probability": 0.9}},
        "usage": {"inputTokens": 12},
        "providerMetadata": {"gateway": {"routing": {"finalProvider": provider}}},
    }


@respx.mock
async def test_evaluate_requests_zdr_and_parses_answers():
    route = respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=_ok()))
    c = JevClient("k")
    r = await c.evaluate("fix it", QS)
    assert r.probability("vague") == 0.9 and r.input_tokens == 12 and c.tokens_used == 12
    body = route.calls[0].request.read()
    assert b'"zeroDataRetention": true' in body or b'"zeroDataRetention":true' in body
    assert QS.key == "t.v1"


@respx.mock
async def test_rejects_non_zdr_provider():
    respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=_ok("digitalocean")))
    with pytest.raises(JevError, match="non-ZDR"):
        await JevClient("k").evaluate("x", QS)


@respx.mock
async def test_retries_transient_then_succeeds(monkeypatch):
    monkeypatch.setattr("neura.telemetry.jev.asyncio.sleep", _no_sleep)
    respx.post(EVALUATE_URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json=_ok())]
    )
    assert (await JevClient("k").evaluate("x", QS)).probability("vague") == 0.9


@respx.mock
async def test_client_error_is_not_retried():
    route = respx.post(EVALUATE_URL).mock(return_value=httpx.Response(400, json={"error": {}}))
    with pytest.raises(JevError):
        await JevClient("k").evaluate("x", QS)
    assert route.call_count == 1


def test_clip_state_keeps_head_and_tail():
    s = "A" * 50 + "B" * 50
    out = clip_state(s, limit=60)
    assert out.startswith("A") and out.endswith("B") and "omitted" in out


def test_requires_key():
    with pytest.raises(ValueError):
        JevClient("")


async def _no_sleep(_s: float) -> None:
    return None


# ---------------------------------------------------------------- errors never echo the state

SECRET = "TOP-SECRET-PROMPT refactor payments.py using key sk-live-123"


def _echo_400(request: httpx.Request) -> httpx.Response:
    """A validation error whose body echoes the submitted state (as real gateways do)."""
    state = json.loads(request.content)["state"]
    return httpx.Response(
        400,
        json={"error": {"type": "invalid_request_error", "message": f"bad state: {state}"}},
        headers={"x-request-id": "req_abc123"},
    )


@respx.mock
async def test_client_error_never_carries_the_response_body():
    respx.post(EVALUATE_URL).mock(side_effect=_echo_400)
    with pytest.raises(JevError) as ei:
        await JevClient("k").evaluate(SECRET, QS)
    exc = ei.value
    for text in (str(exc), repr(exc)):
        assert "TOP-SECRET" not in text and "sk-live" not in text
    assert getattr(exc, "status", None) == 400
    assert getattr(exc, "error_type", None) == "invalid_request_error"
    assert getattr(exc, "request_id", None) == "req_abc123"
    assert "status=400" in str(exc) and "req_abc123" in str(exc)
    assert exc.__cause__ is None


@respx.mock
async def test_unknown_error_type_is_not_copied():
    respx.post(EVALUATE_URL).mock(
        return_value=httpx.Response(422, json={"error": {"type": SECRET, "code": SECRET}})
    )
    with pytest.raises(JevError) as ei:
        await JevClient("k").evaluate("x", QS)
    assert getattr(ei.value, "error_type", None) == "other"
    assert "TOP-SECRET" not in str(ei.value)


@respx.mock
async def test_exhausted_transient_retries_carry_only_status(monkeypatch):
    monkeypatch.setattr("neura.telemetry.jev.asyncio.sleep", _no_sleep)
    respx.post(EVALUATE_URL).mock(return_value=httpx.Response(503, text=f"oops {SECRET}"))
    with pytest.raises(JevError) as ei:
        await JevClient("k", max_attempts=2).evaluate(SECRET, QS)
    assert "TOP-SECRET" not in str(ei.value) and getattr(ei.value, "status", None) == 503


def test_safe_error_reduces_foreign_exceptions_to_their_class():
    from neura.telemetry.jev import safe_error

    assert safe_error(ValueError(SECRET)) == "ValueError"
    assert safe_error(JevError("jev request rejected", status=400)) == (
        "jev request rejected status=400"
    )


# ---------------------------------------------------------------- request id, usage, cost


@respx.mock
async def test_parses_request_id_output_tokens_and_gateway_cost():
    """The shape the gateway returned in the 2026-10-04 live smoke (repo attribution)."""
    body = _ok()
    body["usage"] = {"inputTokens": 585, "outputTokens": 125}
    body["providerMetadata"]["gateway"]["cost"] = "0.00002457"
    respx.post(EVALUATE_URL).mock(
        return_value=httpx.Response(
            200, json=body, headers={"x-vercel-id": "pdx1::cle1::2zmpc-1791149853273-cdb7"}
        )
    )
    r = await JevClient("k").evaluate("x", QS)
    assert (r.input_tokens, r.output_tokens) == (585, 125)
    assert r.cost_usd == pytest.approx(0.00002457)
    assert r.request_id == "pdx1::cle1::2zmpc-1791149853273-cdb7"


@respx.mock
async def test_missing_or_malformed_cost_is_none():
    body = _ok()
    body["providerMetadata"]["gateway"]["cost"] = "free"
    respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=body))
    r = await JevClient("k").evaluate("x", QS)
    assert r.cost_usd is None and r.request_id is None and r.output_tokens == 0
