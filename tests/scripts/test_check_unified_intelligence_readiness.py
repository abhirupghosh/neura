from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import httpx


def _load_module():
    path = (
        Path(__file__).resolve().parents[2] / "scripts" / "check-unified-intelligence-readiness.py"
    )
    spec = importlib.util.spec_from_file_location("check_unified_intelligence_readiness", path)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


checker = _load_module()


def _client(handler):
    return httpx.Client(base_url="https://neura.example", transport=httpx.MockTransport(handler))


def _ok_payload() -> dict[str, object]:
    return {
        "enabled": True,
        "flags": {"intelligence": True},
        "capabilities": [],
        "items": [],
        "summary": {"total": 0},
        "policy_summary": {"ready": 4},
    }


def test_scan_payload_blocks_raw_ids_and_implementation_terms() -> None:
    findings = checker.scan_payload_for_unsafe_metadata(
        {
            "automation_id": "auto-1",
            "nested": [{"detail": "Hermes Gbrain TOKEN must-not-surface"}],
        }
    )

    assert {finding.reason for finding in findings} == {"blocked_key", "blocked_text"}
    assert ("payload.automation_id", "blocked_key", "automation_id") in {
        (finding.path, finding.reason, finding.signal) for finding in findings
    }
    assert any(finding.signal == "hermes" for finding in findings)
    assert any(finding.signal == "gbrain" for finding in findings)


def test_scan_payload_blocks_provider_secret_and_path_shapes() -> None:
    findings = checker.scan_payload_for_unsafe_metadata(
        {
            "provider_copy": "OpenAI Claude Modal Langfuse MCP should-not-surface",
            "tokens": [
                "ghp_123456789abcdefghi",
                "github_pat_123456789abcdefghi",
                "sk-proj-123456789abcdef",
                "xoxb-123456789-secret",
                "python ingest.py --token TOKEN=hidden",
            ],
            "secret_url": "https://secret.example/source?access_token=abc",
            "local_paths": [
                "/tmp/neura/private",
                "/Users/person/.secret",
                "file:///tmp/neura/private",
                r"C:\Users\person\.secret",
            ],
            "marker": "secret-value",
        }
    )

    signals = {finding.signal for finding in findings}
    assert "implementation_term" in signals
    assert "github_token" in signals
    assert "github_pat" in signals
    assert "openai_token" in signals
    assert "slack_token" in signals
    assert "token_marker" in signals
    assert "secret_marker" in signals
    assert "secret_url" in signals
    assert "local_path" in signals


def test_scan_payload_allows_memory_policy_metadata() -> None:
    findings = checker.scan_payload_for_unsafe_metadata(
        {
            "configured": True,
            "token_url_configured": True,
            "scope_configured": True,
            "client_id_suffix": "abcd",
            "policy_requirements": [
                {
                    "key": "data_residency",
                    "label": "Data residency",
                    "status": "ready",
                    "records": ["usage metadata", "token counts"],
                }
            ],
        }
    )

    assert findings == []


def test_readiness_accepts_disabled_optional_endpoint() -> None:
    seen_paths: list[str] = []
    seen_targets: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        target = request.url.path
        if request.url.query:
            target = f"{target}?{request.url.query.decode()}"
        seen_targets.append(target)
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(503, json={"detail": "Schedule ownership is disabled"})
        if request.url.path == "/api/knowledge/memory/credentials":
            return httpx.Response(503, json={"detail": "Memory credential storage is disabled"})
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(client, base_url="https://neura.example")

    assert report.ok is True
    outcomes = {result.key: result.outcome for result in report.results}
    assert outcomes["status"] == "pass"
    assert outcomes["sources"] == "pass"
    assert outcomes["activity"] == "pass"
    assert outcomes["review"] == "pass"
    assert outcomes["conversations"] == "pass"
    assert outcomes["reasoning"] == "pass"
    assert outcomes["briefs"] == "pass"
    assert outcomes["schedules"] == "disabled"
    assert outcomes["memory_credentials"] == "disabled"
    assert set(seen_paths) >= {
        "/api/knowledge/activity",
        "/api/knowledge/briefs",
        "/api/knowledge/conversations",
        "/api/knowledge/reasoning",
        "/api/knowledge/review",
        "/api/knowledge/sources",
        "/api/knowledge/status",
    }
    assert set(seen_targets) >= {
        "/api/knowledge/activity?limit=5",
        "/api/knowledge/briefs?limit=5",
        "/api/knowledge/conversations?limit=5",
        "/api/knowledge/reasoning?limit=5",
    }


def test_readiness_requires_read_only_endpoints_by_default() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/review":
            return httpx.Response(503, json={"detail": "Review queue is disabled"})
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(client, base_url="https://neura.example")

    status = next(result for result in report.results if result.key == "review")
    assert report.ok is False
    assert status.required is True
    assert status.outcome == "fail"


def test_readiness_fails_when_required_endpoint_is_disabled() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(503, json={"detail": "Schedule ownership is disabled"})
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required={"schedules"},
        )

    schedules = next(result for result in report.results if result.key == "schedules")
    assert report.ok is False
    assert schedules.required is True
    assert schedules.outcome == "fail"


def test_readiness_fails_on_metadata_safety_findings() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/status":
            return httpx.Response(200, json={"run_id": "run-1"})
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(client, base_url="https://neura.example")

    status = next(result for result in report.results if result.key == "status")
    assert report.ok is False
    assert status.outcome == "fail"
    assert status.findings[0].signal == "run_id"


def test_render_markdown_does_not_include_token() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        client.headers["Authorization"] = "Bearer secret-token"
        report = checker.run_readiness_checks(client, base_url="https://neura.example")

    markdown = checker.render_markdown(report)
    assert "secret-token" not in markdown
    assert "https://neura.example" in markdown
