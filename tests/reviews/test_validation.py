"""Validation of review.json documents against the vendored contract."""

from __future__ import annotations

import pytest

from neura.reviews.validation import (
    MAX_FINDINGS,
    MAX_PG_INTEGER,
    ReviewValidationError,
    review_errors,
    validate_review,
)
from tests.reviews.helpers import golden_review, review_doc


def test_golden_document_from_neura_review_is_valid() -> None:
    assert review_errors(golden_review()) == []


def test_absent_and_null_optionals_are_equivalent() -> None:
    doc = golden_review()
    del doc["status_reason"]
    del doc["prompt_versions"]
    for finding in doc["findings"]:
        finding.pop("suggestion", None)
        finding.pop("validation_request", None)
        finding.pop("prompt_versions", None)
        finding["evidence"] = [
            {k: v for k, v in ev.items() if v is not None} for ev in finding["evidence"]
        ]
    assert review_errors(doc) == []


def test_failed_run_with_null_score_and_no_findings_is_valid() -> None:
    doc = review_doc(findings=[])
    doc.update(status="failed", status_reason="timeout", confidence_score=None, coverage=[])
    assert review_errors(doc) == []


def test_non_object_is_rejected() -> None:
    assert review_errors([]) == ["$: review must be a JSON object"]


def test_schema_errors_are_reported_with_locations() -> None:
    doc = golden_review()
    doc["schema_version"] = "2"
    doc["reviewer"]["agent"] = "devin"
    doc["findings"][0]["severity"] = "P9"
    errors = review_errors(doc)
    assert any(e.startswith("schema_version:") for e in errors)
    assert any(e.startswith("reviewer/agent:") for e in errors)
    assert any(e.startswith("findings/0/severity:") for e in errors)


def test_completed_run_needs_a_score() -> None:
    doc = golden_review()
    doc["confidence_score"] = None
    assert review_errors(doc)


def test_mismatched_fingerprint_is_rejected() -> None:
    doc = golden_review()
    doc["findings"][0]["fingerprint"] = "0" * 16
    assert any("findings/0/fingerprint" in e for e in review_errors(doc))


def test_finding_id_must_belong_to_the_run() -> None:
    doc = golden_review()
    doc["findings"][1]["id"] = "f-other-run-2"
    assert any("does not belong to run" in e for e in review_errors(doc))


def test_duplicate_fingerprints_and_coverage_paths_are_rejected() -> None:
    doc = golden_review()
    second = dict(doc["findings"][0], id="f-run-20261026-1-2")
    doc["findings"][1] = second
    doc["coverage"].append(dict(doc["coverage"][0]))
    errors = review_errors(doc)
    assert any("duplicate fingerprint" in e for e in errors)
    assert any("duplicate path" in e for e in errors)


def test_inverted_anchor_is_rejected() -> None:
    doc = golden_review()
    doc["findings"][0]["anchor"].update(start_line=10, end_line=9)
    assert any("end_line 9 is before start_line 10" in e for e in review_errors(doc))


def test_integers_past_the_storage_columns_are_rejected() -> None:
    doc = golden_review()
    doc["pr"]["number"] = MAX_PG_INTEGER + 1
    doc["findings"][0]["anchor"].update(start_line=MAX_PG_INTEGER, end_line=MAX_PG_INTEGER + 1)
    assert review_errors(doc) == [
        f"pr/number: {MAX_PG_INTEGER + 1} exceeds the limit of {MAX_PG_INTEGER}",
        f"findings/0/anchor/end_line: {MAX_PG_INTEGER + 1} exceeds the limit of {MAX_PG_INTEGER}",
    ]


def test_integral_floats_are_not_integers() -> None:
    # JSON Schema alone would accept 5.0 as an integer; storage would then fail.
    doc = golden_review()
    doc["pr"]["number"] = 1e10
    doc["findings"][0]["anchor"].update(start_line=5.0, end_line=6.0)
    errors = review_errors(doc)
    assert any(e.startswith("pr/number:") for e in errors)
    assert any(e.startswith("findings/0/anchor/start_line:") for e in errors)
    assert any(e.startswith("findings/0/anchor/end_line:") for e in errors)


def test_integers_at_the_storage_limit_are_accepted() -> None:
    doc = golden_review()
    doc["pr"]["number"] = MAX_PG_INTEGER
    doc["findings"][0]["anchor"].update(start_line=MAX_PG_INTEGER, end_line=MAX_PG_INTEGER)
    assert review_errors(doc) == []


@pytest.mark.parametrize("repo", ["probe/x?y", "own%er/repo", "o/" + "r" * 101, "o/r\u00e9po"])
def test_repo_must_be_a_github_owner_and_name(repo: str) -> None:
    doc = review_doc(repo=repo)
    errors = review_errors(doc)
    assert len(errors) == 1
    assert errors[0].startswith(f"pr/repo: {repo!r} is not a GitHub owner/name")


@pytest.mark.parametrize("repo", ["abhirupghosh/platform", "a_b/c.d-e", "o/" + "r" * 100])
def test_github_names_are_accepted(repo: str) -> None:
    assert review_errors(review_doc(repo=repo)) == []


def test_completed_run_with_failed_coverage_must_be_degraded() -> None:
    doc = golden_review()
    doc["coverage"][0] = {"path": doc["coverage"][0]["path"], "status": "failed", "reason": "x"}
    assert "status: completed run has failed coverage entries; use degraded" in review_errors(doc)
    doc["status"] = "degraded"
    assert review_errors(doc) == []


def test_oversized_documents_are_rejected_before_schema_validation() -> None:
    doc = golden_review()
    doc["findings"] = [{}] * (MAX_FINDINGS + 1)
    assert review_errors(doc) == [
        f"findings: {MAX_FINDINGS + 1} findings exceeds the limit of {MAX_FINDINGS}"
    ]


def test_validate_review_raises_with_every_error() -> None:
    doc = golden_review()
    doc["mode"] = "partial"
    with pytest.raises(ReviewValidationError) as excinfo:
        validate_review(doc)
    assert excinfo.value.errors == review_errors(doc)
    validate_review(golden_review())
