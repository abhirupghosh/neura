"""The review model Literals and the migration CHECK lists cannot drift apart."""

from __future__ import annotations

import importlib
from typing import get_args

import pytest

from neura.db.models import review as models
from neura.reviews.validation import load_schema

_MIGRATION = importlib.import_module("neura.db.migrations.versions.087_review_findings")


@pytest.mark.parametrize(
    ("literal", "check_values"),
    [
        (models.ReviewRunner, _MIGRATION.RUNNERS),
        (models.ReviewTrigger, _MIGRATION.TRIGGERS),
        (models.ReviewTier, _MIGRATION.TIERS),
        (models.ReviewEffort, _MIGRATION.EFFORTS),
        (models.ReviewMode, _MIGRATION.MODES),
        (models.ReviewRunStatus, _MIGRATION.RUN_STATUSES),
        (models.FindingSeverity, _MIGRATION.SEVERITIES),
        (models.FindingSide, _MIGRATION.SIDES),
        (models.FindingVerification, _MIGRATION.VERIFICATIONS),
        (models.FindingStatus, _MIGRATION.FINDING_STATUSES),
        (models.FindingStatusSource, _MIGRATION.STATUS_SOURCES),
        (models.FindingEventKind, _MIGRATION.EVENT_KINDS),
    ],
)
def test_literal_matches_check_constraint(literal: object, check_values: tuple[str, ...]) -> None:
    assert get_args(literal) == check_values


def test_reopenable_statuses_are_real_statuses() -> None:
    statuses = set(get_args(models.FindingStatus))
    assert statuses >= models.REOPENABLE_STATUSES


def test_contract_enums_fit_the_columns() -> None:
    """Every value the review.json contract allows is storable."""
    review = load_schema("review.schema.json")["properties"]
    finding = load_schema("finding.schema.json")
    assert set(review["reviewer"]["properties"]["agent"]["enum"]) == set(_MIGRATION.RUNNERS)
    assert set(review["reviewer"]["properties"]["tier"]["enum"]) == set(_MIGRATION.TIERS)
    assert set(review["reviewer"]["properties"]["effort"]["enum"]) == set(_MIGRATION.EFFORTS)
    assert set(review["mode"]["enum"]) == set(_MIGRATION.MODES)
    assert set(review["status"]["enum"]) <= set(_MIGRATION.RUN_STATUSES)
    assert set(finding["properties"]["severity"]["enum"]) == set(_MIGRATION.SEVERITIES)
    assert set(finding["properties"]["confidence"]["enum"]) == set(_MIGRATION.CONFIDENCES)
    assert set(finding["$defs"]["anchor"]["properties"]["side"]["enum"]) == set(_MIGRATION.SIDES)
