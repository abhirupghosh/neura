#!/usr/bin/env python3
"""Read-only activation checks for Neura's unified intelligence rollout.

The script is an operator preflight for the feature-flagged rollout in
``docs/runbooks/unified-intelligence-activation.md``. It proves that the
Neura-native knowledge endpoints are reachable with an admin/user token and
that their JSON responses remain metadata-safe. It never calls mutating routes
and never prints bearer tokens.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx


@dataclass(frozen=True)
class EndpointSpec:
    """One read-only endpoint checked by the rollout preflight."""

    key: str
    path: str
    description: str


ENDPOINTS: tuple[EndpointSpec, ...] = (
    EndpointSpec(
        key="status",
        path="/api/knowledge/status",
        description="Feature flags, capabilities, commands, data surfaces, and source coverage.",
    ),
    EndpointSpec(
        key="sources",
        path="/api/knowledge/sources",
        description="Source wiring and recent source-health metadata.",
    ),
    EndpointSpec(
        key="store",
        path="/api/knowledge/store",
        description="Materialized knowledge inventory metadata.",
    ),
    EndpointSpec(
        key="activity",
        path="/api/knowledge/activity?limit=5",
        description="Recent metadata-only source, automation, and control activity.",
    ),
    EndpointSpec(
        key="review",
        path="/api/knowledge/review",
        description="Owner-scoped review queue counts and due-date metadata.",
    ),
    EndpointSpec(
        key="conversations",
        path="/api/knowledge/conversations?limit=5",
        description="Owner-scoped conversation and Slack thread metadata.",
    ),
    EndpointSpec(
        key="reasoning",
        path="/api/knowledge/reasoning?limit=5",
        description="Owner-scoped reasoning usage metadata without prompts.",
    ),
    EndpointSpec(
        key="briefs",
        path="/api/knowledge/briefs?limit=5",
        description="Owner-visible brief delivery and run metadata.",
    ),
    EndpointSpec(
        key="schedules",
        path="/api/knowledge/schedules",
        description="Schedule ownership and adoption/handoff readiness metadata.",
    ),
    EndpointSpec(
        key="memory_credentials",
        path="/api/knowledge/memory/credentials",
        description="Secrets-free memory credential and policy readiness metadata.",
    ),
)

_ENDPOINT_KEYS = frozenset(endpoint.key for endpoint in ENDPOINTS)
_DEFAULT_REQUIRED_KEYS = frozenset(
    {
        "activity",
        "briefs",
        "conversations",
        "reasoning",
        "review",
        "sources",
        "status",
        "store",
    }
)
_SOURCE_REFRESH_KEYS = frozenset(
    {
        "briefs",
        "calendar",
        "circleback",
        "github",
        "knowledge",
        "linear",
        "notion",
        "operations",
        "slack",
    }
)
_SOURCE_REFRESH_RESULT_KEYS = frozenset(
    {"calendar", "circleback", "github", "linear", "notion", "slack"}
)
_SOURCE_REFRESH_RESULT_MEETING_CONTENT_SCOPES = frozenset(
    {"meeting_metadata", "scoped_meeting_metadata"}
)
_SOURCE_REFRESH_RESULT_MAX_MEETING_DOMAIN_COUNT = 10
_SOURCE_REFRESH_AVAILABLE_STATUSES = frozenset({"available", "ready"})
_DATA_RESIDENCY_STORAGE_CLASSES = frozenset(
    {
        "audit_state",
        "citations",
        "indexes",
        "metadata",
        "normalized_content",
        "structured_records",
    }
)
_DATA_RESIDENCY_EVIDENCE_KEYS = {
    "artifact_storage": frozenset({"hosting", "lifecycle_policy"}),
    "credential_storage": frozenset({"encrypted_at_rest"}),
    "database_storage": frozenset({"storage_classes"}),
    "product_surface": frozenset({"provider_neutral"}),
    "provenance": frozenset({"status"}),
    "retention_policy": frozenset({"status"}),
}
_CREDENTIAL_SYNC_ALLOWED_SERVICES = frozenset(
    {"neura-api", "neura-frontend", "neura-share", "neura-worker"}
)
_CREDENTIAL_SYNC_REQUIRED_SERVICES = frozenset({"neura-api", "neura-worker"})
_CREDENTIAL_SYNC_EVIDENCE_KEYS = {
    "record": frozenset({"operator_recorded", "timestamp_recorded"}),
    "secret_material": frozenset({"values_excluded"}),
    "sync": frozenset({"apply", "dry_run"}),
    "targets": frozenset({"services"}),
}
_DEPLOYMENT_STATUS_ALLOWED_SERVICES = _CREDENTIAL_SYNC_ALLOWED_SERVICES
_DEPLOYMENT_STATUS_REQUIRED_SERVICES = frozenset({"neura-api", "neura-frontend", "neura-worker"})
_DEPLOYMENT_STATUS_EVIDENCE_KEYS = {
    "content_boundary": frozenset(
        {
            "deployment_urls_excluded",
            "logs_excluded",
            "secret_values_excluded",
        }
    ),
    "record": frozenset({"operator_recorded", "timestamp_recorded"}),
    "services": frozenset({"failed", "ready"}),
    "share_service": frozenset(
        {
            "config_as_code_path_verified",
            "docs_only_noop_verified",
            "watch_pattern_check",
            "watch_patterns_verified",
        }
    ),
}
_DEPLOYMENT_STATUS_WATCH_PATTERN_CHECK_KEYS = frozenset(
    {
        "changed_file_count",
        "matched_file_count",
        "matched_paths_excluded",
        "should_deploy",
        "unmatched_paths_excluded",
    }
)
_SOURCE_REFRESH_RESULT_EVIDENCE_KEYS = {
    "content_boundary": frozenset(
        {
            "local_paths_excluded",
            "provider_payloads_excluded",
            "raw_content_excluded",
            "raw_ids_excluded",
            "secret_values_excluded",
        }
    ),
    "meeting_scope": frozenset(
        {
            "content_scope",
            "domain_values_excluded",
            "meeting_participant_domain_count",
        }
    ),
    "record": frozenset({"operator_recorded", "timestamp_recorded"}),
    "results": frozenset({"counts_recorded", "provenance_recorded", "statuses_recorded"}),
    "sources": frozenset({"completed", "failed"}),
}
_REQUIRE_ALIASES = {
    "activity": "activity",
    "briefs": "briefs",
    "conversations": "conversations",
    "memory": "memory_credentials",
    "memory-credentials": "memory_credentials",
    "memory_credentials": "memory_credentials",
    "knowledge": "store",
    "knowledge-store": "store",
    "materialized-knowledge": "store",
    "reasoning": "reasoning",
    "review": "review",
    "schedules": "schedules",
    "sources": "sources",
    "status": "status",
    "store": "store",
}
_DISABLED_TEXT = ("disabled", "not enabled")
_SENSITIVE_KEYS = frozenset(
    {
        "access_token",
        "api_key",
        "automation_id",
        "automation_ids",
        "ciphertext",
        "client_secret",
        "command",
        "env",
        "local_path",
        "neura_automation_ids",
        "prompt",
        "raw_excerpt",
        "raw_text",
        "refresh_token",
        "response_url",
        "run_id",
        "run_ids",
        "source_text",
        "token",
        "token_url",
        "trigger_id",
    }
)
_SENSITIVE_STRING_TERMS = (
    "access_token",
    "api_key",
    "begin private key",
    "bearer ",
    "client_secret",
    "codex",
    "company brain",
    "company-brain",
    "company_brain",
    "devin",
    "gbrain",
    "hermes",
    "langfuse",
    "mcp",
    "modal",
    "must-not-surface",
    "postgres://",
    "postgresql://",
    "railway.internal",
    "refresh_token",
    "response_url",
    "secret.example",
    "should-not-surface",
    "token=",
    "trigger_id",
    "--token",
    "file://",
    "/home/",
)
_SENSITIVE_STRING_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "implementation_term",
        re.compile(
            r"(?i)\b(?:"
            r"openai|anthropic|claude|cursor|brain|mcp|langfuse|modal|codex|devin"
            r")\b"
        ),
    ),
    ("github_token", re.compile(r"(?i)\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{8,}\b")),
    ("github_pat", re.compile(r"(?i)\bgithub_pat_[A-Za-z0-9_]{8,}\b")),
    ("openai_token", re.compile(r"(?i)\bsk-(?:proj-)?[A-Za-z0-9_-]{8,}\b")),
    ("slack_token", re.compile(r"(?i)\bxox[baprs]-[A-Za-z0-9-]{8,}\b")),
    ("token_marker", re.compile(r"\bTOKEN\b|(?i:--token\b|\btoken\s*=)")),
    (
        "secret_marker",
        re.compile(r"(?i)\bsecret\b|secret[-_=:/][A-Za-z0-9_.-]+|[A-Za-z0-9_.-]+[-_]secret\b"),
    ),
    (
        "secret_url",
        re.compile(
            r"(?i)https?://\S*(?:secret|access[_-]?token|client[_-]?secret|"
            r"api[_-]?key|password|passwd)\S*"
        ),
    ),
    (
        "local_path",
        re.compile(
            r"(?i)(?:"
            r"/(?:home|tmp|users|var|etc|opt|srv|app|workspace|mnt|private)/|"
            r"\b[A-Z]:\\"
            r")"
        ),
    ),
)


@dataclass(frozen=True)
class SafetyFinding:
    """One metadata-safety issue found in an endpoint response."""

    path: str
    reason: str
    signal: str


@dataclass(frozen=True)
class EndpointResult:
    """One endpoint outcome in the readiness report."""

    key: str
    path: str
    status_code: int | None
    outcome: str
    required: bool
    detail: str
    unavailable_count: int = 0
    findings: list[SafetyFinding] = field(default_factory=list)


@dataclass(frozen=True)
class ReadinessReport:
    """Aggregate result for the activation preflight."""

    ok: bool
    base_url: str
    required: list[str]
    results: list[EndpointResult]


def run_unauthenticated_smoke(client: httpx.Client, *, base_url: str) -> ReadinessReport:
    """Verify the deployed API is reachable and knowledge metadata stays protected."""

    results = [
        _check_health_endpoint(client),
        _check_unauthenticated_knowledge_guard(client),
    ]
    return ReadinessReport(
        ok=all(result.outcome == "pass" for result in results),
        base_url=base_url.rstrip("/"),
        required=["unauthenticated_smoke"],
        results=results,
    )


def scan_payload_for_unsafe_metadata(payload: Any) -> list[SafetyFinding]:
    """Return blocked metadata keys or implementation/secret terms in ``payload``."""

    findings: list[SafetyFinding] = []

    def walk(value: Any, path: str) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                key_text = str(key)
                key_path = f"{path}.{key_text}" if path else key_text
                normalized_key = key_text.strip().lower()
                if _is_sensitive_key(normalized_key):
                    findings.append(
                        SafetyFinding(
                            path=key_path,
                            reason="blocked_key",
                            signal=normalized_key,
                        )
                    )
                walk(child, key_path)
            return
        if isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f"{path}[{index}]")
            return
        if isinstance(value, str):
            normalized_value = value.lower()
            for term in _SENSITIVE_STRING_TERMS:
                if term in normalized_value:
                    findings.append(
                        SafetyFinding(
                            path=path,
                            reason="blocked_text",
                            signal=term,
                        )
                    )
            for signal, pattern in _SENSITIVE_STRING_PATTERNS:
                if pattern.search(value):
                    findings.append(
                        SafetyFinding(
                            path=path,
                            reason="blocked_text",
                            signal=signal,
                        )
                    )

    walk(payload, "payload")
    return findings


def run_readiness_checks(
    client: httpx.Client,
    *,
    base_url: str,
    required: set[str] | None = None,
    required_source_refresh: set[str] | None = None,
    required_source_refresh_results: set[str] | None = None,
    source_refresh_result_evidence_path: str | None = None,
    require_all: bool = False,
    require_schedule_adoption_complete: bool = False,
    require_data_residency: bool = False,
    data_residency_evidence_path: str | None = None,
    require_credential_sync: bool = False,
    credential_sync_evidence_path: str | None = None,
    required_credential_sync_services: set[str] | None = None,
    require_deployment_status: bool = False,
    deployment_status_evidence_path: str | None = None,
    required_deployment_services: set[str] | None = None,
) -> ReadinessReport:
    """Run all read-only activation checks and return a secrets-free report."""

    required_keys = _normalize_required(required or set(), require_all=require_all)
    required_source_refresh_keys = _normalize_source_refresh_sources(
        required_source_refresh or set()
    )
    required_source_refresh_result_keys = _normalize_source_refresh_result_sources(
        required_source_refresh_results or set()
    )
    required_credential_services = required_credential_sync_services or set()
    required_deploy_services = required_deployment_services or set()
    activation_requirements: set[str] = set()
    results = [
        _check_endpoint(
            client,
            endpoint,
            required=endpoint.key in required_keys,
        )
        for endpoint in ENDPOINTS
    ]
    if required_source_refresh_keys:
        results.extend(_check_source_refresh_sources(client, required_source_refresh_keys))
    if required_source_refresh_result_keys:
        results.append(
            _check_source_refresh_results_ready(
                source_refresh_result_evidence_path,
                required_sources=required_source_refresh_result_keys,
            )
        )
    if require_schedule_adoption_complete:
        activation_requirements.add("schedule_adoption_complete")
        results.append(_check_schedule_adoption_complete(client))
    if require_data_residency:
        activation_requirements.add("data_residency")
        results.append(
            _check_data_residency_ready(
                client,
                evidence_path=data_residency_evidence_path,
            )
        )
    if require_credential_sync or required_credential_services:
        activation_requirements.add("credential_sync")
        results.append(
            _check_credential_sync_ready(
                credential_sync_evidence_path,
                required_services=required_credential_services,
            )
        )
    if require_deployment_status or required_deploy_services:
        activation_requirements.add("deployment_status")
        results.append(
            _check_deployment_status_ready(
                deployment_status_evidence_path,
                required_services=required_deploy_services,
            )
        )
    required_checks = sorted(
        [
            *required_keys,
            *(f"source_refresh:{key}" for key in required_source_refresh_keys),
            *(f"source_refresh_result:{key}" for key in required_source_refresh_result_keys),
            *activation_requirements,
        ]
    )
    return ReadinessReport(
        ok=all(result.outcome in {"pass", "disabled"} for result in results),
        base_url=base_url.rstrip("/"),
        required=required_checks,
        results=results,
    )


def render_markdown(report: ReadinessReport) -> str:
    """Render a compact report safe to paste into a PR or incident note."""

    lines = [
        "# Unified Intelligence Activation Readiness",
        "",
        f"- Status: `{'pass' if report.ok else 'fail'}`",
        f"- Base URL: `{report.base_url}`",
        f"- Required checks: `{', '.join(report.required)}`",
        "",
        "| Endpoint | HTTP | Outcome | Detail |",
        "|---|---:|---|---|",
    ]
    for result in report.results:
        status = "-" if result.status_code is None else str(result.status_code)
        required = " required" if result.required else ""
        detail = _markdown_cell(result.detail)
        lines.append(f"| `{result.key}` | {status} | `{result.outcome}{required}` | {detail} |")

    findings = [finding for result in report.results for finding in result.findings]
    if findings:
        lines.extend(["", "## Metadata Safety Findings", ""])
        for finding in findings:
            lines.append(f"- `{finding.reason}` at `{finding.path}` matched `{finding.signal}`.")
    return "\n".join(lines) + "\n"


def _check_health_endpoint(client: httpx.Client) -> EndpointResult:
    path = "/health"
    try:
        response = client.get(path)
    except httpx.HTTPError as exc:
        return EndpointResult(
            key="health",
            path=path,
            status_code=None,
            outcome="fail",
            required=True,
            detail=f"request failed: {type(exc).__name__}",
        )

    payload = _response_json(response)
    findings = scan_payload_for_unsafe_metadata(payload)
    if findings:
        outcome = "fail"
        detail = "metadata safety scan failed"
    elif response.status_code == 200:
        outcome = "pass"
        detail = "API health endpoint is reachable"
    else:
        outcome = "fail"
        detail = "API health endpoint is unavailable"
    return EndpointResult(
        key="health",
        path=path,
        status_code=response.status_code,
        outcome=outcome,
        required=True,
        detail=detail,
        findings=findings,
    )


def _check_unauthenticated_knowledge_guard(client: httpx.Client) -> EndpointResult:
    path = "/api/knowledge/status"
    try:
        response = client.get(path)
    except httpx.HTTPError as exc:
        return EndpointResult(
            key="knowledge_auth_guard",
            path=path,
            status_code=None,
            outcome="fail",
            required=True,
            detail=f"request failed: {type(exc).__name__}",
        )

    if response.status_code in {401, 403}:
        outcome = "pass"
        detail = "knowledge status rejects unauthenticated requests"
    elif response.status_code == 200:
        outcome = "fail"
        detail = "knowledge status allowed unauthenticated access"
    else:
        outcome = "fail"
        detail = "knowledge status returned an unexpected unauthenticated response"
    return EndpointResult(
        key="knowledge_auth_guard",
        path=path,
        status_code=response.status_code,
        outcome=outcome,
        required=True,
        detail=detail,
    )


def _check_endpoint(
    client: httpx.Client,
    endpoint: EndpointSpec,
    *,
    required: bool,
) -> EndpointResult:
    try:
        response = client.get(endpoint.path)
    except httpx.HTTPError as exc:
        return EndpointResult(
            key=endpoint.key,
            path=endpoint.path,
            status_code=None,
            outcome="fail",
            required=required,
            detail=f"request failed: {type(exc).__name__}",
        )

    payload = _response_json(response)
    findings = scan_payload_for_unsafe_metadata(payload)
    unavailable_count = _unavailable_metadata_count(payload)
    detail = _response_detail(payload, endpoint.description)
    if findings:
        outcome = "fail"
        detail = "metadata safety scan failed"
    elif response.status_code == 200 and required and unavailable_count > 0:
        outcome = "fail"
        detail = f"{endpoint.description.rstrip('.')} is unavailable"
    elif response.status_code == 200:
        outcome = "pass"
    elif response.status_code == 503 and not required and _looks_disabled(payload):
        outcome = "disabled"
    else:
        outcome = "fail"
    return EndpointResult(
        key=endpoint.key,
        path=endpoint.path,
        status_code=response.status_code,
        outcome=outcome,
        required=required,
        detail=detail,
        unavailable_count=unavailable_count,
        findings=findings,
    )


def _payload_reports_unavailable_metadata(payload: Any) -> bool:
    """Return whether an endpoint reported unavailable metadata."""

    return _unavailable_metadata_count(payload) > 0


def _unavailable_metadata_count(payload: Any) -> int:
    """Return the number of unavailable metadata entries reported by an endpoint."""

    if not isinstance(payload, dict):
        return 0
    unavailable = payload.get("unavailable")
    return len(unavailable) if isinstance(unavailable, list) else 0


def _check_source_refresh_sources(
    client: httpx.Client,
    required_sources: set[str],
) -> list[EndpointResult]:
    """Verify required source-refresh sources are ready before mutable activation."""

    status_path = "/api/knowledge/status"
    try:
        response = client.get(status_path)
    except httpx.HTTPError as exc:
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=None,
                outcome="fail",
                detail=f"request failed: {type(exc).__name__}",
            )
            for source_key in sorted(required_sources)
        ]

    payload = _response_json(response)
    findings = scan_payload_for_unsafe_metadata(payload)
    if findings:
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=response.status_code,
                outcome="fail",
                detail="status payload failed metadata safety scan",
            )
            for source_key in sorted(required_sources)
        ]
    if response.status_code != 200:
        detail = _response_detail(payload, "status endpoint is unavailable")
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=response.status_code,
                outcome="fail",
                detail=detail,
            )
            for source_key in sorted(required_sources)
        ]
    if _payload_reports_unavailable_metadata(payload):
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=response.status_code,
                outcome="fail",
                detail="status endpoint reports unavailable metadata",
            )
            for source_key in sorted(required_sources)
        ]

    coverage = _source_coverage_by_key(payload)
    if coverage is None:
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=response.status_code,
                outcome="fail",
                detail="status payload is missing source coverage",
            )
            for source_key in sorted(required_sources)
        ]

    sources_path = "/api/knowledge/sources"
    try:
        sources_response = client.get(sources_path)
    except httpx.HTTPError as exc:
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=None,
                outcome="fail",
                detail=f"source readiness request failed: {type(exc).__name__}",
            )
            for source_key in sorted(required_sources)
        ]

    sources_payload = _response_json(sources_response)
    source_findings = scan_payload_for_unsafe_metadata(sources_payload)
    if source_findings:
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=sources_response.status_code,
                outcome="fail",
                detail="source readiness payload failed metadata safety scan",
            )
            for source_key in sorted(required_sources)
        ]
    if sources_response.status_code != 200:
        detail = _response_detail(sources_payload, "source readiness is unavailable")
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=sources_response.status_code,
                outcome="fail",
                detail=detail,
            )
            for source_key in sorted(required_sources)
        ]
    if _payload_reports_unavailable_metadata(sources_payload):
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=sources_response.status_code,
                outcome="fail",
                detail="source readiness reports unavailable metadata",
            )
            for source_key in sorted(required_sources)
        ]
    readiness = _source_refresh_readiness_by_key(sources_payload)
    readiness_available = readiness is not None

    schedules_path = "/api/knowledge/schedules"
    try:
        schedules_response = client.get(schedules_path)
    except httpx.HTTPError as exc:
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=None,
                outcome="fail",
                detail=f"schedule request failed: {type(exc).__name__}",
            )
            for source_key in sorted(required_sources)
        ]

    schedules_payload = _response_json(schedules_response)
    schedule_findings = scan_payload_for_unsafe_metadata(schedules_payload)
    if schedule_findings:
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=schedules_response.status_code,
                outcome="fail",
                detail="schedule payload failed metadata safety scan",
            )
            for source_key in sorted(required_sources)
        ]
    if schedules_response.status_code != 200:
        detail = _response_detail(schedules_payload, "schedule ownership is unavailable")
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=schedules_response.status_code,
                outcome="fail",
                detail=detail,
            )
            for source_key in sorted(required_sources)
        ]
    if _payload_reports_unavailable_metadata(schedules_payload):
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=schedules_response.status_code,
                outcome="fail",
                detail="schedule ownership reports unavailable metadata",
            )
            for source_key in sorted(required_sources)
        ]
    schedule_items = _schedule_items_by_source(schedules_payload)
    if schedule_items is None:
        return [
            _source_refresh_result(
                source_key=source_key,
                status_code=schedules_response.status_code,
                outcome="fail",
                detail="schedule payload is missing ownership items",
            )
            for source_key in sorted(required_sources)
        ]

    return [
        _check_one_source_refresh_source(
            source_key=source_key,
            status_code=response.status_code,
            coverage=coverage.get(source_key),
            readiness_available=readiness_available,
            readiness=None if readiness is None else readiness.get(source_key),
            schedule_items=schedule_items.get(source_key, ()),
        )
        for source_key in sorted(required_sources)
    ]


def _check_one_source_refresh_source(
    *,
    source_key: str,
    status_code: int,
    coverage: dict[str, Any] | None,
    readiness_available: bool,
    readiness: dict[str, Any] | None,
    schedule_items: tuple[dict[str, Any], ...],
) -> EndpointResult:
    if coverage is None:
        return _source_refresh_result(
            source_key=source_key,
            status_code=status_code,
            outcome="fail",
            detail="source coverage row is missing",
        )

    ingest_status = _string_value(coverage.get("ingest_status"))
    knowledge_status = _string_value(coverage.get("knowledge_status"))
    if (
        ingest_status not in _SOURCE_REFRESH_AVAILABLE_STATUSES
        or knowledge_status not in _SOURCE_REFRESH_AVAILABLE_STATUSES
    ):
        return _source_refresh_result(
            source_key=source_key,
            status_code=status_code,
            outcome="fail",
            detail=(
                "source coverage is not available: "
                f"ingest={ingest_status or 'missing'}, "
                f"knowledge={knowledge_status or 'missing'}"
            ),
        )

    if not any(_schedule_item_is_neura_controlled(item) for item in schedule_items):
        return _source_refresh_result(
            source_key=source_key,
            status_code=status_code,
            outcome="fail",
            detail="no Neura-controlled schedule item covers this source",
        )

    if readiness_available and readiness is None:
        return _source_refresh_result(
            source_key=source_key,
            status_code=status_code,
            outcome="fail",
            detail="source refresh readiness is missing",
        )

    if readiness is not None:
        readiness_status = _string_value(readiness.get("status"))
        if readiness_status != "configured":
            detail = _string_value(readiness.get("detail"))
            return _source_refresh_result(
                source_key=source_key,
                status_code=status_code,
                outcome="fail",
                detail=detail or f"source refresh readiness is {readiness_status or 'missing'}",
            )

    return _source_refresh_result(
        source_key=source_key,
        status_code=status_code,
        outcome="pass",
        detail="source coverage, schedule ownership, and registered refresh row are ready",
    )


def _source_refresh_result(
    *,
    source_key: str,
    status_code: int | None,
    outcome: str,
    detail: str,
) -> EndpointResult:
    return EndpointResult(
        key=f"source_refresh:{source_key}",
        path=(
            "/api/knowledge/status#source_coverage"
            f"[{source_key}],/api/knowledge/sources#source_refresh"
            f"[{source_key}],/api/knowledge/schedules#items[{source_key}]"
        ),
        status_code=status_code,
        outcome=outcome,
        required=True,
        detail=detail,
    )


def _check_schedule_adoption_complete(client: httpx.Client) -> EndpointResult:
    """Verify approved adoption candidates have been migrated into Neura rows."""

    path = "/api/knowledge/schedules"
    try:
        response = client.get(path)
    except httpx.HTTPError as exc:
        return _activation_result(
            key="schedule_adoption_complete",
            path=f"{path}#adoption",
            status_code=None,
            outcome="fail",
            detail=f"request failed: {type(exc).__name__}",
        )

    payload = _response_json(response)
    findings = scan_payload_for_unsafe_metadata(payload)
    unavailable_count = _unavailable_metadata_count(payload)
    if findings:
        return _activation_result(
            key="schedule_adoption_complete",
            path=f"{path}#adoption",
            status_code=response.status_code,
            outcome="fail",
            detail="schedule adoption payload failed metadata safety scan",
            unavailable_count=unavailable_count,
            findings=findings,
        )
    if response.status_code != 200:
        return _activation_result(
            key="schedule_adoption_complete",
            path=f"{path}#adoption",
            status_code=response.status_code,
            outcome="fail",
            detail=_response_detail(payload, "schedule ownership is unavailable"),
            unavailable_count=unavailable_count,
        )
    if unavailable_count > 0:
        return _activation_result(
            key="schedule_adoption_complete",
            path=f"{path}#adoption",
            status_code=response.status_code,
            outcome="fail",
            detail="schedule ownership reports unavailable metadata",
            unavailable_count=unavailable_count,
        )

    candidate_count = _schedule_adoption_candidate_count(payload)
    if candidate_count is None:
        return _activation_result(
            key="schedule_adoption_complete",
            path=f"{path}#adoption",
            status_code=response.status_code,
            outcome="fail",
            detail="schedule adoption metadata is missing",
        )
    if candidate_count > 0:
        noun = "schedule" if candidate_count == 1 else "schedules"
        verb = "remains" if candidate_count == 1 else "remain"
        return _activation_result(
            key="schedule_adoption_complete",
            path=f"{path}#adoption",
            status_code=response.status_code,
            outcome="fail",
            detail=f"{candidate_count} adoption candidate {noun} {verb} unmigrated",
        )

    return _activation_result(
        key="schedule_adoption_complete",
        path=f"{path}#adoption",
        status_code=response.status_code,
        outcome="pass",
        detail="all adoption candidates are represented as Neura-owned schedule rows",
    )


def _check_data_residency_ready(
    client: httpx.Client,
    *,
    evidence_path: str | None,
) -> EndpointResult:
    """Verify the approved Neura data-residency policy and evidence are ready."""

    path = "/api/knowledge/memory/credentials"
    try:
        response = client.get(path)
    except httpx.HTTPError as exc:
        return _activation_result(
            key="data_residency",
            path=f"{path}#policy_requirements[data_residency]",
            status_code=None,
            outcome="fail",
            detail=f"request failed: {type(exc).__name__}",
        )

    payload = _response_json(response)
    findings = scan_payload_for_unsafe_metadata(payload)
    unavailable_count = _unavailable_metadata_count(payload)
    if findings:
        return _activation_result(
            key="data_residency",
            path=f"{path}#policy_requirements[data_residency]",
            status_code=response.status_code,
            outcome="fail",
            detail="data residency payload failed metadata safety scan",
            unavailable_count=unavailable_count,
            findings=findings,
        )
    if response.status_code != 200:
        return _activation_result(
            key="data_residency",
            path=f"{path}#policy_requirements[data_residency]",
            status_code=response.status_code,
            outcome="fail",
            detail=_response_detail(payload, "memory credential policy is unavailable"),
            unavailable_count=unavailable_count,
        )
    if unavailable_count > 0:
        return _activation_result(
            key="data_residency",
            path=f"{path}#policy_requirements[data_residency]",
            status_code=response.status_code,
            outcome="fail",
            detail="memory credential policy reports unavailable metadata",
            unavailable_count=unavailable_count,
        )

    status = _policy_requirement_status(payload, "data_residency")
    if status is None:
        return _activation_result(
            key="data_residency",
            path=f"{path}#policy_requirements[data_residency]",
            status_code=response.status_code,
            outcome="fail",
            detail="data residency policy requirement is missing",
        )
    if status != "ready":
        return _activation_result(
            key="data_residency",
            path=f"{path}#policy_requirements[data_residency]",
            status_code=response.status_code,
            outcome="fail",
            detail=f"data residency policy is {status}",
        )

    evidence = _load_data_residency_evidence(evidence_path)
    if isinstance(evidence, EndpointResult):
        return evidence
    evidence_gap = _data_residency_evidence_gap(evidence)
    if evidence_gap is not None:
        return _activation_result(
            key="data_residency",
            path="operator_evidence#data_residency",
            status_code=response.status_code,
            outcome="fail",
            detail=evidence_gap,
        )
    evidence_findings = scan_payload_for_unsafe_metadata(evidence)
    if evidence_findings:
        return _activation_result(
            key="data_residency",
            path="operator_evidence#data_residency",
            status_code=response.status_code,
            outcome="fail",
            detail="data residency evidence failed metadata safety scan",
            findings=evidence_findings,
        )

    return _activation_result(
        key="data_residency",
        path=f"{path}#policy_requirements[data_residency],operator_evidence#data_residency",
        status_code=response.status_code,
        outcome="pass",
        detail="data residency policy and storage-boundary evidence are ready",
    )


def _check_credential_sync_ready(
    evidence_path: str | None,
    *,
    required_services: set[str] | None = None,
) -> EndpointResult:
    """Verify operator evidence that rollout credentials were synced without values."""

    evidence = _load_credential_sync_evidence(evidence_path)
    if isinstance(evidence, EndpointResult):
        return evidence
    evidence_gap = _credential_sync_evidence_gap(
        evidence,
        required_services=required_services or set(),
    )
    if evidence_gap is not None:
        return _activation_result(
            key="credential_sync",
            path="operator_evidence#credential_sync",
            status_code=None,
            outcome="fail",
            detail=evidence_gap,
        )
    findings = scan_payload_for_unsafe_metadata(evidence)
    if findings:
        return _activation_result(
            key="credential_sync",
            path="operator_evidence#credential_sync",
            status_code=None,
            outcome="fail",
            detail="credential sync evidence failed metadata safety scan",
            findings=findings,
        )
    return _activation_result(
        key="credential_sync",
        path="operator_evidence#credential_sync",
        status_code=None,
        outcome="pass",
        detail="credential sync evidence is ready",
    )


def _check_deployment_status_ready(
    evidence_path: str | None,
    *,
    required_services: set[str] | None = None,
) -> EndpointResult:
    """Verify operator evidence that required Railway services are deployment-ready."""

    evidence = _load_deployment_status_evidence(evidence_path)
    if isinstance(evidence, EndpointResult):
        return evidence
    evidence_gap = _deployment_status_evidence_gap(
        evidence,
        required_services=required_services or set(),
    )
    if evidence_gap is not None:
        return _activation_result(
            key="deployment_status",
            path="operator_evidence#deployment_status",
            status_code=None,
            outcome="fail",
            detail=evidence_gap,
        )
    findings = scan_payload_for_unsafe_metadata(evidence)
    if findings:
        return _activation_result(
            key="deployment_status",
            path="operator_evidence#deployment_status",
            status_code=None,
            outcome="fail",
            detail="deployment status evidence failed metadata safety scan",
            findings=findings,
        )
    return _activation_result(
        key="deployment_status",
        path="operator_evidence#deployment_status",
        status_code=None,
        outcome="pass",
        detail="deployment status evidence is ready",
    )


def _check_source_refresh_results_ready(
    evidence_path: str | None,
    *,
    required_sources: set[str],
) -> EndpointResult:
    """Verify operator evidence for completed source-refresh parity runs."""

    evidence = _load_source_refresh_result_evidence(evidence_path)
    if isinstance(evidence, EndpointResult):
        return evidence
    evidence_gap = _source_refresh_result_evidence_gap(evidence, required_sources)
    if evidence_gap is not None:
        return _activation_result(
            key="source_refresh_results",
            path="operator_evidence#source_refresh_results",
            status_code=None,
            outcome="fail",
            detail=evidence_gap,
        )
    findings = scan_payload_for_unsafe_metadata(evidence)
    if findings:
        return _activation_result(
            key="source_refresh_results",
            path="operator_evidence#source_refresh_results",
            status_code=None,
            outcome="fail",
            detail="source-refresh result evidence failed metadata safety scan",
            findings=findings,
        )
    return _activation_result(
        key="source_refresh_results",
        path="operator_evidence#source_refresh_results",
        status_code=None,
        outcome="pass",
        detail="source-refresh result evidence is ready",
    )


def _activation_result(
    *,
    key: str,
    path: str,
    status_code: int | None,
    outcome: str,
    detail: str,
    unavailable_count: int = 0,
    findings: list[SafetyFinding] | None = None,
) -> EndpointResult:
    return EndpointResult(
        key=key,
        path=path,
        status_code=status_code,
        outcome=outcome,
        required=True,
        detail=detail,
        unavailable_count=unavailable_count,
        findings=[] if findings is None else findings,
    )


def _schedule_adoption_candidate_count(payload: Any) -> int | None:
    if not isinstance(payload, dict):
        return None
    summary = payload.get("summary")
    if not isinstance(summary, dict):
        return None
    raw_count = summary.get("adoption_candidates")
    if not isinstance(raw_count, int) or isinstance(raw_count, bool):
        return None
    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        return None
    item_count = sum(
        1
        for item in raw_items
        if isinstance(item, dict)
        and _string_value(item.get("authority_status")) == "adoption_candidate"
    )
    return max(raw_count, item_count)


def _policy_requirement_status(payload: Any, key: str) -> str | None:
    if not isinstance(payload, dict):
        return None
    requirements = payload.get("policy_requirements")
    if not isinstance(requirements, list):
        return None
    for item in requirements:
        if not isinstance(item, dict):
            continue
        if _string_value(item.get("key")) == key:
            return _string_value(item.get("status"))
    return None


def _load_data_residency_evidence(evidence_path: str | None) -> Any | EndpointResult:
    if evidence_path is None:
        return _activation_result(
            key="data_residency",
            path="operator_evidence#data_residency",
            status_code=None,
            outcome="fail",
            detail="data residency evidence file is required",
        )
    try:
        with Path(evidence_path).open(encoding="utf-8") as handle:
            return json.load(handle)
    except OSError:
        return _activation_result(
            key="data_residency",
            path="operator_evidence#data_residency",
            status_code=None,
            outcome="fail",
            detail="data residency evidence file is unavailable",
        )
    except ValueError:
        return _activation_result(
            key="data_residency",
            path="operator_evidence#data_residency",
            status_code=None,
            outcome="fail",
            detail="data residency evidence JSON is invalid",
        )


def _load_credential_sync_evidence(evidence_path: str | None) -> Any | EndpointResult:
    if evidence_path is None:
        return _activation_result(
            key="credential_sync",
            path="operator_evidence#credential_sync",
            status_code=None,
            outcome="fail",
            detail="credential sync evidence file is required",
        )
    try:
        with Path(evidence_path).open(encoding="utf-8") as handle:
            return json.load(handle)
    except OSError:
        return _activation_result(
            key="credential_sync",
            path="operator_evidence#credential_sync",
            status_code=None,
            outcome="fail",
            detail="credential sync evidence file is unavailable",
        )
    except ValueError:
        return _activation_result(
            key="credential_sync",
            path="operator_evidence#credential_sync",
            status_code=None,
            outcome="fail",
            detail="credential sync evidence JSON is invalid",
        )


def _load_deployment_status_evidence(evidence_path: str | None) -> Any | EndpointResult:
    if evidence_path is None:
        return _activation_result(
            key="deployment_status",
            path="operator_evidence#deployment_status",
            status_code=None,
            outcome="fail",
            detail="deployment status evidence file is required",
        )
    try:
        with Path(evidence_path).open(encoding="utf-8") as handle:
            return json.load(handle)
    except OSError:
        return _activation_result(
            key="deployment_status",
            path="operator_evidence#deployment_status",
            status_code=None,
            outcome="fail",
            detail="deployment status evidence file is unavailable",
        )
    except ValueError:
        return _activation_result(
            key="deployment_status",
            path="operator_evidence#deployment_status",
            status_code=None,
            outcome="fail",
            detail="deployment status evidence JSON is invalid",
        )


def _load_source_refresh_result_evidence(evidence_path: str | None) -> Any | EndpointResult:
    if evidence_path is None:
        return _activation_result(
            key="source_refresh_results",
            path="operator_evidence#source_refresh_results",
            status_code=None,
            outcome="fail",
            detail="source-refresh result evidence file is required",
        )
    try:
        with Path(evidence_path).open(encoding="utf-8") as handle:
            return json.load(handle)
    except OSError:
        return _activation_result(
            key="source_refresh_results",
            path="operator_evidence#source_refresh_results",
            status_code=None,
            outcome="fail",
            detail="source-refresh result evidence file is unavailable",
        )
    except ValueError:
        return _activation_result(
            key="source_refresh_results",
            path="operator_evidence#source_refresh_results",
            status_code=None,
            outcome="fail",
            detail="source-refresh result evidence JSON is invalid",
        )


def _data_residency_evidence_gap(evidence: Any) -> str | None:
    if not isinstance(evidence, dict):
        return "data residency evidence must be a JSON object"
    unexpected_key = _unexpected_data_residency_evidence_key(evidence)
    if unexpected_key is not None:
        return "data residency evidence contains unsupported fields"
    artifact_storage = evidence.get("artifact_storage")
    if not isinstance(artifact_storage, dict):
        return "data residency evidence is missing artifact_storage"
    if _string_value(artifact_storage.get("hosting")) != "neura_hosted_s3":
        return "data residency evidence is missing artifact_storage.hosting"
    if _string_value(artifact_storage.get("lifecycle_policy")) != "ready":
        return "data residency evidence is missing artifact_storage.lifecycle_policy"

    database_storage = evidence.get("database_storage")
    if not isinstance(database_storage, dict):
        return "data residency evidence is missing database_storage"
    raw_classes = database_storage.get("storage_classes")
    if not isinstance(raw_classes, list):
        return "data residency evidence is missing database_storage.storage_classes"
    classes: set[str] = set()
    for item in raw_classes:
        normalized = _string_value(item)
        if normalized is None:
            return "data residency evidence contains invalid storage class"
        classes.add(normalized)
    missing_classes = sorted(_DATA_RESIDENCY_STORAGE_CLASSES - classes)
    if missing_classes:
        return f"data residency evidence is missing storage class {missing_classes[0]}"
    unsupported_classes = sorted(classes - _DATA_RESIDENCY_STORAGE_CLASSES)
    if unsupported_classes:
        return "data residency evidence contains unsupported storage classes"

    if not _evidence_ready(evidence, "retention_policy"):
        return "data residency evidence is missing retention_policy"
    if not _evidence_ready(evidence, "provenance"):
        return "data residency evidence is missing provenance"

    credential_storage = evidence.get("credential_storage")
    if not isinstance(credential_storage, dict):
        return "data residency evidence is missing credential_storage"
    if credential_storage.get("encrypted_at_rest") is not True:
        return "data residency evidence is missing credential_storage.encrypted_at_rest"

    product_surface = evidence.get("product_surface")
    if not isinstance(product_surface, dict):
        return "data residency evidence is missing product_surface"
    if product_surface.get("provider_neutral") is not True:
        return "data residency evidence is missing product_surface.provider_neutral"
    return None


def _credential_sync_evidence_gap(
    evidence: Any,
    *,
    required_services: set[str] | None = None,
) -> str | None:
    if not isinstance(evidence, dict):
        return "credential sync evidence must be a JSON object"
    unexpected_key = _unexpected_evidence_key(evidence, _CREDENTIAL_SYNC_EVIDENCE_KEYS)
    if unexpected_key is not None:
        return "credential sync evidence contains unsupported fields"

    sync = evidence.get("sync")
    if not isinstance(sync, dict):
        return "credential sync evidence is missing sync"
    if _string_value(sync.get("dry_run")) != "passed":
        return "credential sync evidence is missing sync.dry_run"
    if _string_value(sync.get("apply")) != "applied":
        return "credential sync evidence is missing sync.apply"

    record = evidence.get("record")
    if not isinstance(record, dict):
        return "credential sync evidence is missing record"
    if record.get("timestamp_recorded") is not True:
        return "credential sync evidence is missing record.timestamp_recorded"
    if record.get("operator_recorded") is not True:
        return "credential sync evidence is missing record.operator_recorded"

    targets = evidence.get("targets")
    if not isinstance(targets, dict):
        return "credential sync evidence is missing targets"
    raw_services = targets.get("services")
    if not isinstance(raw_services, list):
        return "credential sync evidence is missing targets.services"
    services: set[str] = set()
    for item in raw_services:
        normalized = _string_value(item)
        if normalized is None:
            return "credential sync evidence contains invalid services"
        services.add(normalized)
    if services - _CREDENTIAL_SYNC_ALLOWED_SERVICES:
        return "credential sync evidence contains unsupported services"
    required = set(_CREDENTIAL_SYNC_REQUIRED_SERVICES)
    if required_services:
        if required_services - _CREDENTIAL_SYNC_ALLOWED_SERVICES:
            return "credential sync evidence contains unsupported required services"
        required.update(required_services)
    if not required.issubset(services):
        return "credential sync evidence is missing required services"

    secret_material = evidence.get("secret_material")
    if not isinstance(secret_material, dict):
        return "credential sync evidence is missing secret_material"
    if secret_material.get("values_excluded") is not True:
        return "credential sync evidence is missing secret_material.values_excluded"
    return None


def _deployment_status_evidence_gap(
    evidence: Any,
    *,
    required_services: set[str] | None = None,
) -> str | None:
    if not isinstance(evidence, dict):
        return "deployment status evidence must be a JSON object"
    unexpected_key = _unexpected_evidence_key(evidence, _DEPLOYMENT_STATUS_EVIDENCE_KEYS)
    if unexpected_key is not None:
        return "deployment status evidence contains unsupported fields"

    record = evidence.get("record")
    if not isinstance(record, dict):
        return "deployment status evidence is missing record"
    if record.get("timestamp_recorded") is not True:
        return "deployment status evidence is missing record.timestamp_recorded"
    if record.get("operator_recorded") is not True:
        return "deployment status evidence is missing record.operator_recorded"

    services = evidence.get("services")
    if not isinstance(services, dict):
        return "deployment status evidence is missing services"
    ready_services = _deployment_status_service_set(services.get("ready"))
    if isinstance(ready_services, str):
        return ready_services
    failed_services = _deployment_status_service_set(services.get("failed"))
    if isinstance(failed_services, str):
        return failed_services
    if ready_services & failed_services:
        return "deployment status evidence has conflicting service statuses"
    if failed_services:
        failed = ", ".join(sorted(failed_services))
        return f"deployment status evidence records failed services: {failed}"
    required = set(_DEPLOYMENT_STATUS_REQUIRED_SERVICES)
    if required_services:
        if required_services - _DEPLOYMENT_STATUS_ALLOWED_SERVICES:
            return "deployment status evidence contains unsupported required services"
        required.update(required_services)
    if not required.issubset(ready_services):
        missing = ", ".join(sorted(required - ready_services))
        return f"deployment status evidence is missing required services: {missing}"

    share_service = evidence.get("share_service")
    share_required = "neura-share" in required
    if share_service is not None or share_required:
        if not isinstance(share_service, dict):
            return "deployment status evidence is missing share_service"
        if share_service.get("config_as_code_path_verified") is not True:
            return (
                "deployment status evidence is missing share_service.config_as_code_path_verified"
            )
        if share_service.get("watch_patterns_verified") is not True:
            return "deployment status evidence is missing share_service.watch_patterns_verified"
        if share_service.get("docs_only_noop_verified") is not True:
            return "deployment status evidence is missing share_service.docs_only_noop_verified"
        watch_pattern_gap = _deployment_status_watch_pattern_check_gap(
            share_service.get("watch_pattern_check")
        )
        if watch_pattern_gap is not None:
            return watch_pattern_gap

    content_boundary = evidence.get("content_boundary")
    if not isinstance(content_boundary, dict):
        return "deployment status evidence is missing content_boundary"
    if content_boundary.get("logs_excluded") is not True:
        return "deployment status evidence is missing content_boundary.logs_excluded"
    if content_boundary.get("deployment_urls_excluded") is not True:
        return "deployment status evidence is missing content_boundary.deployment_urls_excluded"
    if content_boundary.get("secret_values_excluded") is not True:
        return "deployment status evidence is missing content_boundary.secret_values_excluded"
    return None


def _deployment_status_watch_pattern_check_gap(evidence: Any) -> str | None:
    if evidence is None:
        return None
    if not isinstance(evidence, dict):
        return "deployment status evidence has invalid share watch-pattern check"
    if set(str(key) for key in evidence) - _DEPLOYMENT_STATUS_WATCH_PATTERN_CHECK_KEYS:
        return "deployment status evidence contains unsupported share watch-pattern fields"

    changed_file_count = evidence.get("changed_file_count")
    if type(changed_file_count) is not int or changed_file_count < 0:
        return "deployment status evidence has invalid share watch-pattern changed file count"
    matched_file_count = evidence.get("matched_file_count")
    if type(matched_file_count) is not int or matched_file_count < 0:
        return "deployment status evidence has invalid share watch-pattern matched file count"
    if matched_file_count > changed_file_count:
        return "deployment status evidence has inconsistent share watch-pattern check"
    should_deploy = evidence.get("should_deploy")
    if not isinstance(should_deploy, bool):
        return "deployment status evidence has invalid share watch-pattern deploy flag"
    if evidence.get("matched_paths_excluded") is not True:
        return "deployment status evidence is missing share watch-pattern matched_paths_excluded"
    if evidence.get("unmatched_paths_excluded") is not True:
        return "deployment status evidence is missing share watch-pattern unmatched_paths_excluded"
    if should_deploy and matched_file_count == 0:
        return "deployment status evidence has inconsistent share watch-pattern check"
    if not should_deploy and matched_file_count != 0:
        return "deployment status evidence has inconsistent share watch-pattern check"
    return None


def _source_refresh_result_evidence_gap(
    evidence: Any,
    required_sources: set[str],
) -> str | None:
    if not isinstance(evidence, dict):
        return "source-refresh result evidence must be a JSON object"
    unexpected_key = _unexpected_evidence_key(
        evidence,
        _SOURCE_REFRESH_RESULT_EVIDENCE_KEYS,
    )
    if unexpected_key is not None:
        return "source-refresh result evidence contains unsupported fields"

    record = evidence.get("record")
    if not isinstance(record, dict):
        return "source-refresh result evidence is missing record"
    if record.get("timestamp_recorded") is not True:
        return "source-refresh result evidence is missing record.timestamp_recorded"
    if record.get("operator_recorded") is not True:
        return "source-refresh result evidence is missing record.operator_recorded"

    sources = evidence.get("sources")
    if not isinstance(sources, dict):
        return "source-refresh result evidence is missing sources"
    completed = _source_refresh_result_source_set(sources.get("completed"))
    if isinstance(completed, str):
        return completed
    failed = _source_refresh_result_source_set(sources.get("failed"))
    if isinstance(failed, str):
        return failed
    if completed & failed:
        return "source-refresh result evidence has conflicting source statuses"
    if failed & required_sources:
        return "source-refresh result evidence has failed required sources"
    if not required_sources.issubset(completed):
        return "source-refresh result evidence is missing required sources"
    meeting_scope_gap = _source_refresh_result_meeting_scope_gap(
        evidence.get("meeting_scope"),
        completed_sources=completed,
    )
    if meeting_scope_gap is not None:
        return meeting_scope_gap

    results = evidence.get("results")
    if not isinstance(results, dict):
        return "source-refresh result evidence is missing results"
    if results.get("counts_recorded") is not True:
        return "source-refresh result evidence is missing results.counts_recorded"
    if results.get("statuses_recorded") is not True:
        return "source-refresh result evidence is missing results.statuses_recorded"
    if results.get("provenance_recorded") is not True:
        return "source-refresh result evidence is missing results.provenance_recorded"

    content_boundary = evidence.get("content_boundary")
    if not isinstance(content_boundary, dict):
        return "source-refresh result evidence is missing content_boundary"
    if content_boundary.get("raw_content_excluded") is not True:
        return "source-refresh result evidence is missing content_boundary.raw_content_excluded"
    if content_boundary.get("raw_ids_excluded") is not True:
        return "source-refresh result evidence is missing content_boundary.raw_ids_excluded"
    if content_boundary.get("secret_values_excluded") is not True:
        return "source-refresh result evidence is missing content_boundary.secret_values_excluded"
    if content_boundary.get("provider_payloads_excluded") is not True:
        return (
            "source-refresh result evidence is missing content_boundary.provider_payloads_excluded"
        )
    if content_boundary.get("local_paths_excluded") is not True:
        return "source-refresh result evidence is missing content_boundary.local_paths_excluded"
    return None


def _source_refresh_result_meeting_scope_gap(
    meeting_scope: Any,
    *,
    completed_sources: set[str],
) -> str | None:
    if meeting_scope is None:
        return None
    if not isinstance(meeting_scope, dict):
        return "source-refresh result evidence has invalid meeting scope"
    if "circleback" not in completed_sources:
        return "source-refresh result evidence has meeting scope without completed meeting source"

    content_scope = _string_value(meeting_scope.get("content_scope"))
    if content_scope not in _SOURCE_REFRESH_RESULT_MEETING_CONTENT_SCOPES:
        return "source-refresh result evidence is missing meeting_scope.content_scope"

    domain_count = meeting_scope.get("meeting_participant_domain_count")
    if (
        not isinstance(domain_count, int)
        or isinstance(domain_count, bool)
        or domain_count < 0
        or domain_count > _SOURCE_REFRESH_RESULT_MAX_MEETING_DOMAIN_COUNT
    ):
        return (
            "source-refresh result evidence has invalid "
            "meeting_scope.meeting_participant_domain_count"
        )
    if content_scope == "scoped_meeting_metadata" and domain_count == 0:
        return "source-refresh result evidence is missing meeting scope participant count"
    if content_scope == "meeting_metadata" and domain_count != 0:
        return "source-refresh result evidence has inconsistent meeting scope participant count"
    if meeting_scope.get("domain_values_excluded") is not True:
        return "source-refresh result evidence is missing meeting_scope.domain_values_excluded"
    return None


def _source_refresh_result_source_set(value: Any) -> set[str] | str:
    if not isinstance(value, list):
        return "source-refresh result evidence is missing sources"
    sources: set[str] = set()
    for item in value:
        normalized = _string_value(item)
        if normalized is None:
            return "source-refresh result evidence contains invalid sources"
        sources.add(normalized)
    if sources - _SOURCE_REFRESH_RESULT_KEYS:
        return "source-refresh result evidence contains unsupported sources"
    return sources


def _deployment_status_service_set(value: Any) -> set[str] | str:
    if not isinstance(value, list):
        return "deployment status evidence is missing services"
    services: set[str] = set()
    for item in value:
        normalized = _string_value(item)
        if normalized is None:
            return "deployment status evidence contains invalid services"
        services.add(normalized)
    if services - _DEPLOYMENT_STATUS_ALLOWED_SERVICES:
        return "deployment status evidence contains unsupported services"
    return services


def _unexpected_data_residency_evidence_key(evidence: dict[str, Any]) -> str | None:
    return _unexpected_evidence_key(evidence, _DATA_RESIDENCY_EVIDENCE_KEYS)


def _unexpected_evidence_key(
    evidence: dict[str, Any],
    allowed_keys: dict[str, frozenset[str]],
) -> str | None:
    for key, value in evidence.items():
        normalized_key = str(key)
        allowed_nested = allowed_keys.get(normalized_key)
        if allowed_nested is None:
            return normalized_key
        if isinstance(value, dict):
            for nested_key in value:
                normalized_nested_key = str(nested_key)
                if normalized_nested_key not in allowed_nested:
                    return f"{normalized_key}.{normalized_nested_key}"
    return None


def _evidence_ready(evidence: dict[str, Any], key: str) -> bool:
    value = evidence.get(key)
    return isinstance(value, dict) and _string_value(value.get("status")) == "ready"


def _source_coverage_by_key(payload: Any) -> dict[str, dict[str, Any]] | None:
    if not isinstance(payload, dict):
        return None
    raw_coverage = payload.get("source_coverage")
    if not isinstance(raw_coverage, list):
        return None
    coverage: dict[str, dict[str, Any]] = {}
    for item in raw_coverage:
        if not isinstance(item, dict):
            continue
        key = _string_value(item.get("key"))
        if key:
            coverage[key] = item
    return coverage


def _source_refresh_readiness_by_key(payload: Any) -> dict[str, dict[str, Any]] | None:
    if not isinstance(payload, dict):
        return None
    raw_readiness = payload.get("source_refresh")
    if not isinstance(raw_readiness, list):
        return None
    readiness: dict[str, dict[str, Any]] = {}
    for item in raw_readiness:
        if not isinstance(item, dict):
            continue
        key = _string_value(item.get("key"))
        if key:
            readiness[key] = item
    return readiness


def _schedule_items_by_source(payload: Any) -> dict[str, tuple[dict[str, Any], ...]] | None:
    if not isinstance(payload, dict):
        return None
    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        return None
    items_by_source: dict[str, list[dict[str, Any]]] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        source_keys = item.get("source_keys")
        if not isinstance(source_keys, list):
            continue
        for source_key in source_keys:
            key = _string_value(source_key)
            if key:
                items_by_source.setdefault(key, []).append(item)
    return {key: tuple(items) for key, items in items_by_source.items()}


def _schedule_item_is_neura_controlled(item: dict[str, Any]) -> bool:
    if item.get("enabled") is not True:
        return False
    if _string_value(item.get("authority_status")) != "neura_controlled":
        return False
    if _string_value(item.get("ownership_status")) not in {"matched", "neura_only"}:
        return False
    control_status = _string_value(item.get("control_status"))
    if control_status not in {"controllable", "not_enabled"}:
        return False
    if _int_value(item.get("automation_match_count")) < 1:
        return False
    if control_status == "controllable":
        return _string_value(item.get("control_key")) is not None
    detail = _string_value(item.get("detail"))
    if detail is None:
        return False
    detail = detail.lower()
    return "controls are currently off" in detail


def _is_sensitive_key(key: str) -> bool:
    if key in _SENSITIVE_KEYS:
        return True
    return key.endswith("_secret") or key.endswith("_token")


def _normalize_required(required: set[str], *, require_all: bool) -> set[str]:
    if require_all:
        return set(_ENDPOINT_KEYS)
    normalized: set[str] = set(_DEFAULT_REQUIRED_KEYS)
    for item in required:
        if item == "all":
            return set(_ENDPOINT_KEYS)
        if item not in _REQUIRE_ALIASES:
            raise ValueError(f"Unknown endpoint requirement: {item}")
        normalized.add(_REQUIRE_ALIASES[item])
    return normalized


def _normalize_source_refresh_sources(required_sources: set[str]) -> set[str]:
    normalized: set[str] = set()
    for item in required_sources:
        source = item.strip().lower()
        if source == "all":
            return set(_SOURCE_REFRESH_KEYS)
        if source not in _SOURCE_REFRESH_KEYS:
            raise ValueError(f"Unknown source-refresh requirement: {item}")
        normalized.add(source)
    return normalized


def _normalize_source_refresh_result_sources(required_sources: set[str]) -> set[str]:
    normalized: set[str] = set()
    for item in required_sources:
        source = item.strip().lower()
        if source == "all":
            return set(_SOURCE_REFRESH_RESULT_KEYS)
        if source not in _SOURCE_REFRESH_RESULT_KEYS:
            raise ValueError(f"Unknown source-refresh result requirement: {item}")
        normalized.add(source)
    return normalized


def _response_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        text = response.text.strip()
        return {"detail": text[:120] if text else response.reason_phrase}


def _response_detail(payload: Any, default: str) -> str:
    if isinstance(payload, dict):
        detail = payload.get("detail") or payload.get("message") or payload.get("status")
        if isinstance(detail, str) and detail.strip():
            return detail.strip()[:160]
    return default


def _looks_disabled(payload: Any) -> bool:
    detail = _response_detail(payload, "").lower()
    return any(term in detail for term in _DISABLED_TEXT)


def _markdown_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")[:180]


def _string_value(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _int_value(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    return 0


def _sanitize_unauthenticated_base_url(value: str) -> str:
    """Return a base URL that cannot derive HTTP auth from URL userinfo."""

    url = httpx.URL(value.rstrip("/"))
    if url.username or url.password:
        raise ValueError("unauthenticated smoke API URL must not include username or password")
    return str(url).rstrip("/")


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only readiness check for Neura unified intelligence activation. "
            "Does not call mutating routes and does not print tokens."
        )
    )
    parser.add_argument(
        "--api-url",
        default=os.getenv("NEURA_API_URL", "http://127.0.0.1:7892"),
        help="Neura API base URL. Defaults to NEURA_API_URL or local backend.",
    )
    parser.add_argument(
        "--token",
        default=os.getenv("NEURA_ADMIN_TOKEN") or os.getenv("NEURA_USER_TOKEN") or "",
        help="Bearer token. Defaults to NEURA_ADMIN_TOKEN or NEURA_USER_TOKEN.",
    )
    parser.add_argument(
        "--unauthenticated-smoke",
        action="store_true",
        help=(
            "Do not send a bearer token. Check only /health and that "
            "/api/knowledge/status rejects unauthenticated access."
        ),
    )
    parser.add_argument(
        "--require",
        action="append",
        default=[],
        choices=sorted([*set(_REQUIRE_ALIASES), "all"]),
        help="Endpoint that must return 200. Repeatable. Disabled optional endpoints are allowed.",
    )
    parser.add_argument(
        "--require-all",
        action="store_true",
        help="Require every checked endpoint to return 200.",
    )
    parser.add_argument(
        "--require-source-refresh",
        action="append",
        default=[],
        choices=sorted([*_SOURCE_REFRESH_KEYS, "all"]),
        metavar="SOURCE",
        help=(
            "Source key that must have ready source coverage and a Neura-controlled "
            "schedule ownership item before mutable source refresh activation. "
            "Repeatable; use 'all' for every known source row."
        ),
    )
    parser.add_argument(
        "--require-source-refresh-result",
        action="append",
        default=[],
        choices=sorted([*_SOURCE_REFRESH_RESULT_KEYS, "all"]),
        metavar="SOURCE",
        help=(
            "Worker-backed source key whose latest source-refresh result must be "
            "present in metadata-only operator evidence. Repeatable; use 'all' "
            "for every worker-backed source-refresh path."
        ),
    )
    parser.add_argument(
        "--require-schedule-adoption-complete",
        action="store_true",
        help=(
            "Require schedule adoption metadata to show no remaining adoption-candidate "
            "schedules. Uses only the read-only schedules endpoint."
        ),
    )
    parser.add_argument(
        "--require-data-residency",
        action="store_true",
        help=(
            "Require the data-residency policy requirement and operator evidence file to be ready."
        ),
    )
    parser.add_argument(
        "--require-credential-sync",
        action="store_true",
        help=(
            "Require metadata-only operator evidence that rollout credential/flag "
            "sync was recorded for required Railway services."
        ),
    )
    parser.add_argument(
        "--require-credential-sync-service",
        action="append",
        default=[],
        choices=sorted(_CREDENTIAL_SYNC_ALLOWED_SERVICES),
        metavar="SERVICE",
        help=(
            "Additional Railway service that must appear in metadata-only "
            "credential-sync evidence. Repeatable; useful for service-scoped "
            "build/runtime variables such as neura-share."
        ),
    )
    parser.add_argument(
        "--require-deployment-status",
        action="store_true",
        help=(
            "Require metadata-only operator evidence that required Railway "
            "deployment checks are green or intentionally no-op."
        ),
    )
    parser.add_argument(
        "--require-deployment-service",
        action="append",
        default=[],
        choices=sorted(_DEPLOYMENT_STATUS_ALLOWED_SERVICES),
        metavar="SERVICE",
        help=(
            "Additional Railway service that must appear as ready in "
            "metadata-only deployment evidence. Repeatable; useful for "
            "service-scoped rollout dependencies such as neura-share."
        ),
    )
    parser.add_argument(
        "--data-residency-evidence",
        default=os.getenv("NEURA_DATA_RESIDENCY_EVIDENCE"),
        help=(
            "Path to metadata-only JSON evidence for the approved storage boundary. "
            "Required with --require-data-residency; defaults to "
            "NEURA_DATA_RESIDENCY_EVIDENCE."
        ),
    )
    parser.add_argument(
        "--credential-sync-evidence",
        default=os.getenv("NEURA_CREDENTIAL_SYNC_EVIDENCE"),
        help=(
            "Path to metadata-only JSON evidence for Infisical/Railway credential sync. "
            "Required with --require-credential-sync or "
            "--require-credential-sync-service; defaults to NEURA_CREDENTIAL_SYNC_EVIDENCE."
        ),
    )
    parser.add_argument(
        "--deployment-status-evidence",
        default=os.getenv("NEURA_DEPLOYMENT_STATUS_EVIDENCE"),
        help=(
            "Path to metadata-only JSON evidence for Railway deployment status. "
            "Required with --require-deployment-status or "
            "--require-deployment-service; defaults to "
            "NEURA_DEPLOYMENT_STATUS_EVIDENCE."
        ),
    )
    parser.add_argument(
        "--source-refresh-result-evidence",
        default=os.getenv("NEURA_SOURCE_REFRESH_RESULT_EVIDENCE"),
        help=(
            "Path to metadata-only JSON evidence for source-refresh result counts, "
            "statuses, and provenance. Required with "
            "--require-source-refresh-result; defaults to "
            "NEURA_SOURCE_REFRESH_RESULT_EVIDENCE."
        ),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="HTTP timeout in seconds.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print machine-readable JSON instead of Markdown.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else list(argv))
    base_url = str(args.api_url).rstrip("/")
    if args.unauthenticated_smoke:
        try:
            base_url = _sanitize_unauthenticated_base_url(base_url)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        with httpx.Client(
            base_url=base_url,
            headers={"Accept": "application/json"},
            auth=None,
            timeout=args.timeout,
        ) as client:
            report = run_unauthenticated_smoke(client, base_url=base_url)
        if args.json:
            print(json.dumps(asdict(report), indent=2, sort_keys=True))
        else:
            print(render_markdown(report), end="")
        return 0 if report.ok else 1

    if not args.token:
        print(
            "error: provide --token or set NEURA_ADMIN_TOKEN/NEURA_USER_TOKEN",
            file=sys.stderr,
        )
        return 2

    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {args.token}",
    }
    try:
        with httpx.Client(base_url=base_url, headers=headers, timeout=args.timeout) as client:
            report = run_readiness_checks(
                client,
                base_url=base_url,
                required=set(args.require),
                required_source_refresh=set(args.require_source_refresh),
                required_source_refresh_results=set(args.require_source_refresh_result),
                source_refresh_result_evidence_path=args.source_refresh_result_evidence,
                require_all=args.require_all,
                require_schedule_adoption_complete=args.require_schedule_adoption_complete,
                require_data_residency=args.require_data_residency,
                data_residency_evidence_path=args.data_residency_evidence,
                require_credential_sync=args.require_credential_sync,
                credential_sync_evidence_path=args.credential_sync_evidence,
                required_credential_sync_services=set(args.require_credential_sync_service),
                require_deployment_status=args.require_deployment_status,
                deployment_status_evidence_path=args.deployment_status_evidence,
                required_deployment_services=set(args.require_deployment_service),
            )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(asdict(report), indent=2, sort_keys=True))
    else:
        print(render_markdown(report), end="")
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
