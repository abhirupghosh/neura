"""Sticky GitHub issue/PR comments that list Neura evidence player URLs.

One comment per ``(repo, github_pr|github_issue, number)``. Hidden HTML
marker lets us recover the comment if the bookkeeping row is lost.
Upload/attach never fail because of GitHub: errors are stored on
``evidence_github_comment.last_error`` and retried by
:func:`process_evidence_github_comment`.
"""

from __future__ import annotations

import contextlib
from contextlib import asynccontextmanager
from typing import Any

import structlog

from neura.agent_workbench.pool import AgentWorkbenchNotConfiguredError, get_pool
from neura.github.app_auth import resolve_github_client_for_repo
from neura.github.client import GitHubAPIError, GitHubClient
from neura.workbench.evidence_repo import EvidenceRepo, evidence_player_url

logger = structlog.get_logger(__name__)

_MARKER_PREFIX = "<!-- neura-evidence:"


def _split_repo(repo: str) -> tuple[str, str]:
    owner, _, name = repo.partition("/")
    return owner, name


def evidence_comment_marker(*, repo: str, target_kind: str, number: int) -> str:
    short = "pr" if target_kind == "github_pr" else "issue"
    return f"{_MARKER_PREFIX}{repo}:{short}:{number} -->"


def companion_url(*, repo: str, pr_number: int, evidence_id: str) -> str:
    from neura.config import get_settings

    settings = get_settings()
    base = (settings.FRONTEND_PUBLIC_URL or settings.FRONTEND_URL or "").strip().rstrip("/")
    if not base:
        base = "https://neura.abhirupghosh.com"
    owner, name = _split_repo(repo)
    return f"{base}/pr/r/{owner}/{name}/{pr_number}#evidence-{evidence_id}"


def render_evidence_comment(
    *,
    repo: str,
    target_kind: str,
    number: int,
    items: list[dict[str, Any]],
) -> str:
    """Render the sticky markdown body for one issue/PR."""
    marker = evidence_comment_marker(repo=repo, target_kind=target_kind, number=number)
    lines = [marker, "### Neura evidence", ""]
    if not items:
        lines.append("_No evidence attached yet._")
        return "\n".join(lines)
    for item in items:
        title = str(item.get("title") or item.get("filename") or "evidence")
        eid = str(item["id"])
        player = evidence_player_url(eid)
        extra = ""
        if target_kind == "github_pr":
            href = companion_url(repo=repo, pr_number=number, evidence_id=eid)
            extra = f" · also on [PR Companion]({href})"
        lines.append(f"- [{title}]({player}){extra}")
    return "\n".join(lines)


async def _load_items(
    repo_obj: EvidenceRepo,
    *,
    repo: str,
    target_kind: str,
    number: int,
) -> list[dict[str, Any]]:
    if target_kind == "github_pr":
        items, _ = await repo_obj.list(repo=repo, pr_number=number, limit=50, offset=0)
    else:
        items, _ = await repo_obj.list(repo=repo, issue_number=number, limit=50, offset=0)
    return [row.model_dump(mode="json") for row in items]


async def refresh_sticky_comment(
    *,
    repo: str,
    target_kind: str,
    number: int,
    client: GitHubClient | None = None,
) -> dict[str, Any]:
    """Create or update the sticky comment. Never raises to the caller."""
    try:
        pool = await get_pool()
    except AgentWorkbenchNotConfiguredError as exc:
        return {"status": "skipped", "reason": str(exc)}

    evidence_repo = EvidenceRepo(pool)
    owner, name = _split_repo(repo)
    if client is None:
        client = await resolve_github_client_for_repo(owner)
    if client is None:
        await _store_comment_error(
            pool,
            repo=repo,
            target_kind=target_kind,
            number=number,
            error="github_app_not_installed",
        )
        return {"status": "skipped", "reason": "github_app_not_installed"}

    posted_id: str | None = None
    posted_url: str | None = None
    try:
        # Hold the lock across load + GitHub write so a slower waiter
        # cannot PATCH a stale snapshot, and so marker search + POST
        # cannot race a second comment after a failed upsert.
        async with _comment_lock(pool, repo=repo, target_kind=target_kind, number=number) as conn:
            items = await _load_items(
                evidence_repo, repo=repo, target_kind=target_kind, number=number
            )
            body = render_evidence_comment(
                repo=repo, target_kind=target_kind, number=number, items=items
            )
            existing = await _get_comment_row(
                pool, repo=repo, target_kind=target_kind, number=number, conn=conn
            )
            comment_id = _parse_comment_id(existing.get("github_comment_id") if existing else None)
            if comment_id is None:
                found, truncated = await _find_comment_by_marker(
                    client,
                    owner=owner,
                    name=name,
                    number=number,
                    marker=evidence_comment_marker(
                        repo=repo, target_kind=target_kind, number=number
                    ),
                )
                if found is not None:
                    comment_id = _parse_comment_id(found.get("id"))
                elif truncated:
                    await _store_comment_error(
                        pool,
                        repo=repo,
                        target_kind=target_kind,
                        number=number,
                        error="marker_search_truncated",
                        conn=conn,
                    )
                    return {"status": "failed", "error": "marker_search_truncated"}
            if comment_id is not None:
                try:
                    updated = await client.update_issue_comment(owner, name, comment_id, body)
                    await _upsert_comment_row(
                        pool,
                        repo=repo,
                        target_kind=target_kind,
                        number=number,
                        github_comment_id=str(updated.get("id") or comment_id),
                        html_url=updated.get("html_url"),
                        last_error=None,
                        conn=conn,
                    )
                    return {"status": "updated", "comment_id": updated.get("id")}
                except GitHubAPIError as exc:
                    if exc.status_code != 404:
                        raise
                    comment_id = None
            created = await client.post_issue_comment(owner, name, number, body)
            created_id = created.get("id")
            if created_id is None or created_id == "":
                raise RuntimeError("github post_issue_comment returned no id")
            posted_id = str(created_id)
            html_url = created.get("html_url")
            posted_url = html_url if isinstance(html_url, str) else None
            await _upsert_comment_row(
                pool,
                repo=repo,
                target_kind=target_kind,
                number=number,
                github_comment_id=posted_id,
                html_url=posted_url,
                last_error=None,
                conn=conn,
            )
            return {"status": "created", "comment_id": created_id}
    except Exception as exc:  # noqa: BLE001 -- fail-open
        logger.warning(
            "evidence.github_comment.failed",
            repo=repo,
            target_kind=target_kind,
            number=number,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        try:
            if posted_id is not None:
                # POST succeeded; keep the GitHub id so the next waiter
                # PATCHes instead of creating a second sticky comment.
                await _upsert_comment_row(
                    pool,
                    repo=repo,
                    target_kind=target_kind,
                    number=number,
                    github_comment_id=posted_id,
                    html_url=posted_url,
                    last_error=str(exc)[:500],
                )
            else:
                await _store_comment_error(
                    pool,
                    repo=repo,
                    target_kind=target_kind,
                    number=number,
                    error=str(exc)[:500],
                )
        except Exception as store_exc:  # noqa: BLE001 -- never raise to caller
            logger.warning(
                "evidence.github_comment.store_error_failed",
                repo=repo,
                target_kind=target_kind,
                number=number,
                error=str(store_exc),
                error_type=type(store_exc).__name__,
            )
        return {"status": "failed", "error": str(exc)}


async def bind_branch_to_pr(*, repo: str, branch: str, pr_number: int) -> dict[str, Any]:
    """Attach ``github_pr`` links for every blob already on ``branch``."""
    try:
        pool = await get_pool()
    except AgentWorkbenchNotConfiguredError as exc:
        return {"status": "skipped", "reason": str(exc), "bound": 0}

    evidence_repo = EvidenceRepo(pool)
    ids = await evidence_repo.list_ids_for_branch(repo=repo, branch=branch)
    for evidence_id in ids:
        await evidence_repo.attach_link(
            evidence_id, kind="github_pr", repo=repo, pr_number=pr_number
        )
    if ids:
        result = await refresh_sticky_comment(repo=repo, target_kind="github_pr", number=pr_number)
        if result.get("status") == "failed":
            await _enqueue_comment_retry(repo=repo, target_kind="github_pr", number=pr_number)
    return {"status": "ok", "bound": len(ids)}


async def process_pr_opened_evidence_bind(event: Any) -> dict[str, Any]:
    """Webhook hook: ``pull_request`` opened/synchronize → bind branch evidence."""
    source = getattr(event, "source", None)
    event_type = getattr(event, "event_type", None)
    if source is not None and source != "github":
        return {"status": "skipped", "reason": "source"}
    if event_type is not None and event_type != "pull_request":
        return {"status": "skipped", "reason": "event_type"}
    payload = event.payload if hasattr(event, "payload") else event
    raw = payload.get("raw_event") if isinstance(payload, dict) else None
    if not isinstance(raw, dict):
        raw = payload if isinstance(payload, dict) else {}
    action = str(raw.get("action") or getattr(event, "action", "") or "")
    if action not in {"opened", "reopened", "synchronize", "ready_for_review"}:
        return {"status": "skipped", "reason": "action"}
    pull = raw.get("pull_request")
    if not isinstance(pull, dict):
        return {"status": "skipped", "reason": "no_pr"}
    number = pull.get("number")
    head = pull.get("head") if isinstance(pull.get("head"), dict) else {}
    branch = str(head.get("ref") or "")
    repo_obj = raw.get("repository") if isinstance(raw.get("repository"), dict) else {}
    repo = str(repo_obj.get("full_name") or "")
    if not repo or not branch or not isinstance(number, int):
        return {"status": "skipped", "reason": "incomplete"}
    return await bind_branch_to_pr(repo=repo, branch=branch, pr_number=number)


async def process_evidence_github_comment(
    ctx: dict[str, Any],
    *,
    repo: str,
    target_kind: str,
    number: int,
) -> dict[str, Any]:
    """arq retry job for a failed sticky-comment refresh.

    Persist ``last_error`` via :func:`refresh_sticky_comment` (fail-open
    for MCP/webhook callers) then raise so arq retries transient GitHub
    failures. Permanent skips (no GitHub App, workbench unconfigured)
    return without raising.
    """
    del ctx
    result = await refresh_sticky_comment(repo=repo, target_kind=target_kind, number=number)
    if result.get("status") == "failed":
        raise RuntimeError(str(result.get("error") or "github comment refresh failed"))
    return result


async def sweep_failed_github_comments(ctx: dict[str, Any]) -> dict[str, Any]:
    """Re-enqueue sticky-comment rows that only have ``last_error`` set.

    Attach fail-opens Redis outages into ``last_error`` and still returns
    success, so a brief queue blip would otherwise omit the GitHub
    comment until another attach happens. Cron retries those rows.
    """
    del ctx
    try:
        pool = await get_pool()
    except AgentWorkbenchNotConfiguredError as exc:
        return {"status": "skipped", "reason": str(exc), "enqueued": 0}

    sql = """
        SELECT repo, target_kind, pr_number, issue_number
          FROM agent_workbench.evidence_github_comment
         WHERE last_error IS NOT NULL
         ORDER BY last_synced_at NULLS FIRST, created_at ASC
         LIMIT 50
    """
    try:
        async with pool.acquire() as conn:
            rows = await conn.fetch(sql)
    except Exception as exc:  # noqa: BLE001 -- cron must not crash the worker
        logger.warning(
            "evidence.github_comment.sweep_failed",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return {"status": "failed", "error": str(exc), "enqueued": 0}

    enqueued = 0
    for row in rows:
        target_kind = str(row["target_kind"])
        number = row["pr_number"] if target_kind == "github_pr" else row["issue_number"]
        if not isinstance(number, int):
            continue
        await _enqueue_comment_retry(
            repo=str(row["repo"]),
            target_kind=target_kind,
            number=number,
        )
        enqueued += 1
    return {"status": "ok", "seen": len(rows), "enqueued": enqueued}


async def _get_comment_row(
    pool: Any,
    *,
    repo: str,
    target_kind: str,
    number: int,
    conn: Any | None = None,
) -> dict[str, Any] | None:
    if target_kind == "github_pr":
        sql = """
            SELECT * FROM agent_workbench.evidence_github_comment
             WHERE repo = $1 AND target_kind = 'github_pr' AND pr_number = $2
        """
        args = (repo, number)
    else:
        sql = """
            SELECT * FROM agent_workbench.evidence_github_comment
             WHERE repo = $1 AND target_kind = 'github_issue' AND issue_number = $2
        """
        args = (repo, number)
    row = await _run_on_conn(pool, conn, "fetchrow", sql, *args)
    return dict(row) if row is not None else None


async def _upsert_comment_row(
    pool: Any,
    *,
    repo: str,
    target_kind: str,
    number: int,
    github_comment_id: str | None,
    html_url: str | None,
    last_error: str | None,
    conn: Any | None = None,
) -> None:
    if target_kind == "github_pr":
        sql = """
            INSERT INTO agent_workbench.evidence_github_comment (
                repo, target_kind, pr_number, github_comment_id, html_url,
                last_error, last_synced_at
            ) VALUES ($1, 'github_pr', $2, $3, $4, $5, now())
            ON CONFLICT (repo, pr_number) WHERE target_kind = 'github_pr'
            DO UPDATE SET
                github_comment_id = COALESCE(
                    EXCLUDED.github_comment_id,
                    agent_workbench.evidence_github_comment.github_comment_id
                ),
                html_url = COALESCE(
                    EXCLUDED.html_url,
                    agent_workbench.evidence_github_comment.html_url
                ),
                last_error = EXCLUDED.last_error,
                last_synced_at = now()
        """
    else:
        sql = """
            INSERT INTO agent_workbench.evidence_github_comment (
                repo, target_kind, issue_number, github_comment_id, html_url,
                last_error, last_synced_at
            ) VALUES ($1, 'github_issue', $2, $3, $4, $5, now())
            ON CONFLICT (repo, issue_number) WHERE target_kind = 'github_issue'
            DO UPDATE SET
                github_comment_id = COALESCE(
                    EXCLUDED.github_comment_id,
                    agent_workbench.evidence_github_comment.github_comment_id
                ),
                html_url = COALESCE(
                    EXCLUDED.html_url,
                    agent_workbench.evidence_github_comment.html_url
                ),
                last_error = EXCLUDED.last_error,
                last_synced_at = now()
        """
    await _run_on_conn(
        pool, conn, "execute", sql, repo, number, github_comment_id, html_url, last_error
    )


def _parse_comment_id(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


async def _find_comment_by_marker(
    client: GitHubClient,
    *,
    owner: str,
    name: str,
    number: int,
    marker: str,
) -> tuple[dict[str, Any] | None, bool]:
    """Recover the sticky comment from the hidden HTML marker.

    Returns ``(comment, truncated)``. When GitHub still has more pages
    than the paginator cap and the marker was not found, ``truncated``
    is True so the caller must not POST a duplicate comment.
    """
    page = await client.get_issue_comments(owner, name, number, page_cap=100)
    items = getattr(page, "items", page)
    has_more = bool(getattr(page, "has_more", False))
    if not isinstance(items, list):
        return None, has_more
    for comment in items:
        if not isinstance(comment, dict):
            continue
        if marker in str(comment.get("body") or ""):
            return comment, False
    return None, has_more


async def _enqueue_comment_retry(*, repo: str, target_kind: str, number: int) -> None:
    """Queue a retry; never fail the caller if Redis is down."""
    try:
        from neura.queue.manager import QueueManager

        job_id = await QueueManager().enqueue_job(
            "process_evidence_github_comment",
            repo=repo,
            target_kind=target_kind,
            number=number,
        )
        if job_id is None:
            raise RuntimeError("enqueue_not_accepted")
    except Exception as exc:  # noqa: BLE001 -- fail-open
        logger.warning(
            "evidence.github_comment.enqueue_retry_failed",
            repo=repo,
            target_kind=target_kind,
            number=number,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        try:
            pool = await get_pool()
            await _store_comment_error(
                pool,
                repo=repo,
                target_kind=target_kind,
                number=number,
                error=f"enqueue_failed: {exc}"[:500],
            )
        except Exception as store_exc:  # noqa: BLE001 -- already fail-open
            logger.warning(
                "evidence.github_comment.enqueue_error_store_failed",
                repo=repo,
                error=str(store_exc),
                error_type=type(store_exc).__name__,
            )


async def _store_comment_error(
    pool: Any,
    *,
    repo: str,
    target_kind: str,
    number: int,
    error: str,
    conn: Any | None = None,
) -> None:
    """Write ``last_error`` without clobbering a concurrently stored comment id."""
    if target_kind == "github_pr":
        sql = """
            UPDATE agent_workbench.evidence_github_comment
               SET last_error = $3, last_synced_at = now()
             WHERE repo = $1 AND target_kind = 'github_pr' AND pr_number = $2
        """
    else:
        sql = """
            UPDATE agent_workbench.evidence_github_comment
               SET last_error = $3, last_synced_at = now()
             WHERE repo = $1 AND target_kind = 'github_issue' AND issue_number = $2
        """
    result = await _run_on_conn(pool, conn, "execute", sql, repo, number, error)
    if str(result).endswith("0"):
        await _upsert_comment_row(
            pool,
            repo=repo,
            target_kind=target_kind,
            number=number,
            github_comment_id=None,
            html_url=None,
            last_error=error,
            conn=conn,
        )


async def _run_on_conn(
    pool: Any,
    conn: Any | None,
    method: str,
    sql: str,
    *args: Any,
) -> Any:
    if conn is not None:
        return await getattr(conn, method)(sql, *args)
    async with pool.acquire() as acquired:
        return await getattr(acquired, method)(sql, *args)


@asynccontextmanager
async def _comment_lock(
    pool: Any,
    *,
    repo: str,
    target_kind: str,
    number: int,
):
    """Serialize sticky-comment refresh. No-ops when ``pool`` is a test stub.

    Uses two ``hashtext`` int4 keys (``pg_advisory_lock(int, int)``).
    ``hashtextextended`` returns bigint and cannot be passed to the
    two-argument lock. Load + GitHub write stay under this lock so a
    slower waiter cannot PATCH a stale body or POST a second comment.
    If unlock fails the connection is closed so a session lock cannot
    leak back into the pool.
    """
    acquire = getattr(pool, "acquire", None)
    if not callable(acquire):
        yield None
        return
    kind_key = f"{target_kind}:{number}"
    conn = await pool.acquire()
    locked = False
    try:
        await conn.execute(
            "SELECT pg_advisory_lock(hashtext($1), hashtext($2))",
            repo,
            kind_key,
        )
        locked = True
        yield conn
    finally:
        if locked:
            try:
                await conn.execute(
                    "SELECT pg_advisory_unlock(hashtext($1), hashtext($2))",
                    repo,
                    kind_key,
                )
            except Exception:
                logger.warning(
                    "evidence.github_comment.unlock_failed",
                    repo=repo,
                    target_kind=target_kind,
                    number=number,
                    exc_info=True,
                )
                with contextlib.suppress(Exception):
                    await conn.close()
                return
        with contextlib.suppress(Exception):
            await pool.release(conn)


__all__ = [
    "bind_branch_to_pr",
    "companion_url",
    "evidence_comment_marker",
    "process_evidence_github_comment",
    "process_pr_opened_evidence_bind",
    "refresh_sticky_comment",
    "render_evidence_comment",
    "sweep_failed_github_comments",
]
