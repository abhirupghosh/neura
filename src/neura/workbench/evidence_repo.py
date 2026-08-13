"""Async repository over the generic ``agent_workbench.evidence`` tables.

``evidence`` is the blob (no GitHub columns). ``evidence_link`` attaches
a row to a ``github_pr`` / ``github_issue`` / ``github_branch``. Callers
that need an R2 key before the INSERT should allocate a UUID, upload to
``evidence/{id}/{filename}``, then pass that id into :meth:`insert`.
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg

from neura.workbench.models import (
    Evidence,
    EvidenceInput,
    EvidenceKind,
    EvidenceLink,
    EvidenceLinkKind,
    EvidenceStatus,
)

_DEFAULT_PLAYER_ORIGIN = "https://neura.abhirupghosh.com"

_EVIDENCE_COLS = (
    "id, agent_id, kind, status, title, description, filename, "
    "content_type, size_bytes, checksum_sha256, r2_key, public_url, "
    "tags, metadata, created_by, created_at, updated_at"
)
_LINK_COLS = "id, evidence_id, kind, repo, pr_number, issue_number, branch, created_at"


def new_evidence_id() -> str:
    """Allocate a UUID callers can use as the R2 key prefix before insert."""
    return str(uuid.uuid4())


def evidence_player_url(evidence_id: str) -> str:
    """Public dashboard player URL: ``{FRONTEND_PUBLIC_URL}/evidence/{id}``."""
    from neura.config import get_settings

    settings = get_settings()
    base = (settings.FRONTEND_PUBLIC_URL or settings.FRONTEND_URL or "").strip().rstrip("/")
    if not base:
        base = _DEFAULT_PLAYER_ORIGIN
    return f"{base}/evidence/{evidence_id}"


def _row_to_evidence(row: asyncpg.Record) -> Evidence:
    d = dict(row)
    d["id"] = str(d["id"])
    d.pop("_total", None)
    return Evidence.model_validate(d)


def _row_to_link(row: asyncpg.Record) -> EvidenceLink:
    d = dict(row)
    d["id"] = str(d["id"])
    d["evidence_id"] = str(d["evidence_id"])
    return EvidenceLink.model_validate(d)


def _validate_link_shape(
    kind: EvidenceLinkKind,
    *,
    repo: str,
    pr_number: int | None,
    issue_number: int | None,
    branch: str | None,
) -> None:
    if not repo:
        raise ValueError("evidence_link requires repo")
    if kind == "github_pr":
        if pr_number is None:
            raise ValueError("github_pr requires pr_number")
        if issue_number is not None or branch is not None:
            raise ValueError("github_pr rejects issue_number and branch")
    elif kind == "github_issue":
        if issue_number is None:
            raise ValueError("github_issue requires issue_number")
        if pr_number is not None or branch is not None:
            raise ValueError("github_issue rejects pr_number and branch")
    elif kind == "github_branch":
        if not branch:
            raise ValueError("github_branch requires branch")
        if pr_number is not None or issue_number is not None:
            raise ValueError("github_branch rejects pr_number and issue_number")
    else:
        raise ValueError(f"unknown evidence_link kind: {kind!r}")


class EvidenceRepo:
    """CRUD for ``agent_workbench.evidence`` + ``evidence_link``."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def insert(
        self,
        input: EvidenceInput,
        *,
        r2_key: str,
        public_url: str | None,
        size_bytes: int,
        checksum_sha256: str,
        created_by: str | None,
        evidence_id: str | None = None,
        status: EvidenceStatus | None = None,
    ) -> Evidence:
        """Persist a new evidence row.

        Prefer allocating the id first (``new_evidence_id()`` or
        ``input.id``) so the R2 key can be ``evidence/{id}/{filename}``
        before this call. Storage outputs stay positional, matching
        :class:`PREvidenceRepo`.
        """
        row_id = evidence_id or input.id or new_evidence_id()
        row_status = status or input.status
        sql = f"""
            INSERT INTO agent_workbench.evidence (
                id, agent_id, kind, status, title, description,
                filename, content_type, size_bytes, checksum_sha256,
                r2_key, public_url, tags, metadata, created_by
            ) VALUES (
                $1::uuid, $2, $3, $4, $5, $6,
                $7, $8, $9, $10,
                $11, $12, $13::text[], $14::jsonb, $15
            )
            RETURNING {_EVIDENCE_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                row_id,
                input.agent_id,
                input.kind,
                row_status,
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
        return _row_to_evidence(row)

    async def get(self, evidence_id: str) -> Evidence | None:
        sql = f"""
            SELECT {_EVIDENCE_COLS}
              FROM agent_workbench.evidence
             WHERE id = $1::uuid
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, evidence_id)
        return _row_to_evidence(row) if row is not None else None

    async def list(
        self,
        *,
        repo: str | None = None,
        pr_number: int | None = None,
        issue_number: int | None = None,
        branch: str | None = None,
        agent_id: str | None = None,
        kind: EvidenceKind | str | None = None,
        status: EvidenceStatus | str | None = "ready",
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[Evidence], int]:
        """Page through evidence, optionally joined to ``evidence_link``.

        Link filters (``repo`` / ``pr_number`` / ``issue_number`` /
        ``branch``) use ``EXISTS`` so an evidence row with multiple
        attachments is not duplicated. Unscoped lists (typically
        ``agent_id`` only) read ``evidence`` directly.

        ``status`` defaults to ``ready`` so pending/failed uploads are
        not attached, listed, or published as player URLs. Pass
        ``status=None`` to include every row.
        """
        clauses: list[str] = []
        params: list[Any] = []

        if agent_id is not None:
            params.append(agent_id)
            clauses.append(f"e.agent_id = ${len(params)}")
        if kind is not None:
            params.append(kind)
            clauses.append(f"e.kind = ${len(params)}")
        if status is not None:
            params.append(status)
            clauses.append(f"e.status = ${len(params)}")

        link_clauses: list[str] = ["l.evidence_id = e.id"]
        if repo is not None:
            params.append(repo)
            link_clauses.append(f"l.repo = ${len(params)}")
        if pr_number is not None:
            params.append(pr_number)
            link_clauses.append(f"l.kind = 'github_pr' AND l.pr_number = ${len(params)}")
        if issue_number is not None:
            params.append(issue_number)
            link_clauses.append(f"l.kind = 'github_issue' AND l.issue_number = ${len(params)}")
        if branch is not None:
            params.append(branch)
            link_clauses.append(f"l.kind = 'github_branch' AND l.branch = ${len(params)}")
        if (
            repo is not None
            or pr_number is not None
            or issue_number is not None
            or branch is not None
        ):
            clauses.append(
                "EXISTS (SELECT 1 FROM agent_workbench.evidence_link l WHERE "
                + " AND ".join(link_clauses)
                + ")"
            )

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        params.append(offset)
        sql = f"""
            SELECT {_EVIDENCE_COLS}, COUNT(*) OVER () AS _total
              FROM agent_workbench.evidence e
             {where_sql}
             ORDER BY e.created_at DESC
             LIMIT ${len(params) - 1} OFFSET ${len(params)}
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)
        items = [_row_to_evidence(r) for r in rows]
        total = int(rows[0]["_total"]) if rows else 0
        return items, total

    async def attach_link(
        self,
        evidence_id: str,
        *,
        kind: EvidenceLinkKind,
        repo: str,
        pr_number: int | None = None,
        issue_number: int | None = None,
        branch: str | None = None,
    ) -> EvidenceLink:
        """Attach a GitHub target. Idempotent on the partial unique indexes."""
        _validate_link_shape(
            kind,
            repo=repo,
            pr_number=pr_number,
            issue_number=issue_number,
            branch=branch,
        )
        insert_sql = f"""
            INSERT INTO agent_workbench.evidence_link (
                evidence_id, kind, repo, pr_number, issue_number, branch
            ) VALUES ($1::uuid, $2, $3, $4, $5, $6)
            ON CONFLICT DO NOTHING
            RETURNING {_LINK_COLS}
        """
        select_sql = f"""
            SELECT {_LINK_COLS}
              FROM agent_workbench.evidence_link
             WHERE evidence_id = $1::uuid
               AND kind = $2
               AND repo = $3
               AND pr_number IS NOT DISTINCT FROM $4
               AND issue_number IS NOT DISTINCT FROM $5
               AND branch IS NOT DISTINCT FROM $6
             LIMIT 1
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                insert_sql,
                evidence_id,
                kind,
                repo,
                pr_number,
                issue_number,
                branch,
            )
            if row is None:
                row = await conn.fetchrow(
                    select_sql,
                    evidence_id,
                    kind,
                    repo,
                    pr_number,
                    issue_number,
                    branch,
                )
        assert row is not None  # noqa: S101
        return _row_to_link(row)

    async def list_links(self, evidence_id: str) -> list[EvidenceLink]:
        sql = f"""
            SELECT {_LINK_COLS}
              FROM agent_workbench.evidence_link
             WHERE evidence_id = $1::uuid
             ORDER BY created_at ASC
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, evidence_id)
        return [_row_to_link(r) for r in rows]

    async def update_metadata(
        self,
        evidence_id: str,
        metadata: dict[str, Any],
    ) -> Evidence | None:
        """Shallow-merge ``metadata`` into the existing JSONB blob."""
        sql = f"""
            UPDATE agent_workbench.evidence
               SET metadata = metadata || $2::jsonb
             WHERE id = $1::uuid
         RETURNING {_EVIDENCE_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, evidence_id, metadata)
        return _row_to_evidence(row) if row is not None else None

    async def merge_transcode(
        self,
        evidence_id: str,
        patch: dict[str, Any],
        *,
        drop_keys: tuple[str, ...] = (),
        if_not_status: str | None = None,
    ) -> Evidence | None:
        """Deep-merge ``metadata.transcode`` so ``mp4_r2_key`` survives retries.

        ``metadata || '{{transcode: ...}}'`` replaces the whole transcode
        object. This concatenates at the nested key and optionally drops
        stale fields (``enqueue_error`` after a successful enqueue).

        ``if_not_status`` no-ops when ``transcode.status`` already matches
        (a losing ffmpeg retry must not flip ``ready`` back to ``failed``).
        """
        predicates = ["id = $1::uuid"]
        args: list[Any] = [evidence_id, patch, list(drop_keys)]
        if if_not_status is not None:
            predicates.append(
                "COALESCE(metadata->'transcode'->>'status', '') IS DISTINCT FROM $4::text"
            )
            args.append(if_not_status)
        sql = f"""
            UPDATE agent_workbench.evidence
               SET metadata = jsonb_set(
                   COALESCE(metadata, '{{}}'::jsonb),
                   '{{transcode}}',
                   (
                       COALESCE(metadata->'transcode', '{{}}'::jsonb) || $2::jsonb
                   ) - $3::text[]
               )
             WHERE {" AND ".join(predicates)}
         RETURNING {_EVIDENCE_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, *args)
        return _row_to_evidence(row) if row is not None else None

    async def mark_ready(
        self,
        evidence_id: str,
        *,
        size_bytes: int,
        checksum_sha256: str,
        content_type: str | None = None,
        r2_key: str | None = None,
    ) -> Evidence | None:
        """Flip ``pending`` → ``ready`` after a successful presigned upload.

        Only a ``pending`` row is updated. ``r2_key`` is the committed
        object (the original presigned key is no longer read).
        """
        sql = f"""
            UPDATE agent_workbench.evidence
               SET status = 'ready',
                   size_bytes = $2,
                   checksum_sha256 = $3,
                   content_type = COALESCE($4, content_type),
                   r2_key = COALESCE($5, r2_key)
             WHERE id = $1::uuid
               AND status = 'pending'
         RETURNING {_EVIDENCE_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql, evidence_id, size_bytes, checksum_sha256, content_type, r2_key
            )
        return _row_to_evidence(row) if row is not None else None

    async def mark_failed(
        self,
        evidence_id: str,
        *,
        error: str,
    ) -> Evidence | None:
        """Flip ``pending`` → ``failed`` and drop rejected bytes from play."""
        sql = f"""
            UPDATE agent_workbench.evidence
               SET status = 'failed',
                   metadata = metadata || $2::jsonb
             WHERE id = $1::uuid
               AND status = 'pending'
         RETURNING {_EVIDENCE_COLS}
        """
        patch = {"complete_error": error[:200]}
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, evidence_id, patch)
        return _row_to_evidence(row) if row is not None else None

    async def detach_link(
        self,
        evidence_id: str,
        *,
        kind: EvidenceLinkKind,
        repo: str,
        pr_number: int | None = None,
        issue_number: int | None = None,
        branch: str | None = None,
    ) -> bool:
        """Remove one attachment. Returns True when a row was deleted."""
        _validate_link_shape(
            kind,
            repo=repo,
            pr_number=pr_number,
            issue_number=issue_number,
            branch=branch,
        )
        sql = """
            DELETE FROM agent_workbench.evidence_link
             WHERE evidence_id = $1::uuid
               AND kind = $2
               AND repo = $3
               AND pr_number IS NOT DISTINCT FROM $4
               AND issue_number IS NOT DISTINCT FROM $5
               AND branch IS NOT DISTINCT FROM $6
        """
        async with self._pool.acquire() as conn:
            result = await conn.execute(
                sql, evidence_id, kind, repo, pr_number, issue_number, branch
            )
        return result.endswith("1")

    async def list_ids_for_branch(self, *, repo: str, branch: str) -> list[str]:
        """Evidence ids attached to a ``github_branch`` target."""
        sql = """
            SELECT l.evidence_id
              FROM agent_workbench.evidence_link l
              JOIN agent_workbench.evidence e ON e.id = l.evidence_id
             WHERE l.kind = 'github_branch'
               AND l.repo = $1
               AND l.branch = $2
               AND e.status = 'ready'
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, repo, branch)
        return [str(r["evidence_id"]) for r in rows]


__all__ = [
    "EvidenceRepo",
    "evidence_player_url",
    "new_evidence_id",
]
