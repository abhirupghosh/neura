"""Async repositories over the unified ``agent_workbench`` Postgres tables.

Two new repos cover the unified tables added by migration
``044_workbench_consolidation``:

* :class:`LearningRepo` -- writes + reads ``agent_workbench.learning``.
* :class:`LinkRepo`     -- writes + reads ``agent_workbench.link``.

Claim / progress / question state still lives in the
``agent_orchestrator`` schema; the new MCP server calls into the
existing :mod:`neura.agent_orchestrator.repositories` for those flows
rather than duplicating SQL. Evidence rows still live in
``agent_workbench.pr_evidence`` and are read via the existing
:class:`PREvidenceRepo`.

Conventions follow the rest of the codebase: positional asyncpg
parameters, ``$N::uuid`` casts at the SQL boundary, ``(items, total)``
tuples with ``COUNT(*) OVER ()`` window for list endpoints.
"""

from __future__ import annotations

from typing import Any

import asyncpg

from neura.workbench.models import (
    Learning,
    Link,
    LinkInput,
    RankedBy,
    RecordLearningInput,
    SearchLearningsInput,
)

# Centralised column lists so SELECT lists match RETURNING.
_LEARNING_COLS = (
    "id, linear_issue_id, repo, pr_number, agent_id, kind, severity, "
    "title, body, tags, related_evidence_ids, metadata, created_by, "
    "created_at, updated_at"
)
_LINK_COLS = (
    "id, linear_issue_id, repo, pr_number, title, branch, base_branch, "
    "pr_url, pr_state, metadata, created_by, created_at, updated_at"
)


def _row_to_learning(row: asyncpg.Record) -> Learning:
    """Convert a raw asyncpg row to :class:`Learning`."""
    d = dict(row)
    d["id"] = str(d["id"])
    related = d.get("related_evidence_ids") or []
    d["related_evidence_ids"] = [str(x) for x in related]
    d.pop("search_tsv", None)
    return Learning.model_validate(d)


def _row_to_link(row: asyncpg.Record) -> Link:
    d = dict(row)
    d["id"] = str(d["id"])
    return Link.model_validate(d)


# ---------------------------------------------------------------------------
# Learning
# ---------------------------------------------------------------------------


class LearningRepo:
    """CRUD + search for ``agent_workbench.learning``."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def insert(self, input: RecordLearningInput, *, created_by: str | None) -> Learning:
        """Persist a new learning row.

        The CHECK constraint guarantees at least one of
        ``(linear_issue_id, repo)`` is non-null, so we let the DB enforce
        the contract rather than re-checking it here -- the Pydantic
        validator already did the friendly version.
        """
        sql = f"""
            INSERT INTO agent_workbench.learning (
                linear_issue_id, repo, pr_number, agent_id, kind, severity,
                title, body, tags, related_evidence_ids, metadata, created_by
            ) VALUES (
                $1, $2, $3, $4, $5, $6,
                $7, $8, $9::text[], $10::uuid[], $11::jsonb, $12
            )
            RETURNING {_LEARNING_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                input.linear_issue_id,
                input.repo,
                input.pr_number,
                input.agent_id or (created_by or "unknown"),
                input.kind,
                input.severity,
                input.title,
                input.body,
                list(input.tags),
                list(input.related_evidence_ids),
                input.metadata,
                created_by,
            )
        assert row is not None  # noqa: S101
        return _row_to_learning(row)

    async def get(self, learning_id: str) -> Learning | None:
        sql = f"""
            SELECT {_LEARNING_COLS}
              FROM agent_workbench.learning
             WHERE id = $1::uuid
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, learning_id)
        return _row_to_learning(row) if row is not None else None

    async def list_for_ticket(
        self, linear_issue_id: str, *, limit: int = 25, offset: int = 0
    ) -> tuple[list[Learning], int]:
        sql = f"""
            SELECT {_LEARNING_COLS}, COUNT(*) OVER () AS _total
              FROM agent_workbench.learning
             WHERE linear_issue_id = $1
             ORDER BY created_at DESC
             LIMIT $2 OFFSET $3
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, linear_issue_id, limit, offset)
        items = [_row_to_learning(r) for r in rows]
        total = int(rows[0]["_total"]) if rows else 0
        return items, total

    async def list_for_pr(
        self,
        repo: str,
        pr_number: int,
        *,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[Learning], int]:
        sql = f"""
            SELECT {_LEARNING_COLS}, COUNT(*) OVER () AS _total
              FROM agent_workbench.learning
             WHERE repo = $1 AND pr_number = $2
             ORDER BY created_at DESC
             LIMIT $3 OFFSET $4
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, repo, pr_number, limit, offset)
        items = [_row_to_learning(r) for r in rows]
        total = int(rows[0]["_total"]) if rows else 0
        return items, total

    async def search(self, query: SearchLearningsInput) -> tuple[list[Learning], int, RankedBy]:
        """Full-text or recency search across learnings.

        Returns ``(rows, total, ranked_by)``. When ``query.query`` is set
        the result ranks by ``ts_rank_cd`` (DESC) with ``created_at`` as
        a stable tiebreaker; otherwise it falls back to recency.
        """
        clauses: list[str] = []
        params: list[Any] = []

        use_fts = bool(query.query and query.query.strip())
        rank_param_idx: int | None = None
        if use_fts:
            params.append(query.query)
            rank_param_idx = len(params)
            clauses.append(f"search_tsv @@ websearch_to_tsquery('english', ${rank_param_idx})")

        if query.linear_issue_id is not None:
            params.append(query.linear_issue_id)
            clauses.append(f"linear_issue_id = ${len(params)}")
        if query.repo is not None:
            params.append(query.repo)
            clauses.append(f"repo = ${len(params)}")
        if query.pr_number is not None:
            params.append(query.pr_number)
            clauses.append(f"pr_number = ${len(params)}")
        if query.kind is not None:
            params.append(query.kind)
            clauses.append(f"kind = ${len(params)}")
        if query.agent_id is not None:
            params.append(query.agent_id)
            clauses.append(f"agent_id = ${len(params)}")
        if query.since is not None:
            params.append(query.since)
            clauses.append(f"created_at >= ${len(params)}")
        if query.tags_any:
            params.append(list(query.tags_any))
            clauses.append(f"tags && ${len(params)}::text[]")
        if query.tags_all:
            params.append(list(query.tags_all))
            clauses.append(f"tags @> ${len(params)}::text[]")

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

        if use_fts:
            order_sql = (
                f"ORDER BY ts_rank_cd(search_tsv, "
                f"websearch_to_tsquery('english', ${rank_param_idx})) DESC, "
                "created_at DESC"
            )
            ranked_by: RankedBy = "ts_rank"
        else:
            order_sql = "ORDER BY created_at DESC"
            ranked_by = "recency"

        params.append(query.limit)
        params.append(query.offset)
        sql = f"""
            SELECT {_LEARNING_COLS}, COUNT(*) OVER () AS _total
              FROM agent_workbench.learning
             {where_sql}
             {order_sql}
             LIMIT ${len(params) - 1} OFFSET ${len(params)}
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)
        items = [_row_to_learning(r) for r in rows]
        total = int(rows[0]["_total"]) if rows else 0
        return items, total, ranked_by


# ---------------------------------------------------------------------------
# Link
# ---------------------------------------------------------------------------


class LinkRepo:
    """CRUD for ``agent_workbench.link`` covering both kinds of rows.

    Two row shapes share the table:
    1. Ticket<->repo link (``pr_number IS NULL``). Uniqueness on
       ``(linear_issue_id, repo) WHERE pr_number IS NULL`` -- repeated
       calls UPDATE in place.
    2. PR link (``pr_number IS NOT NULL``). Uniqueness on
       ``(repo, pr_number) WHERE pr_number IS NOT NULL`` -- repeated
       calls UPDATE in place.

    The single ``upsert`` method dispatches on whether ``pr_number`` is
    set so callers only see one verb.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def upsert(self, input: LinkInput, *, created_by: str | None) -> Link:
        if input.pr_number is None:
            return await self._upsert_ticket_repo(input, created_by=created_by)
        return await self._upsert_pr(input, created_by=created_by)

    async def _upsert_ticket_repo(self, input: LinkInput, *, created_by: str | None) -> Link:
        # No native ON CONFLICT works against a partial unique index
        # when only one of the equality columns is constrained, so we
        # do INSERT ... ON CONFLICT inside a transaction by chaining
        # against a CTE. The simpler "try update / fall back to insert"
        # is enough here because (linear_issue_id, repo) where
        # pr_number IS NULL admits a unique index that ON CONFLICT
        # WHERE supports natively.
        sql = f"""
            INSERT INTO agent_workbench.link (
                linear_issue_id, repo, pr_number, title, branch,
                base_branch, pr_url, pr_state, metadata, created_by
            ) VALUES ($1, $2, NULL, $3, $4, $5, $6, $7, $8::jsonb, $9)
            ON CONFLICT (linear_issue_id, repo) WHERE pr_number IS NULL
            DO UPDATE SET
                title       = EXCLUDED.title,
                branch      = EXCLUDED.branch,
                base_branch = EXCLUDED.base_branch,
                pr_url      = EXCLUDED.pr_url,
                pr_state    = EXCLUDED.pr_state,
                metadata    = EXCLUDED.metadata
            RETURNING {_LINK_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                input.linear_issue_id,
                input.repo,
                input.title,
                input.branch,
                input.base_branch,
                input.pr_url,
                input.pr_state,
                input.metadata,
                created_by,
            )
        assert row is not None  # noqa: S101
        return _row_to_link(row)

    async def _upsert_pr(self, input: LinkInput, *, created_by: str | None) -> Link:
        sql = f"""
            INSERT INTO agent_workbench.link (
                linear_issue_id, repo, pr_number, title, branch,
                base_branch, pr_url, pr_state, metadata, created_by
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10)
            ON CONFLICT (repo, pr_number) WHERE pr_number IS NOT NULL
            DO UPDATE SET
                linear_issue_id = EXCLUDED.linear_issue_id,
                title           = EXCLUDED.title,
                branch          = EXCLUDED.branch,
                base_branch     = EXCLUDED.base_branch,
                pr_url          = EXCLUDED.pr_url,
                pr_state        = EXCLUDED.pr_state,
                metadata        = EXCLUDED.metadata
            RETURNING {_LINK_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                input.linear_issue_id,
                input.repo,
                input.pr_number,
                input.title,
                input.branch,
                input.base_branch,
                input.pr_url,
                input.pr_state,
                input.metadata,
                created_by,
            )
        assert row is not None  # noqa: S101
        return _row_to_link(row)

    async def get_pr(self, repo: str, pr_number: int) -> Link | None:
        sql = f"""
            SELECT {_LINK_COLS}
              FROM agent_workbench.link
             WHERE repo = $1 AND pr_number = $2
             LIMIT 1
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, repo, pr_number)
        return _row_to_link(row) if row is not None else None

    async def list_for_ticket(self, linear_issue_id: str) -> list[Link]:
        sql = f"""
            SELECT {_LINK_COLS}
              FROM agent_workbench.link
             WHERE linear_issue_id = $1
             ORDER BY updated_at DESC
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, linear_issue_id)
        return [_row_to_link(r) for r in rows]


__all__ = [
    "LearningRepo",
    "LinkRepo",
]
