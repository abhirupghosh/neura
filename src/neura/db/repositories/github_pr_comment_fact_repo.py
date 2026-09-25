"""Repository for ``github_pr_comment_facts`` (migration ``076``).

One derived row per ``github_pr_comments`` row: the deterministic class
from :mod:`neura.github.comment_classifier` plus "addressed" evidence from
:mod:`neura.github.comment_facts`. The per-PR rollup is the
``github_pr_comment_rollup`` view.
"""

from __future__ import annotations

from typing import Any

from neura.db.repositories.base import BaseRepository

_TABLE = "github_pr_comment_facts"

_FACT_COLUMNS = (
    "comment_id",
    "pr_id",
    "class",
    "rule_id",
    "rule_version",
    "has_suggestion",
    "is_bot",
    "reviewer_kind",
    "addressed",
    "addressed_evidence",
)


class GitHubPRCommentFactRepository(BaseRepository):
    """Raw-SQL access to comment facts and the context needed to derive them."""

    TABLE = _TABLE

    async def upsert(
        self,
        *,
        comment_id: str,
        pr_id: str,
        comment_class: str,
        rule_id: str,
        rule_version: int,
        has_suggestion: bool,
        is_bot: bool,
        reviewer_kind: str,
        addressed: bool | None,
        addressed_evidence: list[str],
    ) -> dict[str, Any]:
        values = (
            comment_id,
            pr_id,
            comment_class,
            rule_id,
            rule_version,
            has_suggestion,
            is_bot,
            reviewer_kind,
            addressed,
            addressed_evidence,
        )
        placeholders = ", ".join(["%s"] * len(_FACT_COLUMNS))
        updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in _FACT_COLUMNS[1:])
        await self._execute(
            f"INSERT INTO {_TABLE} ({', '.join(_FACT_COLUMNS)}) VALUES ({placeholders}) "
            f"ON CONFLICT (comment_id) DO UPDATE SET {updates}, classified_at = now()",
            values,
        )
        return dict(zip(_FACT_COLUMNS, values, strict=True))

    async def load_context(self, comment_id: str) -> dict[str, Any] | None:
        """The comment, its PR author, thread replies and the PR's commits."""
        rows = await self._execute(
            "SELECT c.*, p.author_login AS pr_author_login, "
            "p.repo_full_name AS pr_repo_full_name, p.pr_number AS pr_number "
            "FROM github_pr_comments c JOIN github_prs p ON p.id = c.pr_id "
            "WHERE c.id = %s",
            (comment_id,),
        )
        if not rows:
            return None
        ctx = dict(rows[0])
        ctx["replies"] = []
        ctx["commits"] = []
        if ctx.get("kind") == "review_comment" and ctx.get("in_reply_to_id") is None:
            ctx["replies"] = await self._execute(
                "SELECT body, author_login, created_at_remote FROM github_pr_comments "
                "WHERE pr_id = %s AND kind = 'review_comment' AND in_reply_to_id = %s "
                "ORDER BY created_at_remote ASC NULLS LAST",
                (ctx["pr_id"], ctx.get("github_comment_id")),
            )
            ctx["commits"] = await self._execute(
                "SELECT sha, committed_at, authored_at FROM github_pr_commits "
                "WHERE repo_full_name = %s AND pr_number = %s",
                (ctx.get("pr_repo_full_name"), ctx.get("pr_number")),
            )
        return ctx

    async def find_roots(self, pr_id: str | None, github_comment_id: int) -> list[dict[str, Any]]:
        """The thread root row(s) a reply points at, within one PR row."""
        if not pr_id:
            return []
        return await self._execute(
            "SELECT id, pr_id, kind, in_reply_to_id FROM github_pr_comments "
            "WHERE pr_id = %s AND kind = 'review_comment' AND github_comment_id = %s",
            (pr_id, github_comment_id),
        )

    async def list_pending(
        self,
        *,
        rule_version: int,
        after_id: str | None,
        limit: int,
        force: bool = False,
    ) -> list[dict[str, Any]]:
        """Comments with no fact, an older ``rule_version``, or a stale fact.

        Stale = the comment row changed (``updated_at`` trigger) after it was
        classified, e.g. the GraphQL pass patched thread resolution, **or**,
        for a review-thread root, any reply in its thread changed after the
        root was classified (``update_thread_replies``, a new reply). Reply
        deletion touches the root row (:meth:`GitHubPRCommentRepository.delete`),
        so it surfaces through the first condition. Keyset
        on ``c.id`` so the backfill resumes where it stopped.
        """
        clauses = []
        args: list[Any] = []
        if not force:
            clauses.append(
                "(f.comment_id IS NULL OR f.rule_version < %s OR c.updated_at > f.classified_at"
                " OR (c.kind = 'review_comment' AND c.in_reply_to_id IS NULL AND EXISTS ("
                "SELECT 1 FROM github_pr_comments r WHERE r.pr_id = c.pr_id"
                " AND r.kind = 'review_comment' AND r.in_reply_to_id = c.github_comment_id"
                " AND r.updated_at > f.classified_at)))"
            )
            args.append(rule_version)
        if after_id is not None:
            clauses.append("c.id > %s")
            args.append(after_id)
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        args.append(limit)
        return await self._execute(
            "SELECT c.id, c.pr_id, c.kind, c.in_reply_to_id FROM github_pr_comments c "
            f"LEFT JOIN {_TABLE} f ON f.comment_id = c.id "
            f"{where}ORDER BY c.id ASC LIMIT %s",
            tuple(args),
        )

    async def get(self, comment_id: str) -> dict[str, Any] | None:
        rows = await self._execute(f"SELECT * FROM {_TABLE} WHERE comment_id = %s", (comment_id,))
        return rows[0] if rows else None
