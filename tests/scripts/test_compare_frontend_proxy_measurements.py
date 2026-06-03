from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


def _load_module():
    path = (
        Path(__file__).resolve().parents[2] / "scripts" / "compare_frontend_proxy_measurements.py"
    )
    spec = importlib.util.spec_from_file_location("compare_frontend_proxy_measurements", path)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


compare = _load_module()


def _load_measure_module():
    path = Path(__file__).resolve().parents[2] / "scripts" / "measure_frontend_proxy_payloads.py"
    spec = importlib.util.spec_from_file_location("measure_frontend_proxy_payloads", path)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


measure = _load_measure_module()


def _route_required_summary_headers(name: str) -> tuple[str, ...]:
    route = next((route for route in compare.ROUTES if route.name == name), None)
    return route.summary_required_headers if route else ()


def _add_required_summary_headers(result: dict, *, mode: str = "summary") -> None:
    required = _route_required_summary_headers(result["name"])
    if not required:
        return
    headers = result[mode]["headers"]
    headers.update(
        {
            "x-neura-row-count": "50",
            "x-neura-serialized-bytes": "295",
            "x-neura-projection-mode": f"{result['name']}:summary",
        }
    )
    result[mode]["header_history"] = [dict(headers)]


def _payload(
    *,
    name: str = "route",
    phase: str = "public",
    base_url: str = "https://neura.abhirupghosh.com",
    iterations: int = 3,
    require_all: bool = True,
    require_reductions: bool = True,
    save_bodies: bool = False,
    status: int = 200,
    full_status: int = 200,
    summary_statuses: list[int] | None = None,
    full_statuses: list[int] | None = None,
    byte_count: int = 100,
    ms: float = 10.0,
    forbidden_text_hits: list[str] | None = None,
    full_path: str = "/full",
    summary_path: str = "/summary",
    ids_present: list[str] | None = None,
    cookie_source: str = "env",
    cookie_present: bool = True,
    auth_session_verified: bool = True,
    auth_user_id_hash: str | None = "abc123",
    forbidden_response_text: list[str] | None = None,
    backend_url_readback: str | None = None,
    backend_url_readback_source: str | None = "railway-cli",
    oauth_backend_url_readback: str | None = None,
    oauth_backend_url_readback_source: str | None = "railway-cli",
    generated_at: str | None = None,
):
    route_class = "private" if phase == "private" else "public"
    if backend_url_readback is None:
        backend_url_readback = (
            compare.PRIVATE_BACKEND_URL if phase == "private" else compare.PUBLIC_BACKEND_URL
        )
    if oauth_backend_url_readback is None and phase == "private":
        oauth_backend_url_readback = compare.PUBLIC_BACKEND_URL
    if generated_at is None:
        generated_at = (
            "2026-06-02T10:05:00+00:00" if phase == "private" else "2026-06-02T10:00:00+00:00"
        )
    return {
        "measurement_kind": "frontend_proxy",
        "phase": phase,
        "base_url": base_url,
        "generated_at": generated_at,
        "iterations": iterations,
        "require_all": require_all,
        "require_reductions": require_reductions,
        "save_bodies": save_bodies,
        "ids_present": ids_present if ids_present is not None else list(compare.REQUIRED_ID_NAMES),
        "cookie_source": cookie_source,
        "cookie_present": cookie_present,
        "auth_session_verified": auth_session_verified,
        "auth_user_id_hash": auth_user_id_hash,
        "forbidden_response_text": forbidden_response_text
        if forbidden_response_text is not None
        else list(compare.REQUIRED_FORBIDDEN_RESPONSE_TEXT),
        "backend_url_readback": backend_url_readback,
        "backend_url_readback_source": backend_url_readback_source,
        "oauth_backend_url_readback": oauth_backend_url_readback,
        "oauth_backend_url_readback_source": oauth_backend_url_readback_source,
        "results": [
            {
                "name": name,
                "skipped": False,
                "full_path": full_path,
                "summary_path": summary_path,
                "full": {
                    "status": full_status,
                    "statuses": full_statuses or [full_status],
                    "bytes": byte_count * 2,
                    "elapsed_ms": ms + 1,
                    "headers": {
                        "x-neura-proxy-backend-route": route_class,
                    },
                    "header_history": [
                        {
                            "x-neura-proxy-backend-route": route_class,
                        }
                    ],
                    "forbidden_text_hits": [],
                },
                "summary": {
                    "status": status,
                    "statuses": summary_statuses or [status],
                    "bytes": byte_count,
                    "elapsed_ms": ms,
                    "headers": {
                        "x-neura-proxy-backend-route": route_class,
                    },
                    "header_history": [
                        {
                            "x-neura-proxy-backend-route": route_class,
                        }
                    ],
                    "forbidden_text_hits": forbidden_text_hits or [],
                },
            }
        ],
    }


def _canonical_payload(*, phase: str, summary_ms: float = 10.0):
    payload = _payload(phase=phase)
    template = payload["results"][0]
    payload["results"] = []
    for index, name in enumerate(compare.EXPECTED_ROUTE_NAMES):
        result = json.loads(json.dumps(template))
        result["name"] = name
        result["full_path"] = f"/api/proxy/{name}/full"
        result["summary_path"] = f"/api/proxy/{name}/summary"
        result["summary"]["elapsed_ms"] = summary_ms + (index / 100)
        _add_required_summary_headers(result)
        payload["results"].append(result)
    return payload


def test_compare_accepts_healthy_private_route_with_equal_latency() -> None:
    public = _payload(ms=10.0)
    private = _payload(phase="private", ms=10.0)

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert failures == []
    assert comparisons[0].latency_regressed is False
    assert comparisons[0].summary_ms_delta == 0.0


def test_compare_rejects_private_latency_regression_over_budget() -> None:
    public = _payload(ms=10.0)
    private = _payload(phase="private", ms=12.0)

    comparisons = compare._compare(public, private, max_summary_regression_pct=10)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].summary_ms_delta_pct == 20.0
    assert comparisons[0].latency_regressed is True
    assert failures == ["latency_regressed_routes=route allowed=0"]


def test_compare_allows_configured_regressed_route_budget() -> None:
    public = _payload(ms=10.0)
    private = _payload(phase="private", ms=12.0)

    comparisons = compare._compare(public, private, max_summary_regression_pct=10)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=1)

    assert failures == []


def test_compare_rejects_missing_private_route() -> None:
    public = _payload(name="route")
    private = {"measurement_kind": "frontend_proxy", "phase": "private", "results": []}

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert comparisons[0].missing_in == "private"
    assert failures == ["unhealthy_or_missing_routes=route"]


def test_compare_rejects_different_private_route_paths() -> None:
    public = _payload(full_path="/project-a/full", summary_path="/project-a/summary")
    private = _payload(
        phase="private",
        full_path="/project-b/full",
        summary_path="/project-b/summary",
    )

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert comparisons[0].path_mismatch is True
    assert failures == [
        "unhealthy_or_missing_routes=route",
        "path_mismatch_routes=route",
    ]


def test_compare_rejects_unhealthy_private_status() -> None:
    public = _payload(status=200)
    private = _payload(phase="private", status=500)

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert failures == ["unhealthy_or_missing_routes=route"]


def test_compare_rejects_private_redirect_status() -> None:
    public = _payload(status=200)
    private = _payload(phase="private", status=302)

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert failures == ["unhealthy_or_missing_routes=route"]


def test_compare_rejects_transient_public_status_history_failure() -> None:
    public = _payload(status=200, summary_statuses=[500, 200])
    private = _payload(phase="private", status=200)

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert comparisons[0].status_history_failed is True
    assert failures == ["unhealthy_or_missing_routes=route"]


def test_compare_rejects_transient_private_status_history_failure() -> None:
    public = _payload(status=200)
    private = _payload(phase="private", status=200, full_statuses=[502, 200])

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert comparisons[0].status_history_failed is True
    assert failures == ["unhealthy_or_missing_routes=route"]


def test_compare_rejects_unhealthy_private_full_status() -> None:
    public = _payload(full_status=200)
    private = _payload(phase="private", full_status=500)

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert failures == ["unhealthy_or_missing_routes=route"]


def test_compare_rejects_public_summary_byte_regression() -> None:
    public = _payload()
    private = _payload(phase="private")
    public["results"][0]["summary"]["bytes"] = public["results"][0]["full"]["bytes"]

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert comparisons[0].public_reduction_failed is True
    assert comparisons[0].private_reduction_failed is False
    assert failures == ["unhealthy_or_missing_routes=route"]


def test_compare_rejects_transient_private_summary_byte_regression() -> None:
    public = _payload()
    private = _payload(phase="private")
    private["results"][0]["full"]["byte_counts"] = [200, 200]
    private["results"][0]["summary"]["byte_counts"] = [100, 250]

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert comparisons[0].public_reduction_failed is False
    assert comparisons[0].private_reduction_failed is True
    assert failures == ["unhealthy_or_missing_routes=route"]


def test_compare_rejects_forbidden_response_text_hits() -> None:
    public = _payload()
    private = _payload(phase="private", forbidden_text_hits=["railway.internal"])

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert comparisons[0].private_forbidden_text_hits == ["railway.internal"]
    assert failures == ["unhealthy_or_missing_routes=route"]


def test_compare_rejects_missing_public_proxy_route_header() -> None:
    public = _payload()
    private = _payload(phase="private")
    public["results"][0]["summary"]["headers"] = {}

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert failures == ["unhealthy_or_missing_routes=route"]


def test_compare_rejects_wrong_private_proxy_route_header() -> None:
    public = _payload()
    private = _payload(phase="private")
    private["results"][0]["full"]["headers"]["x-neura-proxy-backend-route"] = "public"

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert failures == ["unhealthy_or_missing_routes=route"]


def test_compare_rejects_transient_wrong_private_proxy_route_header() -> None:
    public = _payload()
    private = _payload(phase="private")
    private["results"][0]["summary"]["headers"]["x-neura-proxy-backend-route"] = "private"
    private["results"][0]["summary"]["header_history"] = [
        {"x-neura-proxy-backend-route": "public"},
        {"x-neura-proxy-backend-route": "private"},
    ]

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert failures == ["unhealthy_or_missing_routes=route"]


def test_compare_accepts_required_telemetry_summary_headers() -> None:
    public = _payload(name="telemetry_sessions")
    private = _payload(name="telemetry_sessions", phase="private")
    _add_required_summary_headers(public["results"][0])
    _add_required_summary_headers(private["results"][0])

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is False
    assert failures == []


def test_compare_rejects_missing_telemetry_summary_header() -> None:
    public = _payload(name="telemetry_sessions")
    private = _payload(name="telemetry_sessions", phase="private")
    _add_required_summary_headers(public["results"][0])
    _add_required_summary_headers(private["results"][0])
    public["results"][0]["summary"]["headers"].pop("x-neura-projection-mode")

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert failures == ["unhealthy_or_missing_routes=telemetry_sessions"]


def test_compare_rejects_empty_telemetry_summary_rows() -> None:
    public = _payload(name="telemetry_sessions")
    private = _payload(name="telemetry_sessions", phase="private")
    _add_required_summary_headers(public["results"][0])
    _add_required_summary_headers(private["results"][0])
    public["results"][0]["summary"]["headers"]["x-neura-row-count"] = "0"
    public["results"][0]["summary"]["header_history"] = [
        dict(public["results"][0]["summary"]["headers"])
    ]

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert failures == ["unhealthy_or_missing_routes=telemetry_sessions"]


def test_compare_rejects_malformed_telemetry_summary_rows() -> None:
    public = _payload(name="telemetry_sessions")
    private = _payload(name="telemetry_sessions", phase="private")
    _add_required_summary_headers(public["results"][0])
    _add_required_summary_headers(private["results"][0])
    private["results"][0]["summary"]["headers"]["x-neura-row-count"] = "none"
    private["results"][0]["summary"]["header_history"] = [
        dict(private["results"][0]["summary"]["headers"])
    ]

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert failures == ["unhealthy_or_missing_routes=telemetry_sessions"]


def test_compare_rejects_transient_missing_telemetry_summary_header() -> None:
    public = _payload(name="telemetry_sessions")
    private = _payload(name="telemetry_sessions", phase="private")
    _add_required_summary_headers(public["results"][0])
    _add_required_summary_headers(private["results"][0])
    public["results"][0]["summary"]["header_history"] = [
        {
            "x-neura-proxy-backend-route": "public",
            "x-neura-row-count": "50",
            "x-neura-serialized-bytes": "295",
        },
        dict(public["results"][0]["summary"]["headers"]),
    ]

    comparisons = compare._compare(public, private, max_summary_regression_pct=0)
    failures = compare._failure_reasons(comparisons, max_regressed_routes=0)

    assert comparisons[0].status_failed is True
    assert failures == ["unhealthy_or_missing_routes=telemetry_sessions"]


def test_load_rejects_wrong_phase(tmp_path: Path) -> None:
    path = tmp_path / "measurements.json"
    path.write_text(json.dumps(_payload(phase="private")))

    try:
        compare._load(path, expected_phase="public")
    except ValueError as exc:
        assert "expected 'public'" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_load_rejects_empty_results(tmp_path: Path) -> None:
    path = tmp_path / "measurements.json"
    path.write_text('{"measurement_kind":"frontend_proxy","phase":"public","results":[]}')

    try:
        compare._load(path, expected_phase="public")
    except ValueError as exc:
        assert "empty results list" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_load_rejects_duplicate_route_names(tmp_path: Path) -> None:
    path = tmp_path / "measurements.json"
    payload = _payload()
    payload["results"].append(payload["results"][0].copy())
    path.write_text(json.dumps(payload))

    try:
        compare._load(path, expected_phase="public")
    except ValueError as exc:
        assert "duplicate route name" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_load_rejects_missing_canonical_routes(tmp_path: Path) -> None:
    path = tmp_path / "measurements.json"
    path.write_text(json.dumps(_payload(name="telemetry_sessions")))

    try:
        compare._load(
            path,
            expected_phase="public",
            expected_route_names=compare.EXPECTED_ROUTE_NAMES,
        )
    except ValueError as exc:
        assert "canonical route set" in str(exc)
        assert "github_repo_prs" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_load_rejects_missing_route_paths(tmp_path: Path) -> None:
    path = tmp_path / "measurements.json"
    payload = _payload()
    payload["results"][0].pop("summary_path")
    path.write_text(json.dumps(payload))

    try:
        compare._load(path, expected_phase="public")
    except ValueError as exc:
        assert "missing summary_path" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_rejects_different_base_urls() -> None:
    public = _payload(base_url="https://neura.abhirupghosh.com")
    private = _payload(phase="private", base_url="https://preview.neura.abhirupghosh.com")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "different base_url" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_production_frontend_base_url() -> None:
    public = _payload(base_url="https://preview.neura.abhirupghosh.com")
    private = _payload(phase="private", base_url="https://preview.neura.abhirupghosh.com")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "production frontend" in str(exc)
        assert "https://neura.abhirupghosh.com" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_reduction_guard() -> None:
    public = _payload(require_reductions=False)
    private = _payload(phase="private")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact must be captured with --require-reductions" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_all_guard() -> None:
    public = _payload(require_all=False)
    private = _payload(phase="private")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact must be captured with --require-all" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_unsaved_bodies() -> None:
    public = _payload(save_bodies=True)
    private = _payload(phase="private")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact must record save_bodies=false" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_generated_at() -> None:
    public = _payload()
    private = _payload(phase="private")
    public.pop("generated_at")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact must record generated_at" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_rejects_invalid_generated_at() -> None:
    public = _payload(generated_at="not-a-date")
    private = _payload(phase="private")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact has invalid generated_at" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_rejects_naive_generated_at() -> None:
    public = _payload(generated_at="2026-06-02T10:00:00")
    private = _payload(phase="private")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact generated_at must include timezone" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_private_capture_after_public_capture() -> None:
    public = _payload(generated_at="2026-06-02T10:05:00+00:00")
    private = _payload(phase="private", generated_at="2026-06-02T10:00:00+00:00")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "private artifact generated_at must be later" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_rejects_different_iterations() -> None:
    public = _payload(iterations=3)
    private = _payload(phase="private", iterations=5)

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "different iterations" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_representative_ids() -> None:
    public = _payload(ids_present=["PROJECT_ID", "SESSION_ID"])
    private = _payload(phase="private")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact is missing representative IDs" in str(exc)
        assert "LINEAR_ISSUE_ID" in str(exc)
        assert "PR_NUMBER" in str(exc)
        assert "TEAM_ID" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_cookie_source() -> None:
    public = _payload(cookie_source="none")
    private = _payload(phase="private")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact must record a cookie_source" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_cookie_present() -> None:
    public = _payload(cookie_present=False)
    private = _payload(phase="private")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact must record cookie_present=true" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_verified_auth_session() -> None:
    public = _payload(auth_session_verified=False)
    private = _payload(phase="private")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact must record auth_session_verified=true" in str(exc)
    else:
        raise AssertionError("expected missing verified auth session to fail")


def test_validate_artifact_pair_requires_auth_user_id_hash() -> None:
    public = _payload(auth_user_id_hash=None)
    private = _payload(phase="private")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact must record auth_user_id_hash" in str(exc)
    else:
        raise AssertionError("expected missing auth user hash to fail")


def test_validate_artifact_pair_requires_forbidden_response_text_guard() -> None:
    public = _payload(forbidden_response_text=[])
    private = _payload(phase="private")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact is missing forbidden response text guard" in str(exc)
        assert "railway.internal" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_public_backend_readback() -> None:
    public = _payload(backend_url_readback="http://neura-api.railway.internal:8080")
    private = _payload(phase="private")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact has backend_url_readback" in str(exc)
        assert "https://api.neura.abhirupghosh.com" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_public_backend_readback_source() -> None:
    public = _payload(backend_url_readback_source="")
    private = _payload(phase="private")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "public artifact must record backend_url_readback_source" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_private_backend_readback() -> None:
    public = _payload()
    private = _payload(phase="private", backend_url_readback="https://api.neura.abhirupghosh.com")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "private artifact has backend_url_readback" in str(exc)
        assert "http://neura-api.railway.internal:8080" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_private_backend_readback_source() -> None:
    public = _payload()
    private = _payload(phase="private", backend_url_readback_source=None)

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "private artifact must record backend_url_readback_source" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_private_oauth_readback() -> None:
    public = _payload()
    private = _payload(phase="private", oauth_backend_url_readback=None)
    private["oauth_backend_url_readback"] = None

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "private artifact has oauth_backend_url_readback" in str(exc)
        assert "https://api.neura.abhirupghosh.com" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_validate_artifact_pair_requires_private_oauth_readback_source() -> None:
    public = _payload()
    private = _payload(phase="private", oauth_backend_url_readback_source="")

    try:
        compare._validate_artifact_pair(public, private)
    except ValueError as exc:
        assert "private artifact must record oauth_backend_url_readback_source" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_capture_settings_preserves_rollout_metadata() -> None:
    payload = _payload(phase="private", iterations=3)
    payload["generated_at"] = "2026-06-02T00:00:00+00:00"
    payload["forbidden_response_text"] = ["railway.internal"]
    payload["ids_present"] = ["PROJECT_ID", "SESSION_ID"]
    payload["cookie_source"] = "file"
    payload["cookie_present"] = True

    assert compare._capture_settings(payload) == {
        "phase": "private",
        "base_url": "https://neura.abhirupghosh.com",
        "iterations": 3,
        "require_all": True,
        "require_reductions": True,
        "save_bodies": False,
        "forbidden_response_text": ["railway.internal"],
        "ids_present": ["PROJECT_ID", "SESSION_ID"],
        "cookie_source": "file",
        "cookie_present": True,
        "auth_session_verified": True,
        "auth_user_id_hash": "abc123",
        "backend_url_readback": compare.PRIVATE_BACKEND_URL,
        "backend_url_readback_source": "railway-cli",
        "oauth_backend_url_readback": compare.PUBLIC_BACKEND_URL,
        "oauth_backend_url_readback_source": "railway-cli",
        "generated_at": "2026-06-02T00:00:00+00:00",
    }


def test_canonical_route_names_match_measurement_harness() -> None:
    assert tuple(route.name for route in measure.ROUTES) == compare.EXPECTED_ROUTE_NAMES


def test_main_writes_successful_comparison_outputs(tmp_path: Path, monkeypatch) -> None:
    public_path = tmp_path / "public.json"
    private_path = tmp_path / "private.json"
    output_dir = tmp_path / "comparison"
    public_path.write_text(json.dumps(_canonical_payload(phase="public")))
    private_path.write_text(json.dumps(_canonical_payload(phase="private")))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "compare_frontend_proxy_measurements.py",
            "--public",
            str(public_path),
            "--private",
            str(private_path),
            "--output-dir",
            str(output_dir),
        ],
    )

    assert compare.main() == 0

    comparison = json.loads((output_dir / "comparison.json").read_text())
    markdown = (output_dir / "comparison.md").read_text()
    assert comparison["status"] == "pass"
    assert comparison["public_capture"]["phase"] == "public"
    assert comparison["public_capture"]["require_all"] is True
    assert comparison["public_capture"]["save_bodies"] is False
    assert comparison["public_capture"]["cookie_source"] == "env"
    assert comparison["public_capture"]["cookie_present"] is True
    assert comparison["public_capture"]["auth_session_verified"] is True
    assert comparison["public_capture"]["auth_user_id_hash"] == "abc123"
    assert comparison["public_capture"]["backend_url_readback"] == compare.PUBLIC_BACKEND_URL
    assert comparison["public_capture"]["backend_url_readback_source"] == "railway-cli"
    assert comparison["public_capture"]["generated_at"] == "2026-06-02T10:00:00+00:00"
    assert comparison["private_capture"]["phase"] == "private"
    assert comparison["private_capture"]["require_reductions"] is True
    assert comparison["private_capture"]["save_bodies"] is False
    assert comparison["private_capture"]["ids_present"] == list(compare.REQUIRED_ID_NAMES)
    assert comparison["private_capture"]["backend_url_readback"] == compare.PRIVATE_BACKEND_URL
    assert comparison["private_capture"]["backend_url_readback_source"] == "railway-cli"
    assert comparison["private_capture"]["oauth_backend_url_readback"] == compare.PUBLIC_BACKEND_URL
    assert comparison["private_capture"]["oauth_backend_url_readback_source"] == "railway-cli"
    assert comparison["private_capture"]["generated_at"] == "2026-06-02T10:05:00+00:00"
    assert len(comparison["comparisons"]) == len(compare.EXPECTED_ROUTE_NAMES)
    assert "| telemetry_sessions | 200 | 200 | 200 | 200 |" in markdown
