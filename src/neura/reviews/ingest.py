"""Map a validated neura-review ``review.json`` to repository inserts.

Pure functions: no I/O. The caller validates first
(:func:`neura.reviews.validation.validate_review`), then calls
:func:`prepare_ingest`, then hands the result to
:meth:`neura.db.repositories.review_repo.ReviewRepository.ingest_run`.

* ``runner`` is ``reviewer.agent`` (claude, codex or grok).
* ``attempt`` and ``trigger`` are not part of the review contract; the endpoint
  takes them as query parameters (``attempt`` defaults to 1).
* ``review_sha256`` hashes the document exactly as received (canonical JSON,
  sorted keys), so a byte-different but equal document is still a replay.
* ``repo`` is lowercased: GitHub names are case-insensitive and a case variant
  must not split a PR's findings.
* Text is passed through :func:`neura.db.pg_text.sanitize_pg_text` after
  hashing, because Postgres cannot store NUL or lone surrogates. The fingerprint
  was already checked on the document as received.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from neura.db.models.review import NewReviewFinding, NewReviewRun, ReviewTrigger
from neura.db.pg_text import sanitize_pg_text


def canonical_sha256(review: Mapping[str, Any]) -> str:
    """sha256 of the canonical JSON form (sorted keys, no whitespace, ASCII escapes)."""
    text = json.dumps(review, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def build_finding(finding: Mapping[str, Any]) -> NewReviewFinding:
    anchor = finding["anchor"]
    return NewReviewFinding(
        fingerprint=finding["fingerprint"],
        external_finding_id=finding["id"],
        path=anchor["path"],
        start_line=anchor["start_line"],
        end_line=anchor["end_line"],
        side=anchor["side"],
        existing_code=anchor.get("existing_code") or "",
        taxonomy_class=finding["taxonomy_class"],
        mechanism_key=finding["mechanism_key"],
        category=finding["category"],
        severity=finding["severity"],
        confidence=finding["confidence"],
        blocking=bool(finding["blocking"]),
        title=finding["title"],
        body=finding["body"],
        fix_prompt=finding["fix_prompt"],
        suggestion=finding.get("suggestion"),
        evidence=list(finding.get("evidence") or []),
        claims_to_check=list(finding.get("claims_to_check") or []),
        prompt_versions=finding.get("prompt_versions"),
    )


def prepare_ingest(
    review: Mapping[str, Any],
    *,
    attempt: int = 1,
    trigger: ReviewTrigger | None = None,
    ingested_by: str | None = None,
    pack_inputs: Mapping[str, Any] | None = None,
) -> tuple[NewReviewRun, list[NewReviewFinding]]:
    """Build the run insert and the finding upserts for one validated document.

    ``pack_inputs`` is what the context pack used (``RunnerBridge`` reads it from the pack
    manifest); it is stored beside the document, not in it, so ``review_sha256`` and the
    idempotency check are unchanged.
    """
    if attempt < 1:
        raise ValueError("attempt must be >= 1")
    review_sha256 = canonical_sha256(review)
    doc: dict[str, Any] = sanitize_pg_text(dict(review))
    coverage = list(doc.get("coverage") or [])
    findings = [build_finding(f) for f in doc.get("findings") or []]
    reviewer = doc["reviewer"]
    run = NewReviewRun(
        repo=doc["pr"]["repo"].lower(),
        pr_number=doc["pr"]["number"],
        head_sha=doc["head_sha"],
        base_sha=doc["base_sha"],
        runner=reviewer["agent"],
        attempt=attempt,
        external_run_id=doc["run_id"],
        schema_version=doc["schema_version"],
        review_sha256=review_sha256,
        model=reviewer["model"],
        tier=reviewer["tier"],
        effort=reviewer["effort"],
        mode=doc["mode"],
        status=doc["status"],
        status_reason=doc.get("status_reason"),
        confidence_score=doc.get("confidence_score"),
        summary_md=doc.get("summary") or "",
        coverage=coverage,
        files_total=len(coverage),
        files_reviewed=sum(1 for c in coverage if c.get("status") == "reviewed"),
        findings_count=len(findings),
        prompt_versions=doc.get("prompt_versions"),
        review_doc=doc,
        trigger=trigger,
        ingested_by=ingested_by,
        pack_inputs=sanitize_pg_text(dict(pack_inputs)) if pack_inputs is not None else None,
    )
    return run, findings
