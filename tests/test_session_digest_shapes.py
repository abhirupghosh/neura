"""One digest shape, four definitions: the model's schema, the validators, the API, the store.

A field added to :data:`~neura.telemetry.session_digest.DIGEST_JSON_SCHEMA`
and the validators is stored, but the REST endpoint and the MCP tool would
silently drop it — their pydantic models ignore extra keys. These tests tie
the definitions together so the next field lands in all of them or fails.
(The frontend types mirror the API models; ``frontend/src/lib/api/telemetry.ts``.)
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel

from neura.server.api_telemetry import (
    DigestArtifacts,
    DigestCommit,
    DigestDeadEnd,
    DigestDecision,
    DigestGotcha,
    DigestPullRequest,
    SessionDigestResponse,
)
from neura.telemetry.session_digest import (
    DIGEST_JSON_SCHEMA,
    CommitFact,
    DeadEnd,
    Decision,
    FamilyFacts,
    Gotcha,
    PullRequestFact,
    build_artifacts,
)

_ITEMS = DIGEST_JSON_SCHEMA["properties"]


def _item_properties(field: str) -> set[str]:
    return set(_ITEMS[field]["items"]["properties"])


@pytest.mark.parametrize(
    ("field", "api_model", "validator"),
    [
        ("decisions", DigestDecision, Decision),
        ("dead_ends", DigestDeadEnd, DeadEnd),
        ("gotchas", DigestGotcha, Gotcha),
    ],
)
def test_item_models_match_the_schema(
    field: str, api_model: type[BaseModel], validator: type[BaseModel]
) -> None:
    assert set(api_model.model_fields) == _item_properties(field)
    assert set(validator.model_fields) == _item_properties(field)
    # The response carries the list under the same name.
    assert field in SessionDigestResponse.model_fields


def test_top_level_model_fields_reach_the_response() -> None:
    # ``summary`` is stored rendered, as ``summary_md``.
    expected = {("summary_md" if k == "summary" else k) for k in _ITEMS}
    assert expected <= set(SessionDigestResponse.model_fields)


def _facts() -> FamilyFacts:
    return FamilyFacts(
        tool="claude",
        repos=["a/b"],
        branches=["main"],
        prs=[PullRequestFact("a", "b", 1, "high")],
        commits=[CommitFact("abc1234", "a/b", "main")],
        files_touched=["src/x.py"],
    )


def test_artifacts_match_what_is_stored() -> None:
    artifacts: dict[str, Any] = build_artifacts(_facts())
    assert set(DigestArtifacts.model_fields) == set(artifacts)
    assert set(DigestPullRequest.model_fields) == set(artifacts["prs"][0])
    assert set(DigestCommit.model_fields) == set(artifacts["commits"][0])
