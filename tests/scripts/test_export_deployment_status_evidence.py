from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


def _load_module():
    path = Path(__file__).resolve().parents[2] / "scripts" / "export-deployment-status-evidence.py"
    spec = importlib.util.spec_from_file_location("export_deployment_status_evidence", path)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_readiness_checker():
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


exporter = _load_module()
readiness_checker = _load_readiness_checker()


def _rollup_payload() -> dict[str, object]:
    return {
        "statusCheckRollup": [
            {
                "__typename": "StatusContext",
                "context": "neura - neura-api",
                "state": "SUCCESS",
                "targetUrl": "https://railway.example/api-deploy",
            },
            {
                "__typename": "StatusContext",
                "context": "neura - neura-frontend",
                "state": "SUCCESS",
                "targetUrl": "https://railway.example/frontend-deploy",
            },
            {
                "__typename": "StatusContext",
                "context": "neura - neura-worker",
                "state": "SUCCESS",
                "targetUrl": "https://railway.example/worker-deploy",
            },
            {
                "__typename": "StatusContext",
                "context": "neura - neura-share",
                "state": "FAILURE",
                "targetUrl": "https://railway.example/share-deploy?secret=must-not-copy",
            },
            {
                "__typename": "CheckRun",
                "name": "Test",
                "conclusion": "SUCCESS",
                "detailsUrl": "https://github.example/actions/logs",
            },
        ]
    }


def _commit_status_payload() -> dict[str, object]:
    return {
        "state": "failure",
        "sha": "1f6e3189b20f046b0730620afbea81bc4794241b",
        "statuses": [
            {
                "context": "neura - neura-worker",
                "state": "success",
                "description": "No deployment needed - watched paths not modified",
                "target_url": "https://railway.example/worker-deploy",
            },
            {
                "context": "neura - neura-frontend",
                "state": "success",
                "description": "No deployment needed - watched paths not modified",
                "target_url": "https://railway.example/frontend-deploy",
            },
            {
                "context": "neura - neura-api",
                "state": "success",
                "description": "No deployment needed - watched paths not modified",
                "target_url": "https://railway.example/api-deploy",
            },
            {
                "context": "neura - neura-share",
                "state": "failure",
                "description": "Deployment failed",
                "target_url": "https://railway.example/share-deploy?token=must-not-copy",
            },
        ],
    }


def _watch_pattern_payload() -> dict[str, object]:
    return {
        "changed_file_count": 2,
        "config": {
            "path": "railway.share.toml",
            "watch_pattern_count": 13,
        },
        "matched": [
            {
                "path": "src/neura/share/app.py",
                "pattern": "src/neura/share/**",
            }
        ],
        "should_deploy": True,
        "unmatched": ["docs/runbooks/unified-intelligence-activation.md"],
    }


def test_builds_metadata_only_deployment_status_evidence() -> None:
    evidence = exporter.build_deployment_status_evidence(_rollup_payload())

    assert evidence == {
        "record": {
            "timestamp_recorded": True,
            "operator_recorded": True,
        },
        "services": {
            "ready": ["neura-api", "neura-frontend", "neura-worker"],
            "failed": ["neura-share"],
        },
        "content_boundary": {
            "logs_excluded": True,
            "deployment_urls_excluded": True,
            "secret_values_excluded": True,
        },
    }
    serialized = json.dumps(evidence)
    assert "railway.example" not in serialized
    assert "github.example" not in serialized
    assert "must-not-copy" not in serialized


def test_builds_metadata_only_evidence_from_commit_status_api_payload() -> None:
    evidence = exporter.build_deployment_status_evidence(_commit_status_payload())

    assert evidence["services"] == {
        "ready": ["neura-api", "neura-frontend", "neura-worker"],
        "failed": ["neura-share"],
    }
    serialized = json.dumps(evidence)
    assert "railway.example" not in serialized
    assert "No deployment needed" not in serialized
    assert "Deployment failed" not in serialized
    assert "must-not-copy" not in serialized
    assert "1f6e3189" not in serialized


def test_pending_service_is_not_reported_ready_or_failed() -> None:
    evidence = exporter.build_deployment_status_evidence(
        {
            "statusCheckRollup": [
                {
                    "context": "neura - neura-api",
                    "state": "SUCCESS",
                },
                {
                    "context": "neura - neura-share",
                    "state": "PENDING",
                },
            ]
        }
    )

    assert evidence["services"] == {"ready": ["neura-api"], "failed": []}


def test_rejects_unsupported_deployment_service_without_echoing_name() -> None:
    payload = {
        "statusCheckRollup": [
            {
                "context": "neura - secret-production-service",
                "state": "FAILURE",
            }
        ]
    }

    try:
        exporter.build_deployment_status_evidence(payload)
    except ValueError as exc:
        message = str(exc)
    else:  # pragma: no cover - defensive branch
        raise AssertionError("expected unsupported service to fail")

    assert message == "status check input contains unsupported deployment service"
    assert "secret-production-service" not in message


def test_can_include_optional_share_service_proof() -> None:
    evidence = exporter.build_deployment_status_evidence(
        _rollup_payload(),
        share_config_as_code_path_verified=True,
        share_watch_patterns_verified=True,
        share_docs_only_noop_verified=True,
    )

    assert evidence["share_service"] == {
        "config_as_code_path_verified": True,
        "watch_patterns_verified": True,
        "docs_only_noop_verified": True,
    }


def test_exported_evidence_is_accepted_by_readiness_checker() -> None:
    payload = _rollup_payload()
    for item in payload["statusCheckRollup"]:
        if item.get("context") == "neura - neura-share":
            item["state"] = "SUCCESS"

    evidence = exporter.build_deployment_status_evidence(
        payload,
        share_config_as_code_path_verified=True,
        share_watch_patterns_verified=True,
        share_docs_only_noop_verified=True,
    )

    assert (
        readiness_checker._deployment_status_evidence_gap(
            evidence,
            required_services={"neura-share"},
        )
        is None
    )


def test_can_include_sanitized_share_watch_pattern_check() -> None:
    evidence = exporter.build_deployment_status_evidence(
        _rollup_payload(),
        share_config_as_code_path_verified=True,
        share_watch_patterns_verified=True,
        share_docs_only_noop_verified=True,
        share_watch_pattern_check=_watch_pattern_payload(),
    )

    assert evidence["share_service"]["watch_pattern_check"] == {
        "changed_file_count": 2,
        "matched_file_count": 1,
        "should_deploy": True,
        "matched_paths_excluded": True,
        "unmatched_paths_excluded": True,
    }
    serialized = json.dumps(evidence)
    assert "src/neura/share/app.py" not in serialized
    assert "docs/runbooks/unified-intelligence-activation.md" not in serialized
    assert "railway.share.toml" not in serialized


def test_rejects_impossible_share_watch_pattern_counts() -> None:
    malformed_watch_check = {
        "changed_file_count": 1,
        "matched_file_count": 2,
        "should_deploy": True,
        "matched_paths_excluded": True,
        "unmatched_paths_excluded": True,
    }

    try:
        exporter.build_deployment_status_evidence(
            _rollup_payload(),
            share_config_as_code_path_verified=True,
            share_watch_pattern_check=malformed_watch_check,
        )
    except ValueError as exc:
        message = str(exc)
    else:  # pragma: no cover - defensive branch
        raise AssertionError("expected impossible watch-pattern counts to fail")

    assert message == "watch-pattern input has inconsistent counts"


def test_cli_writes_evidence_file(tmp_path: Path) -> None:
    checks_path = tmp_path / "checks.json"
    output_path = tmp_path / "deployment-status-evidence.json"
    checks_path.write_text(json.dumps(_rollup_payload()))

    result = exporter.main(
        [
            "--checks-json",
            str(checks_path),
            "--output",
            str(output_path),
        ]
    )

    assert result == 0
    evidence = json.loads(output_path.read_text())
    assert evidence["services"]["failed"] == ["neura-share"]
    assert "targetUrl" not in output_path.read_text()


def test_cli_accepts_commit_status_api_payload(tmp_path: Path) -> None:
    checks_path = tmp_path / "commit-status.json"
    output_path = tmp_path / "deployment-status-evidence.json"
    checks_path.write_text(json.dumps(_commit_status_payload()))

    result = exporter.main(
        [
            "--checks-json",
            str(checks_path),
            "--output",
            str(output_path),
        ]
    )

    assert result == 0
    evidence_text = output_path.read_text()
    evidence = json.loads(evidence_text)
    assert evidence["services"]["ready"] == ["neura-api", "neura-frontend", "neura-worker"]
    assert evidence["services"]["failed"] == ["neura-share"]
    assert "target_url" not in evidence_text
    assert "description" not in evidence_text


def test_cli_includes_sanitized_watch_pattern_check(tmp_path: Path) -> None:
    checks_path = tmp_path / "checks.json"
    watch_path = tmp_path / "watch.json"
    output_path = tmp_path / "deployment-status-evidence.json"
    checks_path.write_text(json.dumps(_rollup_payload()))
    watch_path.write_text(json.dumps(_watch_pattern_payload()))

    result = exporter.main(
        [
            "--checks-json",
            str(checks_path),
            "--share-watch-pattern-json",
            str(watch_path),
            "--output",
            str(output_path),
        ]
    )

    assert result == 0
    evidence_text = output_path.read_text()
    evidence = json.loads(evidence_text)
    assert evidence["share_service"]["watch_pattern_check"]["matched_file_count"] == 1
    assert "src/neura/share/app.py" not in evidence_text
    assert "docs/runbooks/unified-intelligence-activation.md" not in evidence_text
