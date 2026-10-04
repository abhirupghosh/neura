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
change when the hourly job rewrites the row. The root session's repo owner,
repo name and branch are stored as captured, so they are redacted
structurally here, the same way the digest's ``artifacts`` already are. Never
L1 text, never raw events. Each digest carries its owner (id, name, email
from the main DB), the root session's tool / repo / branch, the PRs and
commits it produced, and its Neura URL. ``visibility`` is not read (team sees
everything, D1/D2). A digest that will not decode, re-scrub or validate is
never skipped and never served as stored: the page fails 503 naming its root
(``telemetry_export.row_unservable``) until an operator re-digests or deletes
that family.

**Cursor.** Opaque; it encodes the last item's ``(changed_at,
family_root_session_id)``. Items are digests (``kind='digest'``) and
tombstones (``kind='deleted'``: the family's digest was dropped — its root
became another session's child — and the knowledge base should drop its
page). Only changes stamped :data:`SETTLE_SECONDS` before the database clock are served,
a margin over how long a digest write can stay open after its stamp, so a
write still committing does not land behind a cursor already handed out
(``TelemetrySessionDigestRepository.export_page``). It is a margin, not a
guarantee: a ``COMMIT`` itself stalled past the window (synchronous
replication, a slow fsync) is unbounded, so every page also carries
``rewind_cursor``: ``next_cursor`` moved back one settle window. The
collector persists it alongside ``next_cursor`` and starts each run from it;
the repeats are idempotent upserts. ``next_cursor`` is where to resume within
a run (the request's own ``since`` on an empty page); ``has_more`` says to
ask again now.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import uuid
from datetime import datetime, timedelta
from typing import Any, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, ValidationError

from neura.config import get_settings
from neura.db.connection import PoolNotConnectedError
from neura.db.repositories.telemetry_repo import _is_undefined_table
from neura.db.repositories.telemetry_session_digest_repo import UnservableDigestError
from neura.server.api_auth import RateLimiter
from neura.server.api_telemetry import (
    DigestArtifacts,
    DigestDeadEnd,
    DigestDecision,
    DigestGotcha,
)
from neura.telemetry.redaction import redact
from neura.telemetry.session_digest import OUTCOMES
from neura.telemetry.session_text_derivation import is_connection_error

log = structlog.get_logger(__name__)

#: How old a change must be before the feed serves it. Every digest and
#: tombstone write runs under ``session_text_derivation.bound_write_transaction``,
#: except the substrate purge (below): from its stamp, the stamping statement
#: and at most one more each run under ``WRITE_STATEMENT_TIMEOUT`` (30 s), and
#: each gap before the next statement or the ``COMMIT`` under
#: ``WRITE_IDLE_TIMEOUT`` (60 s), past which Postgres rolls the write back —
#: 180 s at worst. Five minutes is a margin over that, pinned by
#: ``tests/test_api_telemetry_export.py``; the ``COMMIT`` itself is the
#: unbounded remainder, which ``rewind_cursor`` covers. The purge's bare
#: ``TRUNCATE … CASCADE`` stamps its tombstones from a ``BEFORE TRUNCATE``
#: trigger, but it holds ``ACCESS EXCLUSIVE`` on the digest table from before
#: they are stamped until it commits, so no later-stamped change can commit
#: ahead of them.
SETTLE_SECONDS = 300
#: Sorts before every root at the same instant: a rewind cursor built on it
#: re-serves everything stamped at or after its time.
_NIL_ROOT = "00000000-0000-0000-0000-000000000000"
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


def rewind_cursor(cursor: str | None) -> str | None:
    """``cursor`` moved back one settle window: where a collector run should start.

    Built on the nil uuid, so the page it starts includes every change stamped
    at or after ``changed_at - SETTLE_SECONDS``, the cursor's own item too.
    """
    if cursor is None:
        return None
    changed_at, _ = decode_cursor(cursor)
    return encode_cursor(changed_at - timedelta(seconds=SETTLE_SECONDS), _NIL_ROOT)


def decode_cursor(cursor: str) -> tuple[datetime, str]:
    """``(changed_at, family_root_session_id)``; 400 on anything else."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (binascii.Error, UnicodeError, ValueError) as exc:
        raise HTTPException(400, "Invalid cursor") from exc
    # Shape first: a JSON number or list where a string belongs must be a 400
    # too, not whatever ``fromisoformat`` / ``uuid.UUID`` raise for it.
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("t"), str)
        or not isinstance(data.get("id"), str)
    ):
        raise HTTPException(400, "Invalid cursor")
    try:
        changed_at = datetime.fromisoformat(data["t"])
        root = str(uuid.UUID(data["id"]))
    except ValueError as exc:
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
    #: A plain ``str`` so one odd stored value cannot fail validation and wedge
    #: the feed; generation normalises it to one of ``OUTCOMES``.
    outcome: str = Field(description=f"One of: {', '.join(OUTCOMES)}.")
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
    #: ``next_cursor`` moved back one settle window (``None`` with it). Persist
    #: it alongside ``next_cursor`` and start each collector run from it: it
    #: re-reads a change whose ``COMMIT`` landed behind the cursor; repeats are
    #: idempotent upserts.
    rewind_cursor: str | None
    #: More changes are ready now; ask again with ``next_cursor``.
    has_more: bool
    #: The newest change this page could include (``SETTLE_SECONDS`` behind the database clock).
    horizon: datetime


def family_url(root: str) -> str:
    base = (get_settings().APP_PUBLIC_BASE_URL or "https://neura.abhirupghosh.com").rstrip("/")
    return f"{base}/transcripts/{root}"


async def _owner_profiles(ctx: Any, user_ids: set[str]) -> dict[str, dict[str, Any]]:
    """``user_id -> {name, email}`` from the main DB.

    Unlike the transcript list, a page with digests and no way to look up
    their owners fails (503) — the lookup erroring or the user repository not
    wired at all: the collector writes what it is given once, so a page
    without owners would stay that way in the knowledge base until the family
    is re-digested. A page of tombstones only needs no lookup.
    """
    if not user_ids:
        return {}
    repo = getattr(ctx, "user_repo", None)
    if repo is None:
        log.warning("telemetry_export.owner_lookup_unavailable", count=len(user_ids))
        raise HTTPException(503, "Owner lookup unavailable; retry")
    try:
        rows = await repo.list_profiles(sorted(user_ids))
    except Exception as exc:
        log.warning("telemetry_export.owner_lookup_failed", count=len(user_ids), exc_info=True)
        raise HTTPException(503, "Owner lookup failed; retry") from exc
    return {str(r["id"]): r for r in rows}


def _structural(value: str | None) -> str | None:
    """An identifier with shaped secrets redacted; ``None`` / empty kept.

    The same rule the digest job applies to the identifiers it puts in
    ``artifacts`` (``session_digest_derivation._structural``).
    """
    return redact(value, structural=True).text if value else value


def _digest_body(row: dict[str, Any], profile: dict[str, Any] | None) -> DigestExportBody:
    # Stored as the session captured them; ``artifacts`` already carries the
    # redacted copies, so the top-level columns must not undo that.
    owner, name = _structural(row.get("repo_owner")), _structural(row.get("repo_name"))
    user_id = str(row["user_id"])
    return DigestExportBody.model_validate(
        {
            **row,
            "repo_owner": owner,
            "repo_name": name,
            "branch": _structural(row.get("branch")),
            "owner": {
                "user_id": user_id,
                "name": (str(profile.get("name") or "").strip() or None) if profile else None,
                "email": (profile.get("email") or None) if profile else None,
            },
            "repo": f"{owner}/{name}" if owner and name else name,
        }
    )


def _unservable(root: str, changed_at: Any, error: str) -> HTTPException:
    """A 503 naming the digest that blocks the feed, logged for an operator."""
    log.error(
        "telemetry_export.row_unservable",
        family_root_session_id=root,
        changed_at=str(changed_at),
        error=error,
    )
    return HTTPException(503, f"Digest {root} cannot be served; see logs")


def _is_schema_behind(exc: BaseException) -> bool:
    return _is_undefined_table(exc) or getattr(exc, "sqlstate", None) == _UNDEFINED_COLUMN_SQLSTATE


def _is_db_unavailable(exc: BaseException) -> bool:
    """The telemetry DB is not reachable: no pool, or the connection itself failed.

    ``OSError`` / ``TimeoutError`` cover a pool that cannot open a connection
    (refused, unresolvable host, connect timeout).
    """
    if isinstance(exc, PoolNotConnectedError | OSError | TimeoutError):
        return True
    return is_connection_error(exc)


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
    except UnservableDigestError as exc:
        raise _unservable(exc.root, exc.changed_at, exc.error) from exc
    except Exception as exc:
        if _is_schema_behind(exc):
            raise HTTPException(503, "Digest export needs telemetry migration 027") from exc
        if getattr(exc, "sqlstate", None) == _QUERY_CANCELED_SQLSTATE:
            raise HTTPException(503, "Digest export timed out; retry") from exc
        if _is_db_unavailable(exc):
            log.warning("telemetry_export.db_unavailable", error=type(exc).__name__)
            raise HTTPException(503, "Telemetry database unavailable; retry") from exc
        raise
    profiles = await _owner_profiles(
        ctx, {str(r["user_id"]) for r in page.items if r["kind"] == "digest"}
    )
    items: list[DigestExportItem] = []
    for row in page.items:
        root = str(row["family_root_session_id"])
        digest = None
        if row["kind"] == "digest":
            try:
                digest = _digest_body(row, profiles.get(str(row["user_id"])))
            # ValidationError is a ValueError; named for the reader.
            except (ValidationError, ValueError, TypeError) as exc:
                raise _unservable(root, row["changed_at"], type(exc).__name__) from exc
        items.append(
            DigestExportItem(
                kind=row["kind"],
                family_root_session_id=root,
                changed_at=row["changed_at"],
                cursor=encode_cursor(row["changed_at"], root),
                url=family_url(root),
                digest=digest,
            )
        )
    log.info(
        "telemetry_export.page",
        items=len(items),
        deleted=sum(1 for i in items if i.kind == "deleted"),
        has_more=page.has_more,
    )
    next_cursor = items[-1].cursor if items else since
    return DigestExportResponse(
        items=items,
        next_cursor=next_cursor,
        rewind_cursor=rewind_cursor(next_cursor),
        has_more=page.has_more,
        horizon=page.horizon,
    )
