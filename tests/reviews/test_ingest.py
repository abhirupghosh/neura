"""Mapping a validated review.json to repository inserts."""

from __future__ import annotations

import pytest

from neura.reviews.ingest import canonical_sha256, prepare_ingest, run_telemetry
from tests.reviews.helpers import GOLDEN_FINGERPRINTS, golden_review


def test_run_fields_come_from_the_document() -> None:
    run, findings = prepare_ingest(golden_review(), attempt=2, trigger="manual", ingested_by="u1")
    assert run.repo == "abhirupghosh/platform"
    assert (run.pr_number, run.head_sha, run.base_sha) == (195, "a" * 40, "b" * 40)
    assert (run.runner, run.model, run.tier, run.effort) == (
        "codex",
        "gpt-5.5-codex",
        "high",
        "high",
    )
    assert (run.attempt, run.trigger, run.ingested_by) == (2, "manual", "u1")
    assert run.external_run_id == "run-20261026-1"
    assert (run.status, run.mode, run.confidence_score) == ("completed", "full", 2)
    assert (run.files_total, run.files_reviewed, run.findings_count) == (2, 1, 2)
    assert run.prompt_versions == {"generalist": "v1", "lens/config-source": "v1"}
    assert run.review_doc["run_id"] == "run-20261026-1"
    assert tuple(f.fingerprint for f in findings) == GOLDEN_FINGERPRINTS


def test_finding_fields_come_from_the_document() -> None:
    _run, findings = prepare_ingest(golden_review())
    first = findings[0]
    assert first.external_finding_id == "f-run-20261026-1-1"
    assert (first.path, first.start_line, first.end_line, first.side) == (
        "apps/api/src/app/workers/temporal/__init__.py",
        41,
        41,
        "RIGHT",
    )
    assert (first.severity, first.category, first.taxonomy_class) == (
        "P1",
        "config",
        "wrong-config-source",
    )
    assert first.blocking is True and first.confidence == 75
    assert first.suggestion == "redis_url = config.worker.redis_url"
    assert first.evidence[0]["kind"] == "code"
    assert findings[1].suggestion is None and findings[1].evidence == []


def test_hash_ignores_key_order_but_not_content() -> None:
    doc = golden_review()
    reordered = dict(reversed(list(doc.items())))
    assert canonical_sha256(reordered) == canonical_sha256(doc)
    doc["summary"] += "!"
    assert canonical_sha256(doc) != canonical_sha256(golden_review())


def test_text_postgres_cannot_store_is_dropped_after_hashing() -> None:
    doc = golden_review()
    doc["summary"] = "before\x00after \ud800"
    run, _ = prepare_ingest(doc)
    assert run.summary_md == "beforeafter "
    assert run.review_doc["summary"] == "beforeafter "
    assert run.review_sha256 == canonical_sha256(doc)


def test_attempt_must_be_positive() -> None:
    with pytest.raises(ValueError):
        prepare_ingest(golden_review(), attempt=0)


def test_telemetry_defaults_to_null() -> None:
    run, _ = prepare_ingest(golden_review())
    assert (run.tokens_in, run.tokens_out, run.cost_usd, run.duration_ms) == (None,) * 4


def test_telemetry_fills_the_run_columns() -> None:
    usage = {"tokens_in": 1040, "tokens_out": 250, "cost_usd": 0.5, "turns": 7}
    run, _ = prepare_ingest(golden_review(), telemetry=run_telemetry(usage, 12.3456))
    assert (run.tokens_in, run.tokens_out, run.cost_usd, run.duration_ms) == (
        1040,
        250,
        0.5,
        12346,
    )


@pytest.mark.parametrize(
    ("usage", "duration_s", "expected"),
    [
        ({}, 0.0, (None, None, None, None)),
        (None, None, (None, None, None, None)),
        ({"tokens_in": -1, "tokens_out": True, "cost_usd": float("nan")}, -3, (None,) * 4),
        ({"tokens_in": 2**63, "cost_usd": 10**6}, float("inf"), (None,) * 4),
        ({"tokens_in": 5.0, "tokens_out": 0, "cost_usd": 0}, 0.0004, (5, 0, 0.0, 0)),
        ({"tokens_in": "12", "cost_usd": "1.0"}, "60", (None,) * 4),
    ],
)
def test_telemetry_keeps_only_values_the_columns_can_hold(usage, duration_s, expected) -> None:
    t = run_telemetry(usage, duration_s)
    assert (t["tokens_in"], t["tokens_out"], t["cost_usd"], t["duration_ms"]) == expected
