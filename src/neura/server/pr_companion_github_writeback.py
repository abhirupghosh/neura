"""GitHub write-back for Phase 2a PR Companion."""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass
from typing import Any

import structlog

from neura.db.sql_dialect import upsert_sql
from neura.github.client import GitHubAPIError
from neura.ingest.models import IngestEventRecord

logger = structlog.get_logger(__name__)

_NAMESPACE = uuid.UUID("39eb9b60-4184-4ad8-b4b5-97c5e67e15c7")
_MARKER_EDGE_TYPE = "PR_COMPANION_GITHUB_COMMENT_WRITEBACK"
_MARKER_SOURCE = "github"


@dataclass(frozen=True)
class GitHubWritebackResult:
    """Outcome summary for a PR Companion GitHub write-back attempt."""

    attempted: int = 0
    posted: int = 0
    skipped: int = 0
    failed: int = 0


async def process_pr_companion_github_writeback(
    ctx: Any,
    event: IngestEventRecord,
) -> GitHubWritebackResult:
    """Post one-time PR Companion comments to GitHub PRs."""
    if event.source != "github" or event.event_type != "pull_request":
        return GitHubWritebackResult()

    raw_event = event.payload.get("raw_event")
    if not isinstance(raw_event, dict):
        return GitHubWritebackResult()

    pull_request = raw_event.get("pull_request")
    if not isinstance(pull_request, dict):
        return GitHubWritebackResult()

    number = _github_pr_number(pull_request)
    if number is None:
        return GitHubWritebackResult()

    repo_full_name = _github_repo_full_name(raw_event, pull_request)
    owner, repo = _split_repo_full_name(repo_full_name)
    if not owner or not repo:
        logger.warning("pr_companion.github_writeback_skipped", reason="repo_unavailable")
        return GitHubWritebackResult(skipped=1)

    companion_url = companion_link(raw_event, number=number)
    if not companion_url:
        logger.warning("pr_companion.github_writeback_skipped", reason="companion_url_unavailable")
        return GitHubWritebackResult(skipped=1)

    db_pool = getattr(ctx, "db_pool", None)
    if db_pool is None:
        logger.warning("pr_companion.github_writeback_skipped", reason="db_pool_unavailable")
        return GitHubWritebackResult(skipped=1)

    pr_source_id = _github_pr_source_key(repo_full_name, number)
    pr_entity = await _find_pr_entity(db_pool, tenant_id=event.tenant_id, source_id=pr_source_id)
    if pr_entity is None:
        logger.warning(
            "pr_companion.github_writeback_skipped",
            reason="pr_entity_missing",
            pr_source_id=pr_source_id,
        )
        return GitHubWritebackResult(skipped=1)

    github = await _github_client_for_owner(owner)
    if github is None:
        logger.warning(
            "pr_companion.github_writeback_skipped",
            reason="github_client_unavailable",
            owner=owner,
        )
        return GitHubWritebackResult(skipped=1)

    marker_source_id = _marker_source_id(pr_source_id)
    body = build_github_companion_comment_body(companion_url)
    claim_nonce = secrets.token_hex(12)
    claimed = await _claim_writeback_marker(
        db_pool,
        tenant_id=event.tenant_id,
        pr_entity_id=str(pr_entity["id"]),
        marker_source_id=marker_source_id,
        claim_nonce=claim_nonce,
        body=body,
        companion_url=companion_url,
        event=event,
    )
    if not claimed:
        await _close_github_client(github)
        return GitHubWritebackResult(attempted=1, skipped=1)

    try:
        comment = await github.post_issue_comment(owner, repo, number, body)
    except GitHubAPIError:
        await _mark_writeback_failed(
            db_pool,
            tenant_id=event.tenant_id,
            marker_source_id=marker_source_id,
        )
        logger.warning(
            "pr_companion.github_writeback_failed",
            repo=repo_full_name,
            pr_number=number,
            marker_source_id=marker_source_id,
            exc_info=True,
        )
        return GitHubWritebackResult(attempted=1, failed=1)
    except Exception:
        await _mark_writeback_failed(
            db_pool,
            tenant_id=event.tenant_id,
            marker_source_id=marker_source_id,
        )
        logger.warning(
            "pr_companion.github_writeback_unexpected_error",
            repo=repo_full_name,
            pr_number=number,
            marker_source_id=marker_source_id,
            exc_info=True,
        )
        return GitHubWritebackResult(attempted=1, failed=1)
    finally:
        await _close_github_client(github)

    await _mark_writeback_posted(
        db_pool,
        tenant_id=event.tenant_id,
        marker_source_id=marker_source_id,
        comment=comment,
    )
    logger.info(
        "pr_companion.github_writeback_posted",
        repo=repo_full_name,
        pr_number=number,
        marker_source_id=marker_source_id,
    )
    return GitHubWritebackResult(attempted=1, posted=1)


def build_github_companion_comment_body(companion_url: str) -> str:
    """Build the narrowly scoped one-shot GitHub comment body."""
    return f"Neura PR Companion: {companion_url}"


def companion_link(raw_event: dict[str, Any], *, number: int) -> str | None:
    """Return the Neura PR Companion URL for a GitHub PR payload.

    Emits a repo-aware URL shape (``/pr/r/{owner}/{repo}/{number}``) so PR
    numbers stay collide-free across repos. The ``/r/`` segment is a static
    disambiguator that prevents a Next.js route-slug collision with the
    legacy ``/pr/{number}`` route (Next refuses two sibling dynamic
    segments with different slug names at the same depth). Falls back to
    the legacy ``/pr/{number}`` shape only when owner or repo cannot be
    determined from the payload, so the bot still emits a usable link.
    """
    for key in ("companion_url", "neura_companion_url", "pr_companion_url"):
        value = raw_event.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    metadata = raw_event.get("metadata")
    if isinstance(metadata, dict):
        for key in ("companion_url", "neura_companion_url", "pr_companion_url"):
            value = metadata.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()

    from neura.config import get_settings

    # Use the public frontend origin for this externally-posted link, not the
    # internal FRONTEND_URL (which is a localhost origin in dev and in the
    # committed .env). Fall back to FRONTEND_URL only when no public URL is set.
    settings = get_settings()
    frontend_url = (settings.FRONTEND_PUBLIC_URL or settings.FRONTEND_URL).strip().rstrip("/")
    if not frontend_url:
        return None

    owner, repo = _companion_link_owner_repo(raw_event)
    if owner and repo:
        return f"{frontend_url}/pr/r/{owner}/{repo}/{number}"

    logger.warning(
        "pr_companion.companion_link_repo_unavailable",
        number=number,
        has_owner=bool(owner),
        has_repo=bool(repo),
    )
    return f"{frontend_url}/pr/{number}"


def _companion_link_owner_repo(raw_event: dict[str, Any]) -> tuple[str, str]:
    """Best-effort extraction of (owner, repo) from a GitHub PR webhook payload."""
    pull_request = raw_event.get("pull_request")
    if isinstance(pull_request, dict):
        base = pull_request.get("base")
        if isinstance(base, dict):
            repo = base.get("repo")
            if isinstance(repo, dict):
                owner_login = _login_value(repo.get("owner"))
                repo_name = repo.get("name")
                if owner_login and isinstance(repo_name, str) and repo_name:
                    return owner_login, repo_name
                full_name = repo.get("full_name")
                if isinstance(full_name, str) and "/" in full_name:
                    owner, name = full_name.split("/", 1)
                    if owner and name:
                        return owner, name

    repository = raw_event.get("repository")
    if isinstance(repository, dict):
        owner_login = _login_value(repository.get("owner"))
        repo_name = repository.get("name")
        if owner_login and isinstance(repo_name, str) and repo_name:
            return owner_login, repo_name
        full_name = repository.get("full_name")
        if isinstance(full_name, str) and "/" in full_name:
            owner, name = full_name.split("/", 1)
            if owner and name:
                return owner, name

    return "", ""


def _login_value(owner: Any) -> str:
    if isinstance(owner, dict):
        login = owner.get("login")
        if isinstance(login, str) and login.strip():
            return login.strip()
    return ""


async def _github_client_for_owner(owner: str) -> Any | None:
    try:
        from neura.github.app_auth import resolve_github_client_for_repo

        return await resolve_github_client_for_repo(owner)
    except Exception:
        logger.warning(
            "pr_companion.github_writeback_client_lookup_failed",
            owner=owner,
            exc_info=True,
        )
        return None


async def _find_pr_entity(db_pool: Any, *, tenant_id: str, source_id: str) -> dict[str, Any] | None:
    rows = await db_pool.execute(
        """
        SELECT id, source_id, source_ref
        FROM entities
        WHERE tenant_id = %s
          AND entity_type = %s
          AND source = %s
          AND source_id = %s
        LIMIT 1
        """,
        (tenant_id, "artifact", "github", source_id),
    )
    return rows[0] if rows else None


async def _claim_writeback_marker(
    db_pool: Any,
    *,
    tenant_id: str,
    pr_entity_id: str,
    marker_source_id: str,
    claim_nonce: str,
    body: str,
    companion_url: str,
    event: IngestEventRecord,
) -> bool:
    marker_id = _stable_uuid(tenant_id, marker_source_id, pr_entity_id)
    marker_entity = await _ensure_github_writeback_entity(
        db_pool,
        tenant_id=tenant_id,
        marker_source_id=marker_source_id,
        companion_url=companion_url,
        body=body,
    )
    existing = await _select_writeback_marker(
        db_pool,
        tenant_id=tenant_id,
        marker_source_id=marker_source_id,
    )
    if existing:
        stored_properties = _json_loads(existing.get("properties"), {})
        if stored_properties.get("status") != "failed":
            return False
        stored_properties.update(
            {
                "status": "claimed",
                "claim_nonce": claim_nonce,
                "body": body,
                "companion_url": companion_url,
            }
        )
        await db_pool.execute(
            "UPDATE edges SET properties = %s WHERE id = %s",
            (_json_dumps(stored_properties), existing["id"]),
        )
        return True

    properties = {
        "status": "claimed",
        "claim_nonce": claim_nonce,
        "actor": "neura-bot",
        "body": body,
        "companion_url": companion_url,
    }
    metadata = {
        "phase": "phase_2a_pr_companion",
        "writeback": "github_pr_comment",
        "source_event_id": event.source_event_id,
    }
    sql = upsert_sql(
        table="edges",
        insert_columns=(
            "id",
            "tenant_id",
            "from_entity_id",
            "to_entity_id",
            "edge_type",
            "confidence",
            "source",
            "source_id",
            "source_ref",
            "properties",
            "metadata",
        ),
        conflict_columns=(
            "tenant_id",
            "source",
            "source_id",
            "from_entity_id",
            "to_entity_id",
            "edge_type",
        ),
        update_columns=(),
        dialect=db_pool.dialect,
    )
    await db_pool.execute(
        sql,
        (
            marker_id,
            tenant_id,
            pr_entity_id,
            marker_entity["id"],
            _MARKER_EDGE_TYPE,
            "1.0000",
            _MARKER_SOURCE,
            marker_source_id,
            companion_url,
            _json_dumps(properties),
            _json_dumps(metadata),
        ),
    )
    row = await _select_writeback_marker(
        db_pool,
        tenant_id=tenant_id,
        marker_source_id=marker_source_id,
    )
    if not row:
        return False
    stored_properties = _json_loads(row.get("properties"), {})
    return stored_properties.get("claim_nonce") == claim_nonce


async def _ensure_github_writeback_entity(
    db_pool: Any,
    *,
    tenant_id: str,
    marker_source_id: str,
    companion_url: str,
    body: str,
) -> dict[str, str]:
    entity_id = _stable_uuid(tenant_id, marker_source_id, "github-writeback-entity")
    display_name = "GitHub PR Companion writeback"
    properties = {
        "subtype": "github_pr_companion_writeback",
        "body": body,
        "companion_url": companion_url,
    }
    metadata = {
        "materialized_from": "pr_companion_github_writeback",
        "phase": "phase_2a_pr_companion",
    }
    sql = upsert_sql(
        table="entities",
        insert_columns=(
            "id",
            "tenant_id",
            "entity_type",
            "slug",
            "display_name",
            "aliases",
            "properties",
            "metadata",
            "source",
            "source_id",
            "source_ref",
            "visibility_scope",
            "compiled_truth_dirty",
        ),
        conflict_columns=("tenant_id", "entity_type", "slug"),
        update_columns=("display_name", "properties", "metadata", "source_ref"),
        dialect=db_pool.dialect,
    )
    await db_pool.execute(
        sql,
        (
            entity_id,
            tenant_id,
            "writeback_marker",
            _slug("github-writeback", marker_source_id),
            display_name,
            _json_dumps(()),
            _json_dumps(properties),
            _json_dumps(metadata),
            _MARKER_SOURCE,
            marker_source_id,
            companion_url,
            _json_dumps({"scope": "workspace", "source": "github"}),
            True,
        ),
    )
    return {"id": entity_id}


async def _select_writeback_marker(
    db_pool: Any,
    *,
    tenant_id: str,
    marker_source_id: str,
) -> dict[str, Any] | None:
    rows = await db_pool.execute(
        """
        SELECT id, properties
        FROM edges
        WHERE tenant_id = %s
          AND source = %s
          AND source_id = %s
          AND edge_type = %s
        LIMIT 1
        """,
        (tenant_id, _MARKER_SOURCE, marker_source_id, _MARKER_EDGE_TYPE),
    )
    return rows[0] if rows else None


async def _mark_writeback_posted(
    db_pool: Any,
    *,
    tenant_id: str,
    marker_source_id: str,
    comment: dict[str, Any],
) -> None:
    rows = await db_pool.execute(
        """
        SELECT id, properties
        FROM edges
        WHERE tenant_id = %s
          AND source = %s
          AND source_id = %s
          AND edge_type = %s
        LIMIT 1
        """,
        (tenant_id, _MARKER_SOURCE, marker_source_id, _MARKER_EDGE_TYPE),
    )
    if not rows:
        return
    properties = _json_loads(rows[0].get("properties"), {})
    properties["status"] = "posted"
    properties["github_comment"] = comment
    await db_pool.execute(
        "UPDATE edges SET properties = %s WHERE id = %s",
        (_json_dumps(properties), rows[0]["id"]),
    )


async def _mark_writeback_failed(
    db_pool: Any,
    *,
    tenant_id: str,
    marker_source_id: str,
) -> None:
    rows = await db_pool.execute(
        """
        SELECT id, properties
        FROM edges
        WHERE tenant_id = %s
          AND source = %s
          AND source_id = %s
          AND edge_type = %s
        LIMIT 1
        """,
        (tenant_id, _MARKER_SOURCE, marker_source_id, _MARKER_EDGE_TYPE),
    )
    if not rows:
        return
    properties = _json_loads(rows[0].get("properties"), {})
    properties["status"] = "failed"
    properties.pop("claim_nonce", None)
    await db_pool.execute(
        "UPDATE edges SET properties = %s WHERE id = %s",
        (_json_dumps(properties), rows[0]["id"]),
    )


async def _close_github_client(github: Any) -> None:
    close = getattr(github, "close", None)
    if callable(close):
        await close()


def _github_pr_number(pull_request: dict[str, Any]) -> int | None:
    value = pull_request.get("number")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _github_repo_full_name(raw_event: dict[str, Any], pull_request: dict[str, Any]) -> str:
    repository = raw_event.get("repository")
    if isinstance(repository, dict) and repository.get("full_name"):
        return str(repository["full_name"])
    base = pull_request.get("base")
    if isinstance(base, dict):
        repo = base.get("repo")
        if isinstance(repo, dict) and repo.get("full_name"):
            return str(repo["full_name"])
    return ""


def _split_repo_full_name(repo_full_name: str) -> tuple[str, str]:
    if "/" not in repo_full_name:
        return "", ""
    owner, repo = repo_full_name.split("/", 1)
    return owner, repo


def _github_pr_source_key(repo_full_name: str, number: int) -> str:
    repo_key = repo_full_name or "unknown-repo"
    return f"github-pr:{repo_key}#{number}"


def _marker_source_id(pr_source_id: str) -> str:
    digest = hashlib.sha256(pr_source_id.encode()).hexdigest()
    return f"pr-companion-github-comment:{digest}"


def _slug(prefix: str, value: str) -> str:
    digest = hashlib.sha256(value.encode()).hexdigest()[:16]
    return f"{prefix}-{digest}"[:255]


def _stable_uuid(*parts: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, "\x1f".join(parts)))


def _json_dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _json_loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, dict | list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return default
        return parsed if parsed is not None else default
    return default
