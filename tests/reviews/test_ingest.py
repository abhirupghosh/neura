"""Mapping a validated review.json to repository inserts."""

from __future__ import annotations

import pytest

from neura.reviews.ingest import canonical_sha256, prepare_ingest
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


def test_pack_inputs_ride_beside_the_document_without_changing_its_hash() -> None:
    pack_inputs = {
        "inputs": {"kb": {"state": "used", "path": "/kb\x00", "reason": None, "commit": None}},
        "pins": {"codebase-knowledge": "c" * 40},
    }
    run, _ = prepare_ingest(golden_review(), pack_inputs=pack_inputs)
    bare, _ = prepare_ingest(golden_review())
    assert run.pack_inputs == {
        "inputs": {"kb": {"state": "used", "path": "/kb", "reason": None, "commit": None}},
        "pins": {"codebase-knowledge": "c" * 40},
    }
    assert "pack_inputs" not in run.review_doc
    assert run.review_sha256 == bare.review_sha256
    assert bare.pack_inputs is None
