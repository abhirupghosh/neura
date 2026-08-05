"""Tests for ``scripts/hookdeck_gateway.py`` (project 028 phase 2).

The script is stdlib-only and talks to the Hookdeck REST API and Railway
GraphQL through a single ``_request`` helper, so the tests monkeypatch that
one function with a router that replays canned responses and records every
call — no network, no live accounts.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gateway(monkeypatch: pytest.MonkeyPatch) -> Any:
    mod = _load_module("hookdeck_gateway_under_test", _SCRIPTS_DIR / "hookdeck_gateway.py")
    monkeypatch.setenv("HOOKDECK_API_KEY", "hd_test_key")
    monkeypatch.delenv("HOOKDECK_SOURCE_NAME", raising=False)
    monkeypatch.delenv("NOTION_WEBHOOK_SECRET", raising=False)
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)
    return mod


class FakeApi:
    """Routes ``_request`` calls to canned responses and records them."""

    def __init__(self, gateway_mod: Any) -> None:
        self.mod = gateway_mod
        self.calls: list[dict[str, Any]] = []
        # name -> source model
        self.sources: dict[str, dict[str, Any]] = {}
        # (name, source_id) -> connection model
        self.connections: dict[tuple[str, str], dict[str, Any]] = {}
        self.railway_env_name = "neura-pr-42"
        self.preview_vars: dict[str, str] = {}

    def add_source(self, name: str, source_id: str) -> dict[str, Any]:
        model = {
            "id": source_id,
            "name": name,
            "type": "GITHUB" if name == "github" else "WEBHOOK",
            "url": f"https://hkdk.events/{source_id}",
            "config": {"allowed_http_methods": ["POST"]},
        }
        self.sources[name] = model
        return model

    def add_connection(self, name: str, source_id: str, destination_id: str) -> dict[str, Any]:
        model = {
            "id": f"web_{name}",
            "name": name,
            "destination": {"id": destination_id, "name": name},
        }
        self.connections[(name, source_id)] = model
        return model

    def __call__(
        self,
        url: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        payload: dict | None = None,
    ) -> dict:
        self.calls.append({"url": url, "method": method, "payload": payload})
        if url == self.mod.RAILWAY_API:
            return self._railway(payload or {})
        return self._hookdeck(url, method, payload)

    # -- Railway GraphQL ---------------------------------------------------

    def _railway(self, payload: dict) -> dict:
        query = payload.get("query", "")
        if "environments(" in query:
            return {
                "data": {
                    "environments": {
                        "edges": [{"node": {"id": "env-1", "name": self.railway_env_name}}]
                    }
                }
            }
        if "services { edges" in query:
            return {
                "data": {
                    "project": {
                        "services": {
                            "edges": [
                                {"node": {"id": "svc-api", "name": "neura-api"}},
                                {"node": {"id": "svc-worker", "name": "neura-worker"}},
                            ]
                        }
                    }
                }
            }
        if "domains(" in query:
            return {
                "data": {
                    "domains": {"serviceDomains": [{"domain": "neura-api-pr-42.up.railway.app"}]}
                }
            }
        if "variables(" in query:
            return {"data": {"variables": dict(self.preview_vars)}}
        if "variableUpsert" in query:
            name = payload["variables"]["input"]["name"]
            self.preview_vars[name] = payload["variables"]["input"]["value"]
            return {"data": {"variableUpsert": True}}
        if "serviceInstanceRedeploy" in query:
            return {"data": {"serviceInstanceRedeploy": True}}
        raise AssertionError(f"Unrouted Railway query: {query[:120]}")

    # -- Hookdeck REST -----------------------------------------------------

    def _hookdeck(self, url: str, method: str, payload: dict | None) -> dict:
        path = url.removeprefix(self.mod.HOOKDECK_API)
        if path.startswith("/sources?name="):
            name = path.removeprefix("/sources?name=")
            model = self.sources.get(name)
            return {"models": [model] if model else []}
        if path == "/sources" and method == "POST":
            assert payload is not None
            return self.add_source(payload["name"], f"src_{payload['name']}")
        if path.startswith("/sources/") and method == "PUT":
            name = (payload or {}).get("name", "")
            if name in self.sources:
                self.sources[name]["config"] = (payload or {}).get("config", {})
            return self.sources.get(name, {})
        if path.startswith("/connections?"):
            query = dict(part.split("=", 1) for part in path.split("?", 1)[1].split("&"))
            model = self.connections.get((query["name"], query["source_id"]))
            return {"models": [model] if model else []}
        if path == "/connections" and method == "POST":
            assert payload is not None
            return self.add_connection(
                payload["name"], payload["source_id"], f"des_{payload['name']}"
            )
        if path.startswith("/connections/") and method == "DELETE":
            conn_id = path.removeprefix("/connections/")
            self.connections = {
                key: model for key, model in self.connections.items() if model["id"] != conn_id
            }
            return {}
        if path.startswith("/destinations/") and method in ("PUT", "DELETE"):
            return {}
        if path.startswith("/requests"):
            return {"models": []}
        raise AssertionError(f"Unrouted Hookdeck call: {method} {path}")


@pytest.fixture()
def api(gateway: Any, monkeypatch: pytest.MonkeyPatch) -> FakeApi:
    fake = FakeApi(gateway)
    monkeypatch.setattr(gateway, "_request", fake)
    return fake


def _calls(api: FakeApi, method: str, fragment: str) -> list[dict[str, Any]]:
    return [c for c in api.calls if c["method"] == method and fragment in c["url"]]


# -- Registry ---------------------------------------------------------------


def test_registry_integrity(gateway: Any) -> None:
    keys = [p.key for p in gateway.PROVIDERS]
    assert len(keys) == len(set(keys))
    prefixes = [p.preview_prefix for p in gateway.PROVIDERS]
    assert len(prefixes) == len(set(prefixes))
    names = [p.source_name for p in gateway.PROVIDERS]
    assert len(names) == len(set(names))
    for provider in gateway.PROVIDERS:
        assert provider.webhook_path.startswith("/webhook/")
        assert provider.prod_connection_name == f"{provider.key}-prod"


def test_linear_is_frozen_out(gateway: Any) -> None:
    assert all(p.key != "linear" for p in gateway.PROVIDERS)


def test_github_source_name_env_override(gateway: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    github = next(p for p in gateway.PROVIDERS if p.key == "github")
    assert github.source_name == "github"
    monkeypatch.setenv("HOOKDECK_SOURCE_NAME", "github-prod-src")
    assert github.source_name == "github-prod-src"


def test_notion_auth_config_requires_secret(gateway: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    notion = next(p for p in gateway.PROVIDERS if p.key == "notion")
    assert notion.auth_config() is None
    monkeypatch.setenv("NOTION_WEBHOOK_SECRET", "secret_tok")
    auth = notion.auth_config()
    assert auth == {
        "auth_type": "HMAC",
        "auth": {
            "algorithm": "sha256",
            "encoding": "hex",
            "header_key": "X-Notion-Signature",
            "webhook_secret_key": "secret_tok",
        },
    }


# -- provision --------------------------------------------------------------


def test_provision_creates_missing_topology(gateway: Any, api: FakeApi) -> None:
    api.add_source("github", "src_gh")

    gateway.provision()

    created_sources = _calls(api, "POST", "/sources")
    assert [c["payload"]["name"] for c in created_sources] == ["notion"]
    # Sources are created WITHOUT auth so unsigned handshakes get through.
    assert "config" not in created_sources[0]["payload"]

    created_conns = _calls(api, "POST", "/connections")
    by_name = {c["payload"]["name"]: c["payload"] for c in created_conns}
    assert set(by_name) == {"github-prod", "notion-prod"}
    assert (
        by_name["notion-prod"]["destination"]["config"]["url"]
        == "https://api.neura.abhirupghosh.com/webhook/notion"
    )
    assert by_name["notion-prod"]["rules"] == [gateway.PROD_RETRY_RULE]


def test_provision_is_idempotent(gateway: Any, api: FakeApi) -> None:
    api.add_source("github", "src_gh")
    api.add_source("notion", "src_no")
    api.add_connection("github-prod", "src_gh", "des_prod_gh")
    api.add_connection("notion-prod", "src_no", "des_prod_no")

    gateway.provision()

    assert not [c for c in api.calls if c["method"] in ("POST", "PUT") and "hookdeck" in c["url"]]


def test_provision_set_verification_applies_notion_auth(
    gateway: Any, api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.add_source("github", "src_gh")
    api.add_source("notion", "src_no")
    api.add_connection("github-prod", "src_gh", "des_prod_gh")
    api.add_connection("notion-prod", "src_no", "des_prod_no")
    monkeypatch.setenv("NOTION_WEBHOOK_SECRET", "secret_tok")

    gateway.provision(set_verification=True)

    puts = _calls(api, "PUT", "/sources/src_no")
    assert len(puts) == 1
    config = puts[0]["payload"]["config"]
    assert config["auth_type"] == "HMAC"
    assert config["auth"]["webhook_secret_key"] == "secret_tok"
    # Existing config keys are preserved, not clobbered.
    assert config["allowed_http_methods"] == ["POST"]
    # github has no verification config — never touched.
    assert not _calls(api, "PUT", "/sources/src_gh")


def test_provision_set_verification_without_secret_is_noop(gateway: Any, api: FakeApi) -> None:
    api.add_source("github", "src_gh")
    api.add_source("notion", "src_no")
    api.add_connection("github-prod", "src_gh", "des_prod_gh")
    api.add_connection("notion-prod", "src_no", "des_prod_no")

    gateway.provision(set_verification=True)

    assert not [c for c in api.calls if c["method"] == "PUT"]


# -- preview-upsert ---------------------------------------------------------


def _preview_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAILWAY_API_TOKEN", "rw_token")
    monkeypatch.setenv("RAILWAY_PROJECT_ID", "proj-1")


def test_preview_upsert_wires_only_fanout_providers(
    gateway: Any, api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    _preview_env(monkeypatch)
    api.add_source("github", "src_gh")
    api.add_source("notion", "src_no")

    gateway.preview_upsert(42)

    created = _calls(api, "POST", "/connections")
    assert [c["payload"]["name"] for c in created] == ["gh-preview-pr-42"]
    payload = created[0]["payload"]
    assert (
        payload["destination"]["config"]["url"]
        == "https://neura-api-pr-42.up.railway.app/webhook/github"
    )
    filter_rules = [r for r in payload["rules"] if r["type"] == "filter"]
    assert filter_rules == [
        {"type": "filter", "headers": {"x-github-event": {"$in": gateway.PREVIEW_GITHUB_EVENTS}}}
    ]
    assert gateway.PREVIEW_RETRY_RULE in payload["rules"]


def test_preview_upsert_enforces_dry_run_before_wiring(
    gateway: Any, api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    _preview_env(monkeypatch)
    api.add_source("github", "src_gh")

    gateway.preview_upsert(42)

    assert api.preview_vars == {"OUTBOUND_DRY_RUN": "true"}
    upsert_indexes = [
        i for i, c in enumerate(api.calls) if "variableUpsert" in json.dumps(c["payload"] or {})
    ]
    connection_indexes = [
        i
        for i, c in enumerate(api.calls)
        if c["method"] == "POST" and c["url"].endswith("/connections")
    ]
    assert upsert_indexes and connection_indexes
    assert max(upsert_indexes) < min(connection_indexes)


def test_preview_upsert_updates_existing_destination(
    gateway: Any, api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    _preview_env(monkeypatch)
    api.add_source("github", "src_gh")
    api.add_connection("gh-preview-pr-42", "src_gh", "des_preview_42")

    gateway.preview_upsert(42)

    assert not _calls(api, "POST", "/connections")
    puts = _calls(api, "PUT", "/destinations/des_preview_42")
    assert len(puts) == 1
    assert (
        puts[0]["payload"]["config"]["url"]
        == "https://neura-api-pr-42.up.railway.app/webhook/github"
    )


# -- preview-delete ---------------------------------------------------------


def test_preview_delete_sweeps_every_provider(gateway: Any, api: FakeApi) -> None:
    api.add_source("github", "src_gh")
    api.add_source("notion", "src_no")
    api.add_connection("gh-preview-pr-42", "src_gh", "des_gh_42")
    api.add_connection("notion-preview-pr-42", "src_no", "des_no_42")

    gateway.preview_delete(42)

    assert not api.connections
    deleted_destinations = {
        c["url"].rsplit("/", 1)[-1] for c in _calls(api, "DELETE", "/destinations/")
    }
    assert deleted_destinations == {"des_gh_42", "des_no_42"}


def test_preview_delete_handles_missing_connections(gateway: Any, api: FakeApi) -> None:
    api.add_source("github", "src_gh")

    gateway.preview_delete(99)

    assert not [c for c in api.calls if c["method"] == "DELETE"]


# -- main gating ------------------------------------------------------------


def test_main_skips_without_api_key(gateway: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HOOKDECK_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["hookdeck_gateway.py", "provision"])
    calls: list[str] = []
    monkeypatch.setattr(gateway, "_request", lambda *a, **k: calls.append("called"))

    assert gateway.main() == 0
    assert not calls


def test_main_preview_upsert_skips_without_railway(
    gateway: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("RAILWAY_API_TOKEN", raising=False)
    monkeypatch.delenv("RAILWAY_PROJECT_ID", raising=False)
    monkeypatch.setattr(sys, "argv", ["hookdeck_gateway.py", "preview-upsert", "--pr", "42"])
    calls: list[str] = []
    monkeypatch.setattr(gateway, "_request", lambda *a, **k: calls.append("called"))

    assert gateway.main() == 0
    assert not calls
