"""Linear write-back for Phase 2a PR Companion."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import uuid
from dataclasses import dataclass
from typing import Any

import structlog

from neura.db.sql_dialect import upsert_sql
from neura.ingest.models import IngestEventRecord
from neura.linear.client import LinearGraphQLClient
from neura.linear.errors import LinearAPIError, LinearAuthError, LinearRateLimitError

logger = structlog.get_logger(__name__)

_NAMESPACE = uuid.UUID("399c5f28-8d72-4e62-9be7-7091d8372367")
_LINEAR_IDENTIFIER_RE = re.compile(r"\b(?P<identifier>[A-Z][A-Z0-9]{1,15}-\d{1,7})\b")
_LINEAR_URL_RE = re.compile(
    r"(?P<url>https?://linear\.app/[^\s)>]+/issue/(?P<issue_part>[^/\s)>]+))",
    re.IGNORECASE,
)
_LINEAR_PREFIX_RE = re.compile(
    r"(?i)\blinear(?:\s+(?:issue|ticket|work))?\s*[:#-]?\s*(?P<tail>[^\n]{0,240})"
)
_LINEAR_METADATA_KEYS = frozenset(
    {
        "linear",
        "linear_issue",
        "linear_issues",
        "linear_issue_id",
        "linear_issue_identifier",
        "linear_ticket",
        "linear_tickets",
        "linked_linear_issue",
        "linked_linear_issues",
        "linked_work",
        "linkedwork",
    }
)
_LINEAR_SOURCE_VALUES = frozenset({"linear", "linear_issue", "linear_ticket", "ticket"})
_MARKER_EDGE_TYPE = "PR_COMPANION_LINEAR_COMMENT_WRITEBACK"
_MARKER_SOURCE = "linear"


@dataclass(frozen=True)
class LinearIssueReference:
    """An explicit Linear issue reference from a GitHub PR payload."""

    lookup: str
    identifier: str | None = None
    issue_id: str | None = None
    url: str | None = None
    source_field: str = ""
    source_text: str = ""


@dataclass(frozen=True)
class LinearWritebackResult:
    """Outcome summary for a PR Companion Linear write-back attempt."""

    attempted: int = 0
    posted: int = 0
    skipped: int = 0
    failed: int = 0


async def process_pr_companion_linear_writeback(
    ctx: Any,
    event: IngestEventRecord,
) -> LinearWritebackResult:
    """Post one-time PR Companion comments to explicitly linked Linear issues."""
    if event.source != "github" or event.event_type != "pull_request":
        return LinearWritebackResult()

    raw_event = event.payload.get("raw_event")
    if not isinstance(raw_event, dict):
        return LinearWritebackResult()

    pull_request = raw_event.get("pull_request")
    if not isinstance(pull_request, dict):
        return LinearWritebackResult()

    number = _github_pr_number(pull_request)
    if number is None:
        return LinearWritebackResult()

    references = extract_explicit_linear_issue_references(raw_event)
    if not references:
        return LinearWritebackResult()

    db_pool = getattr(ctx, "db_pool", None)
    if db_pool is None:
        logger.warning("pr_companion.linear_writeback_skipped", reason="db_pool_unavailable")
        return LinearWritebackResult(skipped=len(references))

    access_token = await _linear_workspace_token(ctx)
    if not access_token:
        logger.warning(
            "pr_companion.linear_writeback_skipped",
            reason="linear_workspace_token_unavailable",
        )
        return LinearWritebackResult(skipped=len(references))

    repo_full_name = _github_repo_full_name(raw_event, pull_request)
    pr_source_id = _github_pr_source_key(repo_full_name, number)
    pr_entity = await _find_pr_entity(db_pool, tenant_id=event.tenant_id, source_id=pr_source_id)
    if pr_entity is None:
        logger.warning(
            "pr_companion.linear_writeback_skipped",
            reason="pr_entity_missing",
            pr_source_id=pr_source_id,
        )
        return LinearWritebackResult(skipped=len(references))

    body = build_linear_comment_body(
        number,
        _github_pr_link(pull_request),
        _companion_link(raw_event, number=number),
    )
    async with LinearGraphQLClient(access_token, authorization_scheme="raw") as client:
        posted = skipped = failed = 0
        for reference in references:
            outcome = await _writeback_one(
                db_pool=db_pool,
                tenant_id=event.tenant_id,
                event=event,
                pr_entity=pr_entity,
                pr_source_id=pr_source_id,
                reference=reference,
                body=body,
                client=client,
            )
            if outcome == "posted":
                posted += 1
            elif outcome == "skipped":
                skipped += 1
            else:
                failed += 1

    return LinearWritebackResult(
        attempted=len(references),
        posted=posted,
        skipped=skipped,
        failed=failed,
    )


def extract_explicit_linear_issue_references(
    payload: dict[str, Any],
) -> tuple[LinearIssueReference, ...]:
    """Extract explicit Linear issue references from GitHub PR payload fields."""
    pull_request = payload.get("pull_request")
    pr = pull_request if isinstance(pull_request, dict) else payload
    references: list[LinearIssueReference] = []

    for field_name in ("title", "body"):
        value = pr.get(field_name)
        if isinstance(value, str) and value.strip():
            references.extend(
                _linear_refs_from_text(field_name, value, require_linear_keyword=True)
            )

    labels = pr.get("labels")
    if isinstance(labels, list):
        for index, label in enumerate(labels):
            name = label.get("name") if isinstance(label, dict) else label
            if isinstance(name, str) and name.strip():
                references.extend(
                    _linear_refs_from_text(
                        f"labels.{index}",
                        name,
                        require_linear_keyword=not _linear_field_name(name),
                    )
                )

    references.extend(_linked_work_references(payload, prefix="payload"))
    references.extend(_linked_work_references(pr, prefix="pull_request"))
    references.extend(_explicit_linear_metadata(payload, prefix="payload"))
    references.extend(_explicit_linear_metadata(pr, prefix="pull_request"))

    deduped: dict[str, LinearIssueReference] = {}
    for ref in references:
        key = _reference_key(ref)
        deduped.setdefault(key, ref)
    return tuple(deduped.values())


def build_linear_comment_body(
    pr_number: int,
    pr_url: str | None = None,
    companion_url: str | None = None,
) -> str:
    """Build the narrowly scoped one-shot Linear comment body."""
    lines = [f"PR #{pr_number} opens against this ticket."]
    links: list[str] = []
    if pr_url:
        links.append(f"GitHub: {pr_url}")
    if companion_url and companion_url != pr_url:
        links.append(f"Companion: {companion_url}")
    if links:
        lines.append("")
        lines.extend(links)
    return "\n".join(lines)


async def _writeback_one(
    *,
    db_pool: Any,
    tenant_id: str,
    event: IngestEventRecord,
    pr_entity: dict[str, Any],
    pr_source_id: str,
    reference: LinearIssueReference,
    body: str,
    client: LinearGraphQLClient,
) -> str:
    issue_entity = await _ensure_linear_issue_entity(
        db_pool,
        tenant_id=tenant_id,
        reference=reference,
    )
    marker_source_id = _marker_source_id(pr_source_id, reference)
    claim_nonce = secrets.token_hex(12)
    claimed = await _claim_writeback_marker(
        db_pool,
        tenant_id=tenant_id,
        pr_entity_id=str(pr_entity["id"]),
        issue_entity_id=str(issue_entity["id"]),
        marker_source_id=marker_source_id,
        claim_nonce=claim_nonce,
        reference=reference,
        body=body,
        event=event,
    )
    if not claimed:
        return "skipped"

    try:
        issue = await client.get_issue(reference.lookup)
        issue_id = str(issue.get("id") or reference.issue_id or reference.lookup)
        comment = await client.create_comment(issue_id, body)
    except (LinearAPIError, LinearAuthError, LinearRateLimitError):
        await _mark_writeback_failed(
            db_pool,
            tenant_id=tenant_id,
            marker_source_id=marker_source_id,
        )
        logger.warning(
            "pr_companion.linear_writeback_failed",
            issue_lookup=reference.lookup,
            marker_source_id=marker_source_id,
            exc_info=True,
        )
        return "failed"
    except Exception:
        await _mark_writeback_failed(
            db_pool,
            tenant_id=tenant_id,
            marker_source_id=marker_source_id,
        )
        logger.warning(
            "pr_companion.linear_writeback_unexpected_error",
            issue_lookup=reference.lookup,
            marker_source_id=marker_source_id,
            exc_info=True,
        )
        return "failed"

    await _mark_writeback_posted(
        db_pool,
        tenant_id=tenant_id,
        marker_source_id=marker_source_id,
        comment=comment,
    )
    logger.info(
        "pr_companion.linear_writeback_posted",
        issue_lookup=reference.lookup,
        marker_source_id=marker_source_id,
    )
    return "posted"


async def _linear_workspace_token(ctx: Any) -> str:
    config_repo = getattr(ctx, "linear_oauth_config_repo", None)
    if config_repo is not None:
        get_workspace_api_key = getattr(config_repo, "get_workspace_api_key", None)
        if callable(get_workspace_api_key):
            try:
                token = await get_workspace_api_key()
                if token:
                    return str(token)
            except Exception:
                logger.warning("pr_companion.linear_workspace_token_lookup_failed", exc_info=True)

    from neura.config import get_settings

    return get_settings().LINEAR_API_KEY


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


async def _ensure_linear_issue_entity(
    db_pool: Any,
    *,
    tenant_id: str,
    reference: LinearIssueReference,
) -> dict[str, Any]:
    entity_id = _stable_uuid(tenant_id, "linear", reference.lookup, "artifact")
    slug = _slug("linear-issue", reference.identifier or reference.lookup)
    display_name = f"Linear {reference.identifier or reference.lookup}"[:255]
    source_id = f"linear-issue:{reference.lookup}"[:255]
    properties = {
        "subtype": "linear_issue",
        "source_system": "linear",
        "lookup": reference.lookup,
        "identifier": reference.identifier,
        "issue_id": reference.issue_id,
    }
    metadata = {
        "materialized_from": "pr_companion_linear_writeback",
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
            "artifact",
            slug,
            display_name,
            _json_dumps(()),
            _json_dumps(properties),
            _json_dumps(metadata),
            "linear",
            source_id,
            reference.url,
            _json_dumps({"scope": "workspace", "source": "linear"}),
            True,
        ),
    )
    return {"id": entity_id, "source_id": source_id}


async def _claim_writeback_marker(
    db_pool: Any,
    *,
    tenant_id: str,
    pr_entity_id: str,
    issue_entity_id: str,
    marker_source_id: str,
    claim_nonce: str,
    reference: LinearIssueReference,
    body: str,
    event: IngestEventRecord,
) -> bool:
    marker_id = _stable_uuid(tenant_id, marker_source_id, pr_entity_id, issue_entity_id)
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
                "linear_issue": {
                    "lookup": reference.lookup,
                    "identifier": reference.identifier,
                    "issue_id": reference.issue_id,
                    "url": reference.url,
                },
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
        "linear_issue": {
            "lookup": reference.lookup,
            "identifier": reference.identifier,
            "issue_id": reference.issue_id,
            "url": reference.url,
        },
    }
    metadata = {
        "phase": "phase_2a_pr_companion",
        "writeback": "linear_comment",
        "source_event_id": event.source_event_id,
        "source_field": reference.source_field,
        "source_text": reference.source_text[:500],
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
            issue_entity_id,
            _MARKER_EDGE_TYPE,
            "1.0000",
            _MARKER_SOURCE,
            marker_source_id,
            reference.url,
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
    properties["linear_comment"] = comment.get("comment") if isinstance(comment, dict) else comment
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


def _linear_refs_from_text(
    source_field: str,
    text: str,
    *,
    require_linear_keyword: bool,
) -> list[LinearIssueReference]:
    refs: list[LinearIssueReference] = []

    if require_linear_keyword:
        for match in _LINEAR_PREFIX_RE.finditer(text):
            tail = match.group("tail")
            for identifier_match in _LINEAR_IDENTIFIER_RE.finditer(tail):
                identifier = identifier_match.group("identifier")
                refs.append(
                    LinearIssueReference(
                        lookup=identifier,
                        identifier=identifier,
                        source_field=source_field,
                        source_text=identifier,
                    )
                )
    else:
        for match in _LINEAR_IDENTIFIER_RE.finditer(text):
            identifier = match.group("identifier")
            refs.append(
                LinearIssueReference(
                    lookup=identifier,
                    identifier=identifier,
                    source_field=source_field,
                    source_text=identifier,
                )
            )

    for match in _LINEAR_URL_RE.finditer(text):
        issue_part = match.group("issue_part")
        identifier = _identifier_from_text(issue_part)
        lookup = identifier or issue_part
        refs.append(
            LinearIssueReference(
                lookup=lookup,
                identifier=identifier,
                url=match.group("url").rstrip(".,;"),
                source_field=source_field,
                source_text=match.group("url"),
            )
        )
    return refs


def _linked_work_references(value: Any, *, prefix: str) -> list[LinearIssueReference]:
    if isinstance(value, dict):
        refs: list[LinearIssueReference] = []
        if _is_linear_linked_work(value):
            ref = _reference_from_dict(value, prefix)
            if ref is not None:
                refs.append(ref)
        for key, item in value.items():
            if _linear_field_name(str(key)) or key in {"linked_work", "linkedWork"}:
                refs.extend(_references_from_value(item, prefix=f"{prefix}.{key}", explicit=True))
        return refs
    if isinstance(value, list | tuple):
        refs = []
        for index, item in enumerate(value):
            refs.extend(_linked_work_references(item, prefix=f"{prefix}.{index}"))
        return refs
    return []


def _explicit_linear_metadata(value: Any, *, prefix: str) -> list[LinearIssueReference]:
    if not isinstance(value, dict):
        return []
    refs: list[LinearIssueReference] = []
    for key, item in value.items():
        key_text = str(key)
        key_path = f"{prefix}.{key_text}"
        if _linear_field_name(key_text):
            refs.extend(_references_from_value(item, prefix=key_path, explicit=True))
            continue
        if isinstance(item, dict) and key_text in {"metadata", "properties"}:
            refs.extend(_explicit_linear_metadata(item, prefix=key_path))
    return refs


def _references_from_value(
    value: Any,
    *,
    prefix: str,
    explicit: bool,
) -> list[LinearIssueReference]:
    if isinstance(value, str):
        return _linear_refs_from_text(prefix, value, require_linear_keyword=not explicit)
    if isinstance(value, dict):
        ref = _reference_from_dict(value, prefix)
        refs = [ref] if ref is not None else []
        for key, item in value.items():
            refs.extend(_references_from_value(item, prefix=f"{prefix}.{key}", explicit=explicit))
        return refs
    if isinstance(value, list | tuple | set):
        refs: list[LinearIssueReference] = []
        for index, item in enumerate(value):
            refs.extend(_references_from_value(item, prefix=f"{prefix}.{index}", explicit=explicit))
        return refs
    return []


def _reference_from_dict(value: dict[str, Any], source_field: str) -> LinearIssueReference | None:
    issue_id = _string_or_none(
        value.get("issueId")
        or value.get("issue_id")
        or value.get("linear_issue_id")
        or value.get("id")
    )
    identifier = _string_or_none(value.get("identifier") or value.get("key"))
    url = _string_or_none(value.get("url") or value.get("webUrl") or value.get("html_url"))
    if identifier:
        identifier = _identifier_from_text(identifier) or identifier
    if url and not identifier:
        identifier = _identifier_from_text(url)
    lookup = issue_id or identifier
    if not lookup:
        return None
    return LinearIssueReference(
        lookup=lookup,
        identifier=identifier,
        issue_id=issue_id,
        url=url,
        source_field=source_field,
        source_text=str(identifier or issue_id or url or "")[:500],
    )


def _is_linear_linked_work(value: dict[str, Any]) -> bool:
    for key in ("source", "source_system", "sourceSystem", "type", "kind", "provider"):
        item = value.get(key)
        if isinstance(item, str) and item.lower() in _LINEAR_SOURCE_VALUES:
            return True
    return False


def _linear_field_name(value: str) -> bool:
    lowered = value.strip().lower().replace("-", "_")
    return lowered in _LINEAR_METADATA_KEYS or "linear" in lowered


def _identifier_from_text(value: str) -> str | None:
    match = _LINEAR_IDENTIFIER_RE.search(value)
    return match.group("identifier") if match else None


def _string_or_none(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _reference_key(ref: LinearIssueReference) -> str:
    return (ref.issue_id or ref.identifier or ref.lookup).lower()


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


def _github_pr_source_key(repo_full_name: str, number: int) -> str:
    repo_key = repo_full_name or "unknown-repo"
    return f"github-pr:{repo_key}#{number}"


def _github_pr_link(pull_request: dict[str, Any]) -> str | None:
    url = pull_request.get("html_url")
    return str(url) if url else None


def _companion_link(raw_event: dict[str, Any], *, number: int) -> str | None:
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

    frontend_url = get_settings().FRONTEND_URL.strip().rstrip("/")
    if not frontend_url:
        return None
    return f"{frontend_url}/pr/{number}"


def _marker_source_id(pr_source_id: str, reference: LinearIssueReference) -> str:
    digest = hashlib.sha256(f"{pr_source_id}:{_reference_key(reference)}".encode()).hexdigest()
    return f"pr-companion-linear-comment:{digest}"


def _slug(prefix: str, value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return f"{prefix}-{normalized or 'unknown'}"[:255].rstrip("-")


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
