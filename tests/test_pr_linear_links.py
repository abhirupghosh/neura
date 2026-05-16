"""Unit tests for ``neura.server.pr_linear_links.find_prs_for_linear_issue``.

The helper queries a JOIN over ``edges`` + ``entities`` to discover PRs
linked to a Linear ticket. These tests use a fake db_pool that records
the exact (query, args) tuple it was called with, returns a configurable
row list, and lets us assert the helper's filter / sort / cap behaviour
without standing up MySQL or Postgres.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import pytest

from neura.server.pr_linear_links import (
    LinkedPR,
    find_prs_for_linear_issue,
)


@dataclass
class _FakeDbPool:
    """Captures the exact query+args; returns the rows configured at init."""

    rows: list[dict[str, Any]]
    dialect: str = "mysql"

    def __post_init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def execute(self, query: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        return list(self.rows)


def _pr_entity_row(
    *,
    entity_id: str,
    owner: str = "abhirupghosh",
    repo: str = "neura",
    number: int = 42,
    title: str = "Feat: ship PR companion",
    state: str = "open",
    merged: bool = False,
    merged_at: str | None = None,
    author_login: str | None = "abhirupghosh",
    updated_at: str = "2026-05-16T01:00:00Z",
    properties: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an ``entities`` row in the shape the helper's SQL would return."""
    pr_data: dict[str, Any] = {
        "number": number,
        "title": title,
        "state": state,
        "merged": merged,
        "merged_at": merged_at,
        "updated_at": updated_at,
        "urls": {"html": f"https://github.com/{owner}/{repo}/pull/{number}"},
        "base": {"ref": "main", "repo_full_name": f"{owner}/{repo}"},
    }
    if author_login is not None:
        pr_data["author"] = {"login": author_login}
    body: dict[str, Any] = {
        "subtype": "github_pr",
        "pr": pr_data,
        "repository": {"full_name": f"{owner}/{repo}"},
    }
    if properties is not None:
        body.update(properties)
    return {
        "id": entity_id,
        "tenant_id": "tenant-test",
        "display_name": f"{owner}/{repo} #{number}: {title}",
        # The helper accepts both dicts and JSON strings to mirror what
        # aiomysql / asyncpg surface; we serialize to exercise the string
        # branch in `_coerce_json`.
        "properties": json.dumps(body),
        "source_id": f"github-pr:{owner}/{repo}#{number}",
        "source_ref": f"https://github.com/{owner}/{repo}/pull/{number}",
        "updated_at": updated_at,
    }


def test_returns_one_linked_pr_with_normalised_fields() -> None:
    """Happy path: one PR linked to NEURA-500."""
    db = _FakeDbPool(rows=[_pr_entity_row(entity_id="pr-1", number=106)])

    result = _run(
        find_prs_for_linear_issue(
            db,
            tenant_id="tenant-test",
            linear_identifier="NEURA-500",
            state="all",
            limit=50,
        )
    )

    assert len(result) == 1
    pr = result[0]
    assert isinstance(pr, LinkedPR)
    assert pr.pr_number == 106
    assert pr.repo_owner == "abhirupghosh"
    assert pr.repo_name == "neura"
    assert pr.title == "Feat: ship PR companion"
    assert pr.state == "open"
    assert pr.html_url == "https://github.com/abhirupghosh/neura/pull/106"
    assert pr.author_login == "abhirupghosh"
    assert pr.updated_at == "2026-05-16T01:00:00Z"


def test_query_sends_marker_edge_type_and_linear_source_id() -> None:
    """The helper must query for the writeback marker edge, not any edge."""
    db = _FakeDbPool(rows=[])

    _run(
        find_prs_for_linear_issue(
            db,
            tenant_id="tenant-x",
            linear_identifier="NEURA-500",
        )
    )

    assert len(db.calls) == 1
    query, args = db.calls[0]
    assert "FROM edges edge" in query
    assert "JOIN entities pr_entity" in query
    assert "JOIN entities linear_entity" in query
    assert args[0] == "tenant-x"
    assert args[1] == "PR_COMPANION_LINEAR_COMMENT_WRITEBACK"
    assert args[2] == "linear"
    assert "linear-issue:NEURA-500" in args


def test_state_filter_open_excludes_merged_and_closed() -> None:
    """state='open' returns only PRs that are open and not merged."""
    db = _FakeDbPool(
        rows=[
            _pr_entity_row(entity_id="pr-open", number=10, state="open", merged=False),
            _pr_entity_row(
                entity_id="pr-merged",
                number=11,
                state="closed",
                merged=True,
                merged_at="2026-05-15T00:00:00Z",
            ),
            _pr_entity_row(
                entity_id="pr-closed",
                number=12,
                state="closed",
                merged=False,
            ),
        ]
    )

    result = _run(
        find_prs_for_linear_issue(
            db,
            tenant_id="t",
            linear_identifier="NEURA-500",
            state="open",
        )
    )

    assert [pr.pr_number for pr in result] == [10]
    assert result[0].state == "open"


def test_state_filter_merged_only_returns_merged() -> None:
    db = _FakeDbPool(
        rows=[
            _pr_entity_row(entity_id="pr-open", number=10, state="open"),
            _pr_entity_row(
                entity_id="pr-merged",
                number=11,
                state="closed",
                merged=True,
                merged_at="2026-05-15T00:00:00Z",
            ),
        ]
    )

    result = _run(
        find_prs_for_linear_issue(
            db,
            tenant_id="t",
            linear_identifier="NEURA-500",
            state="merged",
        )
    )

    assert [pr.pr_number for pr in result] == [11]
    assert result[0].state == "merged"


def test_state_all_returns_every_pr() -> None:
    db = _FakeDbPool(
        rows=[
            _pr_entity_row(entity_id="pr-open", number=10, state="open"),
            _pr_entity_row(
                entity_id="pr-merged",
                number=11,
                merged=True,
                merged_at="2026-05-15T00:00:00Z",
            ),
            _pr_entity_row(entity_id="pr-closed", number=12, state="closed"),
        ]
    )

    result = _run(
        find_prs_for_linear_issue(
            db,
            tenant_id="t",
            linear_identifier="NEURA-500",
            state="all",
        )
    )

    assert sorted(pr.pr_number for pr in result) == [10, 11, 12]


def test_returns_empty_list_when_no_matches() -> None:
    db = _FakeDbPool(rows=[])

    result = _run(
        find_prs_for_linear_issue(
            db,
            tenant_id="t",
            linear_identifier="NEURA-999",
        )
    )

    assert result == []


def test_limit_caps_returned_rows() -> None:
    """Even when DB returns more rows than asked, the result respects ``limit``."""
    db = _FakeDbPool(
        rows=[
            _pr_entity_row(
                entity_id=f"pr-{i}",
                number=i,
                updated_at=f"2026-05-16T00:00:{i:02d}Z",
            )
            for i in range(20)
        ]
    )

    result = _run(
        find_prs_for_linear_issue(
            db,
            tenant_id="t",
            linear_identifier="NEURA-500",
            limit=5,
        )
    )

    assert len(result) == 5


def test_limit_is_hard_capped_at_100() -> None:
    """A caller asking for limit=10_000 must not get more than 100 rows."""
    db = _FakeDbPool(rows=[_pr_entity_row(entity_id=f"pr-{i}", number=i) for i in range(150)])

    result = _run(
        find_prs_for_linear_issue(
            db,
            tenant_id="t",
            linear_identifier="NEURA-500",
            limit=10_000,
        )
    )

    assert len(result) == 100
    # And the SQL itself must have asked for `2 * 100 = 200` rows max,
    # protecting the DB from the caller's wildly inflated limit.
    _, args = db.calls[0]
    assert args[-1] == 200


@pytest.mark.parametrize(
    "bad_identifier",
    [
        "neura-500",  # lowercase
        "500",  # missing prefix
        "",  # empty
        "NEURA-",  # missing number
        "SAI500",  # missing dash
        "-500",  # missing prefix letters
        "NEURA-500x",  # trailing junk
        "NEURA--500",  # double dash, not a valid identifier
        "1AI-500",  # must start with a letter
    ],
)
def test_malformed_identifier_raises_value_error(bad_identifier: str) -> None:
    db = _FakeDbPool(rows=[])

    with pytest.raises(ValueError):
        _run(
            find_prs_for_linear_issue(
                db,
                tenant_id="t",
                linear_identifier=bad_identifier,
            )
        )

    # And no DB call should have been made.
    assert db.calls == []


def test_identifier_with_surrounding_whitespace_is_stripped() -> None:
    """``"  NEURA-500  "`` is fine; we strip before matching."""
    db = _FakeDbPool(rows=[_pr_entity_row(entity_id="pr-1", number=42)])

    result = _run(
        find_prs_for_linear_issue(
            db,
            tenant_id="t",
            linear_identifier="  NEURA-500  ",
        )
    )

    assert len(result) == 1
    _, args = db.calls[0]
    # Stripped identifier in the SQL bind.
    assert "linear-issue:NEURA-500" in args


@pytest.mark.parametrize("bad_state", ["pending", "draft", "", "OPEN", None])
def test_invalid_state_raises_value_error(bad_state: Any) -> None:
    db = _FakeDbPool(rows=[])

    with pytest.raises(ValueError):
        _run(
            find_prs_for_linear_issue(
                db,
                tenant_id="t",
                linear_identifier="NEURA-500",
                state=bad_state,
            )
        )

    assert db.calls == []


@pytest.mark.parametrize("bad_limit", [0, -1, -100])
def test_non_positive_limit_raises_value_error(bad_limit: int) -> None:
    db = _FakeDbPool(rows=[])

    with pytest.raises(ValueError):
        _run(
            find_prs_for_linear_issue(
                db,
                tenant_id="t",
                linear_identifier="NEURA-500",
                limit=bad_limit,
            )
        )


def test_rows_with_wrong_subtype_are_skipped() -> None:
    """An ``entities`` row that is not ``subtype=github_pr`` must be filtered."""
    wrong = _pr_entity_row(entity_id="non-pr", number=99)
    wrong["properties"] = json.dumps({"subtype": "other", "pr": {"number": 99}})
    good = _pr_entity_row(entity_id="good", number=100)
    db = _FakeDbPool(rows=[wrong, good])

    result = _run(
        find_prs_for_linear_issue(
            db,
            tenant_id="t",
            linear_identifier="NEURA-500",
        )
    )

    assert [pr.pr_number for pr in result] == [100]


def test_row_with_dict_properties_does_not_double_decode() -> None:
    """Some drivers (e.g. asyncpg with a JSONB codec) hand us a dict directly."""
    row = _pr_entity_row(entity_id="pr-1", number=77)
    row["properties"] = json.loads(row["properties"])  # type: ignore[arg-type]
    db = _FakeDbPool(rows=[row], dialect="postgres")

    result = _run(
        find_prs_for_linear_issue(
            db,
            tenant_id="t",
            linear_identifier="NEURA-500",
        )
    )

    assert [pr.pr_number for pr in result] == [77]


def _run(coro: Any) -> Any:
    """Run an awaitable synchronously inside a test."""
    import asyncio

    return asyncio.run(coro)
