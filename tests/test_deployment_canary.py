from __future__ import annotations

import asyncio
import runpy
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from neura.deployment_plane.canary import (
    CanaryDefinition,
    Credentials,
    NetworkBlockedError,
    NetworkGuard,
    PlaywrightRuntime,
    RunnerUnavailableError,
    RuntimeSignal,
    StepExecution,
    collect_canary,
    ingest_result,
    run_canary,
)
from neura.deployment_plane.models import (
    CanaryConfig,
    ConfigRecord,
    DeploymentPlaneConfig,
    ReleaseManifest,
    ReleaseRecord,
    ServiceBinding,
)


def definition_data():
    target = dict(repository="acme/web", commit_sha="a" * 40, service="web", environment="preprod")
    return dict(
        definition_version="neura-read-v1",
        enabled=True,
        target=target,
        identity_reference="isolated-reader",
        fixture_reference="fixture-42",
        isolated_identity=True,
        isolated_fixture=True,
        username_env="CANARY_USERNAME",
        password_env="CANARY_PASSWORD",
        allowed_origins=["https://app.example.com"],
        requests=[
            dict(url="https://app.example.com/login", method="GET"),
            dict(url="https://app.example.com/auth/login", method="POST", authentication=True),
            dict(url="https://app.example.com/feed", method="GET"),
            dict(url="https://app.example.com/tickets/fixture-42", method="GET"),
        ],
        sign_in_url="https://app.example.com/login",
        feed_url="https://app.example.com/feed",
        fixture_url="https://app.example.com/tickets/fixture-42",
        username_selector="#username",
        password_selector="#password",
        submit_selector="button[type=submit]",
        identity_selector="[data-canary-identity]",
        identity_attribute="data-canary-identity",
        feed_selector="[data-feed-ready]",
        fixture_selector="[data-fixture-id]",
        fixture_attribute="data-fixture-id",
        versions=[dict(target=target, url="https://app.example.com", prefix=True)],
    )


def release(definition):
    manifest = ReleaseManifest(repositories=[definition.target], services=[definition.target])
    return ReleaseRecord(
        id=uuid4(),
        project_id="project-1",
        name="release-1",
        manifest=manifest,
        manifest_hash=manifest.digest(),
        created_by="actor-1",
        created_at=datetime.now(UTC),
    )


class ControlledRuntime:
    def __init__(self, definition, *, error=None, signals=True, sha=None, duration=5):
        self.definition = definition
        self.error = error
        self.signals = signals
        self.sha = sha or definition.target.commit_sha
        self.duration = duration
        self.steps = []
        self.run_id = None

    def bind(self, run_id):
        self.run_id = run_id
        return self

    async def execute(self, step, credentials):
        self.steps.append(step)
        if self.error:
            raise self.error
        signals = ()
        if self.signals:
            signals = (
                RuntimeSignal(
                    step=step,
                    target=self.definition.target,
                    endpoint=self.definition.feed_url,
                    observed_commit_sha=self.sha,
                    verdict="pass",
                    http_status=200,
                    observed_at=datetime.now(UTC),
                    request_correlation=str(self.run_id),
                    identity_matches=True,
                ),
            )
        return StepExecution(asserted=True, duration_ms=self.duration, versions=signals)


async def invoke(definition, runtime, **kwargs):
    return await run_canary(
        definition,
        release(definition),
        run_id=uuid4(),
        process_enabled=True,
        project_config=DeploymentPlaneConfig(collection_enabled=True),
        runtime_factory=lambda config, run_id: (
            PlaywrightRuntime(config, run_id)
            if isinstance(runtime, PlaywrightRuntime)
            else runtime.bind(run_id)
        ),
        environ={"CANARY_USERNAME": "private-user", "CANARY_PASSWORD": "private-password"},
        **kwargs,
    )


@pytest.mark.asyncio
async def test_full_journey_persists_same_run_runtime_links():
    definition = CanaryDefinition.model_validate(definition_data())
    runtime = ControlledRuntime(definition)
    result = await invoke(definition, runtime)
    assert runtime.steps == ["sign_in", "feed_tickets", "fixture_ticket"]
    assert result.journey_verdict == "pass"
    assert result.version_verdict == "pass"
    assert result.receipts[-1].payload.verdict == "pass"
    assert result.reason_code == "journey_verified"
    payload = result.receipts[-1].payload
    assert payload.definition_digest == definition.digest()
    assert all(item.request_correlation == payload.run_id for item in payload.runtime_versions)
    assert len(result.receipts) == 4
    assert "private-user" not in result.model_dump_json()
    assert "private-password" not in result.model_dump_json()


@pytest.mark.asyncio
async def test_unknown_runtime_is_not_failed_journey_or_railway_sha():
    definition = CanaryDefinition.model_validate(definition_data())
    result = await invoke(definition, ControlledRuntime(definition, signals=False))
    assert result.journey_verdict == "pass"
    assert result.version_verdict == "unknown"
    assert result.receipts[-1].payload.verdict == "unknown"
    assert result.reason_code == "runtime_version_unknown"


@pytest.mark.asyncio
async def test_observed_mismatch_is_conflicting_not_expected_version():
    definition = CanaryDefinition.model_validate(definition_data())
    result = await invoke(definition, ControlledRuntime(definition, sha="b" * 40))
    assert result.version_verdict == "conflicting"
    assert result.receipts[0].payload.observed_commit_sha == "b" * 40
    assert result.receipts[-1].payload.verdict == "conflicting"


@pytest.mark.asyncio
async def test_failure_reports_never_echo_browser_exceptions():
    definition = CanaryDefinition.model_validate(definition_data())
    runtime = ControlledRuntime(definition, error=RuntimeError("private-password tenant-body"))
    result = await invoke(definition, runtime)
    assert result.journey_verdict == "fail"
    assert result.reason_code == "journey_error"
    assert runtime.steps == ["sign_in"]
    assert "private-password" not in result.model_dump_json()
    assert "tenant-body" not in result.model_dump_json()


@pytest.mark.asyncio
async def test_disabled_never_reads_credentials_or_starts_runtime():
    definition = CanaryDefinition.model_validate(definition_data())
    result = await run_canary(definition, release(definition), run_id=uuid4())
    assert result.availability == "disabled"
    assert result.receipts == ()


@pytest.mark.asyncio
async def test_latency_threshold_fails_only_that_asserted_step():
    definition = CanaryDefinition.model_validate(definition_data() | {"max_step_ms": 100})
    result = await invoke(definition, ControlledRuntime(definition, duration=101))
    assert result.journey_verdict == "fail"
    assert result.receipts[-1].payload.steps[0].error_code == "latency_exceeded"


@pytest.mark.parametrize(
    "changes",
    [
        {
            "target": dict(
                repository="acme/web", commit_sha="a" * 40, service="web", environment="preview"
            )
        },
        {"fixture_reference": ""},
        {"isolated_identity": False},
        {"isolated_fixture": False},
        {"feed_url": "https://unapproved.example.com/feed"},
        {"requests": [dict(url="https://app.example.com/tickets/fixture-42", method="DELETE")]},
        {"requests": [dict(url="https://app.example.com/tickets/fixture-42", method="POST")]},
    ],
)
def test_definition_rejects_unapproved_or_mutating_targets(changes):
    with pytest.raises(ValidationError):
        CanaryDefinition.model_validate(definition_data() | changes)


@pytest.mark.asyncio
async def test_network_guard_blocks_private_dns_unlisted_hosts_and_business_posts():
    definition = CanaryDefinition.model_validate(definition_data())
    guard = NetworkGuard(definition)
    assert guard.permits("https://app.example.com/auth/login", "POST", "sign_in")
    assert not guard.permits("https://app.example.com/auth/login", "POST", "fixture_ticket")
    assert not guard.permits("https://app.example.com/tickets/fixture-42", "POST", "sign_in")
    assert not guard.permits("https://unapproved.example.com/feed", "GET", "sign_in")
    assert not guard.permits("https://app.example.com/feed?secret=raw", "GET", "feed_tickets")
    with pytest.raises(ValueError, match="non_public_dns"):
        await guard.resolve(lambda host: ["127.0.0.1"])


def test_credentials_repr_is_redacted():
    assert "private-password" not in repr(Credentials("private-user", "private-password"))


@pytest.mark.parametrize(
    "url",
    [
        "http://app.example.com/feed",
        "https://app.example.com:444/feed",
        "https://private-user:private-password@app.example.com/feed",
        "https://app.example.com/feed#private-password",
        "https://localhost/feed",
        "https://127.0.0.1/feed",
        "https://app.internal/feed",
        "https://singlelabel/feed",
        "https://app.example.com/feed/../auth/login",
        "https://app.example.com/feed/%2e%2e/login",
        "https://app.example.com/feed\\evil",
        "https://app.example.com//feed",
        "https://app.example.com/feed?private-password",
        "https://app.example.com/feed?secret=x",
        "https://app.example.com/feed?secret=x&" * 500,
    ],
)
def test_guard_rejects_unsafe_requests(url):
    guard = NetworkGuard(CanaryDefinition.model_validate(definition_data()))
    assert not guard.permits(url, "GET", "feed_tickets")


@pytest.mark.parametrize(
    "address",
    [
        "10.0.0.1",
        "169.254.169.254",
        "172.16.0.1",
        "192.168.1.1",
        "0.0.0.0",
        "::1",
        "fc00::1",
        "fe80::1",
        "224.0.0.1",
        "192.0.2.1",
    ],
)
async def test_dns_refuses_private_mixed_or_reserved_resolution(address):
    guard = NetworkGuard(CanaryDefinition.model_validate(definition_data()))
    with pytest.raises(ValueError, match="non_public_dns"):
        await guard.resolve(lambda _: ["1.1.1.1", address])


async def test_dns_pins_validated_public_address_once():
    guard = NetworkGuard(CanaryDefinition.model_validate(definition_data()))
    assert await guard.resolve(lambda _: ["1.1.1.1"]) == {"app.example.com": "1.1.1.1"}


@pytest.mark.parametrize("flag", ["process", "project", "definition"])
async def test_each_opt_in_flag_prevents_runtime_and_secret_access(flag):
    class NoSecrets(dict):
        def get(self, *args):
            raise AssertionError("disabled read credentials")

    definition = CanaryDefinition.model_validate(
        definition_data() | {"enabled": flag != "definition"}
    )
    factory = AsyncMock(side_effect=AssertionError("disabled launched runtime"))
    result = await run_canary(
        definition,
        release(definition),
        run_id=uuid4(),
        process_enabled=flag != "process",
        project_config=DeploymentPlaneConfig(collection_enabled=flag != "project"),
        runtime_factory=factory,
        environ=NoSecrets(),
    )
    assert result.availability == "disabled"
    factory.assert_not_called()


async def test_runtime_unavailable_is_not_journey_failure():
    definition = CanaryDefinition.model_validate(definition_data())

    def unavailable(*_):
        raise RunnerUnavailableError("private-password")

    result = await run_canary(
        definition,
        release(definition),
        run_id=uuid4(),
        process_enabled=True,
        project_config=DeploymentPlaneConfig(collection_enabled=True),
        runtime_factory=unavailable,
        environ={"CANARY_USERNAME": "private-user", "CANARY_PASSWORD": "private-password"},
    )
    assert result.availability == "unavailable"
    assert result.journey_verdict == "unknown"
    assert result.receipts[-1].payload.verdict == "unknown"
    assert "private-password" not in result.model_dump_json()


async def test_runtime_receipts_with_wrong_run_correlation_cannot_establish_version():
    definition = CanaryDefinition.model_validate(definition_data())
    runtime = ControlledRuntime(definition)
    runtime.bind = lambda _: runtime
    result = await invoke(definition, runtime)
    assert result.journey_verdict == "pass"
    assert result.version_verdict == "unknown"


async def test_exact_manifest_target_rejected_before_credentials():
    definition = CanaryDefinition.model_validate(definition_data())
    other = CanaryDefinition.model_validate(
        definition_data()
        | {
            "target": {
                **definition_data()["target"],
                "commit_sha": "b" * 40,
            },
            "versions": [
                {
                    **definition_data()["versions"][0],
                    "target": {
                        **definition_data()["target"],
                        "commit_sha": "b" * 40,
                    },
                }
            ],
        }
    )
    with pytest.raises(ValueError, match="exact_manifest_target_required"):
        await run_canary(
            definition,
            release(other),
            run_id=uuid4(),
            process_enabled=True,
            project_config=DeploymentPlaneConfig(collection_enabled=True),
        )


class FakeResponse:
    def __init__(self, definition, *, headers=None, status=200, method="GET"):
        self.url = definition.feed_url
        self.status = status
        self.request = SimpleNamespace(method=method)
        self.names = []
        self.headers = {
            "x-runtime-repository": definition.target.repository,
            "x-runtime-service": definition.target.service,
            "x-runtime-environment": definition.target.environment,
            "x-runtime-commit-sha": definition.target.commit_sha,
            "set-cookie": "private-password",
            "authorization": "private-password",
        } | (headers or {})

    async def header_value(self, name):
        self.names.append(name)
        return self.headers.get(name)

    async def body(self):
        raise AssertionError("raw tenant body must never be read")


@pytest.mark.parametrize(
    "headers,expected,sha",
    [
        ({}, "pass", "a" * 40),
        ({"x-runtime-commit-sha": "b" * 40}, "conflicting", "b" * 40),
        ({"x-runtime-service": "wrong"}, "conflicting", "a" * 40),
        ({"x-runtime-repository": "wrong/repo"}, "conflicting", "a" * 40),
        ({"x-runtime-environment": "production"}, "conflicting", "a" * 40),
        ({"x-runtime-commit-sha": None}, "unknown", None),
        ({"x-runtime-commit-sha": "abc123"}, "unknown", None),
        ({"x-runtime-commit-sha": "tenant-body private-password"}, "unknown", None),
    ],
)
async def test_adapter_reads_only_allowlisted_actual_response_identity(headers, expected, sha):
    definition = CanaryDefinition.model_validate(definition_data())
    run_id = uuid4()
    runtime = PlaywrightRuntime(definition, run_id)
    response = FakeResponse(definition, headers=headers)
    await runtime._capture(response, "feed_tickets", str(run_id), "17")
    (signal,) = runtime.signals
    assert signal.verdict == expected
    assert signal.observed_commit_sha == sha
    assert signal.request_correlation == str(run_id)
    assert signal.request_id == "17"
    assert len(response.names) == 4
    assert "private-password" not in signal.model_dump_json()
    assert "tenant-body" not in signal.model_dump_json()


@pytest.mark.parametrize(
    "step,status,method",
    [
        ("sign_in", 200, "GET"),
        ("feed_tickets", 302, "GET"),
        ("fixture_ticket", 401, "GET"),
        ("feed_tickets", 200, "POST"),
    ],
)
async def test_pre_auth_redirect_error_and_auth_post_cannot_supply_version(step, status, method):
    definition = CanaryDefinition.model_validate(definition_data())
    runtime = PlaywrightRuntime(definition, uuid4())
    response = FakeResponse(definition, status=status, method=method)
    await runtime._capture(response, step, str(runtime.run_id), "1")
    assert runtime.signals == []
    assert response.names == []


@pytest.mark.parametrize(
    "url,method,allowed",
    [
        ("https://app.example.com/feed", "GET", True),
        ("https://evil.example.com/feed", "GET", False),
        ("http://app.example.com/feed", "GET", False),
        ("https://127.0.0.1/feed", "GET", False),
        ("https://app.example.com/auth/login", "POST", False),
        ("https://app.example.com/tickets/fixture-42", "DELETE", False),
    ],
)
async def test_cdp_request_and_redirect_hops_are_guarded(url, method, allowed):
    definition = CanaryDefinition.model_validate(definition_data())
    runtime = PlaywrightRuntime(definition, uuid4())
    runtime.step = "feed_tickets"
    runtime.cdp = SimpleNamespace(send=AsyncMock())
    await runtime._fetch_guard(
        {"requestId": "request-1", "request": {"url": url, "method": method}}
    )
    assert runtime.blocked is not allowed
    assert runtime.cdp.send.call_args.args[0] == (
        "Fetch.continueRequest" if allowed else "Fetch.failRequest"
    )


async def test_stream_byte_budget_aborts_without_consuming_body():
    definition = CanaryDefinition.model_validate(definition_data() | {"max_response_bytes": 1024})
    runtime = PlaywrightRuntime(definition, uuid4())
    runtime.cdp = SimpleNamespace(send=AsyncMock())
    runtime._data_event({"requestId": "1", "dataLength": 1025})
    await asyncio.gather(*tuple(runtime.tasks))
    assert runtime.blocked
    runtime.cdp.send.assert_awaited_with("Page.stopLoading")
    runtime._finished_event({"requestId": "1"})
    assert not runtime.response_bytes


class FakeLocator:
    def __init__(self, definition, selector, calls):
        self.definition, self.selector, self.calls = definition, selector, calls

    async def fill(self, value):
        self.calls.append(("fill", self.selector))

    async def click(self):
        self.calls.append(("click", self.selector))

    async def wait_for(self, **kwargs):
        self.calls.append(("visible", self.selector))

    async def get_attribute(self, name):
        if name == self.definition.identity_attribute:
            return self.definition.identity_reference
        return self.definition.fixture_reference


class FakePage:
    def __init__(self, definition):
        self.definition = definition
        self.calls = []

    async def goto(self, url, **kwargs):
        self.calls.append(("GET", url))

    def locator(self, selector):
        return FakeLocator(self.definition, selector, self.calls)


async def test_real_adapter_executes_only_explicit_isolated_journey_actions():
    definition = CanaryDefinition.model_validate(definition_data())
    runtime = PlaywrightRuntime(definition, uuid4())
    runtime.page = FakePage(definition)
    credentials = Credentials("private-user", "private-password")
    for step in ("sign_in", "feed_tickets", "fixture_ticket"):
        assert (await runtime.execute(step, credentials)).asserted
    assert [url for method, url in runtime.page.calls if method == "GET"] == [
        definition.sign_in_url,
        definition.feed_url,
        definition.fixture_url,
    ]
    assert len([method for method, _ in runtime.page.calls if method == "click"]) == 1
    assert "private-password" not in str(runtime.page.calls)


async def test_guard_failure_invalidates_otherwise_successful_journey():
    definition = CanaryDefinition.model_validate(definition_data())
    runtime = PlaywrightRuntime(definition, uuid4())
    runtime.page = FakePage(definition)
    runtime.blocked = True
    with pytest.raises(NetworkBlockedError):
        await runtime.execute("feed_tickets", Credentials("private-user", "private-password"))


async def test_persistence_uses_server_selected_actor_trust_and_exact_result_on_retry():
    definition = CanaryDefinition.model_validate(definition_data())
    result = await invoke(definition, ControlledRuntime(definition))
    repo = SimpleNamespace(
        authorize=AsyncMock(), append_observation=AsyncMock(return_value="stored")
    )
    assert len(await ingest_result(repo, "project-1", "actor-1", result)) == 4
    first_calls = list(repo.append_observation.call_args_list)
    await ingest_result(repo, "project-1", "actor-1", result)
    assert repo.append_observation.call_args_list[4:] == first_calls
    for call in first_calls:
        assert call.args[:2] == ("project-1", "actor-1")
        assert call.kwargs["producer"].trust == "runtime_probe"
        assert call.kwargs["producer"].actor_user_id == "actor-1"
    repo.authorize.assert_awaited_with("project-1", "actor-1", write=True)
    assert result.receipts[-1].observed_at >= result.receipts[0].observed_at


@pytest.mark.parametrize("gap", ["permission", "reference", "service", "none"])
async def test_collector_binds_stored_project_actor_release_and_config_before_run(gap):
    definition = CanaryDefinition.model_validate(definition_data())
    target = definition.target
    config = DeploymentPlaneConfig(
        collection_enabled=True,
        services=()
        if gap == "service"
        else (
            ServiceBinding(
                repository=target.repository,
                service=target.service,
                environment=target.environment,
            ),
        ),
        canary=CanaryConfig(
            identity_reference="wrong" if gap == "reference" else definition.identity_reference,
            fixture_reference=definition.fixture_reference,
        ),
    )
    stored_release = release(definition)
    repo = SimpleNamespace(
        authorize=AsyncMock(side_effect=PermissionError() if gap == "permission" else None),
        get_release=AsyncMock(return_value=stored_release),
        get_config=AsyncMock(return_value=ConfigRecord(project_id="project-1", config=config)),
        append_observation=AsyncMock(),
    )
    runtime = ControlledRuntime(definition)

    async def run():
        return await collect_canary(
            repo,
            "project-1",
            "actor-1",
            stored_release.id,
            definition,
            run_id=uuid4(),
            process_enabled=True,
            runtime_factory=lambda _, run_id: runtime.bind(run_id),
            environ={"CANARY_USERNAME": "private-user", "CANARY_PASSWORD": "private-password"},
        )

    if gap == "none":
        assert (await run()).journey_verdict == "pass"
        assert repo.append_observation.await_count == 4
        repo.get_release.assert_awaited_with("project-1", "actor-1", stored_release.id)
    else:
        with pytest.raises((PermissionError, ValueError)):
            await run()
        assert runtime.steps == []
        repo.append_observation.assert_not_awaited()


@pytest.mark.parametrize("mode", ["missing", "oversized"])
async def test_missing_or_oversized_credentials_persist_unknown_without_launch(mode):
    definition = CanaryDefinition.model_validate(definition_data())
    factory = AsyncMock()
    result = await run_canary(
        definition,
        release(definition),
        run_id=uuid4(),
        process_enabled=True,
        project_config=DeploymentPlaneConfig(collection_enabled=True),
        runtime_factory=factory,
        environ={}
        if mode == "missing"
        else {
            "CANARY_USERNAME": "private-user",
            "CANARY_PASSWORD": "x" * 5000,
        },
    )
    assert result.availability == "unavailable"
    assert result.journey_verdict == "unknown"
    assert result.receipts[-1].payload.verdict == "unknown"
    factory.assert_not_called()


@pytest.mark.parametrize("debug", ["DEBUG", "PWDEBUG", "PLAYWRIGHT_TRACE_DIR"])
async def test_debug_and_artifact_environments_make_runner_unavailable(monkeypatch, debug):
    monkeypatch.setenv(debug, "private-password")
    definition = CanaryDefinition.model_validate(definition_data())
    result = await invoke(definition, PlaywrightRuntime(definition, uuid4()))
    assert result.availability == "unavailable"
    assert result.journey_verdict == "unknown"
    assert "private-password" not in result.model_dump_json()


async def test_optional_playwright_absence_returns_unavailable_not_failure(monkeypatch):
    monkeypatch.setitem(sys.modules, "playwright", None)
    definition = CanaryDefinition.model_validate(definition_data())
    result = await invoke(definition, PlaywrightRuntime(definition, uuid4()))
    assert result.availability == "unavailable"
    assert result.reason_code == "runner_unavailable"


async def test_browser_session_provisions_guard_without_artifacts_or_secret_env(monkeypatch):
    definition = CanaryDefinition.model_validate(definition_data())
    cdp = SimpleNamespace(send=AsyncMock(), on=lambda *_: None)
    page = FakePage(definition)
    context = SimpleNamespace(
        set_default_timeout=lambda _: None,
        route=AsyncMock(),
        route_web_socket=AsyncMock(),
        on=lambda *_: None,
        new_page=AsyncMock(return_value=page),
        new_cdp_session=AsyncMock(return_value=cdp),
    )
    browser = SimpleNamespace(new_context=AsyncMock(return_value=context), close=AsyncMock())
    chromium = SimpleNamespace(launch=AsyncMock(return_value=browser))

    class APIContext:
        async def __aenter__(self):
            return SimpleNamespace(chromium=chromium)

        async def __aexit__(self, *_):
            return None

    package = ModuleType("playwright")
    module = ModuleType("playwright.async_api")
    module.async_playwright = APIContext
    monkeypatch.setitem(sys.modules, "playwright", package)
    monkeypatch.setitem(sys.modules, "playwright.async_api", module)
    monkeypatch.setattr(
        NetworkGuard, "resolve", AsyncMock(return_value={"app.example.com": "1.1.1.1"})
    )
    monkeypatch.setenv("CANARY_PASSWORD", "private-password")
    runtime = PlaywrightRuntime(definition, uuid4())
    async with runtime.session():
        assert runtime.page is page
    args = chromium.launch.call_args.kwargs
    assert "--host-resolver-rules=MAP app.example.com 1.1.1.1, MAP * ~NOTFOUND" in args["args"]
    assert "--no-proxy-server" in args["args"]
    assert "private-password" not in str(args)
    assert "CANARY_PASSWORD" not in args["env"]
    browser.new_context.assert_awaited_with(service_workers="block", accept_downloads=False)
    context.route_web_socket.assert_awaited()
    assert any(call.args[0] == "Fetch.enable" for call in cdp.send.call_args_list)
    browser.close.assert_awaited()


def test_cli_disabled_does_not_require_definition_credentials_or_db(monkeypatch, capsys):
    monkeypatch.delenv("DEPLOYMENT_PLANE_COLLECTION_ENABLED", raising=False)
    module = runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "scripts/run-deployment-canary.py")
    )
    assert module["main"]() == 0
    assert '"availability": "disabled"' in capsys.readouterr().out


def test_cli_redacts_configuration_errors(monkeypatch, capsys):
    monkeypatch.setenv("DEPLOYMENT_PLANE_COLLECTION_ENABLED", "true")
    monkeypatch.setenv("DEPLOYMENT_CANARY_DEFINITION_JSON", "private-password malformed input")
    module = runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "scripts/run-deployment-canary.py")
    )
    assert module["main"]() == 2
    output = capsys.readouterr().out
    assert "private-password" not in output
    assert "configuration_or_ingestion_error" in output


@pytest.mark.parametrize("header", ["authorization", "set-cookie", "x-api-key", "x-auth-token"])
def test_authentication_headers_cannot_be_runtime_version_sources(header):
    data = definition_data()
    data["versions"][0]["commit_header"] = header
    with pytest.raises(ValidationError, match="Authentication and secret"):
        CanaryDefinition.model_validate(data)


async def test_overall_deadline_is_a_failed_journey_not_unavailable_runtime():
    definition = CanaryDefinition.model_validate(definition_data() | {"total_timeout_seconds": 1})

    class Hanging(ControlledRuntime):
        async def execute(self, *_):
            await asyncio.Event().wait()

    result = await invoke(definition, Hanging(definition))
    assert result.availability == "available"
    assert result.journey_verdict == "fail"
    assert result.reason_code == "journey_timeout"


async def test_missing_required_second_service_runtime_is_unknown():
    data = definition_data()
    other = {**data["target"], "service": "backend"}
    data["versions"].append({"target": other, "url": data["feed_url"], "steps": ["feed_tickets"]})
    definition = CanaryDefinition.model_validate(data)
    stored = release(definition)
    manifest = ReleaseManifest(
        repositories=stored.manifest.repositories, services=(*stored.manifest.services, other)
    )
    stored = stored.model_copy(update={"manifest": manifest, "manifest_hash": manifest.digest()})
    runtime = ControlledRuntime(definition)
    result = await run_canary(
        definition,
        stored,
        run_id=uuid4(),
        process_enabled=True,
        project_config=DeploymentPlaneConfig(collection_enabled=True),
        runtime_factory=lambda _, run_id: runtime.bind(run_id),
        environ={"CANARY_USERNAME": "private-user", "CANARY_PASSWORD": "private-password"},
    )
    assert result.journey_verdict == "pass"
    assert result.version_verdict == "unknown"
    assert result.receipts[-1].payload.verdict == "unknown"
