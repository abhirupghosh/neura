"""Compare public and private frontend-proxy measurement artifacts.

This script consumes the ``measurements.json`` files produced by
``measure_frontend_proxy_payloads.py`` and fails the Railway private-networking
rollout gate when route health changes or private summary latency regresses
beyond the configured allowance. It also rejects malformed artifacts,
non-canonical route sets, mismatched capture settings, and public/private route
path mismatches so artifacts captured with missing or different representative
routes cannot be compared accidentally.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

try:
    from scripts.frontend_proxy_route_metadata import (
        EXPECTED_FRONTEND_BASE_URL,
        EXPECTED_PROXY_BACKEND_ROUTES,
        EXPECTED_ROUTE_NAMES,
        PRIVATE_BACKEND_URL,
        PROXY_BACKEND_ROUTE_HEADER,
        PUBLIC_BACKEND_URL,
        REQUIRED_FORBIDDEN_RESPONSE_TEXT,
        REQUIRED_ID_NAMES,
        ROUTES,
        ROW_COUNT_HEADER,
        VALID_COOKIE_SOURCES,
    )
except ModuleNotFoundError:
    from frontend_proxy_route_metadata import (
        EXPECTED_FRONTEND_BASE_URL,
        EXPECTED_PROXY_BACKEND_ROUTES,
        EXPECTED_ROUTE_NAMES,
        PRIVATE_BACKEND_URL,
        PROXY_BACKEND_ROUTE_HEADER,
        PUBLIC_BACKEND_URL,
        REQUIRED_FORBIDDEN_RESPONSE_TEXT,
        REQUIRED_ID_NAMES,
        ROUTES,
        ROW_COUNT_HEADER,
        VALID_COOKIE_SOURCES,
    )


@dataclass(frozen=True)
class RouteComparison:
    name: str
    public_full_path: str | None
    private_full_path: str | None
    public_summary_path: str | None
    private_summary_path: str | None
    public_full_status: int | None
    private_full_status: int | None
    public_status: int | None
    private_status: int | None
    public_summary_bytes: int | None
    private_summary_bytes: int | None
    public_summary_ms: float | None
    private_summary_ms: float | None
    summary_bytes_delta: int | None
    summary_ms_delta: float | None
    summary_ms_delta_pct: float | None
    latency_regressed: bool
    status_failed: bool
    path_mismatch: bool
    status_history_failed: bool
    public_reduction_failed: bool
    private_reduction_failed: bool
    public_forbidden_text_hits: list[str]
    private_forbidden_text_hits: list[str]
    missing_in: str | None = None


def _load(
    path: Path,
    *,
    expected_phase: str | None = None,
    expected_route_names: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    with path.open() as file:
        payload = json.load(file)
    if payload.get("measurement_kind") != "frontend_proxy":
        raise ValueError(f"{path} is not a frontend_proxy measurement artifact")
    if not isinstance(payload.get("results"), list):
        raise ValueError(f"{path} is missing a results list")
    if not payload["results"]:
        raise ValueError(f"{path} has an empty results list")
    if expected_phase is not None and payload.get("phase") != expected_phase:
        raise ValueError(f"{path} has phase={payload.get('phase')!r}; expected {expected_phase!r}")
    seen_names: set[str] = set()
    for index, result in enumerate(payload["results"]):
        if not isinstance(result, dict):
            raise ValueError(f"{path} result #{index + 1} is not an object")
        name = result.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError(f"{path} result #{index + 1} is missing a route name")
        if name in seen_names:
            raise ValueError(f"{path} contains duplicate route name {name!r}")
        seen_names.add(name)
        for key in ("full_path", "summary_path"):
            if not isinstance(result.get(key), str) or not result[key]:
                raise ValueError(f"{path} result {name!r} is missing {key}")
    if expected_route_names is not None:
        expected = set(expected_route_names)
        actual = seen_names
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        if missing or extra:
            details = []
            if missing:
                details.append(f"missing routes: {', '.join(missing)}")
            if extra:
                details.append(f"unexpected routes: {', '.join(extra)}")
            raise ValueError(f"{path} does not match the canonical route set: {'; '.join(details)}")
    return payload


def _by_name(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for result in payload["results"]:
        name = result.get("name")
        if isinstance(name, str):
            results[name] = result
    return results


def _ids_present(payload: dict[str, Any]) -> set[str]:
    values = payload.get("ids_present")
    if not isinstance(values, list):
        return set()
    return {value for value in values if isinstance(value, str)}


def _validate_artifact_metadata(label: str, payload: dict[str, Any]) -> None:
    missing_ids = sorted(set(REQUIRED_ID_NAMES) - _ids_present(payload))
    if missing_ids:
        raise ValueError(
            f"{label} artifact is missing representative IDs: {', '.join(missing_ids)}"
        )

    cookie_source = payload.get("cookie_source")
    if cookie_source not in VALID_COOKIE_SOURCES:
        valid_sources = ", ".join(sorted(VALID_COOKIE_SOURCES))
        raise ValueError(f"{label} artifact must record a cookie_source from {valid_sources}")
    if payload.get("cookie_present") is not True:
        raise ValueError(f"{label} artifact must record cookie_present=true")
    if payload.get("auth_session_verified") is not True:
        raise ValueError(f"{label} artifact must record auth_session_verified=true")
    user_id_hash = payload.get("auth_user_id_hash")
    if not isinstance(user_id_hash, str) or not user_id_hash.strip():
        raise ValueError(f"{label} artifact must record auth_user_id_hash")

    forbidden_text = payload.get("forbidden_response_text")
    forbidden_text_values = forbidden_text if isinstance(forbidden_text, list) else []
    forbidden_values = {value.lower() for value in forbidden_text_values if isinstance(value, str)}
    missing_forbidden_text = sorted(
        value for value in REQUIRED_FORBIDDEN_RESPONSE_TEXT if value not in forbidden_values
    )
    if missing_forbidden_text:
        raise ValueError(
            f"{label} artifact is missing forbidden response text guard: "
            f"{', '.join(missing_forbidden_text)}"
        )


def _validate_railway_readback(
    label: str,
    payload: dict[str, Any],
    *,
    expected_backend_url: str,
    expected_oauth_backend_url: str | None = None,
) -> None:
    backend_url = payload.get("backend_url_readback")
    if backend_url != expected_backend_url:
        raise ValueError(
            f"{label} artifact has backend_url_readback={backend_url!r}; "
            f"expected {expected_backend_url!r}"
        )
    backend_url_source = payload.get("backend_url_readback_source")
    if not isinstance(backend_url_source, str) or not backend_url_source.strip():
        raise ValueError(f"{label} artifact must record backend_url_readback_source")
    if expected_oauth_backend_url is not None:
        oauth_backend_url = payload.get("oauth_backend_url_readback")
        if oauth_backend_url != expected_oauth_backend_url:
            raise ValueError(
                f"{label} artifact has oauth_backend_url_readback={oauth_backend_url!r}; "
                f"expected {expected_oauth_backend_url!r}"
            )
        oauth_backend_url_source = payload.get("oauth_backend_url_readback_source")
        if not isinstance(oauth_backend_url_source, str) or not oauth_backend_url_source.strip():
            raise ValueError(f"{label} artifact must record oauth_backend_url_readback_source")


def _generated_at(label: str, payload: dict[str, Any]) -> datetime:
    value = payload.get("generated_at")
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} artifact must record generated_at")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label} artifact has invalid generated_at={value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label} artifact generated_at must include timezone")
    return parsed.astimezone(UTC)


def _validate_capture_chronology(
    public_payload: dict[str, Any],
    private_payload: dict[str, Any],
) -> None:
    public_generated_at = _generated_at("public", public_payload)
    private_generated_at = _generated_at("private", private_payload)
    if private_generated_at <= public_generated_at:
        raise ValueError(
            "private artifact generated_at must be later than public artifact generated_at"
        )


def _validate_artifact_pair(
    public_payload: dict[str, Any], private_payload: dict[str, Any]
) -> None:
    _validate_artifact_metadata("public", public_payload)
    _validate_artifact_metadata("private", private_payload)
    _validate_capture_chronology(public_payload, private_payload)

    public_base_url = public_payload.get("base_url")
    private_base_url = private_payload.get("base_url")
    if (
        not isinstance(public_base_url, str)
        or not public_base_url
        or not isinstance(private_base_url, str)
        or not private_base_url
    ):
        raise ValueError("public/private artifacts must include non-empty base_url values")
    if public_base_url != private_base_url:
        raise ValueError(
            "public/private artifacts have different base_url values: "
            f"{public_base_url!r} != {private_base_url!r}"
        )
    if public_base_url != EXPECTED_FRONTEND_BASE_URL:
        raise ValueError(
            "public/private artifacts must be captured against the production frontend "
            f"{EXPECTED_FRONTEND_BASE_URL!r}"
        )

    _validate_railway_readback(
        "public",
        public_payload,
        expected_backend_url=PUBLIC_BACKEND_URL,
    )
    _validate_railway_readback(
        "private",
        private_payload,
        expected_backend_url=PRIVATE_BACKEND_URL,
        expected_oauth_backend_url=PUBLIC_BACKEND_URL,
    )

    if public_payload.get("require_reductions") is not True:
        raise ValueError("public artifact must be captured with --require-reductions")
    if private_payload.get("require_reductions") is not True:
        raise ValueError("private artifact must be captured with --require-reductions")
    if public_payload.get("require_all") is not True:
        raise ValueError("public artifact must be captured with --require-all")
    if private_payload.get("require_all") is not True:
        raise ValueError("private artifact must be captured with --require-all")
    if public_payload.get("save_bodies") is not False:
        raise ValueError("public artifact must record save_bodies=false")
    if private_payload.get("save_bodies") is not False:
        raise ValueError("private artifact must record save_bodies=false")

    public_iterations = public_payload.get("iterations")
    private_iterations = private_payload.get("iterations")
    if (
        not isinstance(public_iterations, int)
        or public_iterations < 1
        or not isinstance(private_iterations, int)
        or private_iterations < 1
    ):
        raise ValueError("public/private artifacts must include positive integer iterations")
    if public_iterations != private_iterations:
        raise ValueError(
            "public/private artifacts have different iterations values: "
            f"{public_iterations!r} != {private_iterations!r}"
        )


def _capture_settings(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "phase": payload.get("phase"),
        "base_url": payload.get("base_url"),
        "iterations": payload.get("iterations"),
        "require_all": payload.get("require_all"),
        "require_reductions": payload.get("require_reductions"),
        "save_bodies": payload.get("save_bodies"),
        "forbidden_response_text": payload.get("forbidden_response_text"),
        "ids_present": payload.get("ids_present"),
        "cookie_source": payload.get("cookie_source"),
        "cookie_present": payload.get("cookie_present"),
        "auth_session_verified": payload.get("auth_session_verified"),
        "auth_user_id_hash": payload.get("auth_user_id_hash"),
        "backend_url_readback": payload.get("backend_url_readback"),
        "backend_url_readback_source": payload.get("backend_url_readback_source"),
        "oauth_backend_url_readback": payload.get("oauth_backend_url_readback"),
        "oauth_backend_url_readback_source": payload.get("oauth_backend_url_readback_source"),
        "generated_at": payload.get("generated_at"),
    }


def _route_order(public: dict[str, Any], private: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for result in public["results"] + private["results"]:
        name = result.get("name")
        if isinstance(name, str) and name not in names:
            names.append(name)
    return names


def _sample_value(
    result: dict[str, Any] | None,
    mode: str,
    key: str,
) -> int | float | None:
    if result is None or result.get("skipped"):
        return None
    sample = result.get(mode)
    if not isinstance(sample, dict):
        return None
    value = sample.get(key)
    if isinstance(value, int | float):
        return value
    return None


def _status(result: dict[str, Any] | None, mode: str) -> int | None:
    value = _sample_value(result, mode, "status")
    if isinstance(value, int):
        return value
    return None


def _path(result: dict[str, Any] | None, key: str) -> str | None:
    if result is None:
        return None
    value = result.get(key)
    return value if isinstance(value, str) else None


def _healthy(status: int | None) -> bool:
    return status is not None and 200 <= status < 300


def _status_history_healthy(result: dict[str, Any] | None, mode: str) -> bool:
    if result is None or result.get("skipped"):
        return False
    sample = result.get(mode)
    if not isinstance(sample, dict):
        return False
    statuses = sample.get("statuses")
    if not isinstance(statuses, list) or not statuses:
        return False
    return all(isinstance(status, int) and _healthy(status) for status in statuses)


def _forbidden_text_hits(result: dict[str, Any] | None) -> list[str]:
    if result is None or result.get("skipped"):
        return []
    hits: set[str] = set()
    for mode in ("full", "summary"):
        sample = result.get(mode)
        if not isinstance(sample, dict):
            continue
        values = sample.get("forbidden_text_hits")
        if isinstance(values, list):
            hits.update(value for value in values if isinstance(value, str))
    return sorted(hits)


def _proxy_route_header_healthy(
    result: dict[str, Any] | None,
    *,
    expected: str,
) -> bool:
    if result is None or result.get("skipped"):
        return False
    for mode in ("full", "summary"):
        sample = result.get(mode)
        if not isinstance(sample, dict):
            return False
        headers = sample.get("headers")
        if not isinstance(headers, dict):
            return False
        if headers.get(PROXY_BACKEND_ROUTE_HEADER) != expected:
            return False
        header_history = sample.get("header_history")
        history = header_history if isinstance(header_history, list) else [headers]
        if any(
            not isinstance(header_set, dict)
            or header_set.get(PROXY_BACKEND_ROUTE_HEADER) != expected
            for header_set in history
        ):
            return False
    return True


def _summary_required_headers_healthy(result: dict[str, Any] | None) -> bool:
    if result is None or result.get("skipped"):
        return False
    route = next((route for route in ROUTES if route.name == result.get("name")), None)
    if not route or not route.summary_required_headers:
        return True
    sample = result.get("summary")
    if not isinstance(sample, dict):
        return False
    headers = sample.get("headers")
    if not isinstance(headers, dict):
        return False
    if any(not headers.get(required) for required in route.summary_required_headers):
        return False
    header_history = sample.get("header_history")
    history = header_history if isinstance(header_history, list) else [headers]
    return all(
        isinstance(header_set, dict)
        and all(header_set.get(required) for required in route.summary_required_headers)
        and _summary_row_count_header_healthy(header_set, route)
        for header_set in history
    )


def _summary_row_count_header_healthy(headers: dict[str, Any], route: Any) -> bool:
    min_row_count = getattr(route, "summary_min_row_count", None)
    if min_row_count is None:
        return True
    try:
        row_count = int(headers.get(ROW_COUNT_HEADER, ""))
    except (TypeError, ValueError):
        return False
    return row_count >= min_row_count


def _summary_reduction_healthy(result: dict[str, Any] | None) -> bool:
    if result is None or result.get("skipped"):
        return False
    full = result.get("full")
    summary = result.get("summary")
    if not isinstance(full, dict) or not isinstance(summary, dict):
        return False

    full_counts = full.get("byte_counts")
    summary_counts = summary.get("byte_counts")
    if isinstance(full_counts, list) and isinstance(summary_counts, list):
        if not full_counts or len(full_counts) != len(summary_counts):
            return False
        return all(
            isinstance(full_bytes, int)
            and isinstance(summary_bytes, int)
            and summary_bytes < full_bytes
            for full_bytes, summary_bytes in zip(full_counts, summary_counts, strict=True)
        )

    full_bytes = full.get("bytes")
    summary_bytes = summary.get("bytes")
    return (
        isinstance(full_bytes, int)
        and isinstance(summary_bytes, int)
        and summary_bytes < full_bytes
    )


def _pct_delta(old: float | None, new: float | None) -> float | None:
    if old in (None, 0) or new is None:
        return None
    return round(((new - old) / old) * 100, 2)


def _compare_route(
    name: str,
    *,
    public_result: dict[str, Any] | None,
    private_result: dict[str, Any] | None,
    max_summary_regression_pct: float,
) -> RouteComparison:
    public_full_path = _path(public_result, "full_path")
    private_full_path = _path(private_result, "full_path")
    public_summary_path = _path(public_result, "summary_path")
    private_summary_path = _path(private_result, "summary_path")
    public_full_status = _status(public_result, "full")
    private_full_status = _status(private_result, "full")
    public_status = _status(public_result, "summary")
    private_status = _status(private_result, "summary")
    public_bytes = _sample_value(public_result, "summary", "bytes")
    private_bytes = _sample_value(private_result, "summary", "bytes")
    public_ms = _sample_value(public_result, "summary", "elapsed_ms")
    private_ms = _sample_value(private_result, "summary", "elapsed_ms")
    public_forbidden_hits = _forbidden_text_hits(public_result)
    private_forbidden_hits = _forbidden_text_hits(private_result)

    missing_in = None
    if public_result is None:
        missing_in = "public"
    elif private_result is None:
        missing_in = "private"
    path_mismatch = missing_in is None and (
        public_full_path != private_full_path or public_summary_path != private_summary_path
    )
    status_history_failed = missing_in is None and not (
        _status_history_healthy(public_result, "full")
        and _status_history_healthy(public_result, "summary")
        and _status_history_healthy(private_result, "full")
        and _status_history_healthy(private_result, "summary")
    )

    summary_bytes_delta = (
        int(private_bytes) - int(public_bytes)
        if isinstance(public_bytes, int) and isinstance(private_bytes, int)
        else None
    )
    summary_ms_delta = (
        round(float(private_ms) - float(public_ms), 3)
        if public_ms is not None and private_ms is not None
        else None
    )
    summary_ms_delta_pct = _pct_delta(
        float(public_ms) if public_ms is not None else None,
        float(private_ms) if private_ms is not None else None,
    )
    public_reduction_failed = not _summary_reduction_healthy(public_result)
    private_reduction_failed = not _summary_reduction_healthy(private_result)

    status_failed = (
        missing_in is not None
        or path_mismatch
        or bool(public_result and public_result.get("skipped"))
        or bool(private_result and private_result.get("skipped"))
        or not _healthy(public_full_status)
        or not _healthy(private_full_status)
        or not _healthy(public_status)
        or not _healthy(private_status)
        or status_history_failed
        or bool(public_forbidden_hits)
        or bool(private_forbidden_hits)
        or public_reduction_failed
        or private_reduction_failed
        or not _proxy_route_header_healthy(
            public_result,
            expected=EXPECTED_PROXY_BACKEND_ROUTES["public"],
        )
        or not _proxy_route_header_healthy(
            private_result,
            expected=EXPECTED_PROXY_BACKEND_ROUTES["private"],
        )
        or not _summary_required_headers_healthy(public_result)
        or not _summary_required_headers_healthy(private_result)
    )
    latency_regressed = (
        not status_failed
        and summary_ms_delta_pct is not None
        and summary_ms_delta_pct > max_summary_regression_pct
    )

    return RouteComparison(
        name=name,
        public_full_path=public_full_path,
        private_full_path=private_full_path,
        public_summary_path=public_summary_path,
        private_summary_path=private_summary_path,
        public_full_status=public_full_status,
        private_full_status=private_full_status,
        public_status=public_status,
        private_status=private_status,
        public_summary_bytes=int(public_bytes) if isinstance(public_bytes, int) else None,
        private_summary_bytes=int(private_bytes) if isinstance(private_bytes, int) else None,
        public_summary_ms=float(public_ms) if public_ms is not None else None,
        private_summary_ms=float(private_ms) if private_ms is not None else None,
        summary_bytes_delta=summary_bytes_delta,
        summary_ms_delta=summary_ms_delta,
        summary_ms_delta_pct=summary_ms_delta_pct,
        latency_regressed=latency_regressed,
        status_failed=status_failed,
        path_mismatch=path_mismatch,
        status_history_failed=status_history_failed,
        public_reduction_failed=public_reduction_failed,
        private_reduction_failed=private_reduction_failed,
        public_forbidden_text_hits=public_forbidden_hits,
        private_forbidden_text_hits=private_forbidden_hits,
        missing_in=missing_in,
    )


def _compare(
    public_payload: dict[str, Any],
    private_payload: dict[str, Any],
    *,
    max_summary_regression_pct: float,
) -> list[RouteComparison]:
    public_by_name = _by_name(public_payload)
    private_by_name = _by_name(private_payload)
    return [
        _compare_route(
            name,
            public_result=public_by_name.get(name),
            private_result=private_by_name.get(name),
            max_summary_regression_pct=max_summary_regression_pct,
        )
        for name in _route_order(public_payload, private_payload)
    ]


def _failure_reasons(
    comparisons: list[RouteComparison],
    *,
    max_regressed_routes: int,
) -> list[str]:
    failures: list[str] = []
    unhealthy = [item.name for item in comparisons if item.status_failed]
    if unhealthy:
        failures.append(f"unhealthy_or_missing_routes={','.join(unhealthy)}")

    mismatched = [item.name for item in comparisons if item.path_mismatch]
    if mismatched:
        failures.append(f"path_mismatch_routes={','.join(mismatched)}")

    regressed = [item.name for item in comparisons if item.latency_regressed]
    if len(regressed) > max_regressed_routes:
        failures.append(
            f"latency_regressed_routes={','.join(regressed)} allowed={max_regressed_routes}"
        )
    return failures


def _format(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def _markdown(comparisons: list[RouteComparison], failures: list[str]) -> str:
    lines = [
        "| Route family | Public full | Private full | Public summary | Private summary | "
        "Public summary bytes | "
        "Private summary bytes | Byte delta | Public p50 ms | Private p50 ms | "
        "MS delta | MS delta % | Result |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for item in comparisons:
        if item.status_failed:
            if item.missing_in:
                result = f"fail: missing in {item.missing_in}"
            elif item.path_mismatch:
                result = "fail: path mismatch"
            elif item.public_forbidden_text_hits or item.private_forbidden_text_hits:
                result = "fail: forbidden response text"
            else:
                result = "fail: route health"
        elif item.latency_regressed:
            result = "fail: latency regression"
        else:
            result = "pass"
        lines.append(
            f"| {item.name} | {_format(item.public_full_status)} | "
            f"{_format(item.private_full_status)} | {_format(item.public_status)} | "
            f"{_format(item.private_status)} | "
            f"{_format(item.public_summary_bytes)} | {_format(item.private_summary_bytes)} | "
            f"{_format(item.summary_bytes_delta)} | {_format(item.public_summary_ms)} | "
            f"{_format(item.private_summary_ms)} | {_format(item.summary_ms_delta)} | "
            f"{_format(item.summary_ms_delta_pct)} | {result} |"
        )
    if failures:
        lines.append("")
        lines.append("Failures:")
        lines.extend(f"- {failure}" for failure in failures)
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public", required=True, type=Path)
    parser.add_argument("--private", required=True, type=Path)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Defaults to /tmp/neura-payload-measurements/<timestamp>-comparison",
    )
    parser.add_argument("--max-regressed-routes", type=int, default=0)
    parser.add_argument("--max-summary-regression-pct", type=float, default=0.0)
    args = parser.parse_args()

    if args.max_regressed_routes < 0:
        raise SystemExit("--max-regressed-routes must be >= 0")
    if args.max_summary_regression_pct < 0:
        raise SystemExit("--max-summary-regression-pct must be >= 0")

    public_payload = _load(
        args.public,
        expected_phase="public",
        expected_route_names=EXPECTED_ROUTE_NAMES,
    )
    private_payload = _load(
        args.private,
        expected_phase="private",
        expected_route_names=EXPECTED_ROUTE_NAMES,
    )
    _validate_artifact_pair(public_payload, private_payload)
    comparisons = _compare(
        public_payload,
        private_payload,
        max_summary_regression_pct=args.max_summary_regression_pct,
    )
    failures = _failure_reasons(
        comparisons,
        max_regressed_routes=args.max_regressed_routes,
    )

    output_dir = args.output_dir or Path(
        f"/tmp/neura-payload-measurements/{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-comparison"
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    payload = {
        "measurement_kind": "frontend_proxy_comparison",
        "generated_at": datetime.now(UTC).isoformat(),
        "public_path": str(args.public),
        "private_path": str(args.private),
        "public_capture": _capture_settings(public_payload),
        "private_capture": _capture_settings(private_payload),
        "max_regressed_routes": args.max_regressed_routes,
        "max_summary_regression_pct": args.max_summary_regression_pct,
        "status": "fail" if failures else "pass",
        "failure_reasons": failures,
        "comparisons": [asdict(item) for item in comparisons],
    }
    (output_dir / "comparison.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n"
    )
    markdown = _markdown(comparisons, failures)
    (output_dir / "comparison.md").write_text(markdown)
    print(markdown)
    print(f"wrote {output_dir}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
