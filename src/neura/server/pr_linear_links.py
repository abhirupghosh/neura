"""Reverse-link helper: find PRs that link to a given Linear issue identifier.

Today the codebase only walks **PR -> Linear** (see
:mod:`neura.server.pr_companion_linear_writeback` which extracts Linear
identifiers from incoming PR webhooks and posts a one-shot comment on the
matching Linear ticket).

This module supplies the missing reverse direction: given an identifier
like ``NEURA-500``, return the PR entities that have been linked to it.

Source of truth
---------------
The writeback flow materializes two rows per (PR, linear-issue) pair:

* an ``entities`` row of ``entity_type='artifact'``, ``source='linear'``,
  ``source_id='linear-issue:<lookup>'`` representing the Linear ticket; and
* an ``edges`` row of ``edge_type='PR_COMPANION_LINEAR_COMMENT_WRITEBACK'``
  with ``from_entity_id`` = PR entity id and ``to_entity_id`` = Linear-issue
  entity id.

This helper queries the edge → PR-entity join and reads canonical PR fields
out of ``entities.properties.pr``. JSONB-path filtering is intentionally
deferred to Python so the same SQL works on both MySQL (legacy) and
Postgres (Phase 0a cutover target); the query lives behind a ``LIMIT`` cap
to keep cost bounded in the absence of a JSONB-path index. A dedicated
index on ``edges (tenant_id, to_entity_id, edge_type)`` is the recommended
follow-up once query volume warrants it — but adding it belongs in a
separate Alembic migration, not this commit.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal

import structlog

logger = structlog.get_logger(__name__)

# Same identifier regex as the PR -> Linear extraction path so callers
# cannot smuggle a malformed lookup into the DB query.
_LINEAR_IDENTIFIER_RE = re.compile(r"\A[A-Z][A-Z0-9]{1,15}-\d{1,7}\Z")

_MARKER_EDGE_TYPE = "PR_COMPANION_LINEAR_COMMENT_WRITEBACK"
_MARKER_EDGE_SOURCE = "linear"

# Hard cap. Mirrors the API layer's max — callers can pass a lower limit
# but never exceed this. Picked to keep the unindexed scan cheap.
_MAX_LIMIT = 100

PRState = Literal["open", "closed", "merged", "all"]
_VALID_STATES: frozenset[str] = frozenset({"open", "closed", "merged", "all"})


@dataclass(frozen=True)
class LinkedPR:
    """A PR entity discovered via its reverse-link to a Linear issue.

    All fields are normalised from ``entities.properties.pr`` so the
    caller does not need to know about JSONB shape. ``state`` is collapsed
    to one of ``"open"``, ``"merged"``, ``"closed"`` for UI consumption.
    """

    pr_number: int
    repo_owner: str
    repo_name: str
    title: str
    state: Literal["open", "merged", "closed"]
    html_url: str
    author_login: str | None
    updated_at: str


def _validate_identifier(identifier: str) -> str:
    """Validate a Linear identifier (e.g. ``NEURA-500``) before query."""
    if not isinstance(identifier, str):
        raise ValueError(f"linear_identifier must be a string, got {type(identifier).__name__}")
    stripped = identifier.strip()
    if not stripped:
        raise ValueError("linear_identifier must not be empty")
    if not _LINEAR_IDENTIFIER_RE.match(stripped):
        raise ValueError(
            "linear_identifier must match pattern ^[A-Z][A-Z0-9]{1,15}-\\d{1,7}$ "
            f"(e.g. 'NEURA-500'); got {identifier!r}"
        )
    return stripped


def _validate_state(state: str) -> PRState:
    if state not in _VALID_STATES:
        raise ValueError(f"state must be one of {sorted(_VALID_STATES)}, got {state!r}")
    return state  # type: ignore[return-value]


def _normalise_limit(limit: int) -> int:
    if not isinstance(limit, int) or isinstance(limit, bool):
        raise ValueError("limit must be an int")
    if limit < 1:
        raise ValueError(f"limit must be >= 1, got {limit}")
    return min(limit, _MAX_LIMIT)


def _coerce_json(value: Any) -> Any:
    """Mirror ``api_admin_orchestration._json_loads`` semantics locally."""
    if value is None:
        return {}
    if isinstance(value, dict | list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if parsed is not None else {}
    return {}


def _collapsed_state(pr_data: dict[str, Any]) -> Literal["open", "merged", "closed"]:
    """Collapse GitHub's state/merged/merged_at into a single UI label."""
    if bool(pr_data.get("merged")) or bool(pr_data.get("merged_at")):
        return "merged"
    raw_state = str(pr_data.get("state") or "").lower()
    if raw_state == "open":
        return "open"
    return "closed"


def _parse_source_id(source_id: str | None) -> tuple[str, str, int] | None:
    """Parse ``github-pr:OWNER/REPO#NUMBER`` into its components."""
    if not isinstance(source_id, str) or not source_id.startswith("github-pr:"):
        return None
    tail = source_id[len("github-pr:") :]
    if "#" not in tail:
        return None
    repo_part, _, number_part = tail.rpartition("#")
    if "/" not in repo_part or not number_part.isdigit():
        return None
    owner, _, repo = repo_part.partition("/")
    if not owner or not repo:
        return None
    return owner, repo, int(number_part)


def _row_to_linked_pr(row: dict[str, Any]) -> LinkedPR | None:
    """Map a joined entities row to ``LinkedPR``; return ``None`` if unusable."""
    properties = _coerce_json(row.get("properties"))
    if not isinstance(properties, dict):
        return None
    if properties.get("subtype") != "github_pr":
        return None
    pr_data = properties.get("pr")
    if not isinstance(pr_data, dict):
        return None
    parsed = _parse_source_id(row.get("source_id"))
    if parsed is None:
        # Fall back to base/head repo_full_name when source_id is malformed.
        repo_data = properties.get("repository")
        repo_full = repo_data.get("full_name") if isinstance(repo_data, dict) else None
        if not isinstance(repo_full, str) or "/" not in repo_full:
            return None
        owner, _, repo = repo_full.partition("/")
        number = pr_data.get("number")
        if not isinstance(number, int):
            return None
    else:
        owner, repo, number = parsed
    html_url = ""
    urls = pr_data.get("urls")
    if isinstance(urls, dict) and isinstance(urls.get("html"), str):
        html_url = str(urls["html"])
    if not html_url:
        source_ref = row.get("source_ref")
        if isinstance(source_ref, str):
            html_url = source_ref
    author = pr_data.get("author")
    author_login = (
        str(author["login"])
        if isinstance(author, dict) and isinstance(author.get("login"), str)
        else None
    )
    updated = pr_data.get("updated_at") or row.get("updated_at") or ""
    if hasattr(updated, "isoformat"):
        updated = updated.isoformat()
    return LinkedPR(
        pr_number=int(number),
        repo_owner=str(owner),
        repo_name=str(repo),
        title=str(pr_data.get("title") or row.get("display_name") or f"PR #{number}"),
        state=_collapsed_state(pr_data),
        html_url=html_url,
        author_login=author_login,
        updated_at=str(updated),
    )


async def find_prs_for_linear_issue(
    db_pool: Any,
    *,
    tenant_id: str,
    linear_identifier: str,
    state: PRState = "all",
    limit: int = 50,
) -> list[LinkedPR]:
    """Return PR entities linked to a given Linear issue identifier.

    The lookup walks ``edges`` from the Linear-issue entity back to the
    originating PR entity (the same edge the PR Companion write-back
    creates). State filtering is done in Python so the helper is dialect
    portable; ``limit`` is hard-capped at 100 because there is no JSONB-path
    index today.

    Args:
        db_pool: A :class:`~neura.db.connection.DatabasePool` (or test
            double) that exposes ``execute(query, args)`` and returns
            ``list[dict]``.
        tenant_id: Caller's tenant id; passed through to the SQL WHERE
            clause to keep multi-tenant isolation intact.
        linear_identifier: Identifier like ``"NEURA-500"``. Validated against
            the Linear identifier regex; mismatched input raises
            ``ValueError`` before any DB round-trip.
        state: Filter the result. ``"open"`` means PR is open and not
            merged. ``"merged"`` and ``"closed"`` map to GitHub's terminal
            states. ``"all"`` returns every linked PR. Defaults to
            ``"all"``.
        limit: Soft cap on the number of rows returned. Hard-capped at 100.

    Returns:
        List of :class:`LinkedPR` ordered by ``updated_at`` descending.
        Empty list when no PRs are linked.

    Raises:
        ValueError: If the identifier or state is malformed, or limit
            is non-positive.
    """
    identifier = _validate_identifier(linear_identifier)
    state_filter = _validate_state(state)
    effective_limit = _normalise_limit(limit)

    # The Linear-issue entity's source_id is deterministic
    # (see ``_ensure_linear_issue_entity`` in pr_companion_linear_writeback).
    linear_source_id = f"linear-issue:{identifier}"

    query = """
        SELECT
            pr_entity.id AS id,
            pr_entity.tenant_id AS tenant_id,
            pr_entity.display_name AS display_name,
            pr_entity.properties AS properties,
            pr_entity.source_id AS source_id,
            pr_entity.source_ref AS source_ref,
            pr_entity.updated_at AS updated_at
        FROM edges edge
        JOIN entities pr_entity
          ON pr_entity.tenant_id = edge.tenant_id
         AND pr_entity.id = edge.from_entity_id
        JOIN entities linear_entity
          ON linear_entity.tenant_id = edge.tenant_id
         AND linear_entity.id = edge.to_entity_id
        WHERE edge.tenant_id = %s
          AND edge.edge_type = %s
          AND edge.source = %s
          AND linear_entity.entity_type = %s
          AND linear_entity.source = %s
          AND linear_entity.source_id = %s
          AND pr_entity.entity_type = %s
          AND pr_entity.source = %s
        ORDER BY pr_entity.updated_at DESC
        LIMIT %s
        """
    args = (
        tenant_id,
        _MARKER_EDGE_TYPE,
        _MARKER_EDGE_SOURCE,
        "artifact",
        "linear",
        linear_source_id,
        "artifact",
        "github",
        # Pull more than `effective_limit` rows so the in-Python state
        # filter does not under-fill the cap when some PRs are merged
        # while the caller asked for `state="open"`. The hard cap of
        # `_MAX_LIMIT` still applies upstream, so the largest scan a
        # caller can force is 2 * _MAX_LIMIT rows.
        effective_limit * 2,
    )
    rows = await db_pool.execute(query, args)

    linked: list[LinkedPR] = []
    for row in rows:
        pr = _row_to_linked_pr(row)
        if pr is None:
            continue
        if state_filter != "all" and pr.state != state_filter:
            continue
        linked.append(pr)
        if len(linked) >= effective_limit:
            break

    logger.info(
        "pr_linear_links.lookup",
        identifier=identifier,
        tenant_id=tenant_id,
        state=state_filter,
        candidates=len(rows),
        returned=len(linked),
    )
    return linked
