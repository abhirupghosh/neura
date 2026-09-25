"""Repository for the ``github_pr_comments`` cache table.

Mirrors :class:`GitHubPRRepository` — one row per cached comment per
cached PR row, across the three GitHub surfaces (``issue_comment`` /
``review_comment`` / ``review``). Natural key is
``(pr_id, github_comment_id, kind)``: ``kind`` because GitHub does not
guarantee comment IDs are unique across the three APIs, and ``pr_id``
because one repo fans out to one ``github_prs`` row per linked project
(migration ``073`` — before it, the last project in a writer's loop stole
the row from the others).

Migration ``073_github_pr_comment_mining`` widened the table into a
review-feedback corpus (inline anchors, threading, ``reviewer_kind``,
``reactions_json``). Two consequences for this module: JSONB columns need
explicit encode/decode, and the GraphQL thread-state pass patches rows
the REST sync already wrote via :meth:`update_thread_state`.
"""

from __future__ import annotations

import contextlib
import json
from datetime import datetime
from typing import Any

import structlog

from neura.db.repositories.base import BaseRepository, _validate_column_names
from neura.db.sql_dialect import upsert_sql

logger = structlog.get_logger(__name__)

# Columns that arrive as Python dicts and must be serialized before
# binding into a raw-SQL parameter — asyncpg will not adapt a dict to
# JSONB on its own. Mirrors the helpers in ``automation_repo``.
_JSONB_COLUMNS = frozenset({"reactions_json"})


def _encode(column: str, value: Any) -> Any:
    """Encode ``value`` for the given ``column`` if it carries JSON."""
    if value is None:
        return None
    if column in _JSONB_COLUMNS and isinstance(value, dict | list):
        return json.dumps(value)
    return value


def _as_timestamp(value: Any) -> Any:
    """Coerce a keyset-cursor timestamp into something asyncpg will bind.

    ``created_at_remote`` is ``timestamptz``; asyncpg binds through a
    prepared statement and rejects a ``str`` with ``DataError`` (the same
    class of bug that kept this table empty — see :func:`neura.github.sync._parse_ts`).
    The API layer hands us a ``datetime`` now, but the cursor is an
    opaque base64 blob that has historically round-tripped as an ISO
    string, so accept either shape and let anything unparseable through
    untouched rather than silently dropping the page boundary.
    """
    if not isinstance(value, str) or not value:
        return value
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value


def _decode_row(row: dict[str, Any]) -> dict[str, Any]:
    """Decode JSONB columns on a row fetched from the DB.

    asyncpg hands back JSONB as Python dicts already, but the fake-pool
    test doubles return the raw string. Normalize either shape so callers
    always see a ``dict``.
    """
    out = dict(row)
    for col in _JSONB_COLUMNS:
        if col in out and isinstance(out[col], str):
            with contextlib.suppress(json.JSONDecodeError):
                out[col] = json.loads(out[col])
    return out


class GitHubPRCommentRepository(BaseRepository):
    """CRUD operations for the ``github_pr_comments`` cache table."""

    TABLE = "github_pr_comments"

    def __init__(self, db: Any, *, facts: Any | None = None) -> None:
        """``facts`` is an optional :class:`neura.github.comment_facts.CommentFactsDeriver`.

        When wired (bootstrap does), every :meth:`upsert` classifies the
        persisted row into ``github_pr_comment_facts`` (Project 033).
        Derivation is best-effort and never fails the comment write.
        """
        super().__init__(db)
        self._facts = facts

    async def upsert(
        self,
        *,
        github_comment_id: int,
        kind: str,
        pr_id: str,
        **fields: object,
    ) -> dict:
        """Insert or update a single cached comment.

        Conflict target is ``(pr_id, github_comment_id, kind)``, matching
        the unique constraint migration ``073`` installed in place of
        ``040``'s global ``(github_comment_id, kind)``.

        ``pr_id`` is part of the key, not merely part of the row. One repo
        fans out to several ``github_prs`` rows — one per linked project,
        plus a ``project_id IS NULL`` row for webhooks that arrived before
        the repo was linked to anything — and every comment writer loops
        over them. Under the global key each iteration's ``ON CONFLICT``
        moved the single comment row to the latest ``pr_id``, so every PR
        row but the last was left with a comment *count* and no comments.
        """
        _validate_column_names(fields.keys())

        natural_cols = ["pr_id", "github_comment_id", "kind"]
        insert_cols = [*natural_cols, *fields.keys()]
        # Nothing outside the key to update on a pure-key row; repeat one
        # key column so the statement stays a valid DO UPDATE.
        update_cols = list(fields.keys()) or ["pr_id"]
        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=insert_cols,
            conflict_columns=natural_cols,
            update_columns=update_cols,
            dialect=self._dialect,
        )
        vals: list[object] = [
            pr_id,
            github_comment_id,
            kind,
            *(_encode(col, val) for col, val in fields.items()),
        ]
        await self._execute(sql, tuple(vals))

        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE pr_id = %s AND github_comment_id = %s AND kind = %s",
            (pr_id, github_comment_id, kind),
        )
        if rows:
            row = _decode_row(rows[0])
            if self._facts is not None:
                await self._facts.safe_derive(row)
            return row
        return {
            "github_comment_id": github_comment_id,
            "kind": kind,
            "pr_id": pr_id,
            **fields,
        }

    async def list_by_pr(
        self,
        pr_id: str,
        *,
        kind: str | None = None,
        after_created_at: str | datetime | None = None,
        after_id: str | None = None,
        limit: int | None = None,
    ) -> list[dict]:
        """List comments for a PR oldest-first.

        ``created_at_remote ASC`` keeps the thread in posting order; the
        frontend then groups by ``kind`` for the three-section detail
        view.

        ``after_created_at`` is the keyset cursor's timestamp half. It is
        normalised to a ``datetime`` before binding — see
        :func:`_as_timestamp`.
        """
        clauses = ["pr_id = %s"]
        args: list[object] = [pr_id]
        if kind is not None:
            clauses.append("kind = %s")
            args.append(kind)
        if after_id is not None:
            if after_created_at is None:
                clauses.append("created_at_remote IS NULL AND id > %s")
                args.append(after_id)
            else:
                after_ts = _as_timestamp(after_created_at)
                clauses.append(
                    "(created_at_remote > %s OR created_at_remote IS NULL "
                    "OR (created_at_remote = %s AND id > %s))"
                )
                args.extend([after_ts, after_ts, after_id])
        limit_sql = ""
        if limit is not None:
            limit_sql = " LIMIT %s"
            args.append(limit)
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE {' AND '.join(clauses)} "
            "ORDER BY created_at_remote ASC NULLS LAST, id ASC"
            f"{limit_sql}",
            tuple(args),
        )
        return [_decode_row(row) for row in rows]

    async def update_thread_state(
        self,
        *,
        github_comment_id: int,
        kind: str,
        **fields: object,
    ) -> None:
        """Patch GraphQL-sourced thread state onto an existing comment row.

        The REST backfill cannot see ``thread_id`` / ``is_resolved`` /
        ``is_outdated`` / ``is_minimized`` — those live only in the
        GraphQL ``ReviewThread`` type. The GraphQL pass therefore runs
        second and patches rows already written by REST, addressing them
        by ``(github_comment_id, kind)``.

        Deliberately **not** scoped to one ``pr_id``: since ``073`` the
        same GitHub comment has one row per linked project's PR row, and
        thread-resolution state is a property of the comment on GitHub,
        not of our fan-out. One patch updates every copy.

        A no-op when ``fields`` is empty.

        For review comments the fact row is re-derived afterwards (Project
        033): resolution / outdated state is ``addressed`` evidence, and a
        patched reply can flip its thread root. The ``updated_at`` trigger
        also marks the row stale for ``scripts/backfill_comment_facts.py``.
        """
        if not fields:
            return
        _validate_column_names(fields.keys())

        assignments = ", ".join(f"{col} = %s" for col in fields)
        args = [_encode(col, val) for col, val in fields.items()]
        args.extend([github_comment_id, kind])
        await self._execute(
            f"UPDATE {self.TABLE} SET {assignments} WHERE github_comment_id = %s AND kind = %s",
            tuple(args),
        )
        if kind == "review_comment":
            # safe_derive on a reply also re-derives its root.
            await self._rederive(github_comment_id)

    async def update_thread_replies(
        self,
        *,
        root_comment_id: int,
        **fields: object,
    ) -> None:
        """Copy thread-level state from a thread's root onto its REST replies.

        The sync's GraphQL pass asks only for each thread's *root* comment
        (``comments(first: 1)``) — 3 points per PR instead of ~52 for the
        full nested list. Replies are then addressed through REST's
        ``in_reply_to_id``, which GitHub always points at the thread's
        top-level comment. Thread-level columns only (``thread_id`` /
        ``is_resolved`` / ``is_outdated`` / ``resolved_by``); per-comment
        minimized state is not implied by the root. Not scoped to ``pr_id``,
        for the same fan-out reason as :meth:`update_thread_state`.

        Served by the partial index ``idx_github_pr_comments_reply_to``
        (migration ``075``); the sync only calls this for threads GitHub
        reports as having replies.
        """
        if not fields:
            return
        _validate_column_names(fields.keys())
        assignments = ", ".join(f"{col} = %s" for col in fields)
        args = [_encode(col, val) for col, val in fields.items()]
        args.append(root_comment_id)
        await self._execute(
            f"UPDATE {self.TABLE} SET {assignments} "
            "WHERE kind = 'review_comment' AND in_reply_to_id = %s",
            tuple(args),
        )
        await self._rederive(root_comment_id)

    async def delete(self, github_comment_id: int, kind: str) -> None:
        """Delete a cached comment across every PR row that holds a copy.

        The webhook payload always carries ``(id, kind)`` for deletion
        events; we never need to resolve via the server-generated ``id``.
        A comment deleted on GitHub is gone for every linked project, so
        this is intentionally not scoped to one ``pr_id``.

        Deleting a review reply can remove the "fixed" reply that made its
        thread root ``addressed``. The root rows are touched (bumping
        ``updated_at`` so the facts backfill sees them as stale) and, when a
        deriver is wired, re-derived immediately. The deleted row's own fact
        goes with it via ``ON DELETE CASCADE``.
        """
        parents: list[int] = []
        if kind == "review_comment":
            rows = await self._execute(
                f"SELECT DISTINCT in_reply_to_id FROM {self.TABLE} "
                "WHERE github_comment_id = %s AND kind = 'review_comment' "
                "AND in_reply_to_id IS NOT NULL",
                (github_comment_id,),
            )
            parents = [int(r["in_reply_to_id"]) for r in rows or [] if r.get("in_reply_to_id")]
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE github_comment_id = %s AND kind = %s",
            (github_comment_id, kind),
        )
        for parent in parents:
            await self._execute(
                f"UPDATE {self.TABLE} SET updated_at = now() "
                "WHERE github_comment_id = %s AND kind = 'review_comment'",
                (parent,),
            )
            await self._rederive(parent)

    async def _rederive(self, github_comment_id: int) -> None:
        """Re-derive facts for every copy of one review comment (best-effort)."""
        if self._facts is None:
            return
        try:
            rows = await self._execute(
                f"SELECT id, pr_id, kind, in_reply_to_id FROM {self.TABLE} "
                "WHERE github_comment_id = %s AND kind = 'review_comment'",
                (github_comment_id,),
            )
        except Exception:  # noqa: BLE001 — facts are derived, never fail the write
            logger.warning(
                "github.comment_facts_rederive_lookup_failed",
                github_comment_id=github_comment_id,
                exc_info=True,
            )
            return
        for row in rows or []:
            await self._facts.safe_derive(dict(row))
