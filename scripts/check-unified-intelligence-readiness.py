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
    }
)
_REQUIRE_ALIASES = {
    "activity": "activity",
    "briefs": "briefs",
    "conversations": "conversations",
    "memory": "memory_credentials",
    "memory-credentials": "memory_credentials",
    "memory_credentials": "memory_credentials",
    "reasoning": "reasoning",
    "review": "review",
    "schedules": "schedules",
    "sources": "sources",
    "status": "status",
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
    findings: list[SafetyFinding] = field(default_factory=list)


@dataclass(frozen=True)
class ReadinessReport:
    """Aggregate result for the activation preflight."""

    ok: bool
    base_url: str
    required: list[str]
    results: list[EndpointResult]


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
    require_all: bool = False,
) -> ReadinessReport:
    """Run all read-only activation checks and return a secrets-free report."""

    required_keys = _normalize_required(required or set(), require_all=require_all)
    results = [
        _check_endpoint(
            client,
            endpoint,
            required=endpoint.key in required_keys,
        )
        for endpoint in ENDPOINTS
    ]
    return ReadinessReport(
        ok=all(result.outcome in {"pass", "disabled"} for result in results),
        base_url=base_url.rstrip("/"),
        required=sorted(required_keys),
        results=results,
    )


def render_markdown(report: ReadinessReport) -> str:
    """Render a compact report safe to paste into a PR or incident note."""

    lines = [
        "# Unified Intelligence Activation Readiness",
        "",
        f"- Status: `{'pass' if report.ok else 'fail'}`",
        f"- Base URL: `{report.base_url}`",
        f"- Required endpoints: `{', '.join(report.required)}`",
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
    detail = _response_detail(payload, endpoint.description)
    if findings:
        outcome = "fail"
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
        findings=findings,
    )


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
    if not args.token:
        print(
            "error: provide --token or set NEURA_ADMIN_TOKEN/NEURA_USER_TOKEN",
            file=sys.stderr,
        )
        return 2

    base_url = str(args.api_url).rstrip("/")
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
                require_all=args.require_all,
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
