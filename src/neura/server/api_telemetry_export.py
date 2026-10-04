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

**What is served.** Only digest content, redacted by
``TelemetrySessionDigestRepository.export_page``: rows stored under an older
redaction version are redacted again on the way out (the repository's
``scrub_row``), and the knowledge base gets the re-scrubbed text again as a
change when the hourly job rewrites the row. The root session's repo owner,
repo name and branch are stored as captured, so the repository redacts them
structurally too, by the rule the digest job applies to ``artifacts``. Never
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
collector persists it alongside ``next_cursor`` and starts each run from it,
which widens the margin by one more window past the last item; a ``COMMIT``
stalled longer is still missed, and a periodic re-read from an older cursor
is the backstop. For one serial collector run at a time the repeats are
idempotent upserts; overlapping runs can re-apply a stale digest after its
tombstone, so runs must be single-flight. ``next_cursor`` is where to resume within
a run (the request's own ``since`` on an empty page); ``has_more`` says to
ask again now. An empty page asked from a rewind cursor hands that same
rewind cursor back, so a quiet feed does not walk the resume point backwards.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Literal

import asyncpg
import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, ValidationError

from neura.config import get_settings
from neura.db.connection import PoolNotConnectedError
from neura.db.repositories.telemetry_repo import _is_query_canceled, _is_undefined_table
from neura.db.repositories.telemetry_session_digest_repo import UnservableDigestError
from neura.server.api_auth import RateLimiter
from neura.server.api_telemetry import (
    DigestArtifacts,
    DigestDeadEnd,
    DigestDecision,
    DigestGotcha,
)
from neura.server.links import transcript_page_url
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
#: ``tests/test_api_telemetry_export.py``. The ``COMMIT`` itself is the
#: unbounded remainder: ``rewind_cursor`` re-reads one more settle window
#: before the last item, so a ``COMMIT`` stalled longer than that is still
#: missed until a periodic re-read from an older cursor. The purge's bare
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
#: Every export token minted by the §9.4 recipe starts with this, so a token
#: pasted where its hash belongs can never pass for a digest.
TOKEN_PREFIX = "nte_"
#: Postgres "column does not exist": the code is ahead of migration 027.
_UNDEFINED_COLUMN_SQLSTATE = "42703"

#: Every error response the route raises carries this header, so the
#: collector branches on a stable value instead of the ``detail`` wording
#: (``docs/telemetry-analytics.md`` §9.4, *Errors*).
ERROR_HEADER = "X-Neura-Export-Error"
#: Seconds the collector should wait before retrying a transient error.
RETRY_AFTER_SECONDS = 60
#: ``ERROR_HEADER`` value -> may the collector retry it? Transient ones also
#: carry ``Retry-After``; the rest need an operator or a client fix.
ERROR_CODES: dict[str, bool] = {
    "invalid_cursor": False,  # 400: the ``since`` cursor is not one this feed issued
    "unauthorized": False,  # 401: missing or wrong service bearer
    "rate_limited": True,  # 429
    "not_configured": False,  # 503: this deployment cannot serve the export at all
    "unavailable": True,  # 503: database down, full, timed out, or schema mid-migration
    "row_unservable": False,  # 503: one stored digest blocks the feed; ``detail`` names it
}


def export_error(status: int, detail: str, code: str) -> HTTPException:
    """An ``HTTPException`` carrying :data:`ERROR_HEADER` (and ``Retry-After`` when transient)."""
    headers = {ERROR_HEADER: code}
    if ERROR_CODES[code]:
        headers["Retry-After"] = str(RETRY_AFTER_SECONDS)
    return HTTPException(status, detail, headers=headers)


@lru_cache(maxsize=4)
def configured_token_hashes(raw: str) -> tuple[str, ...]:
    """The valid SHA-256 hex digests in ``TELEMETRY_EXPORT_TOKEN_HASH``.

    A malformed entry (most likely the token itself pasted where its hash
    belongs) is dropped with a warning rather than compared: a plaintext
    token in this setting must never authenticate. Cached on the raw value:
    the auth dependency runs before the rate limiter, so parsing per request
    would let unauthenticated probes write one warning each; this way each
    distinct setting is parsed, and warned about, once.
    """
    hashes: list[str] = []
    for entry in raw.split(","):
        value = entry.strip().lower()
        if not value:
            continue
        if _HEX_DIGEST_RE.fullmatch(value):
            hashes.append(value)
        elif value.startswith(TOKEN_PREFIX):
            log.warning("telemetry_export.plaintext_token_in_hash_setting", length=len(value))
        else:
            log.warning("telemetry_export.malformed_token_hash", length=len(value))
    return tuple(hashes)


def token_matches(token: str, hashes: Sequence[str]) -> bool:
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
        raise export_error(503, "Digest export is not configured", "not_configured")
    if credentials is None or not token_matches(credentials.credentials, hashes):
        log.warning("telemetry_export.auth_failed", has_token=credentials is not None)
        raise export_error(401, "Invalid or missing export token", "unauthorized")
    # After the bearer check on purpose: the bucket is one global key, so a
    # stranger's requests must never spend the collector's allowance.
    if not _rate_limiter.is_allowed("telemetry-export"):
        raise export_error(429, "Rate limit exceeded", "rate_limited")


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


def rewind_cursor(position: tuple[datetime, str] | None) -> str | None:
    """The cursor one settle window before ``position``: where a collector run should start.

    ``position`` is a decoded ``(changed_at, family_root_session_id)`` — the
    page's last item, or on an empty page the request's own decoded ``since``
    — so a cursor the server built is never pushed back through the
    client-facing validator. Built on the nil uuid, so the page it starts
    includes every change stamped at or after ``changed_at - SETTLE_SECONDS``,
    the position's own item too. A position already on the nil uuid is a
    rewind cursor (no family has that root) and comes back unchanged: an empty
    page asked from one must not move the resume point back another window.
    """
    if position is None:
        return None
    changed_at, root = position
    if root == _NIL_ROOT:
        return encode_cursor(changed_at, root)
    return encode_cursor(changed_at - timedelta(seconds=SETTLE_SECONDS), _NIL_ROOT)


def _invalid_cursor() -> HTTPException:
    return export_error(400, "Invalid cursor", "invalid_cursor")


def decode_cursor(cursor: str) -> tuple[datetime, str]:
    """``(changed_at, family_root_session_id)``; 400 on anything else.

    Accepts exactly the cursors the server can use: every cursor it decodes
    can be bound, and its :func:`rewind_cursor` decodes again.
    """
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    # RecursionError: JSON nested past the interpreter's limit is still just
    # a bad cursor.
    except (binascii.Error, UnicodeError, ValueError, RecursionError) as exc:
        raise _invalid_cursor() from exc
    # Shape first: a JSON number or list where a string belongs must be a 400
    # too, not whatever ``fromisoformat`` / ``uuid.UUID`` raise for it.
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("t"), str)
        or not isinstance(data.get("id"), str)
    ):
        raise _invalid_cursor()
    try:
        changed_at = datetime.fromisoformat(data["t"])
        root = str(uuid.UUID(data["id"]))
    except ValueError as exc:
        raise _invalid_cursor() from exc
    if changed_at.tzinfo is None:
        raise _invalid_cursor()
    # Near the ends of ``datetime``'s range the instant cannot be bound as a
    # ``timestamptz`` (converted to UTC), rewound one settle window, or bound
    # once rewound; each raises ``OverflowError``, which is the client's bad
    # cursor, not a 500. The rewound instant is checked in UTC as well, or a
    # positive offset near year 1 rewinds to a cursor this check would then
    # reject. A rewind cursor (nil root) is never rewound again, so it only
    # needs to bind.
    try:
        changed_at.astimezone(UTC)
        if root != _NIL_ROOT:
            (changed_at - timedelta(seconds=SETTLE_SECONDS)).astimezone(UTC)
    except OverflowError as exc:
        raise _invalid_cursor() from exc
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
    #: re-reads a change whose ``COMMIT`` landed behind the cursor by up to one
    #: more settle window (longer stalls need a periodic re-read from an older
    #: cursor). Repeats are idempotent upserts for one serial reader; runs
    #: must be single-flight.
    rewind_cursor: str | None
    #: More changes are ready now; ask again with ``next_cursor``.
    has_more: bool
    #: The newest change this page could include (``SETTLE_SECONDS`` behind the database clock).
    horizon: datetime


def family_url(root: str) -> str:
    """The family root's transcript page: the same link the workbench MCP tools hand out."""
    return transcript_page_url(root)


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
        # Bootstrap never wired the main DB: retrying will not help.
        raise export_error(503, "Owner lookup is not configured", "not_configured")
    try:
        rows = await repo.list_profiles(sorted(user_ids))
    except Exception as exc:
        log.warning("telemetry_export.owner_lookup_failed", count=len(user_ids), exc_info=True)
        raise export_error(503, "Owner lookup failed; retry", "unavailable") from exc
    return {str(r["id"]): r for r in rows}


def _digest_body(row: dict[str, Any], profile: dict[str, Any] | None) -> DigestExportBody:
    # ``repo_owner`` / ``repo_name`` / ``branch`` arrive redacted from
    # ``export_page``; the derived ``repo`` is built from those copies.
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


def _unservable(root: str, changed_at: Any, error: str) -> HTTPException:
    """A 503 naming the digest that blocks the feed, logged for an operator."""
    log.error(
        "telemetry_export.row_unservable",
        family_root_session_id=root,
        changed_at=str(changed_at),
        error=error,
    )
    return export_error(503, f"Digest {root} cannot be served; see logs", "row_unservable")


def _is_schema_behind(exc: BaseException) -> bool:
    return _is_undefined_table(exc) or getattr(exc, "sqlstate", None) == _UNDEFINED_COLUMN_SQLSTATE


def _is_db_unavailable(exc: BaseException) -> bool:
    """The telemetry DB cannot serve us right now: no pool, no connection, or no room.

    ``OSError`` / ``TimeoutError`` cover a pool that cannot open a connection
    (refused, unresolvable host, connect timeout). SQLSTATE class 53
    (``InsufficientResourcesError``: too many connections, out of memory or
    disk) is the server refusing for lack of room, transient the same way —
    and not a connection error, so ``is_connection_error`` does not see it.
    """
    if isinstance(
        exc,
        PoolNotConnectedError | OSError | TimeoutError | asyncpg.InsufficientResourcesError,
    ):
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
    # ``since=`` (empty, as a first run that interpolates an unset cursor
    # sends it) means no cursor, everywhere below — not a malformed one.
    since = since or None
    after = decode_cursor(since) if since is not None else None
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "telemetry_session_digest_repo", None)
    if repo is None:
        raise export_error(503, "Session digests are not configured", "not_configured")
    try:
        page = await repo.export_page(after=after, limit=limit, settle_seconds=SETTLE_SECONDS)
    except UnservableDigestError as exc:
        raise _unservable(exc.root, exc.changed_at, exc.error) from exc
    except Exception as exc:
        if _is_schema_behind(exc):
            raise export_error(
                503, "Digest export needs telemetry migration 027", "unavailable"
            ) from exc
        if _is_query_canceled(exc):
            raise export_error(503, "Digest export timed out; retry", "unavailable") from exc
        if _is_db_unavailable(exc):
            log.warning("telemetry_export.db_unavailable", error=type(exc).__name__)
            raise export_error(503, "Telemetry database unavailable; retry", "unavailable") from exc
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
    if items:
        last = items[-1]
        next_cursor: str | None = last.cursor
        position = (last.changed_at, last.family_root_session_id)
    else:
        next_cursor, position = since, after
    return DigestExportResponse(
        items=items,
        next_cursor=next_cursor,
        rewind_cursor=rewind_cursor(position),
        has_more=page.has_more,
        horizon=page.horizon,
    )
