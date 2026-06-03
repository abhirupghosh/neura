from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest


def _load_module():
    path = Path(__file__).resolve().parents[2] / "scripts" / "measure_frontend_proxy_payloads.py"
    spec = importlib.util.spec_from_file_location("measure_frontend_proxy_payloads", path)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


measure = _load_module()


def _result(*, full_bytes: int, summary_bytes: int, skipped: bool = False):
    return measure.RouteMeasurement(
        name="route",
        phase="public",
        base_url="https://example.test",
        full_path="/full",
        summary_path="/summary",
        required_ids=[],
        full=measure.Sample(status=200, bytes=full_bytes, elapsed_ms=10.0),
        summary=measure.Sample(status=200, bytes=summary_bytes, elapsed_ms=8.0),
        reduction_bytes=full_bytes - summary_bytes,
        reduction_pct=round(((full_bytes - summary_bytes) / full_bytes) * 100, 2),
        skipped=skipped,
    )


def _healthy_result(*, phase: str = "public"):
    result = _result(full_bytes=1000, summary_bytes=250)
    result.phase = phase
    route_class = "private" if phase == "private" else "public"
    result.full.headers["x-neura-proxy-backend-route"] = route_class
    result.summary.headers["x-neura-proxy-backend-route"] = route_class
    return result


def test_forbidden_text_hits_are_case_insensitive() -> None:
    hits = measure._forbidden_text_hits(
        b'{"url":"http://neura-api.RAILWAY.INTERNAL:8080"}',
        ("railway.internal",),
    )

    assert hits == ["railway.internal"]


def test_artifact_headers_redact_sensitive_values() -> None:
    response = httpx.Response(
        200,
        headers={
            "Authorization": "Bearer secret",
            "Set-Cookie": "better-auth.session_token=secret",
            "X-Neura-Elapsed-Ms": "10",
        },
    )

    headers = measure._artifact_headers(response)

    assert headers["authorization"] == "[redacted]"
    assert headers["set-cookie"] == "[redacted]"
    assert headers["x-neura-elapsed-ms"] == "10"


def test_verify_auth_session_hashes_user_id_without_storing_raw_value() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/auth/get-session"
        return httpx.Response(
            200,
            json={"session": {"id": "session-1"}, "user": {"id": "user-123"}},
        )

    with httpx.Client(
        base_url="https://neura.abhirupghosh.com",
        transport=httpx.MockTransport(handler),
    ) as client:
        verification = measure._verify_auth_session(client)

    assert verification.verified is True
    assert verification.status == 200
    assert verification.session_present is True
    assert verification.user_present is True
    assert verification.user_id_hash == measure._hash_auth_user_id("user-123")
    assert verification.user_id_hash != "user-123"


def test_verify_auth_session_rejects_missing_user() -> None:
    with httpx.Client(
        base_url="https://neura.abhirupghosh.com",
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={"session": {}})),
    ) as client:
        verification = measure._verify_auth_session(client)

    assert verification.verified is False
    assert verification.status == 200
    assert verification.session_present is True
    assert verification.user_present is False
    assert verification.user_id_hash is None


def test_requirement_failures_accepts_successful_smaller_summary() -> None:
    result = _healthy_result()

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == []


def test_requirement_failures_rejects_summary_byte_regression() -> None:
    result = _healthy_result()
    result.summary.bytes = 1200
    result.reduction_bytes = -200

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == [result]


def test_requirement_failures_rejects_transient_summary_byte_regression() -> None:
    result = _healthy_result()
    result.full.byte_counts = [1000, 1000]
    result.summary.byte_counts = [1200, 500]
    result.reduction_bytes = 500

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == [result]


def test_requirement_failures_does_not_require_reductions_unless_requested() -> None:
    result = _healthy_result()
    result.summary.bytes = 1200
    result.reduction_bytes = -200

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=False,
    )

    assert failures == []


def test_requirement_failures_rejects_skipped_route_when_require_all() -> None:
    result = _result(full_bytes=1000, summary_bytes=250, skipped=True)

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == [result]


def test_requirement_failures_rejects_forbidden_response_text_when_require_all() -> None:
    result = _healthy_result()
    result.summary.forbidden_text_hits = ["railway.internal"]

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == [result]


def test_requirement_failures_rejects_redirects_when_require_all() -> None:
    result = _healthy_result()
    result.summary.status = 302

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == [result]


def test_requirement_failures_rejects_transient_iteration_failure() -> None:
    result = _healthy_result()
    result.summary.status = 200
    result.summary.statuses = [302, 200]

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == [result]


def test_requirement_failures_rejects_missing_public_proxy_route_header() -> None:
    result = _result(full_bytes=1000, summary_bytes=250)

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == [result]


def test_requirement_failures_rejects_wrong_private_proxy_route_header() -> None:
    result = _healthy_result(phase="private")
    result.summary.headers["x-neura-proxy-backend-route"] = "public"

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == [result]


def test_requirement_failures_rejects_transient_wrong_private_proxy_route_header() -> None:
    result = _healthy_result(phase="private")
    result.summary.headers["x-neura-proxy-backend-route"] = "private"
    result.summary.header_history = [
        {"x-neura-proxy-backend-route": "public"},
        {"x-neura-proxy-backend-route": "private"},
    ]

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == [result]


def test_requirement_failures_allows_local_capture_without_proxy_route_header() -> None:
    result = _result(full_bytes=1000, summary_bytes=250)
    result.phase = "local"

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == []


def test_requirement_failures_accepts_required_telemetry_summary_headers() -> None:
    result = _healthy_result()
    result.name = "telemetry_sessions"
    result.summary.headers[measure.ROW_COUNT_HEADER] = "50"
    result.summary.headers[measure.SERIALIZED_BYTES_HEADER] = "295"
    result.summary.headers[measure.PROJECTION_MODE_HEADER] = "sessions:summary"
    result.summary.header_history = [dict(result.summary.headers)]

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == []


def test_requirement_failures_rejects_missing_telemetry_summary_header() -> None:
    result = _healthy_result()
    result.name = "telemetry_sessions"
    result.summary.headers[measure.ROW_COUNT_HEADER] = "50"
    result.summary.headers[measure.SERIALIZED_BYTES_HEADER] = "295"

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == [result]


def test_requirement_failures_rejects_empty_telemetry_summary_rows() -> None:
    result = _healthy_result()
    result.name = "telemetry_sessions"
    result.summary.headers[measure.ROW_COUNT_HEADER] = "0"
    result.summary.headers[measure.SERIALIZED_BYTES_HEADER] = "295"
    result.summary.headers[measure.PROJECTION_MODE_HEADER] = "sessions:summary"
    result.summary.header_history = [dict(result.summary.headers)]

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == [result]


def test_requirement_failures_rejects_malformed_telemetry_summary_rows() -> None:
    result = _healthy_result()
    result.name = "telemetry_sessions"
    result.summary.headers[measure.ROW_COUNT_HEADER] = "not-a-number"
    result.summary.headers[measure.SERIALIZED_BYTES_HEADER] = "295"
    result.summary.headers[measure.PROJECTION_MODE_HEADER] = "sessions:summary"
    result.summary.header_history = [dict(result.summary.headers)]

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == [result]


def test_requirement_failures_rejects_transient_missing_telemetry_summary_header() -> None:
    result = _healthy_result()
    result.name = "telemetry_sessions"
    result.summary.headers[measure.ROW_COUNT_HEADER] = "50"
    result.summary.headers[measure.SERIALIZED_BYTES_HEADER] = "295"
    result.summary.headers[measure.PROJECTION_MODE_HEADER] = "sessions:summary"
    result.summary.header_history = [
        {
            "x-neura-proxy-backend-route": "public",
            measure.ROW_COUNT_HEADER: "50",
            measure.SERIALIZED_BYTES_HEADER: "295",
        },
        dict(result.summary.headers),
    ]

    failures = measure._requirement_failures(
        [result],
        require_all=True,
        require_reductions=True,
    )

    assert failures == [result]


def test_measurement_markdown_surfaces_proxy_route_header() -> None:
    result = _healthy_result(phase="private")
    result.full.headers["x-neura-row-count"] = "50"
    result.summary.headers["x-neura-row-count"] = "50"
    result.summary.headers["x-neura-serialized-bytes"] = "295"
    result.summary.headers["x-neura-projection-mode"] = "events:summary"

    markdown = measure._markdown([result])

    assert "Proxy route" in markdown
    assert "Full rows" in markdown
    assert "Summary backend bytes" in markdown
    assert (
        "| route | 200 | 1000 | 200 | 250 | 75.00% | 10.0 | 8.0 | "
        "50 | 50 | 295 | events:summary | private |"
    ) in markdown


def test_measurement_markdown_allows_missing_backend_metric_headers() -> None:
    result = _healthy_result(phase="public")

    markdown = measure._markdown([result])

    assert (
        "| route | 200 | 1000 | 200 | 250 | 75.00% | 10.0 | 8.0 |  |  |  |  | public |"
    ) in markdown


def test_readback_requirements_allow_local_phase_without_readbacks() -> None:
    args = SimpleNamespace(
        phase="local",
        require_all=True,
        backend_url_readback=None,
        backend_url_readback_source=None,
        oauth_backend_url_readback=None,
        oauth_backend_url_readback_source=None,
    )

    assert measure._readback_requirement_failures(args) == []


def test_readback_requirements_skip_when_not_requiring_all() -> None:
    args = SimpleNamespace(
        phase="private",
        require_all=False,
        backend_url_readback=None,
        backend_url_readback_source=None,
        oauth_backend_url_readback=None,
        oauth_backend_url_readback_source=None,
    )

    assert measure._readback_requirement_failures(args) == []


def test_readback_requirements_reject_public_capture_without_public_backend() -> None:
    args = SimpleNamespace(
        phase="public",
        require_all=True,
        backend_url_readback=None,
        backend_url_readback_source=None,
        oauth_backend_url_readback=None,
        oauth_backend_url_readback_source=None,
    )

    failures = measure._readback_requirement_failures(args)

    assert failures == [
        "--phase public with --require-all requires "
        "--backend-url-readback='https://api.neura.abhirupghosh.com'",
        "--phase public with --require-all requires --backend-url-readback-source=<source>",
    ]


def test_readback_requirements_accept_public_capture_with_public_backend() -> None:
    args = SimpleNamespace(
        phase="public",
        require_all=True,
        backend_url_readback="https://api.neura.abhirupghosh.com",
        backend_url_readback_source="railway-cli",
        oauth_backend_url_readback=None,
        oauth_backend_url_readback_source=None,
    )

    assert measure._readback_requirement_failures(args) == []


def test_readback_requirements_reject_bad_private_capture() -> None:
    args = SimpleNamespace(
        phase="private",
        require_all=True,
        backend_url_readback="https://api.neura.abhirupghosh.com",
        backend_url_readback_source=None,
        oauth_backend_url_readback=None,
        oauth_backend_url_readback_source=None,
    )

    failures = measure._readback_requirement_failures(args)

    assert failures == [
        "--phase private with --require-all requires "
        "--backend-url-readback='http://neura-api.railway.internal:8080'",
        "--phase private with --require-all requires --backend-url-readback-source=<source>",
        "--phase private with --require-all requires "
        "--oauth-backend-url-readback='https://api.neura.abhirupghosh.com'",
        "--phase private with --require-all requires --oauth-backend-url-readback-source=<source>",
    ]


def test_readback_requirements_accept_private_capture() -> None:
    args = SimpleNamespace(
        phase="private",
        require_all=True,
        backend_url_readback="http://neura-api.railway.internal:8080",
        backend_url_readback_source="railway-cli",
        oauth_backend_url_readback="https://api.neura.abhirupghosh.com",
        oauth_backend_url_readback_source="railway-cli",
    )

    assert measure._readback_requirement_failures(args) == []


def test_base_url_requirements_allow_local_phase() -> None:
    args = SimpleNamespace(
        phase="local",
        require_all=True,
        base_url="http://127.0.0.1:7891/",
    )

    assert measure._base_url_requirement_failures(args) == []


def test_base_url_requirements_skip_when_not_requiring_all() -> None:
    args = SimpleNamespace(
        phase="public",
        require_all=False,
        base_url="https://preview.neura.abhirupghosh.com",
    )

    assert measure._base_url_requirement_failures(args) == []


def test_base_url_requirements_reject_strict_public_capture_on_wrong_origin() -> None:
    args = SimpleNamespace(
        phase="public",
        require_all=True,
        base_url="https://preview.neura.abhirupghosh.com/",
    )

    failures = measure._base_url_requirement_failures(args)

    assert failures == [
        "--phase public with --require-all requires --base-url='https://neura.abhirupghosh.com'"
    ]


def test_body_capture_requirements_allow_local_phase() -> None:
    args = SimpleNamespace(
        phase="local",
        require_all=True,
        save_bodies=True,
    )

    assert measure._body_capture_requirement_failures(args) == []


def test_body_capture_requirements_skip_when_not_requiring_all() -> None:
    args = SimpleNamespace(
        phase="public",
        require_all=False,
        save_bodies=True,
    )

    assert measure._body_capture_requirement_failures(args) == []


def test_body_capture_requirements_reject_strict_public_capture() -> None:
    args = SimpleNamespace(
        phase="public",
        require_all=True,
        save_bodies=True,
    )

    failures = measure._body_capture_requirement_failures(args)

    assert failures == [
        "--phase public with --require-all cannot use --save-bodies; "
        "rerun without writing authenticated response bodies"
    ]


def test_strict_capture_rejects_wrong_origin_before_sampling(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    def fail_if_sampled(*_args, **_kwargs):
        raise AssertionError("strict preflight should fail before route sampling")

    monkeypatch.setattr(measure, "_measure_route", fail_if_sampled)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "measure_frontend_proxy_payloads.py",
            "--phase",
            "public",
            "--base-url",
            "https://preview.neura.abhirupghosh.com",
            "--backend-url-readback",
            "https://api.neura.abhirupghosh.com",
            "--backend-url-readback-source",
            "railway-cli",
            "--require-all",
            "--output-dir",
            str(tmp_path),
        ],
    )

    assert measure.main() == 1
    assert "--base-url='https://neura.abhirupghosh.com'" in capsys.readouterr().err


def test_strict_capture_rejects_save_bodies_before_sampling(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    def fail_if_sampled(*_args, **_kwargs):
        raise AssertionError("strict preflight should fail before route sampling")

    monkeypatch.setattr(measure, "_measure_route", fail_if_sampled)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "measure_frontend_proxy_payloads.py",
            "--phase",
            "public",
            "--base-url",
            "https://neura.abhirupghosh.com",
            "--backend-url-readback",
            "https://api.neura.abhirupghosh.com",
            "--backend-url-readback-source",
            "railway-cli",
            "--require-all",
            "--save-bodies",
            "--output-dir",
            str(tmp_path),
        ],
    )

    assert measure.main() == 1
    assert "cannot use --save-bodies" in capsys.readouterr().err


def test_strict_capture_rejects_unverified_auth_before_sampling(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    def fail_if_sampled(*_args, **_kwargs):
        raise AssertionError("auth preflight should fail before route sampling")

    monkeypatch.setattr(measure, "_measure_route", fail_if_sampled)
    monkeypatch.setattr(
        measure,
        "_verify_auth_session",
        lambda _client: measure.AuthVerification(
            verified=False,
            status=401,
            session_present=False,
            user_present=False,
            user_id_hash=None,
            error="missing valid Better Auth session/user",
        ),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "measure_frontend_proxy_payloads.py",
            "--phase",
            "public",
            "--base-url",
            "https://neura.abhirupghosh.com",
            "--ids",
            "PROJECT_ID=project-123,SESSION_ID=session-123,TEAM_ID=team-123,"
            "LINEAR_ISSUE_ID=issue-123,PR_NUMBER=42",
            "--backend-url-readback",
            "https://api.neura.abhirupghosh.com",
            "--backend-url-readback-source",
            "railway-cli",
            "--require-all",
            "--output-dir",
            str(tmp_path),
        ],
    )

    assert measure.main() == 1
    assert "Better Auth session preflight failed" in capsys.readouterr().err
    assert "user_id_hash" in (tmp_path / "auth-session.json").read_text()


def test_check_readiness_stdout_only_does_not_create_output_dir(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    def fail_if_sampled(*_args, **_kwargs):
        raise AssertionError("readiness preflight should not sample routes")

    output_dir = tmp_path / "readiness"
    monkeypatch.delenv("BETTER_AUTH_COOKIE", raising=False)
    monkeypatch.setattr(measure, "_measure_route", fail_if_sampled)
    monkeypatch.setattr(measure, "_verify_auth_session", fail_if_sampled)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "measure_frontend_proxy_payloads.py",
            "--phase",
            "public",
            "--base-url",
            "https://neura.abhirupghosh.com",
            "--check-readiness",
            "--stdout-only",
            "--require-all",
            "--backend-url-readback",
            "https://api.neura.abhirupghosh.com",
            "--backend-url-readback-source",
            "railway-cli",
            "--output-dir",
            str(output_dir),
        ],
    )

    assert measure.main() == 1
    captured = capsys.readouterr()
    assert "Status: not ready" in captured.out
    assert "wrote " not in captured.out
    assert not output_dir.exists()


def test_print_route_plan_stdout_only_does_not_create_output_dir(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    def fail_if_sampled(*_args, **_kwargs):
        raise AssertionError("route-plan preflight should not sample routes")

    output_dir = tmp_path / "route-plan"
    monkeypatch.setattr(measure, "_measure_route", fail_if_sampled)
    monkeypatch.setattr(measure, "_verify_auth_session", fail_if_sampled)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "measure_frontend_proxy_payloads.py",
            "--phase",
            "public",
            "--base-url",
            "https://neura.abhirupghosh.com",
            "--print-route-plan",
            "--stdout-only",
            "--output-dir",
            str(output_dir),
        ],
    )

    assert measure.main() == 1
    captured = capsys.readouterr()
    assert "| Route family | Full path | Summary path | Missing IDs | Notes |" in captured.out
    assert "PROJECT_ID" in captured.out
    assert "wrote " not in captured.out
    assert not output_dir.exists()


def test_stdout_only_rejected_for_measurement_mode(
    tmp_path,
    monkeypatch,
) -> None:
    output_dir = tmp_path / "measurement"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "measure_frontend_proxy_payloads.py",
            "--phase",
            "public",
            "--base-url",
            "https://neura.abhirupghosh.com",
            "--stdout-only",
            "--output-dir",
            str(output_dir),
        ],
    )

    with pytest.raises(SystemExit) as exc_info:
        measure.main()

    assert exc_info.value.code == 2
    assert not output_dir.exists()


def test_parse_ids_accepts_pr_number_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("PR_NUMBER", "42")

    ids = measure._parse_ids("")

    assert ids["PR_NUMBER"] == "42"


def test_route_plan_formats_paths_when_ids_are_present() -> None:
    plans = measure._route_plan(
        {
            "PROJECT_ID": "project-123",
            "SESSION_ID": "session-123",
            "TEAM_ID": "team-123",
            "LINEAR_ISSUE_ID": "issue-123",
            "PR_NUMBER": "42",
        }
    )

    comments = next(plan for plan in plans if plan.name == "github_pr_comments")

    assert comments.missing_ids == []
    assert comments.full_path == "/api/proxy/projects/project-123/prs/42/comments"
    assert (
        comments.summary_path
        == "/api/proxy/projects/project-123/prs/42/comments?kind=issue_comment&limit=50"
    )


def test_route_plan_reports_missing_ids_without_formatting_templates() -> None:
    plans = measure._route_plan({"PROJECT_ID": "project-123"})

    events = next(plan for plan in plans if plan.name == "telemetry_events")
    comments = next(plan for plan in plans if plan.name == "github_pr_comments")
    markdown = measure._route_plan_markdown([events, comments])

    assert events.missing_ids == ["SESSION_ID"]
    assert comments.missing_ids == ["PR_NUMBER"]
    assert "{SESSION_ID}" in events.full_path
    assert "SESSION_ID" in markdown
    assert "PR_NUMBER" in markdown


def test_route_plan_records_template_required_ids_even_if_metadata_drifts(
    monkeypatch,
) -> None:
    route = measure.RoutePair(
        name="drifted",
        full_path="/api/proxy/projects/{PROJECT_ID}/sessions",
        summary_path="/api/proxy/projects/{PROJECT_ID}/sessions?view=summary",
        required_ids=(),
    )
    monkeypatch.setattr(measure, "ROUTES", (route,))

    plans = measure._route_plan({})

    assert plans[0].required_ids == ["PROJECT_ID"]
    assert plans[0].missing_ids == ["PROJECT_ID"]


def test_measure_route_records_template_required_ids_when_skipped(
    tmp_path: Path,
) -> None:
    route = measure.RoutePair(
        name="drifted",
        full_path="/api/proxy/projects/{PROJECT_ID}/tasks",
        summary_path="/api/proxy/projects/{PROJECT_ID}/tasks?view=summary",
        required_ids=(),
    )

    with httpx.Client(base_url="https://example.test") as client:
        result = measure._measure_route(
            route,
            client=client,
            ids={},
            phase="public",
            base_url="https://example.test",
            iterations=1,
            output_dir=tmp_path,
            save_bodies=False,
            forbidden_texts=("railway.internal",),
        )

    assert result.skipped is True
    assert result.required_ids == ["PROJECT_ID"]
    assert result.skip_reason == "missing ids: PROJECT_ID"


def test_readiness_requires_cookie_source(monkeypatch) -> None:
    monkeypatch.delenv("BETTER_AUTH_COOKIE", raising=False)
    args = SimpleNamespace(
        phase="public",
        base_url="https://neura.abhirupghosh.com",
        cookie_file=None,
        cookie_env="BETTER_AUTH_COOKIE",
        prompt_cookie=False,
        require_all=False,
        backend_url_readback=None,
        backend_url_readback_source=None,
        oauth_backend_url_readback=None,
        oauth_backend_url_readback_source=None,
    )
    ids = {
        "PROJECT_ID": "project-123",
        "SESSION_ID": "session-123",
        "TEAM_ID": "team-123",
        "LINEAR_ISSUE_ID": "issue-123",
        "PR_NUMBER": "42",
    }

    readiness = measure._readiness(ids, args)

    assert readiness.ready is False
    assert readiness.cookie_source == "none"
    assert readiness.cookie_present is False
    assert readiness.require_all is False
    assert readiness.backend_url_readback is None
    assert readiness.missing_ids == []
    assert readiness.readback_failures == []
    assert readiness.input_template == {
        "BETTER_AUTH_COOKIE": "<Better Auth Cookie header>",
        "BETTER_AUTH_COOKIE_FILE": "/path/to/better-auth.cookie",
    }


def test_readiness_accepts_complete_ids_and_env_cookie(monkeypatch) -> None:
    monkeypatch.setenv("BETTER_AUTH_COOKIE", "better-auth.session_token=redacted")
    args = SimpleNamespace(
        phase="private",
        base_url="https://neura.abhirupghosh.com/",
        cookie_file=None,
        cookie_env="BETTER_AUTH_COOKIE",
        prompt_cookie=False,
        require_all=False,
        backend_url_readback=None,
        backend_url_readback_source=None,
        oauth_backend_url_readback=None,
        oauth_backend_url_readback_source=None,
    )
    ids = {
        "PROJECT_ID": "project-123",
        "SESSION_ID": "session-123",
        "TEAM_ID": "team-123",
        "LINEAR_ISSUE_ID": "issue-123",
        "PR_NUMBER": "42",
    }

    readiness = measure._readiness(ids, args)
    markdown = measure._readiness_markdown(readiness)

    assert readiness.ready is True
    assert readiness.base_url == "https://neura.abhirupghosh.com"
    assert readiness.cookie_source == "env"
    assert readiness.cookie_present is True
    assert readiness.require_all is False
    assert readiness.missing_ids == []
    assert readiness.base_url_failures == []
    assert readiness.readback_failures == []
    assert readiness.input_template == {}
    assert "better-auth.session_token" not in markdown
    assert "Status: ready" in markdown


def test_readiness_template_lists_missing_inputs_without_secrets(monkeypatch) -> None:
    monkeypatch.delenv("BETTER_AUTH_COOKIE", raising=False)
    args = SimpleNamespace(
        phase="public",
        base_url="https://neura.abhirupghosh.com",
        cookie_file=None,
        cookie_env="BETTER_AUTH_COOKIE",
        prompt_cookie=False,
        require_all=True,
        backend_url_readback="https://api.neura.abhirupghosh.com",
        backend_url_readback_source="railway-cli",
        oauth_backend_url_readback=None,
        oauth_backend_url_readback_source=None,
    )

    readiness = measure._readiness({"PROJECT_ID": "project-123"}, args)
    markdown = measure._readiness_markdown(readiness)

    assert readiness.input_template == {
        "LINEAR_ISSUE_ID": "<LINEAR_ISSUE_ID>",
        "PR_NUMBER": "<PR_NUMBER>",
        "SESSION_ID": "<SESSION_ID>",
        "TEAM_ID": "<TEAM_ID>",
        "BETTER_AUTH_COOKIE": "<Better Auth Cookie header>",
        "BETTER_AUTH_COOKIE_FILE": "/path/to/better-auth.cookie",
        "BACKEND_URL_READBACK": "https://api.neura.abhirupghosh.com",
        "BACKEND_URL_READBACK_SOURCE": "railway-cli",
    }
    assert "export PROJECT_ID='project-123'" not in markdown
    assert "better-auth.session_token" not in markdown
    assert "export SESSION_ID='<SESSION_ID>'" in markdown
    assert "export BACKEND_URL_READBACK='https://api.neura.abhirupghosh.com'" in markdown


def test_readiness_rejects_group_readable_cookie_file(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("BETTER_AUTH_COOKIE", raising=False)
    cookie_file = tmp_path / "better-auth.cookie"
    cookie_file.write_text("better-auth.session_token=redacted\n")
    cookie_file.chmod(0o644)
    args = SimpleNamespace(
        phase="public",
        base_url="https://neura.abhirupghosh.com",
        cookie_file=str(cookie_file),
        cookie_env="BETTER_AUTH_COOKIE",
        prompt_cookie=False,
        require_all=False,
        backend_url_readback=None,
        backend_url_readback_source=None,
        oauth_backend_url_readback=None,
        oauth_backend_url_readback_source=None,
    )
    ids = {
        "PROJECT_ID": "project-123",
        "SESSION_ID": "session-123",
        "TEAM_ID": "team-123",
        "LINEAR_ISSUE_ID": "issue-123",
        "PR_NUMBER": "42",
    }

    readiness = measure._readiness(ids, args)
    markdown = measure._readiness_markdown(readiness)

    assert readiness.ready is False
    assert readiness.cookie_source == "file"
    assert readiness.cookie_present is True
    assert readiness.backend_url_readback is None
    assert readiness.cookie_failures == [
        "Cookie file must not be readable or writable by group/other users; "
        f"run chmod 600 {cookie_file}"
    ]
    assert "better-auth.session_token" not in markdown
    assert "chmod 600" in markdown


def test_readiness_accepts_private_cookie_file(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("BETTER_AUTH_COOKIE", raising=False)
    cookie_file = tmp_path / "better-auth.cookie"
    cookie_file.write_text("better-auth.session_token=redacted\n")
    cookie_file.chmod(0o600)
    args = SimpleNamespace(
        phase="public",
        base_url="https://neura.abhirupghosh.com",
        cookie_file=str(cookie_file),
        cookie_env="BETTER_AUTH_COOKIE",
        prompt_cookie=False,
        require_all=False,
        backend_url_readback=None,
        backend_url_readback_source=None,
        oauth_backend_url_readback=None,
        oauth_backend_url_readback_source=None,
    )
    ids = {
        "PROJECT_ID": "project-123",
        "SESSION_ID": "session-123",
        "TEAM_ID": "team-123",
        "LINEAR_ISSUE_ID": "issue-123",
        "PR_NUMBER": "42",
    }

    readiness = measure._readiness(ids, args)

    assert readiness.ready is True
    assert readiness.cookie_source == "file"
    assert readiness.cookie_present is True
    assert readiness.cookie_failures == []


def test_readiness_rejects_strict_capture_on_wrong_origin(monkeypatch) -> None:
    monkeypatch.setenv("BETTER_AUTH_COOKIE", "better-auth.session_token=redacted")
    args = SimpleNamespace(
        phase="public",
        base_url="https://preview.neura.abhirupghosh.com/",
        cookie_file=None,
        cookie_env="BETTER_AUTH_COOKIE",
        prompt_cookie=False,
        require_all=True,
        backend_url_readback="https://api.neura.abhirupghosh.com",
        backend_url_readback_source="railway-cli",
        oauth_backend_url_readback=None,
        oauth_backend_url_readback_source=None,
    )
    ids = {
        "PROJECT_ID": "project-123",
        "SESSION_ID": "session-123",
        "TEAM_ID": "team-123",
        "LINEAR_ISSUE_ID": "issue-123",
        "PR_NUMBER": "42",
    }

    readiness = measure._readiness(ids, args)
    markdown = measure._readiness_markdown(readiness)

    assert readiness.ready is False
    assert readiness.cookie_present is True
    assert readiness.require_all is True
    assert readiness.backend_url_readback == "https://api.neura.abhirupghosh.com"
    assert readiness.backend_url_readback_source == "railway-cli"
    assert readiness.base_url_failures == [
        "--phase public with --require-all requires --base-url='https://neura.abhirupghosh.com'"
    ]
    assert readiness.readback_failures == []
    assert "Base URL failures:" in markdown
    assert "https://preview.neura.abhirupghosh.com" in markdown


def test_readiness_rejects_missing_strict_private_readback_provenance(
    monkeypatch,
) -> None:
    monkeypatch.setenv("BETTER_AUTH_COOKIE", "better-auth.session_token=redacted")
    args = SimpleNamespace(
        phase="private",
        base_url="https://neura.abhirupghosh.com/",
        cookie_file=None,
        cookie_env="BETTER_AUTH_COOKIE",
        prompt_cookie=False,
        require_all=True,
        backend_url_readback="http://neura-api.railway.internal:8080",
        backend_url_readback_source=None,
        oauth_backend_url_readback="https://api.neura.abhirupghosh.com",
        oauth_backend_url_readback_source=None,
    )
    ids = {
        "PROJECT_ID": "project-123",
        "SESSION_ID": "session-123",
        "TEAM_ID": "team-123",
        "LINEAR_ISSUE_ID": "issue-123",
        "PR_NUMBER": "42",
    }

    readiness = measure._readiness(ids, args)
    markdown = measure._readiness_markdown(readiness)

    assert readiness.ready is False
    assert readiness.missing_ids == []
    assert readiness.cookie_present is True
    assert readiness.require_all is True
    assert readiness.backend_url_readback == "http://neura-api.railway.internal:8080"
    assert readiness.oauth_backend_url_readback == "https://api.neura.abhirupghosh.com"
    assert readiness.readback_failures == [
        "--phase private with --require-all requires --backend-url-readback-source=<source>",
        "--phase private with --require-all requires --oauth-backend-url-readback-source=<source>",
    ]
    assert "Status: not ready" in markdown
    assert "oauth-backend-url-readback-source" in markdown
