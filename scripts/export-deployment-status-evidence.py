#!/usr/bin/env python3
"""Export metadata-only deployment status evidence from GitHub PR checks JSON."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_SERVICE_CONTEXT_PREFIX = "neura - "
_ALLOWED_SERVICES = frozenset(
    {
        "neura-api",
        "neura-frontend",
        "neura-share",
        "neura-worker",
    }
)
_READY_STATES = frozenset({"SUCCESS", "PASS"})
_FAILED_STATES = frozenset({"FAILURE", "ERROR", "FAIL", "FAILED"})
_WATCH_PATTERN_CHECK_KEYS = frozenset(
    {
        "changed_file_count",
        "matched_file_count",
        "matched_paths_excluded",
        "should_deploy",
        "unmatched_paths_excluded",
    }
)


def build_deployment_status_evidence(
    payload: Any,
    *,
    share_config_as_code_path_verified: bool = False,
    share_watch_patterns_verified: bool = False,
    share_docs_only_noop_verified: bool = False,
    share_watch_pattern_check: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return deployment evidence without copying URLs, logs, or raw check output."""

    ready: set[str] = set()
    failed: set[str] = set()
    for item in _status_items(payload):
        service = _service_name(item)
        if service is None:
            continue
        state = _state(item)
        if state in _READY_STATES:
            ready.add(service)
            failed.discard(service)
        elif state in _FAILED_STATES:
            failed.add(service)
            ready.discard(service)

    evidence: dict[str, Any] = {
        "record": {
            "timestamp_recorded": True,
            "operator_recorded": True,
        },
        "services": {
            "ready": sorted(ready),
            "failed": sorted(failed),
        },
        "content_boundary": {
            "logs_excluded": True,
            "deployment_urls_excluded": True,
            "secret_values_excluded": True,
        },
    }
    share_proof = {
        "config_as_code_path_verified": share_config_as_code_path_verified,
        "watch_patterns_verified": share_watch_patterns_verified,
        "docs_only_noop_verified": share_docs_only_noop_verified,
    }
    if share_watch_pattern_check is not None:
        share_proof["watch_pattern_check"] = _watch_pattern_check(share_watch_pattern_check)
    if any(share_proof.values()):
        evidence["share_service"] = share_proof
    return evidence


def _status_items(payload: Any) -> list[Any]:
    if isinstance(payload, dict):
        rollup = payload.get("statusCheckRollup")
        if isinstance(rollup, list):
            return rollup
        statuses = payload.get("statuses")
        if isinstance(statuses, list):
            return statuses
        if "context" in payload or "name" in payload:
            return [payload]
    if isinstance(payload, list):
        return payload
    raise ValueError("status check input must contain a statusCheckRollup list")


def _service_name(item: Any) -> str | None:
    if not isinstance(item, dict):
        return None
    context = item.get("context")
    if not isinstance(context, str):
        context = item.get("name")
    if not isinstance(context, str) or not context.startswith(_SERVICE_CONTEXT_PREFIX):
        return None
    service = context.removeprefix(_SERVICE_CONTEXT_PREFIX).strip()
    if service not in _ALLOWED_SERVICES:
        raise ValueError("status check input contains unsupported deployment service")
    return service


def _state(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    value = item.get("state")
    if not isinstance(value, str):
        value = item.get("conclusion")
    if not isinstance(value, str):
        value = item.get("status")
    return value.strip().upper()


def _read_json(path: str, label: str = "status check input") -> Any:
    try:
        text = sys.stdin.read() if path == "-" else Path(path).read_text()
        return json.loads(text)
    except OSError as exc:
        raise ValueError(f"could not read {label}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"{label} is not valid JSON") from exc


def _watch_pattern_check(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("watch-pattern input must be a JSON object")
    if set(str(key) for key in payload) == _WATCH_PATTERN_CHECK_KEYS:
        return _validated_sanitized_watch_pattern_check(payload)
    changed_file_count = payload.get("changed_file_count")
    if type(changed_file_count) is not int or changed_file_count < 0:
        raise ValueError("watch-pattern input is missing changed_file_count")
    matched = payload.get("matched")
    if not isinstance(matched, list):
        raise ValueError("watch-pattern input is missing matched")
    should_deploy = payload.get("should_deploy")
    if not isinstance(should_deploy, bool):
        raise ValueError("watch-pattern input is missing should_deploy")
    matched_file_count = len(matched)
    if matched_file_count > changed_file_count:
        raise ValueError("watch-pattern input has inconsistent counts")
    if should_deploy and matched_file_count == 0:
        raise ValueError("watch-pattern input has inconsistent counts")
    if not should_deploy and matched_file_count != 0:
        raise ValueError("watch-pattern input has inconsistent counts")
    return {
        "changed_file_count": changed_file_count,
        "matched_file_count": matched_file_count,
        "should_deploy": should_deploy,
        "matched_paths_excluded": True,
        "unmatched_paths_excluded": True,
    }


def _validated_sanitized_watch_pattern_check(payload: dict[str, Any]) -> dict[str, Any]:
    changed_file_count = payload.get("changed_file_count")
    if type(changed_file_count) is not int or changed_file_count < 0:
        raise ValueError("watch-pattern input is missing changed_file_count")
    matched_file_count = payload.get("matched_file_count")
    if type(matched_file_count) is not int or matched_file_count < 0:
        raise ValueError("watch-pattern input is missing matched_file_count")
    should_deploy = payload.get("should_deploy")
    if not isinstance(should_deploy, bool):
        raise ValueError("watch-pattern input is missing should_deploy")
    if matched_file_count > changed_file_count:
        raise ValueError("watch-pattern input has inconsistent counts")
    if should_deploy and matched_file_count == 0:
        raise ValueError("watch-pattern input has inconsistent counts")
    if not should_deploy and matched_file_count != 0:
        raise ValueError("watch-pattern input has inconsistent counts")
    if payload.get("matched_paths_excluded") is not True:
        raise ValueError("watch-pattern input is missing matched_paths_excluded")
    if payload.get("unmatched_paths_excluded") is not True:
        raise ValueError("watch-pattern input is missing unmatched_paths_excluded")
    return {
        "changed_file_count": changed_file_count,
        "matched_file_count": matched_file_count,
        "should_deploy": should_deploy,
        "matched_paths_excluded": True,
        "unmatched_paths_excluded": True,
    }


def _write_json(path: str | None, payload: Any) -> None:
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    if path:
        Path(path).write_text(text)
    else:
        sys.stdout.write(text)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Convert GitHub PR check JSON into metadata-only Neura deployment status evidence."
        )
    )
    parser.add_argument(
        "--checks-json",
        required=True,
        help=("Path to `gh pr view --json statusCheckRollup` output, or '-' to read stdin."),
    )
    parser.add_argument(
        "--output",
        help="Path to write deployment-status-evidence.json; defaults to stdout.",
    )
    parser.add_argument(
        "--share-config-as-code-path-verified",
        action="store_true",
        help="Record that neura-share is confirmed to use /railway.share.toml.",
    )
    parser.add_argument(
        "--share-watch-patterns-verified",
        action="store_true",
        help="Record that neura-share watch patterns were inspected.",
    )
    parser.add_argument(
        "--share-docs-only-noop-verified",
        action="store_true",
        help="Record that a docs-only push left neura-share as no-op.",
    )
    parser.add_argument(
        "--share-watch-pattern-json",
        help=(
            "Path to check-railway-watch-patterns.py JSON output. The exporter "
            "records counts and booleans only, not changed paths."
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        payload = _read_json(args.checks_json)
        share_watch_pattern_check = (
            _watch_pattern_check(_read_json(args.share_watch_pattern_json, "watch-pattern input"))
            if args.share_watch_pattern_json
            else None
        )
        evidence = build_deployment_status_evidence(
            payload,
            share_config_as_code_path_verified=args.share_config_as_code_path_verified,
            share_watch_patterns_verified=args.share_watch_patterns_verified,
            share_docs_only_noop_verified=args.share_docs_only_noop_verified,
            share_watch_pattern_check=share_watch_pattern_check,
        )
        _write_json(args.output, evidence)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
