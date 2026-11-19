"""Storage for the review MCP (migration ``098_review_mcp``) and the few reads it adds.

Reads of runs, findings, replies and the inbox go through
:class:`neura.db.repositories.review_repo.ReviewRepository`, as the panel does. This module holds
only what the MCP adds: the audit log, agent feedback, the GitHub identity a Neura user linked,
what Neura knows of that login's access to a repository, and a finding search across PRs.

Every statement on a tenant table runs inside :func:`neura.db.tenant_context.tenant_scope`
(forced row-level security).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from neura.db.connection import PoolNotConnectedError
from neura.db.repositories.base import BaseRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID, tenant_scope

TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
FINDING_STATUSES: tuple[str, ...] = (
    "open",
    "fixed",
    "dismissed",
    "disputed",
    "defended",
    "withdrawn",
    "deferred",
    "resolved_unchanged",
    "stale",
    "superseded",
)
SEVERITIES: tuple[str, ...] = ("P0", "P1", "P2", "P3")


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def glob_to_like(pattern: str) -> str:
    """A path glob as a SQL ``LIKE`` pattern (``ESCAPE '\\'``).

    ``*`` and ``**`` match any run of characters (slashes included), ``?`` one character;
    everything else is literal.
    """
    out: list[str] = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            while i + 1 < len(pattern) and pattern[i + 1] == "*":
                i += 1
            out.append("%")
        elif ch == "?":
            out.append("_")
        else:
            out.append(_like_escape(ch))
        i += 1
    return "".join(out)


@dataclass(frozen=True)
class FindingSearch:
    """Filters for :meth:`ReviewMcpStore.search_findings`; empty means no filter."""

    query: str | None = None
    repo: str | None = None
    statuses: tuple[str, ...] = ()
    severities: tuple[str, ...] = ()
    taxonomy_class: str | None = None
    path_glob: str | None = None
    author: str | None = None
    since: datetime | None = None
    until: datetime | None = None
    limit: int = 25
    offset: int = 0

    def __post_init__(self) -> None:
        bad = [s for s in self.statuses if s not in FINDING_STATUSES]
        bad += [s for s in self.severities if s not in SEVERITIES]
        if bad:
            raise ValueError(f"unknown filter values: {bad}")
        if self.limit < 1 or self.offset < 0:
            raise ValueError("limit must be >= 1 and offset >= 0")


def search_findings_query(tenant_id: str, f: FindingSearch) -> tuple[str, list[Any]]:
    """SQL (``$N`` placeholders) and args for one page of :meth:`search_findings`.

    Newest first by first sighting. ``author`` matches the PR author (``github_prs`` cache)
    case-insensitively as a substring, like the inbox's author filter.
    """
    args: list[Any] = [tenant_id]
    where = ["f.tenant_id = $1"]

    def arg(value: Any) -> str:
        args.append(value)
        return f"${len(args)}"

    if f.repo:
        where.append(f"f.repo = {arg(f.repo.lower())}")
    if f.statuses:
        where.append(f"f.status = ANY({arg(list(f.statuses))}::text[])")
    if f.severities:
        where.append(f"f.severity = ANY({arg(list(f.severities))}::text[])")
    if f.taxonomy_class:
        where.append(f"f.taxonomy_class = {arg(f.taxonomy_class)}")
    if f.path_glob:
        where.append(f"f.path LIKE {arg(glob_to_like(f.path_glob))} ESCAPE '\\'")
    if f.query:
        p = arg(f"%{_like_escape(f.query)}%")
        where.append(f"(f.title ILIKE {p} ESCAPE '\\' OR f.body ILIKE {p} ESCAPE '\\')")
    if f.author:
        where.append(f"gh.author_login ILIKE {arg(f'%{_like_escape(f.author)}%')} ESCAPE '\\'")
    if f.since is not None:
        where.append(f"f.created_at >= {arg(f.since)}")
    if f.until is not None:
        where.append(f"f.created_at < {arg(f.until)}")
    limit = arg(f.limit)
    offset = arg(f.offset)
    sql = (
        "SELECT f.id, f.repo, f.pr_number, f.fingerprint, f.severity, f.category, f.title, "
        "f.path, f.start_line, f.end_line, f.status, f.blocking, f.taxonomy_class, "
        "f.created_at AS first_seen_at, f.last_seen_head_sha, f.updated_at, "
        "gh.author_login, gh.title AS pr_title "
        "FROM review_findings f "
        "LEFT JOIN LATERAL (SELECT g.author_login, g.title FROM github_prs g "
        "WHERE lower(g.repo_full_name) = f.repo AND g.pr_number = f.pr_number "
        "ORDER BY g.updated_at_remote DESC NULLS LAST, g.id DESC LIMIT 1) gh ON TRUE "
        f"WHERE {' AND '.join(where)} "
        f"ORDER BY f.created_at DESC, f.id DESC LIMIT {limit} OFFSET {offset}"
    )
    return sql, args


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


class ReviewMcpStore(BaseRepository):
    """Audit, feedback, identity and access reads for ``/mcp/reviews``."""

    def __init__(self, db: Any) -> None:
        super().__init__(db)

    @asynccontextmanager
    async def _scoped(self, tenant_id: str) -> AsyncIterator[Any]:
        if self._db.pool is None:
            raise PoolNotConnectedError
        async with (
            self._db.pool.acquire() as conn,
            conn.transaction(),
            tenant_scope(conn, tenant_id),
        ):
            yield conn

    # ------------------------------------------------------------------ identity

    async def github_login(self, user_id: str) -> str | None:
        """The GitHub login the user linked and confirmed in ``/settings/identities``."""
        if self._db.pool is None:
            raise PoolNotConnectedError
        async with self._db.pool.acquire() as conn:
            login = await conn.fetchval(
                "SELECT external_id FROM user_identity_links WHERE user_id = $1 "
                "AND provider = 'github' AND verified_at IS NOT NULL",
                user_id,
            )
        if not login:
            return None
        return str(login).strip() or None

    async def login_association(
        self, repo: str, login: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> str | None:
        """The newest ``author_association`` GitHub reported for this login on this repository.

        Taken from comments the review webhooks stored (``review_inbox``). None when the login
        never commented where Neura saw it.
        """
        async with self._scoped(tenant_id) as conn:
            value = await conn.fetchval(
                "SELECT actor_association FROM review_inbox WHERE repo = $1 "
                "AND lower(actor_login) = lower($2) AND actor_association IS NOT NULL "
                "ORDER BY created_at DESC LIMIT 1",
                repo.lower(),
                login,
            )
        return str(value) if value else None

    # ------------------------------------------------------------------- reads

    async def get_finding(
        self, repo: str, pr_number: int, fingerprint: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "SELECT * FROM review_findings WHERE tenant_id = $1 AND repo = $2 "
                "AND pr_number = $3 AND fingerprint = $4",
                tenant_id,
                repo.lower(),
                pr_number,
                fingerprint,
            )
        if row is None:
            return None
        out = dict(row)
        for key in ("id", "first_run_id", "last_run_id"):
            if out.get(key) is not None:
                out[key] = str(out[key])
        return out

    async def search_findings(
        self, search: FindingSearch, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> list[dict[str, Any]]:
        sql, args = search_findings_query(tenant_id, search)
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(sql, *args)
        out = []
        for r in rows:
            d = dict(r)
            d["id"] = str(d["id"])
            out.append(d)
        return out

    # ------------------------------------------------------------------ writes

    async def append_finding_event(
        self,
        finding_id: str,
        event: str,
        payload: dict[str, Any],
        *,
        actor: str | None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> None:
        """Append one ``review_finding_events`` row under the finding's row lock."""
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                "SELECT 1 FROM review_findings WHERE id = $1::uuid FOR UPDATE", finding_id
            )
            await conn.execute(
                "INSERT INTO review_finding_events "
                "(tenant_id, finding_id, run_id, seq, event, payload, actor) "
                "SELECT $1, $2::uuid, NULL, COALESCE(MAX(seq) + 1, 0), $3, $4::jsonb, $5 "
                "FROM review_finding_events WHERE finding_id = $2::uuid",
                tenant_id,
                finding_id,
                event,
                json.dumps(_jsonable(payload)),
                actor,
            )

    async def record_audit(
        self,
        *,
        user_id: str,
        token_id: str | None,
        tool: str,
        repo: str | None,
        pr_number: int | None,
        arguments: dict[str, Any],
        result: dict[str, Any],
        outcome: str,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> None:
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                "INSERT INTO review_mcp_audit_log (tenant_id, user_id, token_id, tool, repo, "
                "pr_number, arguments, result, outcome) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8::jsonb, $9)",
                tenant_id,
                user_id,
                token_id,
                tool,
                repo.lower() if repo else None,
                pr_number,
                json.dumps(_jsonable(arguments)),
                json.dumps(_jsonable(result)),
                outcome,
            )

    async def count_audit(
        self,
        *,
        tool: str,
        repo: str,
        pr_number: int,
        since: datetime,
        result_flag: str,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> int:
        """Accepted calls of ``tool`` on one PR since ``since`` whose ``result.<flag>`` is true."""
        async with self._scoped(tenant_id) as conn:
            n = await conn.fetchval(
                "SELECT COUNT(*) FROM review_mcp_audit_log WHERE tenant_id = $1 AND tool = $2 "
                "AND repo = $3 AND pr_number = $4 AND created_at >= $5 "
                "AND outcome = 'accepted' AND (result #>> $6::text[]) = 'true'",
                tenant_id,
                tool,
                repo.lower(),
                pr_number,
                since,
                result_flag.split("."),
            )
        return int(n or 0)

    async def insert_feedback(
        self, row: dict[str, Any], *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any]:
        cols = [c for c in FEEDBACK_COLUMNS if c in row]
        values = [row[c] for c in cols]
        placeholders = ", ".join(
            f"${i + 2}::uuid" if c == "finding_id" else f"${i + 2}" for i, c in enumerate(cols)
        )
        async with self._scoped(tenant_id) as conn:
            created = await conn.fetchrow(
                f"INSERT INTO review_mcp_feedback (tenant_id, {', '.join(cols)}) "
                f"VALUES ($1, {placeholders}) RETURNING id, created_at",
                tenant_id,
                *values,
            )
        return {"id": str(created["id"]), "created_at": created["created_at"]}

    async def record_rating(
        self,
        feedback: dict[str, Any],
        event: Callable[[str | None, str], dict[str, Any]],
        *,
        actor: str | None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """One user's rating of one finding, atomically: under the finding's row lock, compare
        with their standing rating, then insert the feedback row and the ``reaction`` event.

        ``event(previous, feedback_id)`` builds the event payload. Returns None (nothing
        written) when the standing rating already equals ``feedback["rating"]``, else the
        feedback id, created_at and the replaced rating.
        """
        finding_id = str(feedback["finding_id"])
        cols = [c for c in FEEDBACK_COLUMNS if c in feedback]
        placeholders = ", ".join(
            f"${i + 2}::uuid" if c == "finding_id" else f"${i + 2}" for i, c in enumerate(cols)
        )
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                "SELECT 1 FROM review_findings WHERE id = $1::uuid FOR UPDATE", finding_id
            )
            previous = await conn.fetchval(
                "SELECT rating FROM review_mcp_feedback WHERE tenant_id = $1 "
                "AND kind = 'finding_rating' AND user_id = $2 AND finding_id = $3::uuid "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                tenant_id,
                feedback["user_id"],
                finding_id,
            )
            previous = str(previous) if previous else None
            if previous == feedback.get("rating"):
                return None
            created = await conn.fetchrow(
                f"INSERT INTO review_mcp_feedback (tenant_id, {', '.join(cols)}) "
                f"VALUES ($1, {placeholders}) RETURNING id, created_at",
                tenant_id,
                *[feedback[c] for c in cols],
            )
            feedback_id = str(created["id"])
            await conn.execute(
                "INSERT INTO review_finding_events "
                "(tenant_id, finding_id, run_id, seq, event, payload, actor) "
                "SELECT $1, $2::uuid, NULL, COALESCE(MAX(seq) + 1, 0), 'reaction', $3::jsonb, $4 "
                "FROM review_finding_events WHERE finding_id = $2::uuid",
                tenant_id,
                finding_id,
                json.dumps(_jsonable(event(previous, feedback_id))),
                actor,
            )
        return {"id": feedback_id, "created_at": created["created_at"], "previous": previous}

    async def list_feedback(
        self,
        *,
        kind: str | None = None,
        limit: int = 50,
        offset: int = 0,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> tuple[list[dict[str, Any]], int]:
        """Newest first, with the filtered total."""
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(
                "SELECT f.*, u.email AS user_email, COUNT(*) OVER () AS total_count "
                "FROM review_mcp_feedback f LEFT JOIN users u ON u.id = f.user_id "
                "WHERE f.tenant_id = $1 AND ($2::text IS NULL OR f.kind = $2) "
                "ORDER BY f.created_at DESC, f.id DESC LIMIT $3 OFFSET $4",
                tenant_id,
                kind,
                limit,
                offset,
            )
        out = []
        for r in rows:
            d = dict(r)
            d["id"] = str(d["id"])
            if d.get("finding_id") is not None:
                d["finding_id"] = str(d["finding_id"])
            out.append(d)
        total = int(out[0].pop("total_count")) if out else 0
        for d in out:
            d.pop("total_count", None)
        return out, total


FEEDBACK_COLUMNS: Sequence[str] = (
    "kind",
    "user_id",
    "token_id",
    "agent",
    "tool_name",
    "tried",
    "problem",
    "severity",
    "repo",
    "pr_number",
    "run_id",
    "finding_id",
    "fingerprint",
    "rating",
    "reason",
    "reaction",
    "signal",
    "polarity",
    "weight",
)
