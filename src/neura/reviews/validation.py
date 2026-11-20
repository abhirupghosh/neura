"""Validate a neura-review ``review.json`` against the vendored contract.

Two layers, mirroring ``neura_review.schema.validate``:

1. JSON Schema 2020-12 against the vendored ``review.schema.json`` (which
   ``$ref``s ``finding.schema.json``): structure, enums, patterns.
2. Semantic checks JSON Schema cannot express: line ranges, recomputed
   fingerprints, finding ids that belong to the run, duplicate ids,
   fingerprints and coverage paths, and a ``completed`` run with failed
   coverage.

Neura adds ingest bounds on top: finding and coverage counts, so one request
cannot turn into an unbounded transaction, and the limits of its own storage
(``pr.number`` and anchor lines must fit a Postgres INTEGER, and each half of
``pr.repo`` must be a GitHub name the read route can address), so a
contract-valid document Neura cannot store or serve is a 422, not a 500 or a row
nobody can read back. The taxonomy membership check is not repeated: the
vendored schema already pins ``taxonomy_class`` to an enum.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from functools import cache
from importlib import resources
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from jsonschema.validators import extend
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from neura.reviews.fingerprint import fingerprint as compute_fingerprint

SCHEMA_FILES = ("finding.schema.json", "review.schema.json", "narrative.schema.json")
NARRATIVE_SCHEMA = "narrative.schema.json"

# Ingest bounds. Generous next to real runs (tens of findings, hundreds of
# files) but finite, so a single POST stays a bounded transaction.
MAX_FINDINGS = 500
MAX_COVERAGE_ENTRIES = 10_000

# Storage bounds. The contract sets only ``minimum: 1`` on these integers; the
# columns are Postgres INTEGER (migration 087).
MAX_PG_INTEGER = 2_147_483_647
# One half of ``pr.repo`` (``owner/name``). The contract only forbids slashes and
# whitespace; ``GET /api/prs/{owner}/{repo}/{n}/review`` accepts exactly this, so
# ingest refuses any repo that route could never fetch.
GITHUB_NAME_PATTERN = r"^[A-Za-z0-9_.-]{1,100}$"
_GITHUB_NAME = re.compile(GITHUB_NAME_PATTERN)


def _schema_text(name: str) -> str:
    return resources.files("neura.reviews").joinpath("schema", name).read_text(encoding="utf-8")


@cache
def load_schema(name: str) -> dict[str, Any]:
    """Return one vendored schema (a name in ``SCHEMA_FILES``)."""
    if name not in SCHEMA_FILES:
        raise ValueError(f"unknown review schema {name!r}")
    return json.loads(_schema_text(name))


@cache
def _registry() -> Registry:
    # ``$schema`` is dropped from the registered copies: jsonschema picks the
    # validator class for a ``$ref`` target from its ``$schema``, which would
    # swap the strict-integer validator back to the stock one inside
    # ``finding.schema.json``. The dialect is pinned explicitly instead.
    resources_by_id = []
    for name in SCHEMA_FILES:
        schema = load_schema(name)
        contents = {k: v for k, v in schema.items() if k != "$schema"}
        resources_by_id.append((schema["$id"], DRAFT202012.create_resource(contents)))
    return Registry().with_resources(resources_by_id)


def _is_strict_integer(_checker: Any, value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


# JSON Schema counts an integral float (``5.0``, ``1e10``) as an ``integer``.
# Python keeps it a float, which the INTEGER columns and the bound checks below
# would not treat as an int, so it would reach storage and fail there (a 500).
# Ingest therefore accepts only real JSON integers.
_StrictIntegerValidator = extend(
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine("integer", _is_strict_integer),
)


@cache
def _validator() -> Any:
    schema = load_schema("review.schema.json")
    Draft202012Validator.check_schema(schema)
    return _StrictIntegerValidator(schema, registry=_registry())


@cache
def _narrative_validator() -> Any:
    schema = load_schema(NARRATIVE_SCHEMA)
    Draft202012Validator.check_schema(schema)
    return _StrictIntegerValidator(schema, registry=_registry())


def narrative_errors(doc: Any, *, limit: int = 20) -> list[str]:
    """Schema errors of a ``narrative-1`` document (LIVE-CONTRACT A7.1); empty when it is valid.

    Neura validates every ``NarrateResult.narrative`` with this before storing it, on top of the
    validation neura-review's harness already ran.
    """
    errors = sorted(_narrative_validator().iter_errors(doc), key=lambda e: list(e.absolute_path))
    return [_format(e) for e in errors[:limit]]


def _format(error: ValidationError) -> str:
    location = "/".join(str(p) for p in error.absolute_path) or "$"
    return f"{location}: {error.message}"


def _duplicates(values: Iterable[Any]) -> list[Any]:
    seen: set[Any] = set()
    dupes: list[Any] = []
    for value in values:
        if value in seen and value not in dupes:
            dupes.append(value)
        seen.add(value)
    return dupes


def _too_large(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > MAX_PG_INTEGER


def _storage_bounds(review: Mapping[str, Any], findings: list[Mapping[str, Any]]) -> list[str]:
    errors: list[str] = []
    pr = review.get("pr")
    if not isinstance(pr, Mapping):
        pr = {}
    if _too_large(pr.get("number")):
        errors.append(f"pr/number: {pr['number']} exceeds the limit of {MAX_PG_INTEGER}")
    repo = pr.get("repo")
    halves = repo.split("/") if isinstance(repo, str) else []
    if len(halves) == 2 and not all(_GITHUB_NAME.fullmatch(half) for half in halves):
        errors.append(
            f"pr/repo: {repo!r} is not a GitHub owner/name"
            f" (each half must match {GITHUB_NAME_PATTERN})"
        )
    for i, finding in enumerate(findings):
        anchor = finding.get("anchor")
        if not isinstance(anchor, Mapping):
            continue
        for key in ("start_line", "end_line"):
            if _too_large(anchor.get(key)):
                errors.append(
                    f"findings/{i}/anchor/{key}: {anchor[key]}"
                    f" exceeds the limit of {MAX_PG_INTEGER}"
                )
    return errors


def _finding_semantics(finding: Mapping[str, Any], prefix: str) -> list[str]:
    errors: list[str] = []
    anchor = finding.get("anchor") or {}
    start, end = anchor.get("start_line"), anchor.get("end_line")
    if isinstance(start, int) and isinstance(end, int) and end < start:
        errors.append(f"{prefix}anchor: end_line {end} is before start_line {start}")
    for i, ev in enumerate(finding.get("evidence") or []):
        if not isinstance(ev, Mapping):
            continue
        s, e = ev.get("start_line"), ev.get("end_line")
        if isinstance(s, int) and isinstance(e, int) and e < s:
            errors.append(f"{prefix}evidence/{i}: end_line {e} is before start_line {s}")
    try:
        expected = compute_fingerprint(finding)
    except (KeyError, TypeError, AttributeError):
        expected = None  # structural errors are already reported by the schema layer
    if expected is not None and finding.get("fingerprint") != expected:
        errors.append(
            f"{prefix}fingerprint: {finding.get('fingerprint')!r} != computed {expected!r}"
        )
    return errors


def review_errors(review: Any) -> list[str]:
    """Every problem with one review document; empty when it can be ingested."""
    if not isinstance(review, Mapping):
        return ["$: review must be a JSON object"]
    errors: list[str] = []
    raw_findings = review.get("findings")
    raw_coverage = review.get("coverage")
    if isinstance(raw_findings, list) and len(raw_findings) > MAX_FINDINGS:
        errors.append(f"findings: {len(raw_findings)} findings exceeds the limit of {MAX_FINDINGS}")
    if isinstance(raw_coverage, list) and len(raw_coverage) > MAX_COVERAGE_ENTRIES:
        errors.append(
            f"coverage: {len(raw_coverage)} entries exceeds the limit of {MAX_COVERAGE_ENTRIES}"
        )
    if errors:
        return errors  # do not spend schema validation on an oversized document

    schema_errors = sorted(
        _validator().iter_errors(review), key=lambda e: list(map(str, e.absolute_path))
    )
    errors += [_format(e) for e in schema_errors]

    findings = [f for f in raw_findings or [] if isinstance(f, Mapping)]
    errors += _storage_bounds(review, findings)
    for i, finding in enumerate(findings):
        errors += _finding_semantics(finding, f"findings/{i}/")

    run_id = review.get("run_id")
    if isinstance(run_id, str):
        for i, finding in enumerate(findings):
            fid = finding.get("id")
            if isinstance(fid, str) and not fid.startswith(f"f-{run_id}-"):
                errors.append(f"findings/{i}/id: {fid!r} does not belong to run {run_id!r}")
    for fid in _duplicates(f.get("id") for f in findings):
        errors.append(f"findings: duplicate id {fid!r}")
    for fp in _duplicates(f.get("fingerprint") for f in findings):
        errors.append(f"findings: duplicate fingerprint {fp!r}")

    coverage = [c for c in raw_coverage or [] if isinstance(c, Mapping)]
    for path in _duplicates(c.get("path") for c in coverage):
        errors.append(f"coverage: duplicate path {path!r}")
    if review.get("status") == "completed" and any(c.get("status") == "failed" for c in coverage):
        errors.append("status: completed run has failed coverage entries; use degraded")
    return errors


class ReviewValidationError(ValueError):
    """Raised by :func:`validate_review`; ``errors`` lists every problem found."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        preview = "; ".join(errors[:3]) + (
            f"; ... {len(errors) - 3} more" if len(errors) > 3 else ""
        )
        super().__init__(f"invalid review: {preview}")


def validate_review(review: Any) -> None:
    errors = review_errors(review)
    if errors:
        raise ReviewValidationError(errors)
