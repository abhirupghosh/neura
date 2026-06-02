"""Measure authenticated frontend-proxy payload bytes and latency.

This script is for the production/Railway measurement gate in Project 017. It
does not mutate Railway. Run it once before changing ``BACKEND_URL`` and again
after the authorized private-network rollout, using the same IDs and cookie.

Cookie handling intentionally avoids command-line secrets. Provide one of:

- ``BETTER_AUTH_COOKIE`` environment variable
- ``--cookie-file`` containing a Cookie header value
- ``--prompt-cookie`` to enter the Cookie header interactively

Example:
    BETTER_AUTH_COOKIE='better-auth.session_token=...' \\
    uv run python scripts/measure_frontend_proxy_payloads.py \\
      --phase public \\
      --base-url https://neura.abhirupghosh.com \\
      --ids PROJECT_ID=...,SESSION_ID=...,TEAM_ID=...,LINEAR_ISSUE_ID=...,PR_NUMBER=...
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from string import Formatter

import httpx

try:
    from scripts.frontend_proxy_route_metadata import (
        EXPECTED_FRONTEND_BASE_URL,
        EXPECTED_PROXY_BACKEND_ROUTES,
        PRIVATE_BACKEND_URL,
        PROJECTION_MODE_HEADER,
        PROXY_BACKEND_ROUTE_HEADER,
        PUBLIC_BACKEND_URL,
        REQUIRED_ID_NAMES,
        ROUTES,
        ROW_COUNT_HEADER,
        SERIALIZED_BYTES_HEADER,
        RoutePair,
    )
except ModuleNotFoundError:
    from frontend_proxy_route_metadata import (
        EXPECTED_FRONTEND_BASE_URL,
        EXPECTED_PROXY_BACKEND_ROUTES,
        PRIVATE_BACKEND_URL,
        PROJECTION_MODE_HEADER,
        PROXY_BACKEND_ROUTE_HEADER,
        PUBLIC_BACKEND_URL,
        REQUIRED_ID_NAMES,
        ROUTES,
        ROW_COUNT_HEADER,
        SERIALIZED_BYTES_HEADER,
        RoutePair,
    )


@dataclass
class Sample:
    status: int | None
    bytes: int | None
    elapsed_ms: float | None
    statuses: list[int] = field(default_factory=list)
    byte_counts: list[int] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)
    header_history: list[dict[str, str]] = field(default_factory=list)
    forbidden_text_hits: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass
class RouteMeasurement:
    name: str
    phase: str
    base_url: str
    full_path: str
    summary_path: str
    required_ids: list[str]
    full: Sample | None
    summary: Sample | None
    reduction_bytes: int | None
    reduction_pct: float | None
    skipped: bool
    skip_reason: str | None = None
    notes: str = ""


@dataclass(frozen=True)
class RoutePlan:
    name: str
    full_path: str
    summary_path: str
    required_ids: list[str]
    missing_ids: list[str]
    notes: str = ""


@dataclass(frozen=True)
class Readiness:
    measurement_kind: str
    phase: str
    base_url: str
    require_all: bool
    generated_at: str
    ids_present: list[str]
    missing_ids: list[str]
    cookie_source: str
    cookie_present: bool
    backend_url_readback: str | None
    backend_url_readback_source: str | None
    oauth_backend_url_readback: str | None
    oauth_backend_url_readback_source: str | None
    cookie_failures: list[str]
    base_url_failures: list[str]
    readback_failures: list[str]
    input_template: dict[str, str]
    ready: bool
    routes: list[RoutePlan]


@dataclass(frozen=True)
class AuthVerification:
    verified: bool
    status: int | None
    session_present: bool
    user_present: bool
    user_id_hash: str | None
    error: str | None = None


HEADER_PREFIXES = ("x-neura-",)
SENSITIVE_HEADER_NAMES = {
    "authorization",
    "cookie",
    "proxy-authorization",
    "set-cookie",
}


def _parse_ids(raw: str) -> dict[str, str]:
    ids: dict[str, str] = {}
    if raw:
        for chunk in raw.split(","):
            if not chunk.strip():
                continue
            if "=" not in chunk:
                raise ValueError(f"Invalid --ids fragment {chunk!r}; expected KEY=value")
            key, value = chunk.split("=", 1)
            ids[key.strip()] = value.strip()

    for key in ("PROJECT_ID", "SESSION_ID", "TEAM_ID", "LINEAR_ISSUE_ID", "PR_NUMBER"):
        value = os.environ.get(key)
        if value and key not in ids:
            ids[key] = value
    return ids


def _fields(path: str) -> set[str]:
    return {field for _, field, _, _ in Formatter().parse(path) if field}


def _route_required_ids(route: RoutePair) -> list[str]:
    return sorted(_fields(route.full_path) | _fields(route.summary_path))


def _route_plan(ids: dict[str, str]) -> list[RoutePlan]:
    plans: list[RoutePlan] = []
    for route in ROUTES:
        required = _route_required_ids(route)
        missing = [key for key in required if not ids.get(key)]
        full_path = route.full_path if missing else route.full_path.format(**ids)
        summary_path = route.summary_path if missing else route.summary_path.format(**ids)
        plans.append(
            RoutePlan(
                name=route.name,
                full_path=full_path,
                summary_path=summary_path,
                required_ids=required,
                missing_ids=missing,
                notes=route.notes,
            )
        )
    return plans


def _route_plan_markdown(plans: list[RoutePlan]) -> str:
    lines = [
        "| Route family | Full path | Summary path | Missing IDs | Notes |",
        "|---|---|---|---|---|",
    ]
    for plan in plans:
        missing = ", ".join(plan.missing_ids)
        lines.append(
            f"| {plan.name} | `{plan.full_path}` | `{plan.summary_path}` | {missing} | "
            f"{plan.notes} |"
        )
    return "\n".join(lines) + "\n"


def _cookie_source(args: argparse.Namespace) -> str:
    if args.cookie_file:
        return "file"
    if os.environ.get(args.cookie_env):
        return "env"
    if args.prompt_cookie:
        return "prompt"
    return "none"


def _cookie_present(args: argparse.Namespace) -> bool:
    if args.cookie_file:
        try:
            return bool(Path(args.cookie_file).read_text().strip())
        except OSError:
            return False
    env_value = os.environ.get(args.cookie_env)
    return bool(env_value and env_value.strip())


def _cookie_file_permission_failures(args: argparse.Namespace) -> list[str]:
    if not args.cookie_file:
        return []
    path = Path(args.cookie_file)
    try:
        mode = path.stat().st_mode & 0o777
    except OSError:
        return []
    if mode & 0o077:
        return [
            "Cookie file must not be readable or writable by group/other users; "
            f"run chmod 600 {path}"
        ]
    return []


def _readiness(ids: dict[str, str], args: argparse.Namespace) -> Readiness:
    plans = _route_plan(ids)
    missing_ids = sorted({missing for plan in plans for missing in plan.missing_ids})
    cookie_source = _cookie_source(args)
    cookie_present = _cookie_present(args)
    cookie_failures = _cookie_file_permission_failures(args)
    base_url_failures = _base_url_requirement_failures(args)
    readback_failures = _readback_requirement_failures(args)
    return Readiness(
        measurement_kind="frontend_proxy_readiness",
        phase=args.phase,
        base_url=args.base_url.rstrip("/"),
        require_all=args.require_all,
        generated_at=datetime.now(UTC).isoformat(),
        ids_present=sorted(ids),
        missing_ids=missing_ids,
        cookie_source=cookie_source,
        cookie_present=cookie_present,
        backend_url_readback=args.backend_url_readback,
        backend_url_readback_source=args.backend_url_readback_source,
        oauth_backend_url_readback=args.oauth_backend_url_readback,
        oauth_backend_url_readback_source=args.oauth_backend_url_readback_source,
        cookie_failures=cookie_failures,
        base_url_failures=base_url_failures,
        readback_failures=readback_failures,
        input_template=_readiness_input_template(missing_ids, args),
        ready=(
            not missing_ids
            and cookie_present
            and not cookie_failures
            and not base_url_failures
            and not readback_failures
        ),
        routes=plans,
    )


def _readiness_input_template(missing_ids: list[str], args: argparse.Namespace) -> dict[str, str]:
    template = {key: f"<{key}>" for key in REQUIRED_ID_NAMES if key in missing_ids}
    if _cookie_source(args) == "none" or not _cookie_present(args):
        template[args.cookie_env] = "<Better Auth Cookie header>"
        template["BETTER_AUTH_COOKIE_FILE"] = "/path/to/better-auth.cookie"
    if args.require_all and args.phase == "public":
        template["BACKEND_URL_READBACK"] = PUBLIC_BACKEND_URL
        template["BACKEND_URL_READBACK_SOURCE"] = "railway-cli"
    elif args.require_all and args.phase == "private":
        template["BACKEND_URL_READBACK"] = PRIVATE_BACKEND_URL
        template["BACKEND_URL_READBACK_SOURCE"] = "railway-cli"
        template["OAUTH_BACKEND_URL_READBACK"] = PUBLIC_BACKEND_URL
        template["OAUTH_BACKEND_URL_READBACK_SOURCE"] = "railway-cli"
    return template


def _readiness_input_template_markdown(template: dict[str, str]) -> str:
    if not template:
        return ""
    lines = [
        "Input template:",
        "",
        "```bash",
    ]
    for key, value in template.items():
        lines.append(f"export {key}='{value}'")
    if "BETTER_AUTH_COOKIE_FILE" in template:
        lines.append("# Or store the cookie header in that file and run chmod 600 on it.")
    lines.extend(
        [
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def _readiness_markdown(readiness: Readiness) -> str:
    status = "ready" if readiness.ready else "not ready"
    lines = [
        f"Status: {status}",
        "",
        f"- Phase: `{readiness.phase}`",
        f"- Base URL: `{readiness.base_url}`",
        f"- Require all: `{readiness.require_all}`",
        f"- IDs present: {', '.join(readiness.ids_present)}",
        f"- Missing IDs: {', '.join(readiness.missing_ids)}",
        f"- Cookie source: `{readiness.cookie_source}`",
        f"- Cookie present: `{readiness.cookie_present}`",
        f"- BACKEND_URL readback: `{readiness.backend_url_readback}`",
        f"- BACKEND_URL readback source: `{readiness.backend_url_readback_source}`",
        f"- OAUTH_BACKEND_URL readback: `{readiness.oauth_backend_url_readback}`",
        f"- OAUTH_BACKEND_URL readback source: `{readiness.oauth_backend_url_readback_source}`",
        f"- Cookie failures: {'; '.join(readiness.cookie_failures)}",
        f"- Base URL failures: {'; '.join(readiness.base_url_failures)}",
        f"- Readback failures: {'; '.join(readiness.readback_failures)}",
        "",
        _readiness_input_template_markdown(readiness.input_template).rstrip(),
        "",
        _route_plan_markdown(readiness.routes).rstrip(),
    ]
    return "\n".join(lines) + "\n"


def _cookie(args: argparse.Namespace) -> str:
    if args.cookie_file:
        return Path(args.cookie_file).read_text().strip()
    env_value = os.environ.get(args.cookie_env)
    if env_value:
        return env_value.strip()
    if args.prompt_cookie:
        return getpass.getpass("Better Auth Cookie header: ").strip()
    return ""


def _headers(resp: httpx.Response) -> dict[str, str]:
    return {
        key.lower(): value
        for key, value in resp.headers.items()
        if key.lower().startswith(HEADER_PREFIXES)
    }


def _artifact_headers(resp: httpx.Response) -> dict[str, str]:
    return {
        key: "[redacted]" if key.lower() in SENSITIVE_HEADER_NAMES else value
        for key, value in resp.headers.items()
    }


def _percentile(values: list[float], percentile: int) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return round(values[0], 3)
    return round(
        statistics.quantiles(values, n=100, method="inclusive")[percentile - 1],
        3,
    )


def _forbidden_text_hits(content: bytes, forbidden_texts: tuple[str, ...]) -> list[str]:
    if not forbidden_texts:
        return []
    text = content.decode("utf-8", errors="ignore").lower()
    return sorted({needle for needle in forbidden_texts if needle.lower() in text})


def _request(
    client: httpx.Client,
    path: str,
    *,
    iterations: int,
    output_dir: Path,
    name: str,
    mode: str,
    save_bodies: bool,
    forbidden_texts: tuple[str, ...],
) -> Sample:
    samples: list[float] = []
    statuses: list[int] = []
    byte_counts: list[int] = []
    header_history: list[dict[str, str]] = []
    forbidden_hits: set[str] = set()
    last_response: httpx.Response | None = None
    for i in range(iterations):
        started = time.perf_counter()
        try:
            response = client.get(path)
        except httpx.HTTPError as exc:
            return Sample(
                status=None,
                bytes=None,
                elapsed_ms=None,
                statuses=[],
                error=f"{type(exc).__name__}: {exc}",
            )
        elapsed_ms = (time.perf_counter() - started) * 1000
        samples.append(elapsed_ms)
        statuses.append(response.status_code)
        byte_counts.append(len(response.content))
        header_history.append(_headers(response))
        forbidden_hits.update(_forbidden_text_hits(response.content, forbidden_texts))
        last_response = response
        if save_bodies:
            (output_dir / f"{name}.{mode}.{i + 1}.body").write_bytes(response.content)

    assert last_response is not None
    (output_dir / f"{name}.{mode}.headers.json").write_text(
        json.dumps(_artifact_headers(last_response), indent=2, sort_keys=True) + "\n"
    )
    return Sample(
        status=statuses[-1],
        bytes=len(last_response.content),
        elapsed_ms=_percentile(samples, 50),
        statuses=statuses,
        byte_counts=byte_counts,
        headers=_headers(last_response),
        header_history=header_history,
        forbidden_text_hits=sorted(forbidden_hits),
    )


def _hash_auth_user_id(user_id: str) -> str:
    return hashlib.sha256(user_id.encode("utf-8")).hexdigest()


def _verify_auth_session(client: httpx.Client) -> AuthVerification:
    try:
        response = client.get("/api/auth/get-session")
    except httpx.HTTPError as exc:
        return AuthVerification(
            verified=False,
            status=None,
            session_present=False,
            user_present=False,
            user_id_hash=None,
            error=f"{type(exc).__name__}: {exc}",
        )
    try:
        payload = response.json()
    except ValueError:
        payload = None
    session = payload.get("session") if isinstance(payload, dict) else None
    user = payload.get("user") if isinstance(payload, dict) else None
    user_id = user.get("id") if isinstance(user, dict) else None
    verified = response.is_success and isinstance(session, dict) and isinstance(user_id, str)
    return AuthVerification(
        verified=verified,
        status=response.status_code,
        session_present=isinstance(session, dict),
        user_present=isinstance(user, dict),
        user_id_hash=_hash_auth_user_id(user_id) if isinstance(user_id, str) else None,
        error=None if verified else "missing valid Better Auth session/user",
    )


def _measure_route(
    route: RoutePair,
    *,
    client: httpx.Client,
    ids: dict[str, str],
    phase: str,
    base_url: str,
    iterations: int,
    output_dir: Path,
    save_bodies: bool,
    forbidden_texts: tuple[str, ...],
) -> RouteMeasurement:
    required = _route_required_ids(route)
    missing = [key for key in required if not ids.get(key)]
    if missing:
        return RouteMeasurement(
            name=route.name,
            phase=phase,
            base_url=base_url,
            full_path=route.full_path,
            summary_path=route.summary_path,
            required_ids=required,
            full=None,
            summary=None,
            reduction_bytes=None,
            reduction_pct=None,
            skipped=True,
            skip_reason=f"missing ids: {', '.join(missing)}",
            notes=route.notes,
        )

    full_path = route.full_path.format(**ids)
    summary_path = route.summary_path.format(**ids)
    full = _request(
        client,
        full_path,
        iterations=iterations,
        output_dir=output_dir,
        name=route.name,
        mode="full",
        save_bodies=save_bodies,
        forbidden_texts=forbidden_texts,
    )
    summary = _request(
        client,
        summary_path,
        iterations=iterations,
        output_dir=output_dir,
        name=route.name,
        mode="summary",
        save_bodies=save_bodies,
        forbidden_texts=forbidden_texts,
    )

    reduction_bytes: int | None = None
    reduction_pct: float | None = None
    if full.bytes is not None and summary.bytes is not None:
        reduction_bytes = full.bytes - summary.bytes
        reduction_pct = round((reduction_bytes / full.bytes) * 100, 2) if full.bytes else 0.0

    return RouteMeasurement(
        name=route.name,
        phase=phase,
        base_url=base_url,
        full_path=full_path,
        summary_path=summary_path,
        required_ids=required,
        full=full,
        summary=summary,
        reduction_bytes=reduction_bytes,
        reduction_pct=reduction_pct,
        skipped=False,
        notes=route.notes,
    )


def _markdown(results: list[RouteMeasurement]) -> str:
    lines = [
        "| Route family | Full status | Full bytes | Summary status | Summary bytes | "
        "Reduction | p50 full ms | p50 summary ms | Full rows | Summary rows | "
        "Summary backend bytes | Projection | Proxy route | Notes |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|",
    ]
    for result in results:
        if result.skipped:
            lines.append(
                f"| {result.name} | skipped |  | skipped |  |  |  |  |  |  |  |  |  | "
                f"{result.skip_reason} |"
            )
            continue
        assert result.full is not None and result.summary is not None
        reduction = f"{result.reduction_pct:.2f}%" if result.reduction_pct is not None else ""
        full_rows = _sample_header(result.full, ROW_COUNT_HEADER)
        summary_rows = _sample_header(result.summary, ROW_COUNT_HEADER)
        summary_backend_bytes = _sample_header(result.summary, SERIALIZED_BYTES_HEADER)
        projection_mode = _sample_header(result.summary, PROJECTION_MODE_HEADER)
        proxy_route = result.summary.headers.get(
            PROXY_BACKEND_ROUTE_HEADER,
            result.full.headers.get(PROXY_BACKEND_ROUTE_HEADER, ""),
        )
        notes = result.notes
        forbidden_hits = sorted(
            set(result.full.forbidden_text_hits) | set(result.summary.forbidden_text_hits)
        )
        if forbidden_hits:
            notes = f"{notes} forbidden text: {', '.join(forbidden_hits)}".strip()
        lines.append(
            f"| {result.name} | {result.full.status} | {result.full.bytes} | "
            f"{result.summary.status} | {result.summary.bytes} | {reduction} | "
            f"{result.full.elapsed_ms} | {result.summary.elapsed_ms} | "
            f"{full_rows} | {summary_rows} | {summary_backend_bytes} | "
            f"{projection_mode} | {proxy_route} | {notes} |"
        )
    return "\n".join(lines) + "\n"


def _status_or_skip_failed(result: RouteMeasurement) -> bool:
    full_statuses = result.full.statuses if result.full else []
    summary_statuses = result.summary.statuses if result.summary else []
    return (
        result.skipped
        or not result.full
        or not result.summary
        or not (200 <= (result.full.status or 0) < 300)
        or not (200 <= (result.summary.status or 0) < 300)
        or any(not (200 <= status < 300) for status in full_statuses)
        or any(not (200 <= status < 300) for status in summary_statuses)
        or bool(result.full.forbidden_text_hits)
        or bool(result.summary.forbidden_text_hits)
    )


def _sample_header(sample: Sample, name: str) -> str:
    return sample.headers.get(name, "")


def _proxy_route_header_failed(result: RouteMeasurement) -> bool:
    expected = EXPECTED_PROXY_BACKEND_ROUTES.get(result.phase)
    if not expected or result.skipped or not result.full or not result.summary:
        return False
    for sample in (result.full, result.summary):
        history = sample.header_history or [sample.headers]
        if any(headers.get(PROXY_BACKEND_ROUTE_HEADER) != expected for headers in history):
            return True
    return False


def _summary_row_count_header_failed(headers: dict[str, str], route: RoutePair) -> bool:
    if route.summary_min_row_count is None:
        return False
    try:
        row_count = int(headers.get(ROW_COUNT_HEADER, ""))
    except ValueError:
        return True
    return row_count < route.summary_min_row_count


def _summary_required_headers_failed(result: RouteMeasurement) -> bool:
    if result.skipped or result.summary is None:
        return False
    route = next((route for route in ROUTES if route.name == result.name), None)
    if not route or not route.summary_required_headers:
        return False
    history = result.summary.header_history or [result.summary.headers]
    return any(
        any(not headers.get(required) for required in route.summary_required_headers)
        or _summary_row_count_header_failed(headers, route)
        for headers in history
    )


def _reduction_failed(result: RouteMeasurement) -> bool:
    if result.skipped or result.full is None or result.summary is None:
        return False
    if result.full.byte_counts and result.summary.byte_counts:
        paired = zip(result.full.byte_counts, result.summary.byte_counts, strict=False)
        return any(summary_bytes >= full_bytes for full_bytes, summary_bytes in paired)
    return result.reduction_bytes is not None and result.reduction_bytes <= 0


def _requirement_failures(
    results: list[RouteMeasurement],
    *,
    require_all: bool,
    require_reductions: bool,
) -> list[RouteMeasurement]:
    failures: list[RouteMeasurement] = []
    for result in results:
        if require_all and (
            _status_or_skip_failed(result)
            or _proxy_route_header_failed(result)
            or _summary_required_headers_failed(result)
        ):
            failures.append(result)
            continue
        if require_reductions and _reduction_failed(result):
            failures.append(result)
    return failures


def _readback_requirement_failures(args: argparse.Namespace) -> list[str]:
    if not args.require_all or args.phase == "local":
        return []
    failures: list[str] = []
    if args.phase == "public":
        if args.backend_url_readback != PUBLIC_BACKEND_URL:
            failures.append(
                "--phase public with --require-all requires "
                f"--backend-url-readback={PUBLIC_BACKEND_URL!r}"
            )
        if not args.backend_url_readback_source:
            failures.append(
                "--phase public with --require-all requires --backend-url-readback-source=<source>"
            )
    elif args.phase == "private":
        if args.backend_url_readback != PRIVATE_BACKEND_URL:
            failures.append(
                "--phase private with --require-all requires "
                f"--backend-url-readback={PRIVATE_BACKEND_URL!r}"
            )
        if not args.backend_url_readback_source:
            failures.append(
                "--phase private with --require-all requires --backend-url-readback-source=<source>"
            )
        if args.oauth_backend_url_readback != PUBLIC_BACKEND_URL:
            failures.append(
                "--phase private with --require-all requires "
                f"--oauth-backend-url-readback={PUBLIC_BACKEND_URL!r}"
            )
        if not args.oauth_backend_url_readback_source:
            failures.append(
                "--phase private with --require-all requires "
                "--oauth-backend-url-readback-source=<source>"
            )
    return failures


def _base_url_requirement_failures(args: argparse.Namespace) -> list[str]:
    if not args.require_all or args.phase == "local":
        return []
    base_url = args.base_url.rstrip("/")
    if base_url == EXPECTED_FRONTEND_BASE_URL:
        return []
    return [
        f"--phase {args.phase} with --require-all requires "
        f"--base-url={EXPECTED_FRONTEND_BASE_URL!r}"
    ]


def _body_capture_requirement_failures(args: argparse.Namespace) -> list[str]:
    if not args.require_all or args.phase == "local" or not args.save_bodies:
        return []
    return [
        f"--phase {args.phase} with --require-all cannot use --save-bodies; "
        "rerun without writing authenticated response bodies"
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", required=True, choices=("public", "private", "local"))
    parser.add_argument("--base-url", required=True)
    parser.add_argument(
        "--ids",
        default="",
        help=(
            "Comma-separated KEY=value IDs. Env PROJECT_ID, SESSION_ID, "
            "TEAM_ID, LINEAR_ISSUE_ID, PR_NUMBER also work."
        ),
    )
    parser.add_argument("--cookie-env", default="BETTER_AUTH_COOKIE")
    parser.add_argument("--cookie-file")
    parser.add_argument("--prompt-cookie", action="store_true")
    parser.add_argument("--iterations", type=int, default=1)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Defaults to /tmp/neura-payload-measurements/<timestamp>-<phase>",
    )
    parser.add_argument(
        "--stdout-only",
        action="store_true",
        help=(
            "For --check-readiness or --print-route-plan, print the preflight output "
            "without creating output-dir or writing JSON/Markdown artifacts."
        ),
    )
    parser.add_argument(
        "--save-bodies",
        action="store_true",
        help="Write response bodies under output-dir. Do not commit these files.",
    )
    parser.add_argument(
        "--forbid-response-text",
        action="append",
        default=["railway.internal"],
        help=(
            "Fail --require-all if this case-insensitive text appears in any measured "
            "response body. Defaults to railway.internal."
        ),
    )
    parser.add_argument(
        "--require-all",
        action="store_true",
        help="Exit non-zero if any route is skipped or any executed route is not 2xx.",
    )
    parser.add_argument(
        "--require-reductions",
        action="store_true",
        help="Exit non-zero if any executed summary route is not smaller than its full route.",
    )
    parser.add_argument(
        "--backend-url-readback",
        default=None,
        help=(
            "Railway neura-frontend BACKEND_URL value read before this capture. "
            "Recorded for rollout proof; this script does not read or mutate Railway."
        ),
    )
    parser.add_argument(
        "--backend-url-readback-source",
        default=None,
        help=(
            "Where the BACKEND_URL readback came from, for example railway-cli, "
            "Railway dashboard, or operator note."
        ),
    )
    parser.add_argument(
        "--oauth-backend-url-readback",
        default=None,
        help=(
            "Railway neura-frontend OAUTH_BACKEND_URL value read before this capture. "
            "Recorded for rollout proof; this script does not read or mutate Railway."
        ),
    )
    parser.add_argument(
        "--oauth-backend-url-readback-source",
        default=None,
        help=(
            "Where the OAUTH_BACKEND_URL readback came from, for example railway-cli, "
            "Railway dashboard, or operator note."
        ),
    )
    parser.add_argument(
        "--print-route-plan",
        action="store_true",
        help=(
            "Print and write the full/summary route plan without reading a cookie "
            "or making network requests. Exits non-zero if any required IDs are missing."
        ),
    )
    parser.add_argument(
        "--check-readiness",
        action="store_true",
        help=(
            "Write readiness.json/readiness.md without making network requests. "
            "Exits non-zero unless all representative IDs and a non-empty env/file cookie "
            "source are present."
        ),
    )
    args = parser.parse_args()

    if args.iterations < 1:
        raise SystemExit("--iterations must be >= 1")
    if args.stdout_only and not (args.check_readiness or args.print_route_plan):
        parser.error("--stdout-only requires --check-readiness or --print-route-plan")

    ids = _parse_ids(args.ids)
    if args.check_readiness:
        readiness = _readiness(ids, args)
        markdown = _readiness_markdown(readiness)
        print(markdown)
        if not args.stdout_only:
            output_dir = args.output_dir or Path(
                "/tmp/neura-payload-measurements/"
                f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{args.phase}"
            )
            output_dir.mkdir(parents=True, exist_ok=True)
            (output_dir / "readiness.json").write_text(
                json.dumps(asdict(readiness), indent=2, sort_keys=True) + "\n"
            )
            (output_dir / "readiness.md").write_text(markdown)
            print(f"wrote {output_dir}")
        return 0 if readiness.ready else 1

    if args.print_route_plan:
        plans = _route_plan(ids)
        payload = {
            "measurement_kind": "frontend_proxy_route_plan",
            "phase": args.phase,
            "base_url": args.base_url.rstrip("/"),
            "generated_at": datetime.now(UTC).isoformat(),
            "ids_present": sorted(ids),
            "routes": [asdict(plan) for plan in plans],
        }
        markdown = _route_plan_markdown(plans)
        print(markdown)
        if not args.stdout_only:
            output_dir = args.output_dir or Path(
                "/tmp/neura-payload-measurements/"
                f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{args.phase}"
            )
            output_dir.mkdir(parents=True, exist_ok=True)
            (output_dir / "route-plan.json").write_text(
                json.dumps(payload, indent=2, sort_keys=True) + "\n"
            )
            (output_dir / "route-plan.md").write_text(markdown)
            print(f"wrote {output_dir}")
        return 1 if any(plan.missing_ids for plan in plans) else 0

    output_dir = args.output_dir or Path(
        f"/tmp/neura-payload-measurements/{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{args.phase}"
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    strict_failures = [
        *_base_url_requirement_failures(args),
        *_readback_requirement_failures(args),
        *_body_capture_requirement_failures(args),
    ]
    if strict_failures:
        for failure in strict_failures:
            print(failure, file=sys.stderr)
        return 1
    cookie_failures = _cookie_file_permission_failures(args)
    if cookie_failures:
        for failure in cookie_failures:
            print(failure, file=sys.stderr)
        return 1

    cookie = _cookie(args)
    headers = {"Cookie": cookie} if cookie else {}

    with httpx.Client(base_url=args.base_url.rstrip("/"), headers=headers, timeout=30.0) as client:
        auth_verification = (
            _verify_auth_session(client)
            if args.phase != "local" and args.require_all
            else AuthVerification(
                verified=False,
                status=None,
                session_present=False,
                user_present=False,
                user_id_hash=None,
                error="auth preflight skipped",
            )
        )
        (output_dir / "auth-session.json").write_text(
            json.dumps(asdict(auth_verification), indent=2, sort_keys=True) + "\n"
        )
        if args.phase != "local" and args.require_all and not auth_verification.verified:
            print(
                "Better Auth session preflight failed; refresh the cookie and rerun.",
                file=sys.stderr,
            )
            return 1
        results = [
            _measure_route(
                route,
                client=client,
                ids=ids,
                phase=args.phase,
                base_url=args.base_url.rstrip("/"),
                iterations=args.iterations,
                output_dir=output_dir,
                save_bodies=args.save_bodies,
                forbidden_texts=tuple(args.forbid_response_text),
            )
            for route in ROUTES
        ]

    payload = {
        "measurement_kind": "frontend_proxy",
        "phase": args.phase,
        "base_url": args.base_url.rstrip("/"),
        "generated_at": datetime.now(UTC).isoformat(),
        "iterations": args.iterations,
        "require_all": args.require_all,
        "require_reductions": args.require_reductions,
        "save_bodies": args.save_bodies,
        "forbidden_response_text": args.forbid_response_text,
        "ids_present": sorted(ids),
        "cookie_source": _cookie_source(args),
        "cookie_present": bool(cookie),
        "auth_session_verified": auth_verification.verified,
        "auth_session_status": auth_verification.status,
        "auth_user_id_hash": auth_verification.user_id_hash,
        "backend_url_readback": args.backend_url_readback,
        "backend_url_readback_source": args.backend_url_readback_source,
        "oauth_backend_url_readback": args.oauth_backend_url_readback,
        "oauth_backend_url_readback_source": args.oauth_backend_url_readback_source,
        "results": [asdict(result) for result in results],
    }
    (output_dir / "measurements.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n"
    )
    markdown = _markdown(results)
    (output_dir / "measurements.md").write_text(markdown)
    print(markdown)
    print(f"wrote {output_dir}")

    failures = _requirement_failures(
        results,
        require_all=args.require_all,
        require_reductions=args.require_reductions,
    )
    if failures:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
