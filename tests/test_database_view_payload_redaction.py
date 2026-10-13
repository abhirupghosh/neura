"""Database-view payload summaries never show what the transcripts API redacts.

Parity property: for every payload shape in
:mod:`tests.database_view_payload_corpus`, each secret ``redact_value`` removes
from the whole payload is absent from ``payload_summary`` of the payload's
oversized projection (and of the whole payload).
"""

from __future__ import annotations

import pytest

from neura.database_views.telemetry_redaction import payload_summary
from tests.database_view_payload_corpus import (
    corpus,
    project_like_sql,
    secrets_removed_by_full_redaction,
)

CORPUS = corpus()


@pytest.mark.parametrize("case", sorted(CORPUS))
def test_projection_summary_hides_every_secret_the_full_redactor_hides(case: str) -> None:
    payload = CORPUS[case]
    secrets = secrets_removed_by_full_redaction(payload)
    assert secrets, f"{case}: the corpus case hides no secret from redact_value"

    projected = payload_summary(project_like_sql(payload), projected=True)
    whole = payload_summary(payload)

    for secret in secrets:
        assert secret not in projected, (case, secret, projected)
        assert secret not in whole, (case, secret, whole)


def test_the_reviewers_repros_fail_closed_on_the_hidden_name() -> None:
    ssm = project_like_sql(CORPUS["ssm_long_name"])
    dotted = project_like_sql(CORPUS["dotted_long_key"])

    # The 287-character SSM name is pair-name shaped, so it is kept whole and
    # judged; a name past the 2048-character cap is a placeholder and fails
    # closed.
    assert ssm["Name"].endswith("/db/password")
    assert "Tr0ub4dor&3horse" not in payload_summary(ssm, projected=True)
    # Past the 240-character cut too: the value itself is redacted, not just cut.
    from neura.telemetry.payload_redaction import redact_json_preview

    whole_projection = redact_json_preview(ssm, 100_000, 2560)
    assert "Tr0ub4dor&3horse" not in whole_projection and "REDACTED" in whole_projection
    assert "hunter2-dotted-value" not in payload_summary(dotted, projected=True)

    very_long = project_like_sql(CORPUS["name_value_very_long"])
    assert very_long["Name"].endswith("characters>")
    assert "[REDACTED:secret_assignment]" in payload_summary(very_long, projected=True)


def test_a_name_dropped_past_the_key_limit_fails_closed() -> None:
    projection = project_like_sql(CORPUS["name_past_key_limit"])
    assert "a_b_c_d_e_name" not in projection and "abcdevalue" in projection
    assert "pw-dropped-name-0013" not in payload_summary(projection, projected=True)


def test_an_unprojected_payload_is_not_over_redacted() -> None:
    # Fail-closed applies to projections only: a whole payload's "<7 characters>"
    # string is just a string.
    summary = payload_summary({"name": "<7 characters>", "value": "visible"})
    assert "visible" in summary
