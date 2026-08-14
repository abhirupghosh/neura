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

    def add_connection(
        self,
        name: str,
        source_id: str,
        destination_id: str,
        *,
        rules: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        model = {
            "id": f"web_{name}",
            "name": name,
            "destination": {"id": destination_id, "name": name},
            "rules": list(rules or []),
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
        if path.startswith("/connections/") and method == "PUT":
            conn_id = path.removeprefix("/connections/")
            for model in self.connections.values():
                if model["id"] == conn_id:
                    model["rules"] = list((payload or {}).get("rules") or [])
                    return model
            return {}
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


def test_prod_github_events_drop_ci_and_push_noise(gateway: Any) -> None:
    assert "push" not in gateway.PROD_GITHUB_EVENTS
    assert "check_run" not in gateway.PROD_GITHUB_EVENTS
    assert "workflow_run" not in gateway.PROD_GITHUB_EVENTS
    assert "check_suite" in gateway.PROD_GITHUB_EVENTS
    assert "installation" in gateway.PROD_GITHUB_EVENTS
    assert "installation_repositories" in gateway.PROD_GITHUB_EVENTS
    assert "push" not in gateway.PREVIEW_GITHUB_EVENTS
    assert "check_suite" not in gateway.PREVIEW_GITHUB_EVENTS


def test_provision_updates_stale_github_prod_filter(gateway: Any, api: FakeApi) -> None:
    api.add_source("github", "src_gh")
    api.add_source("notion", "src_no")
    api.add_connection("github-prod", "src_gh", "des_prod_gh", rules=[gateway.PROD_RETRY_RULE])
    api.add_connection("notion-prod", "src_no", "des_prod_no", rules=[gateway.PROD_RETRY_RULE])

    gateway.provision()

    puts = _calls(api, "PUT", "/connections/web_github-prod")
    assert len(puts) == 1
    assert puts[0]["payload"]["rules"] == gateway._prod_rules(
        next(p for p in gateway.PROVIDERS if p.key == "github")
    )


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
    assert by_name["github-prod"]["rules"] == gateway._prod_rules(
        next(p for p in gateway.PROVIDERS if p.key == "github")
    )


def test_provision_is_idempotent(gateway: Any, api: FakeApi) -> None:
    api.add_source("github", "src_gh")
    api.add_source("notion", "src_no")
    _seed_prod_connections(gateway, api)

    gateway.provision()

    assert not [c for c in api.calls if c["method"] in ("POST", "PUT") and "hookdeck" in c["url"]]


def _seed_prod_connections(gateway: Any, api: FakeApi) -> None:
    github = next(p for p in gateway.PROVIDERS if p.key == "github")
    api.add_connection("github-prod", "src_gh", "des_prod_gh", rules=gateway._prod_rules(github))
    api.add_connection("notion-prod", "src_no", "des_prod_no", rules=[gateway.PROD_RETRY_RULE])


def test_provision_set_verification_applies_notion_auth(
    gateway: Any, api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.add_source("github", "src_gh")
    api.add_source("notion", "src_no")
    _seed_prod_connections(gateway, api)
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
    _seed_prod_connections(gateway, api)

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


# -- Railway provisioning race (CI flake 2026-08-08 / 2026-08-10) ------------

# The exact GraphQL error CI observed both times: serviceDomainCreate issued
# while the preview environment's service instances were still provisioning.
_NOT_READY_ERROR = {
    "message": "ServiceInstance not found",
    "locations": [{"line": 3, "column": 11}],
    "path": ["serviceDomainCreate"],
    "extensions": {"code": "INTERNAL_SERVER_ERROR"},
    "traceId": "283712436156247542",
}


def test_railway_not_ready_raises_dedicated_error(
    gateway: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RAILWAY_API_TOKEN", "rw_token")
    monkeypatch.setattr(gateway, "_request", lambda *a, **k: {"errors": [_NOT_READY_ERROR]})

    with pytest.raises(gateway.RailwayNotReadyError, match="ServiceInstance not found"):
        gateway._railway("mutation { serviceDomainCreate }", {})


def test_railway_unrelated_errors_stay_fatal(gateway: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAILWAY_API_TOKEN", "rw_token")
    monkeypatch.setattr(
        gateway, "_request", lambda *a, **k: {"errors": [{"message": "Not Authorized"}]}
    )

    with pytest.raises(SystemExit, match="Railway GraphQL errors"):
        gateway._railway("query { environments }", {})


def test_railway_mixed_errors_stay_fatal(gateway: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    # One retryable message must not mask a genuine failure riding alongside.
    monkeypatch.setattr(
        gateway,
        "_request",
        lambda *a, **k: {"errors": [_NOT_READY_ERROR, {"message": "Not Authorized"}]},
    )
    monkeypatch.setenv("RAILWAY_API_TOKEN", "rw_token")

    with pytest.raises(SystemExit, match="Railway GraphQL errors"):
        gateway._railway("mutation { serviceDomainCreate }", {})


class ProvisioningFakeApi(FakeApi):
    """FakeApi where the service instance finishes provisioning one tick late.

    domains() has no domain yet, and the first serviceDomainCreate fails the
    way Railway fails it mid-provisioning; the retry succeeds.
    """

    def __init__(self, gateway_mod: Any) -> None:
        super().__init__(gateway_mod)
        self.domain_create_attempts = 0

    def _railway(self, payload: dict) -> dict:
        query = payload.get("query", "")
        if "domains(" in query:
            return {"data": {"domains": {"serviceDomains": []}}}
        if "serviceDomainCreate" in query:
            self.domain_create_attempts += 1
            if self.domain_create_attempts == 1:
                return {"errors": [_NOT_READY_ERROR]}
            return {"data": {"serviceDomainCreate": {"domain": "neura-api-pr-42.up.railway.app"}}}
        return super()._railway(payload)


def test_discover_preview_url_waits_out_service_instance_provisioning(
    gateway: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _preview_env(monkeypatch)
    fake = ProvisioningFakeApi(gateway)
    monkeypatch.setattr(gateway, "_request", fake)

    url, env_id, service_ids = gateway._discover_preview_url(42)

    assert url == "https://neura-api-pr-42.up.railway.app"
    assert env_id == "env-1"
    assert service_ids["neura-api"] == "svc-api"
    # First attempt hit the provisioning window and was retried, not fatal.
    assert fake.domain_create_attempts == 2


def test_railway_malformed_error_shapes_stay_fatal(
    gateway: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Railway owns the error shape; anything not list-of-dicts must exit
    # cleanly (pre-fix behavior), never raise AttributeError.
    monkeypatch.setenv("RAILWAY_API_TOKEN", "rw_token")
    for malformed in (["boom"], [None], "boom", {"message": "boom"}, [_NOT_READY_ERROR, "boom"]):
        monkeypatch.setattr(gateway, "_request", lambda *a, _m=malformed, **k: {"errors": _m})
        with pytest.raises(SystemExit, match="Railway GraphQL errors"):
            gateway._railway("query { environments }", {})


def test_not_ready_error_carries_full_payload(
    gateway: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RAILWAY_API_TOKEN", "rw_token")
    monkeypatch.setattr(gateway, "_request", lambda *a, **k: {"errors": [_NOT_READY_ERROR]})
    with pytest.raises(gateway.RailwayNotReadyError) as excinfo:
        gateway._railway("mutation { serviceDomainCreate }", {})
    # path + traceId survive so an escaped error is attributable.
    assert "serviceDomainCreate" in str(excinfo.value)
    assert "traceId" in str(excinfo.value)


class NeverReadyFakeApi(FakeApi):
    """Service instance that never finishes provisioning."""

    def _railway(self, payload: dict) -> dict:
        query = payload.get("query", "")
        if "domains(" in query:
            return {"data": {"domains": {"serviceDomains": []}}}
        if "serviceDomainCreate" in query:
            return {"errors": [_NOT_READY_ERROR]}
        return super()._railway(payload)


def test_discover_preview_url_exhaustion_names_the_real_cause(
    gateway: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _preview_env(monkeypatch)
    monkeypatch.setattr(gateway, "ENV_DISCOVERY_ATTEMPTS", 2)
    monkeypatch.setattr(gateway, "_request", NeverReadyFakeApi(gateway))

    with pytest.raises(SystemExit, match="service instance never became ready"):
        gateway._discover_preview_url(42)


class WorkerLagFakeApi(FakeApi):
    """neura-api is ready; neura-worker's variables query lags one tick.

    The exact shape of the second observed flake window: discovery succeeds,
    then the dry-run gate hits the provisioning race on the sibling service.
    """

    def __init__(self, gateway_mod: Any) -> None:
        super().__init__(gateway_mod)
        self.worker_variable_attempts = 0

    def _railway(self, payload: dict) -> dict:
        query = payload.get("query", "")
        variables = payload.get("variables") or {}
        if "variables(" in query and variables.get("serviceId") == "svc-worker":
            self.worker_variable_attempts += 1
            if self.worker_variable_attempts == 1:
                return {"errors": [_NOT_READY_ERROR]}
        return super()._railway(payload)


def test_dry_run_gate_waits_out_worker_provisioning(
    gateway: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _preview_env(monkeypatch)
    fake = WorkerLagFakeApi(gateway)
    monkeypatch.setattr(gateway, "_request", fake)
    fake.add_source("github", "src_gh")

    gateway.preview_upsert(42)

    assert fake.worker_variable_attempts == 2
    # The gate still completed: both services carry the dry-run flag.
    assert fake.preview_vars == {"OUTBOUND_DRY_RUN": "true"}
    # And the wiring still happened after the gate.
    assert _calls(fake, "POST", "/connections")


def test_main_converts_escaped_not_ready_to_clean_exit(
    gateway: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOOKDECK_API_KEY", "hd_test_key")
    monkeypatch.setenv("RAILWAY_API_TOKEN", "rw_token")
    monkeypatch.setenv("RAILWAY_PROJECT_ID", "proj-1")
    monkeypatch.setattr(sys, "argv", ["hookdeck_gateway.py", "preview-upsert", "--pr", "42"])
    monkeypatch.setattr(
        gateway,
        "preview_upsert",
        lambda pr: (_ for _ in ()).throw(gateway.RailwayNotReadyError("ServiceInstance not found")),
    )

    with pytest.raises(SystemExit, match="still provisioning"):
        gateway.main()
