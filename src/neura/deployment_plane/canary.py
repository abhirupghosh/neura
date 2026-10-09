"""Opt-in isolated read journey. No scheduler, provider SHA fallback or business writes.

Definitions are versioned operator configuration, never credentials. Python Playwright
and Chromium are optional operator-provisioned dependencies. Journey success requires
authenticated same-run runtime identity for every explicitly required service.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import os
import re
import socket
import time
from collections.abc import Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Protocol
from urllib.parse import parse_qsl, unquote, urlsplit, urlunsplit
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from neura.deployment_plane.models import (
    CanaryPayload,
    CanaryRuntimeVersion,
    CanaryStep,
    CommitSHA,
    ConfigRecord,
    DeploymentPlaneConfig,
    EvidenceTarget,
    Identifier,
    ObservationInput,
    ObservationRecord,
    PlaneModel,
    ProducerIdentity,
    ReleaseRecord,
    RuntimeVersionPayload,
    SafeURL,
    Verdict,
)

StepName = Literal["sign_in", "feed_tickets", "fixture_ticket"]
Selector = Annotated[str, Field(min_length=1, max_length=512)]
HeaderName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,63}$")]
EnvName = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{0,127}$")]
STEPS: tuple[StepName, ...] = ("sign_in", "feed_tickets", "fixture_ticket")


def _clean_path(path: str) -> bool:
    decoded = unquote(path)
    return not (
        "\\" in decoded
        or "%" in decoded
        or "//" in decoded
        or any(part in (".", "..") for part in decoded.split("/"))
        or any(ord(char) < 32 for char in decoded)
    )


def _url_match(url: str, allowed: str, prefix: bool = False) -> bool:
    actual, configured = urlsplit(url), urlsplit(allowed)
    if (actual.scheme, actual.netloc) != (configured.scheme, configured.netloc):
        return False
    actual_path, configured_path = actual.path or "/", configured.path or "/"
    return actual_path == configured_path or (
        prefix and actual_path.startswith(configured_path.rstrip("/") + "/")
    )


class RequestAllowance(PlaneModel):
    url: SafeURL
    method: Literal["GET", "HEAD", "POST"] = "GET"
    prefix: bool = False
    authentication: bool = False
    query_keys: tuple[Identifier, ...] = Field(default=(), max_length=20)

    @model_validator(mode="after")
    def authentication_only(self) -> RequestAllowance:
        if self.method == "POST" and (not self.authentication or self.prefix):
            raise ValueError("POST requires an exact approved authentication endpoint")
        if self.authentication and self.method != "POST":
            raise ValueError("Authentication allowance must use POST")
        if not _clean_path(urlsplit(self.url).path):
            raise ValueError("Noncanonical path")
        return self


class JourneyVersionSource(PlaneModel):
    target: EvidenceTarget
    url: SafeURL
    prefix: bool = False
    steps: tuple[Literal["feed_tickets", "fixture_ticket"], ...] = Field(
        default=("feed_tickets", "fixture_ticket"),
        min_length=1,
        max_length=2,
    )
    repository_header: HeaderName = "x-runtime-repository"
    service_header: HeaderName = "x-runtime-service"
    environment_header: HeaderName = "x-runtime-environment"
    commit_header: HeaderName = "x-runtime-commit-sha"

    @model_validator(mode="after")
    def unique_headers(self) -> JourneyVersionSource:
        headers = (
            self.repository_header,
            self.service_header,
            self.environment_header,
            self.commit_header,
        )
        if any(
            any(
                part in header
                for part in (
                    "cookie",
                    "authorization",
                    "token",
                    "secret",
                    "password",
                    "session",
                    "api-key",
                )
            )
            for header in headers
        ):
            raise ValueError("Authentication and secret headers cannot be version sources")
        if (
            len(set(headers)) != 4
            or self.target.environment == "preview"
            or len(set(self.steps)) != len(self.steps)
        ):
            raise ValueError("Distinct identity headers and non-preview target required")
        return self


class CanaryDefinition(PlaneModel):
    schema_version: Literal[1] = 1
    definition_version: Identifier
    enabled: bool = False
    target: EvidenceTarget
    identity_reference: Identifier
    fixture_reference: Identifier
    isolated_identity: Literal[True]
    isolated_fixture: Literal[True]
    username_env: EnvName
    password_env: EnvName
    allowed_origins: tuple[SafeURL, ...] = Field(min_length=1, max_length=20)
    requests: tuple[RequestAllowance, ...] = Field(min_length=1, max_length=100)
    sign_in_url: SafeURL
    feed_url: SafeURL
    fixture_url: SafeURL
    username_selector: Selector
    password_selector: Selector
    submit_selector: Selector
    identity_selector: Selector
    identity_attribute: HeaderName
    feed_selector: Selector
    fixture_selector: Selector
    fixture_attribute: HeaderName
    versions: tuple[JourneyVersionSource, ...] = Field(min_length=1, max_length=20)
    network_timeout_seconds: int = Field(default=10, ge=1, le=30)
    step_timeout_seconds: int = Field(default=30, ge=1, le=120)
    total_timeout_seconds: int = Field(default=120, ge=1, le=480)
    max_step_ms: int = Field(ge=1, le=120000, default=30000)
    max_requests: int = Field(default=500, ge=1, le=2000)
    max_response_bytes: int = Field(default=8388608, ge=1024, le=33554432)

    @model_validator(mode="after")
    def safe_topology(self) -> CanaryDefinition:
        if self.target.environment == "preview":
            raise ValueError("Preview supports provider evidence only")
        origins = {urlsplit(url).netloc for url in self.allowed_origins}
        if any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", host)
            or any(
                not label or label.startswith("-") or label.endswith("-")
                for label in host.split(".")
            )
            for host in origins
        ):
            raise ValueError("Canonical ASCII DNS origins without explicit ports required")
        if len(origins) != len(self.allowed_origins) or any(
            urlsplit(url).path not in ("", "/") for url in self.allowed_origins
        ):
            raise ValueError("Unique HTTPS origins required")
        urls = (
            self.sign_in_url,
            self.feed_url,
            self.fixture_url,
            *(rule.url for rule in self.requests),
            *(source.url for source in self.versions),
        )
        if any(
            urlsplit(url).netloc not in origins or not _clean_path(urlsplit(url).path)
            for url in urls
        ):
            raise ValueError("Every URL needs an approved origin and canonical path")
        if self.username_env == self.password_env:
            raise ValueError("Separate credential environment references required")
        targets = [source.target for source in self.versions]
        if self.target not in targets or len(
            set((t.repository, t.service) for t in targets)
        ) != len(targets):
            raise ValueError("Unique runtime targets including canary target required")
        if any(t.environment != self.target.environment for t in targets):
            raise ValueError("Runtime targets must share the selected environment")
        guard = NetworkGuard(self)
        if not all(guard.permits(url, "GET", "sign_in") for url in urls[:3]):
            raise ValueError("Journey navigation must have explicit GET allowances")
        if sum(rule.authentication for rule in self.requests) != 1:
            raise ValueError("Exactly one explicit authentication endpoint required")
        return self

    def digest(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


@dataclass(frozen=True)
class Credentials:
    username: str = field(repr=False)
    password: str = field(repr=False)


class NetworkGuard:
    def __init__(self, definition: CanaryDefinition):
        self.definition = definition

    def permits(self, url: str, method: str, step: StepName | None) -> bool:
        if len(url) > 4096 or any(ord(char) <= 32 or ord(char) == 127 for char in url):
            return False
        try:
            parts = urlsplit(url)
            if (
                parts.scheme != "https"
                or parts.username
                or parts.password
                or parts.fragment
                or parts.port not in (None, 443)
                or not _clean_path(parts.path)
            ):
                return False
            keys = [
                key for key, _ in parse_qsl(parts.query, max_num_fields=20, keep_blank_values=True)
            ]
        except ValueError:
            return False
        return any(
            method == rule.method
            and _url_match(url, rule.url, rule.prefix)
            and set(keys) <= set(rule.query_keys)
            and (not rule.authentication or step == "sign_in")
            for rule in self.definition.requests
        )

    async def resolve(self, resolver: Callable[[str], list[str]] | None = None) -> dict[str, str]:
        def resolve_public(host: str) -> list[str]:
            return [
                str(item[4][0]) for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            ]

        pinned = {}
        for origin in self.definition.allowed_origins:
            host = urlsplit(origin).hostname
            addresses = await asyncio.wait_for(
                asyncio.to_thread(resolver or resolve_public, host),
                self.definition.network_timeout_seconds,
            )
            parsed = [ipaddress.ip_address(ip) for ip in addresses]
            if not parsed or any(
                not ip.is_global
                or ip.is_multicast
                or ip.is_reserved
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_unspecified
                for ip in parsed
            ):
                raise ValueError("non_public_dns")
            # Chromium resolver rules pin the validated public address for this run.
            pinned[host] = str(ipaddress.ip_address(addresses[0]))
        return pinned


class RuntimeSignal(PlaneModel):
    step: StepName
    target: EvidenceTarget
    endpoint: SafeURL
    observed_commit_sha: CommitSHA | None = None
    verdict: Verdict = "unknown"
    http_status: int = Field(ge=100, le=599)
    observed_at: AwareDatetime
    request_correlation: Identifier = "unlinked"
    request_id: Identifier = "unlinked"
    identity_matches: bool = False


class StepExecution(PlaneModel):
    asserted: bool
    duration_ms: int = Field(ge=0, le=120000)
    versions: tuple[RuntimeSignal, ...] = Field(default=(), max_length=100)


class CanaryResult(PlaneModel):
    run_id: UUID
    definition_version: Identifier
    definition_digest: str
    availability: Literal["disabled", "unavailable", "available"]
    journey_verdict: Verdict = "unknown"
    version_verdict: Verdict = "unknown"
    reason_code: Identifier
    runtime_versions: tuple[RuntimeSignal, ...] = Field(default=(), max_length=300)
    receipts: tuple[ObservationInput, ...] = Field(default=(), max_length=301)


class JourneyRuntime(Protocol):
    async def execute(self, step: StepName, credentials: Credentials) -> StepExecution: ...


class RunnerUnavailableError(Exception):
    pass


class NetworkBlockedError(Exception):
    pass


class PlaywrightRuntime:
    """Fresh isolated browser; strict request/DNS guard, no artifacts or raw logging."""

    def __init__(self, definition: CanaryDefinition, run_id: UUID):
        self.definition = definition
        self.guard = NetworkGuard(definition)
        self.step: StepName | None = None
        self.signals: list[RuntimeSignal] = []
        self.request_count = 0
        self.blocked = False
        self.response_error = False
        self.tasks: set[asyncio.Task] = set()
        self.requests: dict[Any, tuple[StepName, str, str]] = {}
        self.run_id = run_id
        self.response_bytes: dict[str, int] = {}
        self.fetch_count = 0

    @asynccontextmanager
    async def session(self):
        if any(os.environ.get(key) for key in ("DEBUG", "PWDEBUG", "PLAYWRIGHT_TRACE_DIR")):
            raise RunnerUnavailableError
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            raise RunnerUnavailableError from None
        pinned = await self.guard.resolve()
        rules = ", ".join(
            f"MAP {host} {'[' + ip + ']' if ':' in ip else ip}" for host, ip in pinned.items()
        )
        async with async_playwright() as playwright:
            try:
                browser = await playwright.chromium.launch(
                    headless=True,
                    env={
                        key: os.environ[key]
                        for key in ("PATH", "HOME", "LANG", "TMPDIR")
                        if key in os.environ
                    },
                    args=[
                        f"--host-resolver-rules={rules}, MAP * ~NOTFOUND",
                        "--no-proxy-server",
                        "--disable-quic",
                        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                    ],
                )
            except Exception:
                raise RunnerUnavailableError from None
            try:
                context = await browser.new_context(
                    service_workers="block",
                    accept_downloads=False,
                )
                context.set_default_timeout(self.definition.network_timeout_seconds * 1000)
                await context.route("**/*", self._route)
                await context.route_web_socket("**/*", lambda ws: ws.close())
                context.on("response", self._response_event)
                self.page = await context.new_page()
                self.cdp = await context.new_cdp_session(self.page)
                # Browser routing alone does not intercept every redirect hop.
                self.cdp.on("Fetch.requestPaused", self._fetch_event)
                self.cdp.on("Network.dataReceived", self._data_event)
                self.cdp.on("Network.loadingFinished", self._finished_event)
                self.cdp.on("Network.loadingFailed", self._finished_event)
                await self.cdp.send("Network.enable")
                await self.cdp.send(
                    "Fetch.enable",
                    {
                        "patterns": [{"urlPattern": "*", "requestStage": "Request"}],
                    },
                )
                context.on("page", self._extra_page)
                yield self
            finally:
                for task in self.tasks:
                    task.cancel()
                await asyncio.gather(*self.tasks, return_exceptions=True)
                await asyncio.wait_for(browser.close(), timeout=5)

    def _extra_page(self, page: Any) -> None:
        if page is not self.page:
            self.blocked = True
            self._track_task(page.close())

    def _track_task(self, coroutine: Any) -> None:
        async def safe_task() -> None:
            try:
                await coroutine
            except Exception:
                self.blocked = True

        task = asyncio.create_task(safe_task())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def _fetch_event(self, event: dict[str, Any]) -> None:
        self._track_task(self._fetch_guard(event))

    async def _fetch_guard(self, event: dict[str, Any]) -> None:
        try:
            self.fetch_count += 1
            request = event["request"]
            if self.fetch_count > self.definition.max_requests or not self.guard.permits(
                request["url"], request["method"], self.step
            ):
                self.blocked = True
                await self.cdp.send(
                    "Fetch.failRequest",
                    {
                        "requestId": event["requestId"],
                        "errorReason": "BlockedByClient",
                    },
                )
            else:
                await self.cdp.send("Fetch.continueRequest", {"requestId": event["requestId"]})
        except Exception:
            self.blocked = True

    def _data_event(self, event: dict[str, Any]) -> None:
        request_id = event["requestId"]
        self.response_bytes[request_id] = (
            self.response_bytes.get(request_id, 0) + event["dataLength"]
        )
        if self.response_bytes[request_id] > self.definition.max_response_bytes:
            self.blocked = True
            self._track_task(self.cdp.send("Page.stopLoading"))

    def _finished_event(self, event: dict[str, Any]) -> None:
        self.response_bytes.pop(event["requestId"], None)

    async def _route(self, route: Any) -> None:
        self.request_count += 1
        request = route.request
        if self.request_count > self.definition.max_requests or not self.guard.permits(
            request.url, request.method, self.step
        ):
            self.blocked = True
            await route.abort("blockedbyclient")
        else:
            if self.step is not None and self.run_id is not None:
                self.requests[request] = (self.step, str(self.run_id), str(self.request_count))
            await route.continue_()

    def _response_event(self, response: Any) -> None:
        binding = self.requests.pop(response.request, None)
        if binding is not None:
            step, correlation, request_id = binding
            self._track_task(self._capture(response, step, correlation, request_id))

    async def _capture(
        self, response: Any, step: StepName, correlation: str, request_id: str
    ) -> None:
        try:
            request = response.request
            sources = [
                source
                for source in self.definition.versions
                if step in source.steps and _url_match(response.url, source.url, source.prefix)
            ]
            if request.method != "GET" or not sources or not 200 <= response.status < 300:
                return
            for source in sources:
                if len(self.signals) >= 100:
                    self.response_error = True
                    return
                # Read only the four allowlisted identity headers, never auth/body/logs.
                values = [
                    await response.header_value(name)
                    for name in (
                        source.repository_header,
                        source.service_header,
                        source.environment_header,
                        source.commit_header,
                    )
                ]
                repo, service, environment, sha = values
                expected = source.target
                verdict: Verdict = "unknown"
                observed_sha = None
                identity_matches = (repo, service, environment) == (
                    expected.repository,
                    expected.service,
                    expected.environment,
                )
                if all(values) and all(len(value) <= 256 for value in values):
                    if re.fullmatch(r"[a-f0-9]{40}", sha):
                        observed_sha = sha
                    if (repo, service, environment) != (
                        expected.repository,
                        expected.service,
                        expected.environment,
                    ):
                        verdict = "conflicting"
                    elif re.fullmatch(r"[a-f0-9]{40}", sha):
                        observed_sha = sha
                        verdict = "pass" if sha == expected.commit_sha else "conflicting"
                parts = urlsplit(response.url)
                endpoint = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
                self.signals.append(
                    RuntimeSignal(
                        step=step,
                        target=expected,
                        endpoint=endpoint,
                        verdict=verdict,
                        observed_commit_sha=observed_sha,
                        http_status=response.status,
                        observed_at=datetime.now(UTC),
                        request_correlation=correlation,
                        request_id=request_id,
                        identity_matches=identity_matches,
                    )
                )
        except Exception:
            self.response_error = True

    async def execute(self, step: StepName, credentials: Credentials) -> StepExecution:
        self.step = step
        self.signals = []
        self.response_error = False
        start = time.monotonic()
        definition = self.definition
        if step == "sign_in":
            await self.page.goto(definition.sign_in_url, wait_until="domcontentloaded")
            await self.page.locator(definition.username_selector).fill(credentials.username)
            await self.page.locator(definition.password_selector).fill(credentials.password)
            await self.page.locator(definition.submit_selector).click()
            identity = self.page.locator(definition.identity_selector)
            await identity.wait_for(state="visible")
            asserted = (
                await identity.get_attribute(definition.identity_attribute)
                == definition.identity_reference
            )
        elif step == "feed_tickets":
            await self.page.goto(definition.feed_url, wait_until="domcontentloaded")
            await self.page.locator(definition.feed_selector).wait_for(state="visible")
            asserted = True
        else:
            await self.page.goto(definition.fixture_url, wait_until="domcontentloaded")
            fixture = self.page.locator(definition.fixture_selector)
            await fixture.wait_for(state="visible")
            asserted = (
                await fixture.get_attribute(definition.fixture_attribute)
                == definition.fixture_reference
            )
        if self.tasks:
            await asyncio.gather(*tuple(self.tasks))
        if self.blocked:
            raise NetworkBlockedError
        self.step = None
        return StepExecution(
            asserted=asserted,
            duration_ms=min(120000, int((time.monotonic() - start) * 1000)),
            versions=() if self.response_error else tuple(self.signals),
        )


@asynccontextmanager
async def _runtime_session(runtime: JourneyRuntime):
    if isinstance(runtime, PlaywrightRuntime):
        async with runtime.session():
            yield runtime
    else:
        yield runtime


async def run_canary(
    definition: CanaryDefinition,
    release: ReleaseRecord,
    *,
    run_id: UUID,
    process_enabled: bool = False,
    project_config: DeploymentPlaneConfig | None = None,
    runtime_factory: Callable[[CanaryDefinition, UUID], JourneyRuntime] = PlaywrightRuntime,
    environ: Mapping[str, str] | None = None,
) -> CanaryResult:
    """One finite run; production identity approval remains an operator prerequisite.

    Config flags must all be on, but this is NOT a scheduling activation interface.
    Never cache/save credentials. Trusted runtime injection is for controlled tests.
    """
    common = dict(
        run_id=run_id,
        definition_version=definition.definition_version,
        definition_digest=definition.digest(),
    )
    if not (
        process_enabled
        and definition.enabled
        and project_config
        and project_config.collection_enabled
    ):
        return CanaryResult(**common, availability="disabled", reason_code="collection_disabled")
    if any(source.target not in release.manifest.services for source in definition.versions):
        raise ValueError("exact_manifest_target_required")
    env = os.environ if environ is None else environ
    username, password = env.get(definition.username_env), env.get(definition.password_env)
    if not username or not password or len(username) > 1024 or len(password) > 4096:
        return CanaryResult(
            **common,
            availability="unavailable",
            reason_code="credentials_unavailable",
            receipts=(
                ObservationInput(
                    release_id=release.id,
                    target=definition.target,
                    source_id=f"canary:v1:{definition.digest()}",
                    source_event_id=str(run_id),
                    observed_at=datetime.now(UTC),
                    payload=CanaryPayload(
                        run_id=str(run_id),
                        definition_version=definition.definition_version,
                        definition_digest=definition.digest(),
                        verdict="unknown",
                        steps=(),
                        identity_reference=definition.identity_reference,
                        fixture_reference=definition.fixture_reference,
                    ),
                ),
            ),
        )
    credentials = Credentials(username, password)
    steps: list[CanaryStep] = []
    versions: list[RuntimeSignal] = []
    reason = "runtime_version_unknown"
    available: Literal["available", "unavailable"] = "available"
    started_at = datetime.now(UTC)
    journey_started = False
    active_step: StepName = "sign_in"
    effective = definition.model_copy(
        update={
            "network_timeout_seconds": min(
                definition.network_timeout_seconds, project_config.network_timeout_seconds
            ),
        }
    )
    try:
        async with asyncio.timeout(definition.total_timeout_seconds):
            runtime = runtime_factory(effective, run_id)
            async with _runtime_session(runtime) as runtime:
                journey_started = True
                for step in STEPS:
                    active_step = step
                    tick = time.monotonic()
                    try:
                        async with asyncio.timeout(definition.step_timeout_seconds):
                            execution = await runtime.execute(step, credentials)
                        valid = (
                            execution.asserted
                            and execution.duration_ms <= definition.max_step_ms
                            and (time.monotonic() - tick) * 1000 <= definition.max_step_ms
                        )
                        code = (
                            None
                            if valid
                            else ("latency_exceeded" if execution.asserted else "assertion_failed")
                        )
                        versions.extend(
                            v
                            for v in execution.versions
                            if v.step == step
                            and v.target in (source.target for source in definition.versions)
                            and NetworkGuard(effective).permits(v.endpoint, "GET", step)
                            and started_at <= v.observed_at <= datetime.now(UTC)
                        )
                        steps.append(
                            CanaryStep(
                                step=step,
                                verdict="pass" if valid else "fail",
                                duration_ms=execution.duration_ms,
                                error_code=code,
                            )
                        )
                        if not valid:
                            reason = code or "assertion_failed"
                            break
                    except Exception as exc:
                        code = (
                            "network_blocked"
                            if isinstance(exc, NetworkBlockedError)
                            else (
                                "step_timeout" if isinstance(exc, TimeoutError) else "journey_error"
                            )
                        )
                        steps.append(
                            CanaryStep(
                                step=step,
                                verdict="fail",
                                error_code=code,
                                duration_ms=min(120000, int((time.monotonic() - tick) * 1000)),
                            )
                        )
                        reason = code
                        break
    except RunnerUnavailableError:
        available, reason = "unavailable", "runner_unavailable"
    except TimeoutError:
        if journey_started and len(steps) < 3:
            reason = "journey_timeout"
            if not any(s.step == active_step for s in steps):
                steps.append(CanaryStep(step=active_step, verdict="fail", error_code=reason))
        else:
            available, reason = "unavailable", "runner_timeout"
    except Exception:
        available, reason = "unavailable", "runner_setup_failed"
    journey: Verdict = (
        "pass"
        if len(steps) == 3 and all(s.verdict == "pass" for s in steps)
        else ("fail" if any(s.verdict == "fail" for s in steps) else "unknown")
    )
    version: Verdict = (
        "conflicting"
        if any(
            v.verdict == "conflicting"
            or (v.observed_commit_sha is not None and v.observed_commit_sha != v.target.commit_sha)
            for v in versions
        )
        else "unknown"
    )
    if version != "conflicting" and all(
        any(
            v.step == step
            and v.target == source.target
            and v.verdict == "pass"
            and v.identity_matches
            and v.observed_commit_sha == source.target.commit_sha
            and v.request_correlation == str(run_id)
            and 200 <= v.http_status < 300
            and _url_match(v.endpoint, source.url, source.prefix)
            for v in versions
        )
        for source in definition.versions
        for step in source.steps
    ):
        version = "pass"
    verdict: Verdict = (
        "fail"
        if journey == "fail"
        else (
            "pass"
            if journey == version == "pass"
            else ("conflicting" if version == "conflicting" else "unknown")
        )
    )
    if journey == "pass":
        reason = (
            "runtime_version_conflicting"
            if version == "conflicting"
            else ("journey_verified" if version == "pass" else "runtime_version_unknown")
        )
    source_id = f"canary:v1:{definition.digest()}"
    receipts = [
        ObservationInput(
            release_id=release.id if v.identity_matches else None,
            target=v.target if v.identity_matches else None,
            source_id=source_id,
            source_event_id=f"{run_id}:runtime:{index}",
            observed_at=v.observed_at,
            payload=RuntimeVersionPayload(
                endpoint=v.endpoint,
                observed_commit_sha=v.observed_commit_sha,
                http_status=v.http_status,
                readiness="unknown",
            ),
        )
        for index, v in enumerate(versions)
    ]
    receipts.append(
        ObservationInput(
            release_id=release.id,
            target=definition.target,
            source_id=source_id,
            source_event_id=str(run_id),
            observed_at=datetime.now(UTC),
            payload=CanaryPayload(
                run_id=str(run_id),
                definition_version=definition.definition_version,
                definition_digest=definition.digest(),
                runtime_versions=tuple(
                    CanaryRuntimeVersion(
                        repository=source.target.repository,
                        service=source.target.service,
                        observed_commit_sha=source.target.commit_sha,
                        request_correlation=str(run_id),
                    )
                    for source in definition.versions
                    if version == "pass"
                ),
                verdict=verdict,
                steps=tuple(steps),
                identity_reference=definition.identity_reference,
                fixture_reference=definition.fixture_reference,
            ),
        )
    )
    return CanaryResult(
        **common,
        availability=available,
        journey_verdict=journey,
        version_verdict=version,
        reason_code=reason,
        runtime_versions=tuple(versions),
        receipts=tuple(receipts),
    )


class CanaryRepository(Protocol):
    async def authorize(
        self, project_id: str, actor_user_id: str, *, write: bool = False
    ) -> None: ...
    async def get_release(
        self, project_id: str, actor_user_id: str, release_id: UUID
    ) -> ReleaseRecord: ...
    async def get_config(self, project_id: str, actor_user_id: str) -> ConfigRecord: ...
    async def append_observation(
        self,
        project_id: str,
        actor_user_id: str,
        receipt: ObservationInput,
        *,
        producer: ProducerIdentity,
    ) -> ObservationRecord: ...


async def ingest_result(
    repository: CanaryRepository, project_id: str, actor_user_id: str, result: CanaryResult
) -> tuple[ObservationRecord, ...]:
    """Retry this exact immutable result, not a rerun with altered timestamps/content."""
    await repository.authorize(project_id, actor_user_id, write=True)
    producer = ProducerIdentity(
        producer_id="deployment-canary-v1", trust="runtime_probe", actor_user_id=actor_user_id
    )
    return tuple(
        [
            await repository.append_observation(
                project_id, actor_user_id, receipt, producer=producer
            )
            for receipt in result.receipts
        ]
    )


async def collect_canary(
    repository: CanaryRepository,
    project_id: str,
    actor_user_id: str,
    release_id: UUID,
    definition: CanaryDefinition,
    *,
    run_id: UUID,
    process_enabled: bool = False,
    runtime_factory: Callable[[CanaryDefinition, UUID], JourneyRuntime] = PlaywrightRuntime,
    environ: Mapping[str, str] | None = None,
) -> CanaryResult:
    await repository.authorize(project_id, actor_user_id, write=True)
    release = await repository.get_release(project_id, actor_user_id, release_id)
    config = (await repository.get_config(project_id, actor_user_id)).config
    if process_enabled and definition.enabled and config.collection_enabled:
        if (
            config.canary.identity_reference != definition.identity_reference
            or config.canary.fixture_reference != definition.fixture_reference
        ):
            raise ValueError("stored_isolated_references_required")
        for source in definition.versions:
            if not any(
                (binding.repository, binding.service, binding.environment)
                == (
                    source.target.repository,
                    source.target.service,
                    source.target.environment,
                )
                for binding in config.services
            ):
                raise ValueError("stored_service_binding_required")
    result = await run_canary(
        definition,
        release,
        run_id=run_id,
        process_enabled=process_enabled,
        project_config=config,
        runtime_factory=runtime_factory,
        environ=environ,
    )
    await ingest_result(repository, project_id, actor_user_id, result)
    return result
