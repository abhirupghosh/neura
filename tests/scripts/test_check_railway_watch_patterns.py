from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


def _load_module():
    path = Path(__file__).resolve().parents[2] / "scripts" / "check-railway-watch-patterns.py"
    spec = importlib.util.spec_from_file_location("check_railway_watch_patterns", path)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


watch_checker = _load_module()


def test_docs_and_script_changes_do_not_match_share_watch_patterns() -> None:
    report = watch_checker.build_watch_pattern_report(
        config_path="railway.share.toml",
        changed_files=[
            "docs/runbooks/unified-intelligence-activation.md",
            "docs/_agent/index.v1.json",
            "scripts/export-deployment-status-evidence.py",
            "tests/scripts/test_export_deployment_status_evidence.py",
        ],
    )

    assert report == {
        "config": {
            "path": "railway.share.toml",
            "watch_pattern_count": 11,
        },
        "changed_file_count": 4,
        "matched": [],
        "should_deploy": False,
        "unmatched_file_count": 4,
    }


def test_share_app_change_matches_share_watch_patterns() -> None:
    report = watch_checker.build_watch_pattern_report(
        config_path="railway.share.toml",
        changed_files=["src/neura/share/app.py"],
    )

    assert report["should_deploy"] is True
    assert report["matched"] == [
        {
            "path": "src/neura/share/app.py",
            "pattern": "src/neura/share/**",
        }
    ]


def test_share_config_change_matches_exact_watch_pattern() -> None:
    report = watch_checker.build_watch_pattern_report(
        config_path="railway.share.toml",
        changed_files=["./railway.share.toml"],
    )

    assert report["should_deploy"] is True
    assert report["matched"] == [{"path": "railway.share.toml", "pattern": "railway.share.toml"}]


def test_cli_accepts_stdin_and_expect_no_deploy(capsys) -> None:
    original_stdin = sys.stdin
    try:
        sys.stdin = type("Input", (), {"read": lambda self: "docs/foo.md\n"})()
        result = watch_checker.main(
            [
                "--config",
                "railway.share.toml",
                "--changed-files",
                "-",
                "--expect-no-deploy",
            ]
        )
    finally:
        sys.stdin = original_stdin

    assert result == 0
    output = json.loads(capsys.readouterr().out)
    assert output["should_deploy"] is False


def test_cli_expect_no_deploy_fails_when_watch_pattern_matches(capsys) -> None:
    original_stdin = sys.stdin
    try:
        sys.stdin = type("Input", (), {"read": lambda self: "src/neura/share/app.py\n"})()
        result = watch_checker.main(
            [
                "--config",
                "railway.share.toml",
                "--changed-files",
                "-",
                "--expect-no-deploy",
            ]
        )
    finally:
        sys.stdin = original_stdin

    assert result == 1
    output = json.loads(capsys.readouterr().out)
    assert output["should_deploy"] is True
