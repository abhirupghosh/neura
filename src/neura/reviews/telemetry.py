"""Review quality guardrails and telemetry queries.

Day-1 stop-the-line guardrail: **PRs merged with an open blocking P0/P1 finding**.
Under the P0+P1-only inline review contract, every P0/P1 finding across all seven defect
categories is ``blocking=True`` and posted inline; any increase in PRs merged while a
blocking P0/P1 remains unresolved (``open`` or ``disputed``) is an immediate rollback signal.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

UNRESOLVED_BLOCKING_STATUSES: tuple[str, ...] = ("open", "disputed")
BLOCKING_SEVERITIES: tuple[str, ...] = ("P0", "P1")


@dataclass(frozen=True)
class MergedBlockingPR:
    repo: str
    pr_number: int
    title: str | None
    author_login: str | None
    merged_at: datetime | str | None
    url: str | None
    open_blocking_count: int
    open_p0_count: int
    open_p1_count: int
    fingerprints: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo": self.repo,
            "pr_number": self.pr_number,
            "title": self.title,
            "author_login": self.author_login,
            "merged_at": self.merged_at.isoformat()
            if isinstance(self.merged_at, datetime)
            else self.merged_at,
            "url": self.url,
            "open_blocking_count": self.open_blocking_count,
            "open_p0_count": self.open_p0_count,
            "open_p1_count": self.open_p1_count,
            "fingerprints": list(self.fingerprints),
        }


@dataclass(frozen=True)
class MergedBlockingGuardrail:
    """Metric snapshot for PRs merged with an open blocking P0/P1 finding."""

    prs_merged_with_open_blocking: int
    open_blocking_p0: int
    open_blocking_p1: int
    total_merged_reviewed: int | None
    prs: tuple[MergedBlockingPR, ...]

    @property
    def breached(self) -> bool:
        return self.prs_merged_with_open_blocking > 0

    @property
    def rate(self) -> float | None:
        if self.total_merged_reviewed is None:
            return None
        if self.total_merged_reviewed == 0:
            return 0.0
        return self.prs_merged_with_open_blocking / self.total_merged_reviewed

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric": "prs_merged_with_open_blocking_p0_p1",
            "prs_merged_with_open_blocking": self.prs_merged_with_open_blocking,
            "open_blocking_p0": self.open_blocking_p0,
            "open_blocking_p1": self.open_blocking_p1,
            "total_merged_reviewed": self.total_merged_reviewed,
            "rate": self.rate,
            "breached": self.breached,
            "prs": [p.to_dict() for p in self.prs],
        }


def _merged_prs_cte(
    *,
    repo: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> tuple[str, list[Any]]:
    args: list[Any] = []
    where = ["(g.merged_at_remote IS NOT NULL OR g.state = 'merged')"]
    if repo is not None:
        where.append("lower(g.repo_full_name) = %s")
        args.append(repo.lower())
    if since is not None:
        where.append("g.merged_at_remote >= %s")
        args.append(since)
    if until is not None:
        where.append("g.merged_at_remote < %s")
        args.append(until)
    cte = (
        "SELECT DISTINCT ON (lower(g.repo_full_name), g.pr_number) "
        "lower(g.repo_full_name) AS repo, g.pr_number, g.title, g.author_login, "
        "g.merged_at_remote, g.url "
        f"FROM github_prs g WHERE {' AND '.join(where)} "
        "ORDER BY lower(g.repo_full_name), g.pr_number, "
        "g.updated_at_remote DESC NULLS LAST, g.id DESC"
    )
    return cte, args


def merged_with_open_blocking_query(
    tenant_id: str,
    *,
    repo: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 100,
) -> tuple[str, list[Any]]:
    """SQL (``%s`` placeholders) and args listing merged PRs with open blocking P0/P1 findings."""
    if limit < 1:
        raise ValueError("limit must be >= 1")
    merged_cte, args = _merged_prs_cte(repo=repo, since=since, until=until)
    unresolved = ", ".join(f"'{s}'" for s in UNRESOLVED_BLOCKING_STATUSES)
    severities = ", ".join(f"'{s}'" for s in BLOCKING_SEVERITIES)
    finding_where = [
        "f.tenant_id = %s",
        "f.blocking IS TRUE",
        f"f.severity IN ({severities})",
        f"f.status IN ({unresolved})",
    ]
    args.append(tenant_id)
    if repo is not None:
        finding_where.append("f.repo = %s")
        args.append(repo.lower())
    args.append(limit)
    sql = (
        f"WITH merged_prs AS ({merged_cte}), "
        "open_blocking AS ("
        "SELECT f.repo, f.pr_number, "
        "COUNT(*) AS open_blocking_count, "
        "COUNT(*) FILTER (WHERE f.severity = 'P0') AS open_p0_count, "
        "COUNT(*) FILTER (WHERE f.severity = 'P1') AS open_p1_count, "
        "ARRAY_AGG(f.fingerprint ORDER BY f.severity, f.fingerprint) AS fingerprints "
        f"FROM review_findings f WHERE {' AND '.join(finding_where)} "
        "GROUP BY f.repo, f.pr_number"
        ") "
        "SELECT m.repo, m.pr_number, m.title, m.author_login, m.merged_at_remote, m.url, "
        "b.open_blocking_count, b.open_p0_count, b.open_p1_count, b.fingerprints, "
        "COUNT(*) OVER () AS total_breaching, "
        "SUM(b.open_p0_count) OVER () AS total_p0, "
        "SUM(b.open_p1_count) OVER () AS total_p1 "
        "FROM merged_prs m "
        "JOIN open_blocking b ON b.repo = m.repo AND b.pr_number = m.pr_number "
        "ORDER BY m.merged_at_remote DESC NULLS LAST, m.repo, m.pr_number DESC LIMIT %s"
    )
    return sql, args


def merged_reviewed_prs_count_query(
    tenant_id: str,
    *,
    repo: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> tuple[str, list[Any]]:
    """SQL (``%s`` placeholders) and args counting merged PRs with a completed/degraded review."""
    merged_cte, args = _merged_prs_cte(repo=repo, since=since, until=until)
    run_where = ["r.tenant_id = %s", "r.status IN ('completed', 'degraded')"]
    args.append(tenant_id)
    if repo is not None:
        run_where.append("r.repo = %s")
        args.append(repo.lower())
    sql = (
        f"WITH merged_prs AS ({merged_cte}), "
        "reviewed AS ("
        f"SELECT DISTINCT r.repo, r.pr_number FROM review_runs r WHERE {' AND '.join(run_where)}"
        ") "
        "SELECT COUNT(*) AS total_merged_reviewed "
        "FROM merged_prs m JOIN reviewed r ON r.repo = m.repo AND r.pr_number = m.pr_number"
    )
    return sql, args


def summarize_merged_with_open_blocking(
    rows: Sequence[Mapping[str, Any]],
    *,
    total_merged_reviewed: int | None = None,
) -> MergedBlockingGuardrail:
    """Build a :class:`MergedBlockingGuardrail` snapshot from SQL query rows."""
    prs = tuple(
        MergedBlockingPR(
            repo=str(r["repo"]),
            pr_number=int(r["pr_number"]),
            title=r.get("title"),
            author_login=r.get("author_login"),
            merged_at=r.get("merged_at_remote"),
            url=r.get("url"),
            open_blocking_count=int(r.get("open_blocking_count") or 0),
            open_p0_count=int(r.get("open_p0_count") or 0),
            open_p1_count=int(r.get("open_p1_count") or 0),
            fingerprints=tuple(str(fp) for fp in (r.get("fingerprints") or ())),
        )
        for r in rows
    )
    if rows and rows[0].get("total_breaching") is not None:
        total_breaching = int(rows[0]["total_breaching"])
    else:
        total_breaching = len(prs)
    if rows and rows[0].get("total_p0") is not None:
        total_p0 = int(rows[0]["total_p0"])
    else:
        total_p0 = sum(p.open_p0_count for p in prs)
    if rows and rows[0].get("total_p1") is not None:
        total_p1 = int(rows[0]["total_p1"])
    else:
        total_p1 = sum(p.open_p1_count for p in prs)
    return MergedBlockingGuardrail(
        prs_merged_with_open_blocking=total_breaching,
        open_blocking_p0=total_p0,
        open_blocking_p1=total_p1,
        total_merged_reviewed=total_merged_reviewed,
        prs=prs,
    )


__all__ = [
    "BLOCKING_SEVERITIES",
    "UNRESOLVED_BLOCKING_STATUSES",
    "MergedBlockingGuardrail",
    "MergedBlockingPR",
    "merged_reviewed_prs_count_query",
    "merged_with_open_blocking_query",
    "summarize_merged_with_open_blocking",
]
