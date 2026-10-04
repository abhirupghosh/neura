"""The session-digest export feed for the knowledge base (telemetry migration 027).

``GET /api/telemetry/export/digests?since=<cursor>&limit=<n>`` hands the
knowledge-base collector (an external ingest job, ``docs/telemetry-analytics.md``
§9.4) every session-family digest, and every deletion of one, in the order
they changed. The collector stores the last cursor and asks again from there;
a re-digested family comes back with its new content under the same
``family_root_session_id``, so the knowledge base updates its page rather
than adding one.

**Auth.** A dedicated service bearer, never a person's API token and never
the dashboard proxy's shared ``API_AUTH_TOKEN``: the request must carry
``Authorization: Bearer <token>`` whose SHA-256 hex digest is in
``TELEMETRY_EXPORT_TOKEN_HASH`` (comma-separated, so the next token can be
added before the old one is removed). Compared in constant time. With the
setting empty the route answers 503 — it never fails open. That is why this
router carries no ``api_auth_dependency``: those credentials are exactly the
ones this route must refuse.

**What is served.** Only digest content, redacted: rows stored under an older
redaction version are redacted again on the way out (the repository's
``scrub_row``), and the knowledge base gets the re-scrubbed text again as a
change when the hourly job rewrites the row. Never L1 text, never raw events. Each digest
carries its owner (id, name, email from the main DB), the root session's tool
/ repo / branch, the PRs and commits it produced, and its Neura URL.
``visibility`` is not read (team sees everything, D1/D2).

**Cursor.** Opaque; it encodes the last item's ``(changed_at,
family_root_session_id)``. Items are digests (``kind='digest'``) and
tombstones (``kind='deleted'``: the family's digest was dropped — its root
became another session's child — and the knowledge base should drop its
page). Only changes stamped :data:`SETTLE_SECONDS` before the database clock are served,
so a digest write still committing can never land behind a cursor already
handed out (``TelemetrySessionDigestRepository.export_page``).
``next_cursor`` is where to resume (the request's own ``since`` on an empty
page); ``has_more`` says to ask again now.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import uuid
from datetime import datetime
from typing import Any, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from neura.config import get_settings
from neura.db.repositories.telemetry_repo import _is_undefined_table
from neura.server.api_auth import RateLimiter
from neura.server.api_telemetry import (
    DigestArtifacts,
    DigestDeadEnd,
    DigestDecision,
    DigestGotcha,
)

log = structlog.get_logger(__name__)

#: How old a change must be before the feed serves it. A digest write commits
#: within seconds of its stamp: at most one more statement follows it, under
#: the 30 s ``session_text_derivation.WRITE_STATEMENT_TIMEOUT``, with no client
#: work in between. Five minutes leaves a wide margin over that.
SETTLE_SECONDS = 300
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
#: One collector polls hourly; this only caps a misbehaving one.
_rate_limiter = RateLimiter(max_requests=120, window_seconds=60)

_bearer = HTTPBearer(auto_error=False)
_HEX_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
#: Postgres "column does not exist": the code is ahead of migration 027.
_UNDEFINED_COLUMN_SQLSTATE = "42703"
_QUERY_CANCELED_SQLSTATE = "57014"


def configured_token_hashes(raw: str) -> list[str]:
    """The valid SHA-256 hex digests in ``TELEMETRY_EXPORT_TOKEN_HASH``.

    A malformed entry (most likely the token itself pasted where its hash
    belongs) is dropped with a warning rather than compared: a plaintext
    token in this setting must never authenticate.
    """
    hashes: list[str] = []
    for entry in raw.split(","):
        value = entry.strip().lower()
        if not value:
            continue
        if _HEX_DIGEST_RE.fullmatch(value):
            hashes.append(value)
        else:
            log.warning("telemetry_export.malformed_token_hash", length=len(value))
    return hashes


def token_matches(token: str, hashes: list[str]) -> bool:
    """Constant-time: is ``sha256(token)`` one of ``hashes``? Every entry is compared."""
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest().encode("ascii")
    matched = False
    for expected in hashes:
        matched |= hmac.compare_digest(digest, expected.encode("ascii"))
    return matched


async def export_auth_dependency(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),  # noqa: B008
) -> None:
    """503 while the export is unconfigured, 401 without the service bearer, 429 past the cap."""
    hashes = configured_token_hashes(get_settings().TELEMETRY_EXPORT_TOKEN_HASH)
    if not hashes:
        raise HTTPException(503, "Digest export is not configured")
    if credentials is None or not token_matches(credentials.credentials, hashes):
        log.warning("telemetry_export.auth_failed", has_token=credentials is not None)
        raise HTTPException(401, "Invalid or missing export token")
    if not _rate_limiter.is_allowed("telemetry-export"):
        raise HTTPException(429, "Rate limit exceeded")


telemetry_export_router = APIRouter(
    prefix="/api/telemetry/export",
    tags=["telemetry"],
    dependencies=[Depends(export_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Cursor
# ---------------------------------------------------------------------------


def encode_cursor(changed_at: datetime, root: str) -> str:
    raw = json.dumps({"t": changed_at.isoformat(), "id": root}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, str]:
    """``(changed_at, family_root_session_id)``; 400 on anything else."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        changed_at = datetime.fromisoformat(data["t"])
        root = str(uuid.UUID(data["id"]))
    except (binascii.Error, UnicodeError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(400, "Invalid cursor") from exc
    if changed_at.tzinfo is None:
        raise HTTPException(400, "Invalid cursor")
    return changed_at, root


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class DigestExportOwner(BaseModel):
    """Who ran the family's root session. ``name`` / ``email`` are ``None`` for an unknown id."""

    user_id: str
    name: str | None = None
    email: str | None = None


class DigestExportBody(BaseModel):
    """One family's digest, redacted (telemetry migration 025)."""

    title: str
    goal: str = ""
    outcome: str
    summary_md: str = ""
    decisions: list[DigestDecision] = Field(default_factory=list)
    dead_ends: list[DigestDeadEnd] = Field(default_factory=list)
    gotchas: list[DigestGotcha] = Field(default_factory=list)
    follow_ups: list[str] = Field(default_factory=list)
    artifacts: DigestArtifacts = Field(default_factory=DigestArtifacts)
    owner: DigestExportOwner
    tool: str
    #: ``owner/name`` when both are known, else the bare name.
    repo: str | None = None
    repo_owner: str | None = None
    repo_name: str | None = None
    branch: str | None = None
    model: str
    prompt_version: str
    generated_at: datetime
    source_watermark: datetime | None = None
    source_sessions: int = 0
    family_started_at: datetime | None = None
    family_last_activity_at: datetime | None = None


class DigestExportItem(BaseModel):
    """A change to one family: its digest (``kind='digest'``) or its deletion (``'deleted'``)."""

    kind: Literal["digest", "deleted"]
    family_root_session_id: str
    changed_at: datetime
    #: Resume here to continue after this item.
    cursor: str
    #: The family root's Neura transcript page.
    url: str
    digest: DigestExportBody | None = None


class DigestExportResponse(BaseModel):
    items: list[DigestExportItem]
    #: Where to resume: the last item's cursor, or the request's ``since``.
    next_cursor: str | None
    #: More changes are ready now; ask again with ``next_cursor``.
    has_more: bool
    #: The newest change this page could include (``SETTLE_SECONDS`` behind the database clock).
    horizon: datetime


def family_url(root: str) -> str:
    base = (get_settings().APP_PUBLIC_BASE_URL or "https://neura.abhirupghosh.com").rstrip("/")
    return f"{base}/transcripts/{root}"


async def _owner_profiles(ctx: Any, user_ids: set[str]) -> dict[str, dict[str, Any]]:
    """``user_id -> {name, email}`` from the main DB.

    Unlike the transcript list, a failed lookup fails the page (503): the
    collector writes what it is given once, so a page without owners would
    stay that way in the knowledge base until the family is re-digested.
    """
    repo = getattr(ctx, "user_repo", None)
    if not user_ids or repo is None:
        return {}
    try:
        rows = await repo.list_profiles(sorted(user_ids))
    except Exception as exc:
        log.warning("telemetry_export.owner_lookup_failed", count=len(user_ids), exc_info=True)
        raise HTTPException(503, "Owner lookup failed; retry") from exc
    return {str(r["id"]): r for r in rows}


def _digest_body(row: dict[str, Any], profile: dict[str, Any] | None) -> DigestExportBody:
    owner, name = row.get("repo_owner"), row.get("repo_name")
    user_id = str(row["user_id"])
    return DigestExportBody.model_validate(
        {
            **row,
            "owner": {
                "user_id": user_id,
                "name": (str(profile.get("name") or "").strip() or None) if profile else None,
                "email": (profile.get("email") or None) if profile else None,
            },
            "repo": f"{owner}/{name}" if owner and name else name,
        }
    )


def _is_schema_behind(exc: BaseException) -> bool:
    return _is_undefined_table(exc) or getattr(exc, "sqlstate", None) == _UNDEFINED_COLUMN_SQLSTATE


@telemetry_export_router.get(
    "/digests",
    response_model=DigestExportResponse,
    summary="Session-family digests and their deletions, in change order (service bearer).",
)
async def export_digests(
    request: Request,
    since: str | None = Query(default=None, description="Cursor from a previous page."),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
) -> DigestExportResponse:
    after = decode_cursor(since) if since else None
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "telemetry_session_digest_repo", None)
    if repo is None:
        raise HTTPException(503, "Session digests are not available")
    try:
        page = await repo.export_page(after=after, limit=limit, settle_seconds=SETTLE_SECONDS)
    except Exception as exc:
        if _is_schema_behind(exc):
            raise HTTPException(503, "Digest export needs telemetry migration 027") from exc
        if getattr(exc, "sqlstate", None) == _QUERY_CANCELED_SQLSTATE:
            raise HTTPException(503, "Digest export timed out; retry") from exc
        raise
    profiles = await _owner_profiles(
        ctx, {str(r["user_id"]) for r in page.items if r["kind"] == "digest"}
    )
    items: list[DigestExportItem] = []
    for row in page.items:
        root = str(row["family_root_session_id"])
        items.append(
            DigestExportItem(
                kind=row["kind"],
                family_root_session_id=root,
                changed_at=row["changed_at"],
                cursor=encode_cursor(row["changed_at"], root),
                url=family_url(root),
                digest=(
                    _digest_body(row, profiles.get(str(row["user_id"])))
                    if row["kind"] == "digest"
                    else None
                ),
            )
        )
    log.info(
        "telemetry_export.page",
        items=len(items),
        deleted=sum(1 for i in items if i.kind == "deleted"),
        has_more=page.has_more,
    )
    return DigestExportResponse(
        items=items,
        next_cursor=items[-1].cursor if items else since,
        has_more=page.has_more,
        horizon=page.horizon,
    )
