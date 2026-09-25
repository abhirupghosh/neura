from __future__ import annotations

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
