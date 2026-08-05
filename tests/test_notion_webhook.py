"""Tests for the Notion webhook route (project 028 phase 2).

The route trusts the Hookdeck gateway signature (Notion's own
``X-Notion-Signature`` is verified at the Hookdeck edge, not in-app), so
these tests exercise the route through ``HMACMiddleware`` with
gateway-signed and unsigned requests.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import neura.config as config_module
import neura.server.app as server_app
from neura.config import Settings
from neura.server.middleware import HMACMiddleware

HOOKDECK_SECRET = "hookdeck-test-secret"


def _hookdeck_sign(body: bytes, secret: str = HOOKDECK_SECRET) -> str:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "GITHUB_WEBHOOK_SECRET": "github-test-secret",
        "HOOKDECK_SIGNATURE_SECRET": HOOKDECK_SECRET,
        "NOTION_TOKEN": "ntn_test_token",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture()
def ingest_tasks(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Capture scheduled Notion ingest tasks instead of hitting the network."""
    captured: list[dict[str, Any]] = []

    async def _capture(**kwargs: Any) -> None:
        captured.append(kwargs)

    monkeypatch.setattr(server_app, "_ingest_notion_page", _capture)
    return captured


def _make_client(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
    *,
    with_repo: bool = True,
) -> TestClient:
    monkeypatch.setattr(config_module, "get_settings", lambda: settings)
    test_app = FastAPI()
    test_app.add_middleware(
        HMACMiddleware,
        secret=None,
        hookdeck_secret=settings.HOOKDECK_SIGNATURE_SECRET,
    )
    test_app.include_router(server_app.router)
    if with_repo:
        test_app.state.ctx = SimpleNamespace(ingest_event_repo=SimpleNamespace())
    return TestClient(test_app)


def _post(client: TestClient, payload: dict, *, signed: bool = True, **header_overrides: str):
    body = json.dumps(payload).encode()
    headers = {"content-type": "application/json"}
    if signed:
        headers["x-hookdeck-signature"] = _hookdeck_sign(body)
    headers.update(header_overrides)
    return client.post("/webhook/notion", content=body, headers=headers)


def _event_payload(event_type: str = "page.content_updated", **overrides: Any) -> dict:
    payload = {
        "id": "evt-123",
        "type": event_type,
        "workspace_id": "ws-1",
        "entity": {"id": "page-abc", "type": "page"},
        "attempt_number": 1,
    }
    payload.update(overrides)
    return payload


class TestNotionWebhookTrust:
    def test_unsigned_request_is_rejected_when_gateway_configured(
        self, monkeypatch: pytest.MonkeyPatch, ingest_tasks: list
    ) -> None:
        client = _make_client(monkeypatch, _settings())
        resp = _post(client, _event_payload(), signed=False)
        assert resp.status_code == 401
        assert not ingest_tasks

    def test_invalid_gateway_signature_is_rejected(
        self, monkeypatch: pytest.MonkeyPatch, ingest_tasks: list
    ) -> None:
        client = _make_client(monkeypatch, _settings())
        resp = _post(client, _event_payload(), signed=False, **{"x-hookdeck-signature": "bogus"})
        assert resp.status_code == 401
        assert not ingest_tasks

    def test_unsigned_request_allowed_in_dev_mode(
        self, monkeypatch: pytest.MonkeyPatch, ingest_tasks: list
    ) -> None:
        """Empty HOOKDECK_SIGNATURE_SECRET (dev) leaves the route open."""
        client = _make_client(monkeypatch, _settings(HOOKDECK_SIGNATURE_SECRET=""))
        resp = _post(client, _event_payload(), signed=False)
        assert resp.status_code == 200
        assert resp.json()["status"] == "accepted"
        assert len(ingest_tasks) == 1


class TestNotionWebhookHandshake:
    def test_verification_token_is_acknowledged_and_never_logged(
        self,
        monkeypatch: pytest.MonkeyPatch,
        ingest_tasks: list,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        client = _make_client(monkeypatch, _settings())
        token = "secret_testVerificationToken0000000"
        with caplog.at_level("DEBUG"):
            resp = _post(client, {"verification_token": token})
        assert resp.status_code == 200
        assert resp.json() == {"status": "verification_pending"}
        assert token not in caplog.text
        assert not ingest_tasks


class TestNotionWebhookEvents:
    def test_content_updated_schedules_page_ingest(
        self, monkeypatch: pytest.MonkeyPatch, ingest_tasks: list
    ) -> None:
        client = _make_client(monkeypatch, _settings())
        resp = _post(client, _event_payload("page.content_updated"))
        assert resp.status_code == 200
        assert resp.json() == {"status": "accepted", "event_type": "page.content_updated"}
        assert len(ingest_tasks) == 1
        task = ingest_tasks[0]
        assert task["page_id"] == "page-abc"
        assert task["workspace_id"] == "ws-1"
        assert task["notion_token"] == "ntn_test_token"
        assert task["provenance"]["trigger"] == "notion_webhook"
        assert task["provenance"]["webhook_event_type"] == "page.content_updated"
        assert task["provenance"]["webhook_event_id"] == "evt-123"

    def test_properties_updated_schedules_page_ingest(
        self, monkeypatch: pytest.MonkeyPatch, ingest_tasks: list
    ) -> None:
        client = _make_client(monkeypatch, _settings())
        resp = _post(client, _event_payload("page.properties_updated"))
        assert resp.status_code == 200
        assert resp.json()["status"] == "accepted"
        assert len(ingest_tasks) == 1

    def test_unsubscribed_event_type_is_ignored(
        self, monkeypatch: pytest.MonkeyPatch, ingest_tasks: list
    ) -> None:
        client = _make_client(monkeypatch, _settings())
        resp = _post(client, _event_payload("page.created"))
        assert resp.status_code == 200
        assert resp.json() == {"status": "ignored", "event_type": "page.created"}
        assert not ingest_tasks

    def test_missing_entity_id_is_ignored(
        self, monkeypatch: pytest.MonkeyPatch, ingest_tasks: list
    ) -> None:
        client = _make_client(monkeypatch, _settings())
        resp = _post(client, _event_payload(entity={}))
        assert resp.status_code == 200
        assert resp.json()["status"] == "ignored"
        assert not ingest_tasks

    def test_missing_notion_token_skips(
        self, monkeypatch: pytest.MonkeyPatch, ingest_tasks: list
    ) -> None:
        client = _make_client(monkeypatch, _settings(NOTION_TOKEN=""))
        resp = _post(client, _event_payload())
        assert resp.status_code == 200
        assert resp.json()["status"] == "skipped"
        assert not ingest_tasks

    def test_missing_ingest_repository_skips(
        self, monkeypatch: pytest.MonkeyPatch, ingest_tasks: list
    ) -> None:
        client = _make_client(monkeypatch, _settings(), with_repo=False)
        resp = _post(client, _event_payload())
        assert resp.status_code == 200
        assert resp.json()["status"] == "skipped"
        assert not ingest_tasks


class TestIngestNotionPage:
    async def test_fetches_page_and_enqueues(self, monkeypatch: pytest.MonkeyPatch) -> None:
        created: dict[str, Any] = {}

        class FakeClient:
            def __init__(self, **kwargs: Any) -> None:
                created["client_kwargs"] = kwargs
                self.closed = False
                created["client"] = self

            async def aclose(self) -> None:
                self.closed = True

        class FakeRunner:
            def __init__(self, client: Any, repository: Any) -> None:
                created["runner_args"] = (client, repository)

            async def run_once(self, *, tenant_id: str, provenance_extra: dict) -> Any:
                created["run_once"] = {
                    "tenant_id": tenant_id,
                    "provenance_extra": provenance_extra,
                }
                return SimpleNamespace(pages_seen=1, pages_enqueued=1)

        import neura.notion.ingestion as ingestion_module

        monkeypatch.setattr(ingestion_module, "ScopedNotionPageClient", FakeClient)
        monkeypatch.setattr(ingestion_module, "NotionIngestionRunner", FakeRunner)

        repo = SimpleNamespace()
        await server_app._ingest_notion_page(
            notion_token="ntn_tok",
            repository=repo,
            page_id="page-abc",
            workspace_id="ws-1",
            tenant_id="platform",
            provenance={"trigger": "notion_webhook"},
        )

        assert created["client_kwargs"] == {
            "notion_token": "ntn_tok",
            "workspace_id": "ws-1",
            "page_ids": ["page-abc"],
        }
        assert created["runner_args"] == (created["client"], repo)
        assert created["run_once"] == {
            "tenant_id": "platform",
            "provenance_extra": {"trigger": "notion_webhook"},
        }
        assert created["client"].closed is True

    async def test_fetch_failure_is_swallowed_and_client_closed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        closed: list[bool] = []

        class FakeClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            async def aclose(self) -> None:
                closed.append(True)

        class FakeRunner:
            def __init__(self, client: Any, repository: Any) -> None:
                pass

            async def run_once(self, **kwargs: Any) -> Any:
                raise RuntimeError("notion api down")

        import neura.notion.ingestion as ingestion_module

        monkeypatch.setattr(ingestion_module, "ScopedNotionPageClient", FakeClient)
        monkeypatch.setattr(ingestion_module, "NotionIngestionRunner", FakeRunner)

        await server_app._ingest_notion_page(
            notion_token="ntn_tok",
            repository=SimpleNamespace(),
            page_id="page-abc",
            workspace_id="ws-1",
            tenant_id="platform",
            provenance={},
        )
        assert closed == [True]
