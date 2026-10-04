"""Tests for the Vercel AI Gateway client helpers (neura.llm.gateway)."""

from __future__ import annotations

import httpx
import openai
import pytest

from neura.config import get_settings
from neura.llm import gateway
from neura.llm.gateway import AI_GATEWAY_BASE_URL, error_detail, gateway_client, request_options


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "vck-from-settings")
    monkeypatch.delenv("AI_GATEWAY_ZERO_DATA_RETENTION", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_client_targets_gateway_with_settings_key() -> None:
    client = gateway_client()

    assert str(client.base_url).rstrip("/") == AI_GATEWAY_BASE_URL
    assert AI_GATEWAY_BASE_URL == "https://ai-gateway.vercel.sh/v1"
    assert client.api_key == "vck-from-settings"


def test_client_explicit_key_wins_and_empty_key_gets_placeholder() -> None:
    assert gateway_client("vck-explicit").api_key == "vck-explicit"
    assert gateway_client("").api_key == "missing-ai-gateway-api-key"


def test_request_options_default_is_empty() -> None:
    assert request_options() == {}


def test_request_options_reasoning_and_stream_usage() -> None:
    assert request_options(reasoning_effort="high", stream=True) == {
        "reasoning_effort": "high",
        "stream_options": {"include_usage": True},
    }


def test_request_options_zero_data_retention_from_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_GATEWAY_ZERO_DATA_RETENTION", "true")
    get_settings.cache_clear()

    assert request_options() == {
        "extra_body": {"providerOptions": {"gateway": {"zeroDataRetention": True}}}
    }
    # An explicit argument overrides the setting.
    assert request_options(zero_data_retention=False) == {}


def _status_error(status: int, body: object) -> openai.APIStatusError:
    request = httpx.Request("POST", f"{AI_GATEWAY_BASE_URL}/chat/completions")
    response = httpx.Response(status, json=body, request=request)
    return gateway_client()._make_status_error_from_response(response)


def test_error_detail_reads_openai_shaped_gateway_error() -> None:
    # Observed live (2026-10-04) for an unknown model id.
    exc = _status_error(
        404,
        {
            "error": {
                "message": "Model 'openai/does-not-exist' not found",
                "type": "model_not_found",
                "param": {"modelId": "openai/does-not-exist"},
            }
        },
    )

    detail = error_detail(exc)

    assert isinstance(exc, openai.NotFoundError)
    assert detail == gateway.GatewayErrorDetail(
        status=404,
        type="model_not_found",
        code="",
        message="Model 'openai/does-not-exist' not found",
    )


def test_error_detail_reads_flat_routing_error() -> None:
    exc = _status_error(
        400,
        {
            "error": "No ZDR (Zero Data Retention) providers available for model: x",
            "type": "no_providers_available",
            "statusCode": 400,
        },
    )

    detail = error_detail(exc)

    assert detail.status == 400
    assert detail.type == "no_providers_available"
    assert detail.message.startswith("No ZDR")


def test_error_detail_without_response_uses_exception_message() -> None:
    request = httpx.Request("POST", f"{AI_GATEWAY_BASE_URL}/chat/completions")
    exc = openai.APIConnectionError(request=request)

    detail = error_detail(exc)

    assert detail.status is None
    assert detail.type == ""
    assert detail.message
