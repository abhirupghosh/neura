"""The backend verdict matches the Reviews UI's (``frontend/src/lib/reviews/verdict.ts``).

Both sides run ``frontend/src/lib/reviews/__fixtures__/verdict-cases.json``; the frontend half is
``frontend/src/lib/reviews/__tests__/verdict-parity.test.ts``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from neura.reviews.verdict import (
    VerdictInput,
    derive_verdict,
    input_from_inbox_row,
    input_from_panel,
)
from neura.server.api_reviews_panel import build_panel

FIXTURES = (
    Path(__file__).resolve().parents[2] / "frontend/src/lib/reviews/__fixtures__/verdict-cases.json"
)
CASES: list[dict[str, Any]] = json.loads(FIXTURES.read_text(encoding="utf-8"))["cases"]


def _input(raw: dict[str, Any]) -> VerdictInput:
    return VerdictInput(
        run_status=raw.get("runStatus"),
        run_status_reason=raw.get("runStatusReason"),
        job_active=bool(raw["jobActive"]),
        score=raw.get("score"),
        open_counts=raw["openCounts"],
        open_total=raw["openTotal"],
        blocking_count=raw["blockingCount"],
        review_count=raw["reviewCount"],
        run_head_sha=raw.get("runHeadSha"),
        pr_head_sha=raw.get("prHeadSha"),
    )


def test_fixture_covers_every_kind() -> None:
    assert {c["expected"]["kind"] for c in CASES} == {
        "blocked",
        "ready",
        "reviewing",
        "stale",
        "unreviewed",
    }


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_backend_matches_the_shared_fixture(case: dict[str, Any]) -> None:
    v = derive_verdict(_input(case["input"]))
    assert {"kind": v.kind, "label": v.label, "short": v.short, "reason": v.reason} == case[
        "expected"
    ]


def test_inbox_row_input() -> None:
    row = {
        "run_status": "completed",
        "run_status_reason": None,
        "job_active": False,
        "confidence_score": 2,
        "open_p0": 1,
        "open_p1": 0,
        "open_p2": 0,
        "open_p3": 0,
        "open_total": 1,
        "blocking_open": 1,
        "review_count": 3,
        "head_sha": "a" * 40,
        "pr_head_sha": None,
    }
    inp = input_from_inbox_row(row)
    assert (inp.score, inp.blocking_count, inp.review_count) == (2, 1, 3)
    assert derive_verdict(inp).short == "Issues to fix"


def _finding(fid: str, severity: str, status: str, blocking: bool) -> dict[str, Any]:
    return {
        "id": fid,
        "fingerprint": fid * 16,
        "severity": severity,
        "status": status,
        "blocking": blocking,
        "path": "a.py",
        "start_line": 1,
        "title": "t",
    }


def test_panel_input_counts_unresolved_findings_and_live_review_jobs() -> None:
    runs = [
        {"id": "r1", "status": "completed", "head_sha": "a" * 40, "confidence_score": 4},
    ]
    findings = [
        _finding("a", "P1", "open", True),
        _finding("b", "P2", "disputed", False),
        _finding("c", "P0", "fixed", True),
    ]
    jobs = [{"id": "j", "kind": "reply", "status": "running"}]
    panel = build_panel(repo="o/r", pr_number=1, runs=runs, findings=findings, events=[], jobs=jobs)
    inp = input_from_panel(panel)
    assert (inp.open_total, inp.blocking_count, inp.job_active, inp.review_count) == (
        2,
        1,
        False,
        1,
    )
    assert dict(inp.open_counts) == {"P0": 0, "P1": 1, "P2": 1, "P3": 0}
    live = build_panel(
        repo="o/r",
        pr_number=1,
        runs=runs,
        findings=findings,
        events=[],
        jobs=[{"id": "j", "kind": "review", "status": "pending"}],
    )
    assert input_from_panel(live).job_active is True
    assert derive_verdict(input_from_panel(live)).kind == "reviewing"
