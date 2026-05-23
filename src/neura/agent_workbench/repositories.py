"""Async repositories over the ``agent_workbench`` Postgres schema.

Three repos: :class:`PRLinkRepo`, :class:`PREvidenceRepo`, and
:class:`AgentLearningRepo`. Each takes a pool in its constructor and
exposes ``async`` methods returning typed Pydantic models.

SQL safety
----------

Every query uses asyncpg positional parameters (``$1``, ``$2``, …).
String concatenation / f-strings into the SQL body is **never** used
for values. WHERE-clause assembly is dynamic but only appends
``column = $N`` fragments with the parameter index — there is no path
from user input into SQL text.

Conventions
-----------

* All UUIDs are strings on the wire — we cast at the SQL boundary using
  ``$N::uuid`` so callers don't have to know about :class:`uuid.UUID`.
* ``list_*`` methods return ``(rows, total)`` tuples where ``total`` is
  the unfiltered count for the same WHERE clause, computed via the
  ``COUNT(*) OVER ()`` window so a single round-trip serves both.
* Repos are stateless. Building one is cheap — instantiate per request
  or hoist to a module-global, whichever the caller prefers.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import asyncpg

from neura.agent_workbench.models import (
    AgentLearning,
    AgentLearningInput,
    EvidenceKind,
    LearningKind,
    LearningSearchQuery,
    PREvidence,
    PREvidenceInput,
    PRLink,
    PRLinkInput,
    RankedBy,
)

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _row_to_pr_link(row: asyncpg.Record) -> PRLink:
    """Convert a raw asyncpg row to :class:`PRLink` with UUID → str."""
    d = dict(row)
    d["id"] = str(d["id"])
    return PRLink.model_validate(d)


def _row_to_pr_evidence(row: asyncpg.Record) -> PREvidence:
    d = dict(row)
    d["id"] = str(d["id"])
    return PREvidence.model_validate(d)


def _row_to_agent_learning(row: asyncpg.Record) -> AgentLearning:
    d = dict(row)
    d["id"] = str(d["id"])
    related = d.get("related_evidence_ids") or []
    d["related_evidence_ids"] = [str(x) for x in related]
    # search_tsv is never surfaced — drop it if the query happened to
    # include it (it shouldn't, but defence-in-depth).
    d.pop("search_tsv", None)
    return AgentLearning.model_validate(d)


# Columns we read for the three tables, in stable order. Centralised so
# the SELECT lists match between get/list/insert RETURNING.
_PR_LINK_COLS = (
    "id, repo, pr_number, linear_ticket_id, title, branch, base_branch, "
    "pr_url, pr_state, metadata, created_by, created_at, updated_at"
)
_PR_EVIDENCE_COLS = (
    "id, repo, pr_number, agent_id, kind, title, description, filename, "
    "content_type, size_bytes, checksum_sha256, r2_key, public_url, "
    "tags, metadata, created_by, created_at"
)
_AGENT_LEARNING_COLS = (
    "id, repo, pr_number, agent_id, kind, title, content, tags, severity, "
    "related_evidence_ids, metadata, created_by, created_at, updated_at"
)


# ---------------------------------------------------------------------------
# pr_link
# ---------------------------------------------------------------------------


class PRLinkRepo:
    """CRUD for the ``agent_workbench.pr_link`` table."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def upsert(self, input: PRLinkInput, created_by: str | None) -> PRLink:
        """Insert a new link or update the existing one on ``(repo, pr_number)``.

        ``created_by`` is only written on the initial insert — UPDATE
        leaves it untouched so we always know who *first* linked the PR.
        """
        sql = f"""
            INSERT INTO agent_workbench.pr_link (
                repo, pr_number, linear_ticket_id, title, branch,
                base_branch, pr_url, pr_state, metadata, created_by
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10)
            ON CONFLICT (repo, pr_number) DO UPDATE SET
                linear_ticket_id = EXCLUDED.linear_ticket_id,
                title            = EXCLUDED.title,
                branch           = EXCLUDED.branch,
                base_branch      = EXCLUDED.base_branch,
                pr_url           = EXCLUDED.pr_url,
                pr_state         = EXCLUDED.pr_state,
                metadata         = EXCLUDED.metadata
            RETURNING {_PR_LINK_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                input.repo,
                input.pr_number,
                input.linear_ticket_id,
                input.title,
                input.branch,
                input.base_branch,
                input.pr_url,
                input.pr_state,
                input.metadata,
                created_by,
            )
        assert row is not None  # noqa: S101 — RETURNING guarantees a row
        return _row_to_pr_link(row)

    async def get(self, repo: str, pr_number: int) -> PRLink | None:
        sql = f"""
            SELECT {_PR_LINK_COLS}
              FROM agent_workbench.pr_link
             WHERE repo = $1 AND pr_number = $2
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, repo, pr_number)
        return _row_to_pr_link(row) if row is not None else None

    async def delete(self, repo: str, pr_number: int) -> bool:
        """Return ``True`` iff a row was deleted."""
        sql = """
            DELETE FROM agent_workbench.pr_link
             WHERE repo = $1 AND pr_number = $2
        """
        async with self._pool.acquire() as conn:
            result = await conn.execute(sql, repo, pr_number)
        # asyncpg returns the command tag like "DELETE 1" or "DELETE 0".
        return result.endswith(" 1")

    async def list_for_linear_ticket(self, linear_ticket_id: str) -> list[PRLink]:
        sql = f"""
            SELECT {_PR_LINK_COLS}
              FROM agent_workbench.pr_link
             WHERE linear_ticket_id = $1
             ORDER BY updated_at DESC
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, linear_ticket_id)
        return [_row_to_pr_link(r) for r in rows]


# ---------------------------------------------------------------------------
# pr_evidence
# ---------------------------------------------------------------------------


class PREvidenceRepo:
    """CRUD for the ``agent_workbench.pr_evidence`` table."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def insert(
        self,
        input: PREvidenceInput,
        r2_key: str,
        public_url: str | None,
        size_bytes: int,
        checksum_sha256: str,
        created_by: str | None,
    ) -> PREvidence:
        """Persist a new evidence row.

        Storage-layer outputs (``r2_key``, ``public_url``, ``size_bytes``,
        ``checksum_sha256``) are positional rather than living on the
        input model — they're computed by the MCP layer after the R2 PUT
        completes and have no business in client-facing tool schemas.
        """
        sql = f"""
            INSERT INTO agent_workbench.pr_evidence (
                repo, pr_number, agent_id, kind, title, description,
                filename, content_type, size_bytes, checksum_sha256,
                r2_key, public_url, tags, metadata, created_by
            ) VALUES (
                $1, $2, $3, $4, $5, $6,
                $7, $8, $9, $10,
                $11, $12, $13, $14::jsonb, $15
            )
            RETURNING {_PR_EVIDENCE_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                input.repo,
                input.pr_number,
                input.agent_id,
                input.kind,
                input.title,
                input.description,
                input.filename,
                input.content_type,
                size_bytes,
                checksum_sha256,
                r2_key,
                public_url,
                list(input.tags),
                input.metadata,
                created_by,
            )
        assert row is not None  # noqa: S101
        return _row_to_pr_evidence(row)

    async def get(self, evidence_id: str) -> PREvidence | None:
        sql = f"""
            SELECT {_PR_EVIDENCE_COLS}
              FROM agent_workbench.pr_evidence
             WHERE id = $1::uuid
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, evidence_id)
        return _row_to_pr_evidence(row) if row is not None else None

    async def list(
        self,
        repo: str,
        pr_number: int,
        kind: EvidenceKind | str | None,
        agent_id: str | None,
        tags_any: list[str],
        limit: int,
        offset: int,
    ) -> tuple[list[PREvidence], int]:
        """Page through evidence for one PR.

        Returns ``(items, total)`` where ``total`` ignores limit/offset
        but respects every filter. The count comes from a window function
        on the same query so we keep the trip count at one.
        """
        clauses: list[str] = ["repo = $1", "pr_number = $2"]
        params: list[Any] = [repo, pr_number]
        if kind is not None:
            params.append(kind)
            clauses.append(f"kind = ${len(params)}")
        if agent_id is not None:
            params.append(agent_id)
            clauses.append(f"agent_id = ${len(params)}")
        if tags_any:
            params.append(list(tags_any))
            clauses.append(f"tags && ${len(params)}::text[]")
        where = " AND ".join(clauses)

        # COUNT(*) OVER () gives the unbounded total alongside the page.
        params.append(limit)
        params.append(offset)
        sql = f"""
            SELECT {_PR_EVIDENCE_COLS}, COUNT(*) OVER () AS _total
              FROM agent_workbench.pr_evidence
             WHERE {where}
             ORDER BY created_at DESC
             LIMIT ${len(params) - 1} OFFSET ${len(params)}
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)

        items = [_row_to_pr_evidence(r) for r in rows]
        total = int(rows[0]["_total"]) if rows else 0
        return items, total

    async def delete(self, evidence_id: str) -> PREvidence | None:
        """Delete and return the row that was removed (or ``None``).

        The caller needs the deleted row's ``r2_key`` to purge the
        object from R2 — returning the model keeps the orchestration
        atomic-from-the-caller's-perspective and avoids a separate read.
        """
        sql = f"""
            DELETE FROM agent_workbench.pr_evidence
             WHERE id = $1::uuid
             RETURNING {_PR_EVIDENCE_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, evidence_id)
        return _row_to_pr_evidence(row) if row is not None else None


# ---------------------------------------------------------------------------
# agent_learning
# ---------------------------------------------------------------------------


class AgentLearningRepo:
    """CRUD + search for the ``agent_workbench.agent_learning`` table."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def insert(self, input: AgentLearningInput, created_by: str | None) -> AgentLearning:
        sql = f"""
            INSERT INTO agent_workbench.agent_learning (
                repo, pr_number, agent_id, kind, title, content,
                tags, severity, related_evidence_ids, metadata, created_by
            ) VALUES (
                $1, $2, $3, $4, $5, $6,
                $7, $8, $9::uuid[], $10::jsonb, $11
            )
            RETURNING {_AGENT_LEARNING_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                input.repo,
                input.pr_number,
                input.agent_id,
                input.kind,
                input.title,
                input.content,
                list(input.tags),
                input.severity,
                list(input.related_evidence_ids),
                input.metadata,
                created_by,
            )
        assert row is not None  # noqa: S101
        return _row_to_agent_learning(row)

    async def get(self, learning_id: str) -> AgentLearning | None:
        sql = f"""
            SELECT {_AGENT_LEARNING_COLS}
              FROM agent_workbench.agent_learning
             WHERE id = $1::uuid
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, learning_id)
        return _row_to_agent_learning(row) if row is not None else None

    async def delete(self, learning_id: str) -> bool:
        sql = """
            DELETE FROM agent_workbench.agent_learning
             WHERE id = $1::uuid
        """
        async with self._pool.acquire() as conn:
            result = await conn.execute(sql, learning_id)
        return result.endswith(" 1")

    async def list_for_pr(
        self,
        repo: str,
        pr_number: int,
        kind: LearningKind | str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[AgentLearning], int]:
        clauses: list[str] = ["repo = $1", "pr_number = $2"]
        params: list[Any] = [repo, pr_number]
        if kind is not None:
            params.append(kind)
            clauses.append(f"kind = ${len(params)}")
        where = " AND ".join(clauses)

        params.append(limit)
        params.append(offset)
        sql = f"""
            SELECT {_AGENT_LEARNING_COLS}, COUNT(*) OVER () AS _total
              FROM agent_workbench.agent_learning
             WHERE {where}
             ORDER BY created_at DESC
             LIMIT ${len(params) - 1} OFFSET ${len(params)}
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)

        items = [_row_to_agent_learning(r) for r in rows]
        total = int(rows[0]["_total"]) if rows else 0
        return items, total

    async def search(self, query: LearningSearchQuery) -> tuple[list[AgentLearning], int, RankedBy]:
        """Full-text or recency search across learnings.

        When ``query.query`` is set, the query uses
        ``search_tsv @@ plainto_tsquery('english', $N)`` and orders by
        ``ts_rank_cd`` (DESC) with ``created_at`` as a stable tiebreaker.
        Without a query term the result is just a recency-ordered scan
        with the same filters applied — the API surface stays uniform.
        """
        clauses: list[str] = []
        params: list[Any] = []

        # The full-text term is parameter $1 when present so the
        # ts_rank_cd expression can reuse the same binding without
        # forcing a second copy of the string into the query plan.
        use_fts = bool(query.query and query.query.strip())
        rank_param_idx: int | None = None
        if use_fts:
            params.append(query.query)
            rank_param_idx = len(params)
            clauses.append(f"search_tsv @@ plainto_tsquery('english', ${rank_param_idx})")

        if query.repo is not None:
            params.append(query.repo)
            clauses.append(f"repo = ${len(params)}")
        if query.pr_number is not None:
            params.append(query.pr_number)
            clauses.append(f"pr_number = ${len(params)}")
        if query.agent_id is not None:
            params.append(query.agent_id)
            clauses.append(f"agent_id = ${len(params)}")
        if query.kind is not None:
            params.append(query.kind)
            clauses.append(f"kind = ${len(params)}")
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
                f"plainto_tsquery('english', ${rank_param_idx})) DESC, "
                "created_at DESC"
            )
            ranked_by: RankedBy = "ts_rank"
        else:
            order_sql = "ORDER BY created_at DESC"
            ranked_by = "recency"

        params.append(query.limit)
        params.append(query.offset)
        sql = f"""
            SELECT {_AGENT_LEARNING_COLS}, COUNT(*) OVER () AS _total
              FROM agent_workbench.agent_learning
             {where_sql}
             {order_sql}
             LIMIT ${len(params) - 1} OFFSET ${len(params)}
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)

        items = [_row_to_agent_learning(r) for r in rows]
        total = int(rows[0]["_total"]) if rows else 0
        return items, total, ranked_by

    async def update_tags(
        self,
        learning_id: str,
        add_tags: list[str],
        remove_tags: list[str],
    ) -> AgentLearning | None:
        """Atomically add/remove tags on one learning row.

        Implementation note: we use ``array_remove`` to strip every value
        in ``remove_tags`` in a single statement (asyncpg lacks
        ``array_remove(arr, ANY(...))``, so we chain via a CTE that
        unnests the remove-list and reduces it with ``array_agg`` after
        anti-joining against the current array). Then we ``||`` the
        add-list and dedup the union — order isn't part of the
        contract, presence is.
        """
        sql = f"""
            WITH current AS (
                SELECT tags FROM agent_workbench.agent_learning
                 WHERE id = $1::uuid
                 FOR UPDATE
            ),
            stripped AS (
                SELECT COALESCE(
                    (SELECT array_agg(t) FROM unnest(current.tags) t
                      WHERE t <> ALL($2::text[])),
                    ARRAY[]::text[]
                ) AS tags
                  FROM current
            ),
            merged AS (
                SELECT (
                    SELECT array_agg(DISTINCT t)
                      FROM unnest(stripped.tags || $3::text[]) t
                ) AS tags
                  FROM stripped
            )
            UPDATE agent_workbench.agent_learning AS al
               SET tags = COALESCE(merged.tags, ARRAY[]::text[])
              FROM merged
             WHERE al.id = $1::uuid
         RETURNING {", ".join("al." + c.strip() for c in _AGENT_LEARNING_COLS.split(","))}
        """
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                sql,
                learning_id,
                list(remove_tags),
                list(add_tags),
            )
        return _row_to_agent_learning(row) if row is not None else None


__all__ = [
    "AgentLearningRepo",
    "PREvidenceRepo",
    "PRLinkRepo",
]


# Re-export the model types that downstream modules will commonly import
# alongside the repos. Keeping the surface concentrated here avoids the
# "did you import from models or repositories?" inconsistency.
_ = (AgentLearning, AgentLearningInput, datetime, PREvidence, PRLink)
