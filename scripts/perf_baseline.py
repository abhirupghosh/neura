"""Capture p95 latency for the Phase 0a hot-endpoint set.

Step 8 of the Postgres cutover. Hits the 10 endpoints listed in the cutover
plan and writes ``{endpoint: p95_ms}`` JSON to the output path. Run once
against MySQL to establish a baseline, then again post-cutover; the regression
test ``tests/test_spike_postgres_perf.py`` enforces the 110% gate.

Usage:
    uv run python scripts/perf_baseline.py \\
        --base-url http://localhost:7892 \\
        --auth-cookie better-auth.session_token=... \\
        --iterations 30 \\
        --output tests/fixtures/mysql_perf_baseline.json

The script makes synthetic, idempotent reads where possible. Webhook POSTs
are skipped unless ``--include-webhooks`` is passed (they require valid HMAC
signatures and a project context). Endpoints that return 4xx or 5xx are
recorded as ``null`` and skipped by the regression gate; only 2xx/3xx
responses contribute to the latency percentiles.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import httpx

# Endpoint set from the Phase 0a cutover plan (Step 8). Tuples of
# (label, method, path-template). Path templates use ``{...}`` for ids that
# get filled at runtime; ids must be passed via ``--ids project_id=...,chat_id=...``.
HOT_ENDPOINTS: list[tuple[str, str, str]] = [
    ("auth_sign_in", "POST", "/api/auth/sign-in"),
    ("projects_list", "GET", "/api/projects"),
    ("chats_create", "POST", "/api/chats"),
    ("chat_messages", "GET", "/api/chats/{chat_id}/messages"),
    ("chat_send", "POST", "/api/proxy/chats/{chat_id}/messages"),
    ("webhook_slack", "POST", "/webhooks/slack"),
    ("webhook_linear", "POST", "/webhooks/linear"),
    ("webhook_github", "POST", "/webhooks/github"),
    ("tasks_list", "GET", "/api/tasks"),
    ("project_integrations", "GET", "/api/projects/{project_id}/integrations"),
]

WEBHOOK_LABELS = frozenset({"webhook_slack", "webhook_linear", "webhook_github"})


def _parse_ids(raw: str) -> dict[str, str]:
    if not raw:
        return {}
    out: dict[str, str] = {}
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "=" not in chunk:
            raise ValueError(f"Invalid --ids fragment {chunk!r}; expected key=value")
        key, value = chunk.split("=", 1)
        out[key.strip()] = value.strip()
    return out


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    if len(values) < 2:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[int(pct) - 1]


def _measure(
    client: httpx.Client,
    method: str,
    url: str,
    iterations: int,
    body: dict[str, Any] | None,
) -> dict[str, float | int | None]:
    samples: list[float] = []
    statuses: list[int] = []
    for _ in range(iterations):
        start = time.perf_counter()
        try:
            resp = client.request(method, url, json=body)
        except httpx.HTTPError as exc:
            print(f"  ! request error: {exc}", file=sys.stderr)
            samples.append(0.0)
            statuses.append(0)
            continue
        elapsed_ms = (time.perf_counter() - start) * 1000
        samples.append(elapsed_ms)
        statuses.append(resp.status_code)

    valid = [s for s, st in zip(samples, statuses, strict=True) if 200 <= st < 400]
    if not valid:
        return {"p50_ms": None, "p95_ms": None, "p99_ms": None, "samples": iterations}
    return {
        "p50_ms": round(_percentile(valid, 50), 2),
        "p95_ms": round(_percentile(valid, 95), 2),
        "p99_ms": round(_percentile(valid, 99), 2),
        "samples": len(valid),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:7892")
    parser.add_argument(
        "--auth-cookie",
        default="",
        help="Cookie header value (e.g. better-auth.session_token=abc123)",
    )
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument(
        "--ids",
        default="",
        help="Comma-separated key=value path-param ids (e.g. project_id=proj_123,chat_id=chat_456)",
    )
    parser.add_argument(
        "--include-webhooks",
        action="store_true",
        help="Include webhook POSTs (requires valid HMAC + signing secrets)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("tests/fixtures/mysql_perf_baseline.json"),
    )
    args = parser.parse_args()

    ids = _parse_ids(args.ids)
    headers = {"Cookie": args.auth_cookie} if args.auth_cookie else {}
    results: dict[str, dict[str, float | int | None]] = {}

    with httpx.Client(base_url=args.base_url, headers=headers, timeout=10.0) as client:
        for label, method, path_template in HOT_ENDPOINTS:
            if label in WEBHOOK_LABELS and not args.include_webhooks:
                results[label] = {"p50_ms": None, "p95_ms": None, "p99_ms": None, "samples": 0}
                continue
            try:
                path = path_template.format(**ids)
            except KeyError as missing:
                print(f"  ! missing id for {label}: {missing}", file=sys.stderr)
                results[label] = {"p50_ms": None, "p95_ms": None, "p99_ms": None, "samples": 0}
                continue
            body = {"title": "perf-baseline"} if method == "POST" else None
            print(f"measuring {label} ({method} {path}) ...")
            results[label] = _measure(client, method, path, args.iterations, body)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
