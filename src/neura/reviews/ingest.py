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
* ``telemetry`` (:func:`run_telemetry`) fills ``tokens_in``, ``tokens_out``, ``cost_usd`` and
  ``duration_ms`` from the runner's ``RunResult``; they are not part of the review contract, so a
  document ingested without one leaves them null.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from typing import Any

from neura.db.models.review import NewReviewFinding, NewReviewRun, ReviewTrigger
from neura.db.pg_text import sanitize_pg_text

_TELEMETRY_FIELDS = frozenset({"tokens_in", "tokens_out", "cost_usd", "duration_ms"})


def canonical_sha256(review: Mapping[str, Any]) -> str:
    """sha256 of the canonical JSON form (sorted keys, no whitespace, ASCII escapes)."""
    text = json.dumps(review, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


_BIGINT_MAX = 2**63 - 1
_COST_MAX = 999_999  # review_runs.cost_usd is NUMERIC(12, 6)


def _number(value: Any, limit: float) -> float | None:
    """A finite number in ``[0, limit)``, else None: telemetry never fails an ingest."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not math.isfinite(value) or not 0 <= value < limit:
        return None
    return value


def run_telemetry(usage: Mapping[str, Any] | None, duration_s: Any) -> dict[str, Any]:
    """``review_runs`` telemetry from ``usage_dict`` output and ``RunResult.duration_s``.

    ``tokens_in`` is uncached input plus cache writes (cache reads left out), as in
    ``review_jobs.usage``. A value the runner did not report, or one the column cannot hold,
    stays None; a zero duration means the runner did not time the run.
    """
    usage = usage or {}
    tokens_in = _number(usage.get("tokens_in"), _BIGINT_MAX)
    tokens_out = _number(usage.get("tokens_out"), _BIGINT_MAX)
    cost = _number(usage.get("cost_usd"), _COST_MAX)
    seconds = _number(duration_s, _BIGINT_MAX / 1000)
    return {
        "tokens_in": None if tokens_in is None else int(tokens_in),
        "tokens_out": None if tokens_out is None else int(tokens_out),
        "cost_usd": None if cost is None else round(float(cost), 6),
        "duration_ms": round(seconds * 1000) if seconds else None,
    }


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
    telemetry: Mapping[str, Any] | None = None,
) -> tuple[NewReviewRun, list[NewReviewFinding]]:
    """Build the run insert and the finding upserts for one validated document."""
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
        **{k: v for k, v in (telemetry or {}).items() if k in _TELEMETRY_FIELDS},
    )
    return run, findings
