from __future__ import annotations

import importlib.util
import json
import sys
from dataclasses import asdict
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


def _status_payload(
    *,
    source_key: str = "github",
    ingest_status: str = "ready",
    knowledge_status: str = "ready",
    managed_automation_count: int = 1,
) -> dict[str, object]:
    return {
        **_ok_payload(),
        "source_coverage": [
            {
                "key": source_key,
                "label": "GitHub pull requests",
                "scope": "organization",
                "ingest_status": ingest_status,
                "knowledge_status": knowledge_status,
                "managed_automation_count": managed_automation_count,
                "managed_automation_names": ["Pull request refresh"],
                "signals": ["pull requests"],
                "detail": "Pull request activity links review discussions to Neura knowledge.",
            }
        ],
    }


def _sources_payload(
    *,
    source_key: str = "github",
    status: str = "configured",
    detail: str = "One registered manual source refresh row is ready.",
) -> dict[str, object]:
    return {
        **_ok_payload(),
        "sources": [],
        "source_refresh": [
            {
                "key": source_key,
                "status": status,
                "configured_count": 1 if status == "configured" else 0,
                "metadata_only_count": 0,
                "manual_request_count": 1 if status == "configured" else 0,
                "needs_review_count": 0 if status == "configured" else 1,
                "detail": detail,
            }
        ],
        "unavailable": [],
    }


def _schedules_payload(
    *,
    source_key: str = "github",
    authority_status: str = "neura_controlled",
    ownership_status: str = "matched",
    control_status: str = "not_enabled",
    automation_match_count: int = 1,
    control_key: str | None = None,
    enabled: bool = True,
    detail: str = "Matched to one Neura automation; controls are currently off.",
) -> dict[str, object]:
    return {
        "enabled": True,
        "status": "ready",
        "summary": {
            "total": 1,
            "neura_controlled": 1 if authority_status == "neura_controlled" else 0,
            "adoption_candidates": 1 if authority_status == "adoption_candidate" else 0,
            "needs_review": 1 if authority_status == "needs_review" else 0,
            "observed_only": 1 if authority_status == "observed_only" else 0,
            "controllable": 0,
            "not_controllable": 1,
        },
        "items": [
            {
                "key": "pull-request-refresh",
                "name": "Pull request refresh",
                "scope": "organization",
                "source_keys": [source_key],
                "source_labels": ["GitHub pull requests"],
                "schedule": "0 7 * * *",
                "enabled": enabled,
                "ownership_status": ownership_status,
                "authority_status": authority_status,
                "control_status": control_status,
                "control_key": control_key,
                "automation_match_count": automation_match_count,
                "detail": detail,
            }
        ],
        "unavailable": [],
    }


def _memory_credentials_payload(
    *,
    data_residency_status: str = "ready",
) -> dict[str, object]:
    return {
        "configured": True,
        "revoked": False,
        "token_url_configured": True,
        "scope_configured": True,
        "client_id_suffix": "abcd",
        "policy_requirements": [
            {
                "key": "credential_provisioning",
                "label": "Credential provisioning",
                "status": "ready",
                "detail": "Stored access is configured for runtime use.",
            },
            {
                "key": "timeout_posture",
                "label": "Timeout posture",
                "status": "ready",
                "detail": "Memory answers use Neura request timeouts.",
            },
            {
                "key": "audit_trail",
                "label": "Audit trail",
                "status": "ready",
                "detail": "Control activity metadata is available.",
            },
            {
                "key": "data_residency",
                "label": "Data residency",
                "status": data_residency_status,
                "detail": "Approved Neura residency boundary covers storage classes.",
            },
        ],
        "policy_summary": {
            "total": 4,
            "ready": 4 if data_residency_status == "ready" else 3,
            "needs_setup": 0,
            "needs_review": 0 if data_residency_status == "ready" else 1,
            "next_review": "none" if data_residency_status == "ready" else "data_residency_review",
        },
    }


def _data_residency_evidence_payload(
    *,
    storage_classes: list[str] | None = None,
) -> dict[str, object]:
    return {
        "artifact_storage": {
            "hosting": "neura_hosted_s3",
            "lifecycle_policy": "ready",
        },
        "database_storage": {
            "storage_classes": storage_classes
            or [
                "audit_state",
                "citations",
                "indexes",
                "metadata",
                "normalized_content",
                "structured_records",
            ],
        },
        "retention_policy": {"status": "ready"},
        "provenance": {"status": "ready"},
        "credential_storage": {"encrypted_at_rest": True},
        "product_surface": {"provider_neutral": True},
    }


def _credential_sync_evidence_payload(
    *,
    services: list[str] | None = None,
) -> dict[str, object]:
    return {
        "sync": {
            "dry_run": "passed",
            "apply": "applied",
        },
        "record": {
            "timestamp_recorded": True,
            "operator_recorded": True,
        },
        "targets": {
            "services": services or ["neura-api", "neura-worker"],
        },
        "secret_material": {
            "values_excluded": True,
        },
    }


def _deployment_status_evidence_payload(
    *,
    ready: list[str] | None = None,
    failed: list[str] | None = None,
    share_service: dict[str, object] | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "record": {
            "timestamp_recorded": True,
            "operator_recorded": True,
        },
        "services": {
            "ready": ready or ["neura-api", "neura-worker", "neura-frontend"],
            "failed": failed or [],
        },
        "content_boundary": {
            "logs_excluded": True,
            "deployment_urls_excluded": True,
            "secret_values_excluded": True,
        },
    }
    if share_service is not None:
        payload["share_service"] = share_service
    return payload


def _source_refresh_result_evidence_payload(
    *,
    completed: list[str] | None = None,
    failed: list[str] | None = None,
    meeting_scope: dict[str, object] | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "record": {
            "timestamp_recorded": True,
            "operator_recorded": True,
        },
        "sources": {
            "completed": completed or ["github", "linear", "notion"],
            "failed": failed or [],
        },
        "results": {
            "counts_recorded": True,
            "statuses_recorded": True,
            "provenance_recorded": True,
        },
        "content_boundary": {
            "raw_content_excluded": True,
            "raw_ids_excluded": True,
            "secret_values_excluded": True,
            "provider_payloads_excluded": True,
            "local_paths_excluded": True,
        },
    }
    if meeting_scope is not None:
        payload["meeting_scope"] = meeting_scope
    return payload


def _write_json(path: Path, payload: dict[str, object]) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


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
    assert outcomes["store"] == "pass"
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
        "/api/knowledge/store",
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


def test_readiness_requires_knowledge_store_by_default() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/store":
            return httpx.Response(503, json={"detail": "Knowledge store is disabled"})
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(client, base_url="https://neura.example")

    store = next(result for result in report.results if result.key == "store")
    assert report.ok is False
    assert store.required is True
    assert store.outcome == "fail"


def test_readiness_fails_when_required_endpoint_reports_unavailable_metadata() -> None:
    required_endpoints = [
        endpoint for endpoint in checker.ENDPOINTS if endpoint.key in checker._DEFAULT_REQUIRED_KEYS
    ]

    for endpoint in required_endpoints:
        target_path = endpoint.path.split("?", maxsplit=1)[0]

        def handler(
            request: httpx.Request,
            *,
            target_path: str = target_path,
        ) -> httpx.Response:
            if request.url.path == target_path:
                return httpx.Response(
                    200,
                    json={**_ok_payload(), "unavailable": ["metadata_store"]},
                )
            return httpx.Response(
                200,
                json=_ok_payload(),
            )

        with _client(handler) as client:
            report = checker.run_readiness_checks(client, base_url="https://neura.example")

        result = next(result for result in report.results if result.key == endpoint.key)
        assert report.ok is False
        assert result.required is True
        assert result.outcome == "fail"
        assert result.detail == f"{endpoint.description.rstrip('.')} is unavailable"


def test_readiness_fails_when_optional_endpoint_is_required_and_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path in {
            "/api/knowledge/schedules",
            "/api/knowledge/memory/credentials",
        }:
            return httpx.Response(
                200,
                json={**_ok_payload(), "unavailable": ["metadata_store"]},
            )
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required={"schedules", "memory_credentials"},
        )

    outcomes = {result.key: result.outcome for result in report.results}
    assert report.ok is False
    assert outcomes["schedules"] == "fail"
    assert outcomes["memory_credentials"] == "fail"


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
    assert status.detail == "metadata safety scan failed"
    assert status.findings[0].signal == "run_id"


def test_json_report_redacts_detail_when_safety_findings_exist() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/status":
            return httpx.Response(
                503,
                json={"detail": "Bearer should-not-surface TOKEN=/tmp/private"},
            )
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(client, base_url="https://neura.example")

    status = next(result for result in report.results if result.key == "status")
    serialized = asdict(report)
    serialized_text = repr(serialized)
    assert report.ok is False
    assert status.outcome == "fail"
    assert status.detail == "metadata safety scan failed"
    assert "Bearer should-not-surface TOKEN=/tmp/private" not in serialized_text
    assert any(finding.reason == "blocked_text" for finding in status.findings)


def test_readiness_counts_unavailable_metadata_entries() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/store":
            return httpx.Response(
                200,
                json={**_ok_payload(), "unavailable": ["source_a", "source_b"]},
            )
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(client, base_url="https://neura.example")

    store = next(result for result in report.results if result.key == "store")
    assert report.ok is False
    assert store.outcome == "fail"
    assert store.unavailable_count == 2


def test_render_markdown_does_not_include_token() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        client.headers["Authorization"] = "Bearer secret-token"
        report = checker.run_readiness_checks(client, base_url="https://neura.example")

    markdown = checker.render_markdown(report)
    assert "secret-token" not in markdown
    assert "https://neura.example" in markdown


def test_unauthenticated_smoke_passes_health_and_auth_guard() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/api/knowledge/status":
            return httpx.Response(401, json={"detail": "Invalid or missing API token"})
        return httpx.Response(404, json={"detail": "not found"})

    with _client(handler) as client:
        report = checker.run_unauthenticated_smoke(client, base_url="https://neura.example")

    outcomes = {result.key: result.outcome for result in report.results}
    assert report.ok is True
    assert report.required == ["unauthenticated_smoke"]
    assert outcomes == {"health": "pass", "knowledge_auth_guard": "pass"}
    markdown = checker.render_markdown(report)
    assert "Invalid or missing API token" not in markdown
    assert "knowledge status rejects unauthenticated requests" in markdown


def test_unauthenticated_smoke_fails_when_knowledge_status_is_public() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/api/knowledge/status":
            return httpx.Response(200, json=_ok_payload())
        return httpx.Response(404, json={"detail": "not found"})

    with _client(handler) as client:
        report = checker.run_unauthenticated_smoke(client, base_url="https://neura.example")

    result = next(result for result in report.results if result.key == "knowledge_auth_guard")
    assert report.ok is False
    assert result.status_code == 200
    assert result.outcome == "fail"
    assert result.detail == "knowledge status allowed unauthenticated access"


def test_unauthenticated_smoke_parser_flag_does_not_require_token(monkeypatch) -> None:
    monkeypatch.delenv("NEURA_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("NEURA_USER_TOKEN", raising=False)
    args = checker._parse_args(["--unauthenticated-smoke"])

    assert args.unauthenticated_smoke is True
    assert args.token == ""


def test_unauthenticated_smoke_rejects_url_userinfo(capsys) -> None:
    result = checker.main(
        [
            "--api-url",
            "https://user:pass@neura.example",
            "--unauthenticated-smoke",
            "--json",
        ]
    )

    captured = capsys.readouterr()
    assert result == 2
    assert "must not include username or password" in captured.err
    assert "user:pass" not in captured.err
    assert captured.out == ""


def test_cli_deployment_status_flags_use_env_evidence_path(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    evidence_path = _write_json(
        tmp_path / "deployment-status.json",
        _deployment_status_evidence_payload(
            ready=["neura-api", "neura-worker", "neura-frontend", "neura-share"],
            share_service={
                "config_as_code_path_verified": True,
                "watch_patterns_verified": True,
                "docs_only_noop_verified": True,
            },
        ),
    )
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.method != "GET":
            return httpx.Response(500, json={"detail": "unexpected mutation"})
        return httpx.Response(200, json=_ok_payload())

    real_client = httpx.Client

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            self.client = real_client(
                base_url=kwargs["base_url"],
                headers=kwargs["headers"],
                timeout=kwargs["timeout"],
                transport=httpx.MockTransport(handler),
            )

        def __enter__(self):
            return self.client.__enter__()

        def __exit__(self, exc_type, exc, tb):
            return self.client.__exit__(exc_type, exc, tb)

    monkeypatch.setenv("NEURA_ADMIN_TOKEN", "test-admin-token")
    monkeypatch.setenv("NEURA_DEPLOYMENT_STATUS_EVIDENCE", str(evidence_path))
    monkeypatch.setattr(checker.httpx, "Client", FakeClient)

    result = checker.main(
        [
            "--api-url",
            "https://neura.example",
            "--require-deployment-status",
            "--require-deployment-service",
            "neura-share",
            "--json",
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    deployment = next(item for item in payload["results"] if item["key"] == "deployment_status")
    assert deployment["outcome"] == "pass"
    assert "deployment_status" in payload["required"]
    assert seen_paths
    assert "test-admin-token" not in captured.out
    assert str(evidence_path) not in captured.out


def test_source_refresh_requirement_uses_read_only_status_metadata() -> None:
    seen_methods: list[str] = []
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_methods.append(request.method)
        seen_paths.append(request.url.path)
        if request.method != "GET":
            return httpx.Response(500, json={"detail": "unexpected mutation"})
        if request.url.path == "/api/knowledge/status":
            return httpx.Response(200, json=_status_payload())
        if request.url.path == "/api/knowledge/sources":
            return httpx.Response(200, json=_sources_payload())
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(200, json=_schedules_payload())
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh={"github"},
        )

    result = next(result for result in report.results if result.key == "source_refresh:github")
    assert report.ok is True
    assert result.required is True
    assert result.outcome == "pass"
    assert result.path == (
        "/api/knowledge/status#source_coverage[github],"
        "/api/knowledge/sources#source_refresh[github],"
        "/api/knowledge/schedules#items[github]"
    )
    assert set(seen_methods) == {"GET"}
    assert "/api/knowledge/status" in seen_paths
    assert "/api/knowledge/sources" in seen_paths
    assert all("refresh" not in path for path in seen_paths)
    assert "source_refresh:github" in report.required


def test_source_refresh_requirement_fails_on_intermediate_unavailable_metadata() -> None:
    cases = {
        "/api/knowledge/status": (
            {**_status_payload(), "unavailable": ["source_events"]},
            "status endpoint reports unavailable metadata",
        ),
        "/api/knowledge/sources": (
            {**_sources_payload(), "unavailable": ["automation_registry"]},
            "source readiness reports unavailable metadata",
        ),
        "/api/knowledge/schedules": (
            {**_schedules_payload(), "unavailable": ["automation_registry"]},
            "schedule ownership reports unavailable metadata",
        ),
    }

    for path, (payload, expected_detail) in cases.items():

        def handler(
            request: httpx.Request,
            *,
            path: str = path,
            payload: dict[str, object] = payload,
        ) -> httpx.Response:
            if request.url.path == path:
                return httpx.Response(200, json=payload)
            if request.url.path == "/api/knowledge/status":
                return httpx.Response(200, json=_status_payload())
            if request.url.path == "/api/knowledge/sources":
                return httpx.Response(200, json=_sources_payload())
            if request.url.path == "/api/knowledge/schedules":
                return httpx.Response(200, json=_schedules_payload())
            return httpx.Response(200, json=_ok_payload())

        with _client(handler) as client:
            report = checker.run_readiness_checks(
                client,
                base_url="https://neura.example",
                required_source_refresh={"github"},
            )

        result = next(result for result in report.results if result.key == "source_refresh:github")
        assert report.ok is False
        assert result.outcome == "fail"
        assert result.detail == expected_detail


def test_source_refresh_requirement_fails_without_registered_source_refresh_row() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/status":
            return httpx.Response(200, json=_status_payload())
        if request.url.path == "/api/knowledge/sources":
            return httpx.Response(
                200,
                json=_sources_payload(
                    status="missing",
                    detail="No registered source refresh row is ready for this source.",
                ),
            )
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(200, json=_schedules_payload())
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh={"github"},
        )

    result = next(result for result in report.results if result.key == "source_refresh:github")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "No registered source refresh row is ready for this source."


def test_source_refresh_requirement_fails_when_readiness_key_is_missing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/status":
            return httpx.Response(200, json=_status_payload())
        if request.url.path == "/api/knowledge/sources":
            return httpx.Response(200, json=_sources_payload(source_key="linear"))
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(200, json=_schedules_payload())
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh={"github"},
        )

    result = next(result for result in report.results if result.key == "source_refresh:github")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "source refresh readiness is missing"


def test_source_refresh_requirement_fails_without_neura_automation_row() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/status":
            return httpx.Response(200, json=_status_payload())
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(200, json={**_schedules_payload(), "items": []})
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh={"github"},
        )

    result = next(result for result in report.results if result.key == "source_refresh:github")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "no Neura-controlled schedule item covers this source"


def test_source_refresh_requirement_fails_for_paused_schedule_item() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/status":
            return httpx.Response(200, json=_status_payload())
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(200, json=_schedules_payload(enabled=False))
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh={"github"},
        )

    result = next(result for result in report.results if result.key == "source_refresh:github")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "no Neura-controlled schedule item covers this source"


def test_source_refresh_requirement_fails_for_pending_schedule_handoff() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/status":
            return httpx.Response(200, json=_status_payload())
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(
                200,
                json=_schedules_payload(
                    detail="Adopted into Neura; execution handoff is pending.",
                ),
            )
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh={"github"},
        )

    result = next(result for result in report.results if result.key == "source_refresh:github")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "no Neura-controlled schedule item covers this source"


def test_source_refresh_requirement_fails_for_unknown_not_enabled_reason() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/status":
            return httpx.Response(200, json=_status_payload())
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(
                200,
                json=_schedules_payload(
                    detail="Matched to one Neura automation.",
                ),
            )
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh={"github"},
        )

    result = next(result for result in report.results if result.key == "source_refresh:github")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "no Neura-controlled schedule item covers this source"


def test_source_refresh_requirement_accepts_controllable_schedule_item() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/status":
            return httpx.Response(200, json=_status_payload())
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(
                200,
                json=_schedules_payload(
                    control_status="controllable",
                    control_key="pull-request-refresh",
                    detail="Matched to one Neura automation; schedule control can target this row.",
                ),
            )
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh={"github"},
        )

    result = next(result for result in report.results if result.key == "source_refresh:github")
    assert report.ok is True
    assert result.outcome == "pass"


def test_schedule_adoption_complete_requirement_uses_read_only_schedule_metadata() -> None:
    seen_methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_methods.append(request.method)
        if request.method != "GET":
            return httpx.Response(500, json={"detail": "unexpected mutation"})
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(
                200,
                json=_schedules_payload(
                    authority_status="neura_controlled",
                    ownership_status="matched",
                    control_status="not_enabled",
                    detail="Matched to one Neura automation; controls are currently off.",
                ),
            )
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_schedule_adoption_complete=True,
        )

    result = next(result for result in report.results if result.key == "schedule_adoption_complete")
    assert report.ok is True
    assert result.required is True
    assert result.outcome == "pass"
    assert set(seen_methods) == {"GET"}
    assert "schedule_adoption_complete" in report.required


def test_schedule_adoption_complete_requirement_fails_with_remaining_candidates() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(
                200,
                json=_schedules_payload(
                    authority_status="adoption_candidate",
                    ownership_status="visible_only",
                    control_status="visible_only",
                    automation_match_count=0,
                    detail="Visible schedule can be adopted after review.",
                ),
            )
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_schedule_adoption_complete=True,
        )

    result = next(result for result in report.results if result.key == "schedule_adoption_complete")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "1 adoption candidate schedule remains unmigrated"


def test_schedule_adoption_complete_requirement_fails_on_summary_candidates() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(
                200,
                json={
                    **_schedules_payload(),
                    "summary": {
                        "total": 2,
                        "neura_controlled": 1,
                        "adoption_candidates": 2,
                    },
                    "items": [],
                },
            )
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_schedule_adoption_complete=True,
        )

    result = next(result for result in report.results if result.key == "schedule_adoption_complete")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "2 adoption candidate schedules remain unmigrated"


def test_schedule_adoption_complete_requirement_fails_when_summary_count_is_missing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(
                200,
                json={
                    **_schedules_payload(),
                    "summary": {"total": 0},
                    "items": [],
                },
            )
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_schedule_adoption_complete=True,
        )

    result = next(result for result in report.results if result.key == "schedule_adoption_complete")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "schedule adoption metadata is missing"


def test_schedule_adoption_complete_requirement_fails_when_items_are_missing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/schedules":
            payload = _schedules_payload()
            payload.pop("items")
            return httpx.Response(200, json=payload)
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_schedule_adoption_complete=True,
        )

    result = next(result for result in report.results if result.key == "schedule_adoption_complete")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "schedule adoption metadata is missing"


def test_data_residency_requirement_uses_read_only_memory_policy_and_evidence_metadata(
    tmp_path: Path,
) -> None:
    seen_methods: list[str] = []
    evidence_path = _write_json(
        tmp_path / "data-residency.json",
        _data_residency_evidence_payload(),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen_methods.append(request.method)
        if request.method != "GET":
            return httpx.Response(500, json={"detail": "unexpected mutation"})
        if request.url.path == "/api/knowledge/memory/credentials":
            return httpx.Response(200, json=_memory_credentials_payload())
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_data_residency=True,
            data_residency_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "data_residency")
    assert report.ok is True
    assert result.required is True
    assert result.outcome == "pass"
    assert result.path == (
        "/api/knowledge/memory/credentials#policy_requirements[data_residency],"
        "operator_evidence#data_residency"
    )
    assert set(seen_methods) == {"GET"}
    assert "data_residency" in report.required


def test_data_residency_requirement_fails_without_evidence_file() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/memory/credentials":
            return httpx.Response(200, json=_memory_credentials_payload())
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_data_residency=True,
        )

    result = next(result for result in report.results if result.key == "data_residency")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.path == "operator_evidence#data_residency"
    assert result.detail == "data residency evidence file is required"


def test_data_residency_requirement_fails_when_policy_is_not_ready() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/memory/credentials":
            return httpx.Response(
                200,
                json=_memory_credentials_payload(data_residency_status="needs_review"),
            )
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_data_residency=True,
        )

    result = next(result for result in report.results if result.key == "data_residency")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "data residency policy is needs_review"


def test_data_residency_requirement_fails_when_evidence_is_incomplete(tmp_path: Path) -> None:
    evidence_path = _write_json(
        tmp_path / "data-residency.json",
        _data_residency_evidence_payload(storage_classes=["metadata"]),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/memory/credentials":
            return httpx.Response(200, json=_memory_credentials_payload())
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_data_residency=True,
            data_residency_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "data_residency")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.path == "operator_evidence#data_residency"
    assert result.detail == "data residency evidence is missing storage class audit_state"


def test_data_residency_requirement_rejects_unexpected_evidence_fields(
    tmp_path: Path,
) -> None:
    evidence = _data_residency_evidence_payload()
    artifact_storage = evidence["artifact_storage"]
    assert isinstance(artifact_storage, dict)
    artifact_storage["client_secret"] = "internal-rollout-bucket"
    evidence_path = _write_json(tmp_path / "data-residency.json", evidence)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/memory/credentials":
            return httpx.Response(200, json=_memory_credentials_payload())
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_data_residency=True,
            data_residency_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "data_residency")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "data residency evidence contains unsupported fields"
    assert result.findings == []
    assert "client_secret" not in repr(asdict(report))
    assert "internal-rollout-bucket" not in repr(asdict(report))


def test_data_residency_requirement_rejects_extra_storage_classes(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "data-residency.json",
        _data_residency_evidence_payload(
            storage_classes=[
                "audit_state",
                "citations",
                "indexes",
                "metadata",
                "normalized_content",
                "raw_provider_payloads",
                "structured_records",
            ],
        ),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/memory/credentials":
            return httpx.Response(200, json=_memory_credentials_payload())
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_data_residency=True,
            data_residency_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "data_residency")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "data residency evidence contains unsupported storage classes"
    assert result.findings == []
    assert "raw_provider_payloads" not in repr(asdict(report))


def test_data_residency_requirement_rejects_invalid_storage_classes(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "data-residency.json",
        _data_residency_evidence_payload(
            storage_classes=[
                "audit_state",
                "citations",
                "indexes",
                "metadata",
                "normalized_content",
                "structured_records",
                {"raw": "content"},
            ],
        ),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/memory/credentials":
            return httpx.Response(200, json=_memory_credentials_payload())
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_data_residency=True,
            data_residency_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "data_residency")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "data residency evidence contains invalid storage class"


def test_data_residency_requirement_fails_when_policy_is_missing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/memory/credentials":
            return httpx.Response(
                200,
                json={**_memory_credentials_payload(), "policy_requirements": []},
            )
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_data_residency=True,
        )

    result = next(result for result in report.results if result.key == "data_residency")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "data residency policy requirement is missing"


def test_credential_sync_requirement_uses_metadata_only_operator_evidence(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "credential-sync.json",
        _credential_sync_evidence_payload(),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            return httpx.Response(500, json={"detail": "unexpected mutation"})
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_credential_sync=True,
            credential_sync_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "credential_sync")
    assert report.ok is True
    assert result.required is True
    assert result.status_code is None
    assert result.outcome == "pass"
    assert result.path == "operator_evidence#credential_sync"
    assert result.detail == "credential sync evidence is ready"
    assert "credential_sync" in report.required


def test_credential_sync_requirement_fails_without_evidence_file() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_credential_sync=True,
        )

    result = next(result for result in report.results if result.key == "credential_sync")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.path == "operator_evidence#credential_sync"
    assert result.detail == "credential sync evidence file is required"


def test_credential_sync_requirement_is_default_off(tmp_path: Path) -> None:
    evidence_path = tmp_path / "credential-sync.json"
    evidence_path.write_text('{"client_secret":"should-not-surface"}', encoding="utf-8")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            credential_sync_evidence_path=str(evidence_path),
        )

    assert report.ok is True
    assert "credential_sync" not in report.required
    assert all(result.key != "credential_sync" for result in report.results)
    assert "should-not-surface" not in repr(asdict(report))


def test_credential_sync_requirement_rejects_invalid_json_without_echoing_contents(
    tmp_path: Path,
) -> None:
    evidence_path = tmp_path / "credential-sync.json"
    evidence_path.write_text('{"client_secret":"should-not-surface"', encoding="utf-8")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_credential_sync=True,
            credential_sync_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "credential_sync")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "credential sync evidence JSON is invalid"
    assert result.findings == []
    assert "client_secret" not in repr(asdict(report))
    assert "should-not-surface" not in repr(asdict(report))


def test_credential_sync_requirement_rejects_unexpected_evidence_fields(
    tmp_path: Path,
) -> None:
    evidence = _credential_sync_evidence_payload()
    sync = evidence["sync"]
    assert isinstance(sync, dict)
    sync["client_secret"] = "infisical-secret-name"
    evidence_path = _write_json(tmp_path / "credential-sync.json", evidence)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_credential_sync=True,
            credential_sync_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "credential_sync")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "credential sync evidence contains unsupported fields"
    assert result.findings == []
    assert "client_secret" not in repr(asdict(report))
    assert "infisical-secret-name" not in repr(asdict(report))


def test_credential_sync_requirement_rejects_unsupported_services(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "credential-sync.json",
        _credential_sync_evidence_payload(
            services=["neura-api", "neura-worker", "secret-production-service"],
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_credential_sync=True,
            credential_sync_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "credential_sync")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "credential sync evidence contains unsupported services"
    assert result.findings == []
    assert "secret-production-service" not in repr(asdict(report))


def test_credential_sync_requirement_requires_api_and_worker_services(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "credential-sync.json",
        _credential_sync_evidence_payload(services=["neura-api"]),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_credential_sync=True,
            credential_sync_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "credential_sync")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "credential sync evidence is missing required services"


def test_credential_sync_requirement_can_require_share_service(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "credential-sync.json",
        _credential_sync_evidence_payload(),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            credential_sync_evidence_path=str(evidence_path),
            required_credential_sync_services={"neura-share"},
        )

    result = next(result for result in report.results if result.key == "credential_sync")
    assert report.ok is False
    assert "credential_sync" in report.required
    assert result.required is True
    assert result.outcome == "fail"
    assert result.detail == "credential sync evidence is missing required services"


def test_credential_sync_requirement_accepts_required_share_service(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "credential-sync.json",
        _credential_sync_evidence_payload(
            services=["neura-api", "neura-worker", "neura-share"],
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            credential_sync_evidence_path=str(evidence_path),
            required_credential_sync_services={"neura-share"},
        )

    result = next(result for result in report.results if result.key == "credential_sync")
    assert report.ok is True
    assert result.required is True
    assert result.outcome == "pass"
    assert result.detail == "credential sync evidence is ready"


def test_deployment_status_requirement_uses_metadata_only_operator_evidence(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "deployment-status.json",
        _deployment_status_evidence_payload(),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            return httpx.Response(500, json={"detail": "unexpected mutation"})
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_deployment_status=True,
            deployment_status_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is True
    assert result.required is True
    assert result.status_code is None
    assert result.outcome == "pass"
    assert result.path == "operator_evidence#deployment_status"
    assert result.detail == "deployment status evidence is ready"
    assert "deployment_status" in report.required


def test_deployment_status_requirement_fails_without_evidence_file() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_deployment_status=True,
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.path == "operator_evidence#deployment_status"
    assert result.detail == "deployment status evidence file is required"


def test_deployment_status_requirement_is_default_off(tmp_path: Path) -> None:
    evidence_path = tmp_path / "deployment-status.json"
    evidence_path.write_text('{"deployment_url":"should-not-surface"}', encoding="utf-8")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            deployment_status_evidence_path=str(evidence_path),
        )

    assert report.ok is True
    assert "deployment_status" not in report.required
    assert all(result.key != "deployment_status" for result in report.results)
    assert "should-not-surface" not in repr(asdict(report))


def test_deployment_status_requirement_rejects_invalid_json_without_echoing_contents(
    tmp_path: Path,
) -> None:
    evidence_path = tmp_path / "deployment-status.json"
    evidence_path.write_text('{"deployment_url":"should-not-surface"', encoding="utf-8")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_deployment_status=True,
            deployment_status_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "deployment status evidence JSON is invalid"
    assert result.findings == []
    assert "deployment_url" not in repr(asdict(report))
    assert "should-not-surface" not in repr(asdict(report))


def test_deployment_status_requirement_rejects_unexpected_evidence_fields(
    tmp_path: Path,
) -> None:
    evidence = _deployment_status_evidence_payload()
    services = evidence["services"]
    assert isinstance(services, dict)
    services["deployment_url"] = "https://secret.example/deployment"
    evidence_path = _write_json(tmp_path / "deployment-status.json", evidence)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_deployment_status=True,
            deployment_status_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "deployment status evidence contains unsupported fields"
    assert result.findings == []
    assert "deployment_url" not in repr(asdict(report))
    assert "secret.example" not in repr(asdict(report))


def test_deployment_status_requirement_rejects_unsupported_services(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "deployment-status.json",
        _deployment_status_evidence_payload(
            ready=["neura-api", "neura-worker", "secret-production-service"],
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_deployment_status=True,
            deployment_status_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "deployment status evidence contains unsupported services"
    assert result.findings == []
    assert "secret-production-service" not in repr(asdict(report))


def test_deployment_status_requirement_rejects_unsupported_failed_services(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "deployment-status.json",
        _deployment_status_evidence_payload(
            failed=["secret-production-service"],
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_deployment_status=True,
            deployment_status_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "deployment status evidence contains unsupported services"
    assert result.findings == []
    assert "secret-production-service" not in repr(asdict(report))


def test_deployment_status_requirement_requires_core_services(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "deployment-status.json",
        _deployment_status_evidence_payload(ready=["neura-api", "neura-worker"]),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_deployment_status=True,
            deployment_status_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is False
    assert result.outcome == "fail"
    assert (
        result.detail == "deployment status evidence is missing required services: neura-frontend"
    )


def test_deployment_status_requirement_can_require_share_service(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "deployment-status.json",
        _deployment_status_evidence_payload(),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            deployment_status_evidence_path=str(evidence_path),
            required_deployment_services={"neura-share"},
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is False
    assert "deployment_status" in report.required
    assert result.required is True
    assert result.outcome == "fail"
    assert result.detail == "deployment status evidence is missing required services: neura-share"


def test_deployment_status_requirement_accepts_required_share_service(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "deployment-status.json",
        _deployment_status_evidence_payload(
            ready=["neura-api", "neura-worker", "neura-frontend", "neura-share"],
            share_service={
                "config_as_code_path_verified": True,
                "watch_patterns_verified": True,
                "docs_only_noop_verified": True,
            },
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            deployment_status_evidence_path=str(evidence_path),
            required_deployment_services={"neura-share"},
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is True
    assert result.required is True
    assert result.outcome == "pass"
    assert result.detail == "deployment status evidence is ready"


def test_deployment_status_requirement_accepts_sanitized_share_watch_pattern_check(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "deployment-status.json",
        _deployment_status_evidence_payload(
            ready=["neura-api", "neura-worker", "neura-frontend", "neura-share"],
            share_service={
                "config_as_code_path_verified": True,
                "watch_patterns_verified": True,
                "docs_only_noop_verified": True,
                "watch_pattern_check": {
                    "changed_file_count": 11,
                    "matched_file_count": 0,
                    "should_deploy": False,
                    "matched_paths_excluded": True,
                    "unmatched_paths_excluded": True,
                },
            },
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            deployment_status_evidence_path=str(evidence_path),
            required_deployment_services={"neura-share"},
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is True
    assert result.outcome == "pass"


def test_deployment_status_requirement_rejects_raw_share_watch_pattern_report(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "deployment-status.json",
        _deployment_status_evidence_payload(
            ready=["neura-api", "neura-worker", "neura-frontend", "neura-share"],
            share_service={
                "config_as_code_path_verified": True,
                "watch_patterns_verified": True,
                "docs_only_noop_verified": True,
                "watch_pattern_check": {
                    "changed_file_count": 1,
                    "matched": [{"path": "src/neura/share/app.py"}],
                    "should_deploy": True,
                },
            },
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            deployment_status_evidence_path=str(evidence_path),
            required_deployment_services={"neura-share"},
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is False
    assert result.outcome == "fail"
    assert (
        result.detail
        == "deployment status evidence contains unsupported share watch-pattern fields"
    )


def test_deployment_status_requirement_rejects_inconsistent_share_watch_pattern_check(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "deployment-status.json",
        _deployment_status_evidence_payload(
            ready=["neura-api", "neura-worker", "neura-frontend", "neura-share"],
            share_service={
                "config_as_code_path_verified": True,
                "watch_patterns_verified": True,
                "docs_only_noop_verified": True,
                "watch_pattern_check": {
                    "changed_file_count": 1,
                    "matched_file_count": 1,
                    "should_deploy": False,
                    "matched_paths_excluded": True,
                    "unmatched_paths_excluded": True,
                },
            },
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            deployment_status_evidence_path=str(evidence_path),
            required_deployment_services={"neura-share"},
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "deployment status evidence has inconsistent share watch-pattern check"


def test_deployment_status_requirement_rejects_impossible_share_watch_pattern_counts(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "deployment-status.json",
        _deployment_status_evidence_payload(
            ready=["neura-api", "neura-worker", "neura-frontend", "neura-share"],
            share_service={
                "config_as_code_path_verified": True,
                "watch_patterns_verified": True,
                "docs_only_noop_verified": True,
                "watch_pattern_check": {
                    "changed_file_count": 1,
                    "matched_file_count": 2,
                    "should_deploy": True,
                    "matched_paths_excluded": True,
                    "unmatched_paths_excluded": True,
                },
            },
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            deployment_status_evidence_path=str(evidence_path),
            required_deployment_services={"neura-share"},
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "deployment status evidence has inconsistent share watch-pattern check"


def test_deployment_status_requirement_requires_share_config_evidence(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "deployment-status.json",
        _deployment_status_evidence_payload(
            ready=["neura-api", "neura-worker", "neura-frontend", "neura-share"],
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            deployment_status_evidence_path=str(evidence_path),
            required_deployment_services={"neura-share"},
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "deployment status evidence is missing share_service"


def test_deployment_status_requirement_requires_each_share_proof(
    tmp_path: Path,
) -> None:
    cases = {
        "config_as_code_path_verified": (
            "deployment status evidence is missing share_service.config_as_code_path_verified"
        ),
        "watch_patterns_verified": (
            "deployment status evidence is missing share_service.watch_patterns_verified"
        ),
        "docs_only_noop_verified": (
            "deployment status evidence is missing share_service.docs_only_noop_verified"
        ),
    }

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    for missing_field, expected_detail in cases.items():
        share_service = {
            "config_as_code_path_verified": True,
            "watch_patterns_verified": True,
            "docs_only_noop_verified": True,
        }
        share_service[missing_field] = False
        evidence_path = _write_json(
            tmp_path / f"deployment-status-{missing_field}.json",
            _deployment_status_evidence_payload(
                ready=["neura-api", "neura-worker", "neura-frontend", "neura-share"],
                share_service=share_service,
            ),
        )

        with _client(handler) as client:
            report = checker.run_readiness_checks(
                client,
                base_url="https://neura.example",
                deployment_status_evidence_path=str(evidence_path),
                required_deployment_services={"neura-share"},
            )

        result = next(result for result in report.results if result.key == "deployment_status")
        assert report.ok is False
        assert result.outcome == "fail"
        assert result.detail == expected_detail


def test_deployment_status_requirement_fails_when_any_service_failed(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "deployment-status.json",
        _deployment_status_evidence_payload(
            ready=["neura-frontend"],
            failed=["neura-share", "neura-worker", "neura-api"],
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            require_deployment_status=True,
            deployment_status_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "deployment_status")
    assert report.ok is False
    assert result.outcome == "fail"
    expected = (
        "deployment status evidence records failed services: neura-api, neura-share, neura-worker"
    )
    assert result.detail == expected


def test_source_refresh_result_requirement_uses_metadata_only_operator_evidence(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "source-refresh-results.json",
        _source_refresh_result_evidence_payload(completed=["github", "linear"]),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            return httpx.Response(500, json={"detail": "unexpected mutation"})
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh_results={"github", "linear"},
            source_refresh_result_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "source_refresh_results")
    assert report.ok is True
    assert result.required is True
    assert result.status_code is None
    assert result.outcome == "pass"
    assert result.path == "operator_evidence#source_refresh_results"
    assert result.detail == "source-refresh result evidence is ready"
    assert "source_refresh_result:github" in report.required
    assert "source_refresh_result:linear" in report.required


def test_source_refresh_result_requirement_accepts_scoped_meeting_metadata(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "source-refresh-results.json",
        _source_refresh_result_evidence_payload(
            completed=["circleback"],
            meeting_scope={
                "content_scope": "scoped_meeting_metadata",
                "meeting_participant_domain_count": 2,
                "domain_values_excluded": True,
            },
        ),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            return httpx.Response(500, json={"detail": "unexpected mutation"})
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh_results={"circleback"},
            source_refresh_result_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "source_refresh_results")
    assert report.ok is True
    assert result.outcome == "pass"
    assert result.detail == "source-refresh result evidence is ready"
    assert "abhirupghosh.com" not in repr(asdict(report))
    assert "meeting_participant_domains" not in repr(asdict(report))


def test_source_refresh_result_requirement_accepts_unscoped_meeting_metadata(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "source-refresh-results.json",
        _source_refresh_result_evidence_payload(
            completed=["circleback"],
            meeting_scope={
                "content_scope": "meeting_metadata",
                "meeting_participant_domain_count": 0,
                "domain_values_excluded": True,
            },
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh_results={"circleback"},
            source_refresh_result_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "source_refresh_results")
    assert report.ok is True
    assert result.outcome == "pass"


def test_source_refresh_result_requirement_fails_without_evidence_file() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh_results={"github"},
        )

    result = next(result for result in report.results if result.key == "source_refresh_results")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.path == "operator_evidence#source_refresh_results"
    assert result.detail == "source-refresh result evidence file is required"


def test_source_refresh_result_requirement_is_default_off(tmp_path: Path) -> None:
    evidence_path = tmp_path / "source-refresh-results.json"
    evidence_path.write_text('{"client_secret":"should-not-surface"}', encoding="utf-8")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            source_refresh_result_evidence_path=str(evidence_path),
        )

    assert report.ok is True
    assert not any(item.startswith("source_refresh_result:") for item in report.required)
    assert all(result.key != "source_refresh_results" for result in report.results)
    assert "should-not-surface" not in repr(asdict(report))


def test_source_refresh_result_requirement_rejects_invalid_json_without_echoing_contents(
    tmp_path: Path,
) -> None:
    evidence_path = tmp_path / "source-refresh-results.json"
    evidence_path.write_text('{"client_secret":"should-not-surface"', encoding="utf-8")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh_results={"github"},
            source_refresh_result_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "source_refresh_results")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "source-refresh result evidence JSON is invalid"
    assert result.findings == []
    assert "client_secret" not in repr(asdict(report))
    assert "should-not-surface" not in repr(asdict(report))


def test_source_refresh_result_requirement_rejects_unexpected_evidence_fields(
    tmp_path: Path,
) -> None:
    evidence = _source_refresh_result_evidence_payload()
    results = evidence["results"]
    assert isinstance(results, dict)
    results["client_secret"] = "infisical-secret-name"
    evidence_path = _write_json(tmp_path / "source-refresh-results.json", evidence)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh_results={"github"},
            source_refresh_result_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "source_refresh_results")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "source-refresh result evidence contains unsupported fields"
    assert result.findings == []
    assert "client_secret" not in repr(asdict(report))
    assert "infisical-secret-name" not in repr(asdict(report))


def test_source_refresh_result_requirement_rejects_raw_meeting_domains(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "source-refresh-results.json",
        _source_refresh_result_evidence_payload(
            completed=["circleback"],
            meeting_scope={
                "content_scope": "scoped_meeting_metadata",
                "meeting_participant_domain_count": 1,
                "domain_values_excluded": True,
                "meeting_participant_domains": ["abhirupghosh.com"],
            },
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh_results={"circleback"},
            source_refresh_result_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "source_refresh_results")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "source-refresh result evidence contains unsupported fields"
    assert result.findings == []
    assert "meeting_participant_domains" not in repr(asdict(report))
    assert "abhirupghosh.com" not in repr(asdict(report))


def test_source_refresh_result_requirement_rejects_invalid_meeting_scope_content(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "source-refresh-results.json",
        _source_refresh_result_evidence_payload(
            completed=["circleback"],
            meeting_scope={
                "content_scope": "meeting_transcripts_abhirupghosh.com",
                "meeting_participant_domain_count": 1,
                "domain_values_excluded": True,
            },
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh_results={"circleback"},
            source_refresh_result_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "source_refresh_results")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "source-refresh result evidence is missing meeting_scope.content_scope"
    assert result.findings == []
    assert "meeting_transcripts_abhirupghosh.com" not in repr(asdict(report))


def test_source_refresh_result_requirement_rejects_unsupported_sources(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "source-refresh-results.json",
        _source_refresh_result_evidence_payload(
            completed=["github", "secret-production-source"],
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh_results={"github"},
            source_refresh_result_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "source_refresh_results")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "source-refresh result evidence contains unsupported sources"
    assert result.findings == []
    assert "secret-production-source" not in repr(asdict(report))


def test_source_refresh_result_requirement_rejects_invalid_meeting_scope_count(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "source-refresh-results.json",
        _source_refresh_result_evidence_payload(
            completed=["circleback"],
            meeting_scope={
                "content_scope": "scoped_meeting_metadata",
                "meeting_participant_domain_count": 11,
                "domain_values_excluded": True,
            },
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh_results={"circleback"},
            source_refresh_result_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "source_refresh_results")
    assert report.ok is False
    assert result.outcome == "fail"
    assert (
        result.detail == "source-refresh result evidence has invalid "
        "meeting_scope.meeting_participant_domain_count"
    )


def test_source_refresh_result_requirement_requires_meeting_scope_domain_exclusion(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "source-refresh-results.json",
        _source_refresh_result_evidence_payload(
            completed=["circleback"],
            meeting_scope={
                "content_scope": "scoped_meeting_metadata",
                "meeting_participant_domain_count": 1,
                "domain_values_excluded": False,
            },
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh_results={"circleback"},
            source_refresh_result_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "source_refresh_results")
    assert report.ok is False
    assert result.outcome == "fail"
    assert (
        result.detail
        == "source-refresh result evidence is missing meeting_scope.domain_values_excluded"
    )


def test_source_refresh_result_requirement_requires_completed_source(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "source-refresh-results.json",
        _source_refresh_result_evidence_payload(completed=["github"]),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh_results={"github", "linear"},
            source_refresh_result_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "source_refresh_results")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "source-refresh result evidence is missing required sources"


def test_source_refresh_result_requirement_rejects_failed_required_source(
    tmp_path: Path,
) -> None:
    evidence_path = _write_json(
        tmp_path / "source-refresh-results.json",
        _source_refresh_result_evidence_payload(
            completed=["github"],
            failed=["linear"],
        ),
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh_results={"linear"},
            source_refresh_result_evidence_path=str(evidence_path),
        )

    result = next(result for result in report.results if result.key == "source_refresh_results")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "source-refresh result evidence has failed required sources"


def test_source_refresh_requirement_fails_when_source_coverage_is_disabled() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/knowledge/status":
            return httpx.Response(
                200,
                json=_status_payload(
                    ingest_status="disabled",
                    knowledge_status="disabled",
                ),
            )
        if request.url.path == "/api/knowledge/schedules":
            return httpx.Response(200, json=_schedules_payload())
        return httpx.Response(200, json=_ok_payload())

    with _client(handler) as client:
        report = checker.run_readiness_checks(
            client,
            base_url="https://neura.example",
            required_source_refresh={"github"},
        )

    result = next(result for result in report.results if result.key == "source_refresh:github")
    assert report.ok is False
    assert result.outcome == "fail"
    assert result.detail == "source coverage is not available: ingest=disabled, knowledge=disabled"


def test_source_refresh_requirement_all_normalizes_known_source_rows() -> None:
    sources = checker._normalize_source_refresh_sources({"all"})

    assert sources == {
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


def test_readiness_accepts_knowledge_store_requirement_aliases() -> None:
    required = checker._normalize_required(
        {"knowledge", "knowledge-store", "materialized-knowledge"},
        require_all=False,
    )

    assert "store" in required
