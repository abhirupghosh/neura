"""FastAPI routes for marketing-site inquiries (project 030).

Two routers in one module, mirroring
:mod:`neura.server.api_automations` (public HMAC tick + bearer-auth
management surface for the same domain):

* ``website_inquiry_router`` — ``POST /webhook/website-inquiry``, the
  HMAC-auth sink for the abhirupghosh.com demo / contact forms. No ``/api``
  prefix and no bearer auth (the shared HMAC secret is the credential),
  so the website can post to it directly. ``include_in_schema=False``
  keeps a machine-to-machine route out of the public OpenAPI surface.
* ``website_inquiries_router`` — ``GET /api/website-inquiries`` and
  ``GET /api/website-inquiries/{id}``, the bearer-auth read surface the
  dashboard's inquiries table talks to through the Next
  ``/api/proxy/*`` shim. Auth + rate limiting are router-level
  dependencies, so there is no unauthenticated read path.

**Contract v1** is pinned across two repos — ``neura-website``
implements the sender half byte-for-byte. See
``docs/api/webhook-website-inquiry.md`` for the authoritative
description and ADR-0028 for why Neura is the store of record.

Auth order mirrors ``POST /automations/tick``
(:func:`neura.server.api_automations._verify_tick_signature`): the
feature flag is evaluated **before** signature verification, so a
deployment with the feature off never does crypto work on
unauthenticated input, and an unconfigured secret 503s rather than
failing open.

Two places this route deliberately diverges from that template, both
because it is a public endpoint that must not be turned into a 500:

* The body is read through :func:`read_bounded_body` rather than
  ``await request.body()``, so an oversized payload is a 413 before it
  is buffered or hashed. That puts 413 *ahead* of the signature check.
* Every string in the decoded payload is passed through
  :func:`neura.db.pg_text.sanitize_pg_text` before pydantic validation.
  See the comment in :func:`ingest_website_inquiry`.

Response semantics matter more here than on a normal webhook: the
website treats a 2xx as "the lead is durably stored" and only falls
back to its Slack rescue path on a non-2xx. The 202 is therefore
emitted **after** the row is committed, never before.

``HMACMiddleware`` sits in front of every ``/webhook/*`` path but only
resolves a secret for ``/webhook/github``; for any other webhook path
it falls through to ``call_next`` untouched
(:meth:`neura.server.middleware.HMACMiddleware._get_signature_info`).
``tests/test_website_inquiries_ingest.py`` proves that against the
assembled app rather than trusting the read.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote, urlparse

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from neura.config import get_settings
from neura.db.pg_text import sanitize_pg_text
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

log = structlog.get_logger(__name__)

# Public (HMAC-auth) router for the ingest sink.
website_inquiry_router = APIRouter(tags=["website-inquiries"])

# Bearer-auth router for the dashboard read surface.
website_inquiries_router = APIRouter(
    prefix="/api/website-inquiries",
    tags=["website-inquiries"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

# Page size ceiling for the list endpoint.
MAX_LIST_LIMIT = 200
DEFAULT_LIST_LIMIT = 50

# Ceiling on ``offset``. Not a business rule — a crash guard. ``ge=0``
# alone lets ``?offset=9223372036854775808`` through pydantic, and
# asyncpg's int8 codec then raises OverflowError, which no handler
# catches: a 500 on a read anyone can call. A million pages past the
# newest lead is far beyond any real use of this table.
MAX_LIST_OFFSET = 1_000_000

# Mirrors the ``ck_website_inquiries_processing_status`` CHECK. Used to
# reject an unknown ``?status=`` with a 422 instead of silently
# returning an empty page, which reads like "no leads" to a human.
PROCESSING_STATUSES = (
    "pending",
    "snapshot_done",
    "snapshot_skipped",
    "snapshot_failed",
)

_SIGNATURE_HEADER = "x-neura-signature"

# Hard ceiling on the raw request body. The bounded pydantic fields
# (200 / 254 / 4000 chars) plus a 16 KB context cannot legitimately
# exceed this; anything larger is a bug or an abuse attempt and is
# rejected before JSON parsing.
MAX_BODY_BYTES = 64 * 1024

# Ceiling on the serialized ``context`` object actually persisted.
MAX_CONTEXT_BYTES = 16 * 1024

# Per-value caps applied while allowlisting ``context``. URLs get the
# conventional 2048; ids and UTM values are short by nature.
_CONTEXT_URL_MAX = 2048
_CONTEXT_PATH_MAX = 512
_CONTEXT_ID_MAX = 200
_ATTRIBUTION_VALUE_MAX = 512

# Client-controlled ``context`` allowlist. Anything not named here is
# dropped — the website can add telemetry keys without a Neura deploy,
# but nothing unreviewed reaches the JSONB column.
_CONTEXT_STRING_KEYS: dict[str, int] = {
    "pagePath": _CONTEXT_PATH_MAX,
    "pageUrl": _CONTEXT_URL_MAX,
    "referrer": _CONTEXT_URL_MAX,
    "posthogDistinctId": _CONTEXT_ID_MAX,
    "posthogSessionId": _CONTEXT_ID_MAX,
    "posthogReplayUrl": _CONTEXT_URL_MAX,
}
_ATTRIBUTION_KEYS = (
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_content",
    "utm_term",
    "gclid",
)

# Order in which keys are shed if the allowlisted context still exceeds
# MAX_CONTEXT_BYTES. Least load-bearing first: the PostHog ids and the
# page path are what downstream work actually needs.
_CONTEXT_SHED_ORDER = ("referrer", "pageUrl", "posthogReplayUrl", "attribution")


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class InquiryPayload(BaseModel):
    """The ``inquiry`` object of contract v1.

    ``requestId`` deliberately does **not** appear here — it is
    top-level only, so there is exactly one place the idempotency key
    can come from.

    ``systems`` is what a demo submission carries and ``message`` what a
    contact submission carries; both are declared optional rather than
    cross-field-required because a 422 on this route loses a lead, and
    the explicit reject list in the contract is limited to
    ``schemaVersion``, ``formType``, and the length bounds.
    """

    model_config = ConfigDict(extra="ignore")

    form_type: Literal["demo", "contact"] = Field(alias="formType")
    name: str = Field(max_length=200)
    work_email: str = Field(alias="workEmail", max_length=254)
    company: str = Field(max_length=200)
    systems: str | None = Field(default=None, max_length=4000)
    topic: str | None = Field(default=None, max_length=200)
    message: str | None = Field(default=None, max_length=4000)
    context: dict[str, Any] = Field(default_factory=dict)


class WebsiteInquiryEnvelope(BaseModel):
    """Contract-v1 envelope for ``POST /webhook/website-inquiry``.

    ``schemaVersion`` is a ``Literal[1]`` so a v2 sender is rejected
    with 422 by the model itself rather than by a hand-rolled branch.

    ``submittedAt`` is generated at *send* time by the website and is
    advisory: a rescue retry of the same ``requestId`` carries a later
    ``submittedAt``. It is stored as-is; ``received_at`` (stamped by
    Postgres on insert) is the authoritative arrival time.
    """

    model_config = ConfigDict(extra="ignore")

    schema_version: Literal[1] = Field(alias="schemaVersion")
    event: str = Field(max_length=200)
    request_id: str = Field(alias="requestId", max_length=64)
    submitted_at: str | None = Field(default=None, alias="submittedAt", max_length=64)
    inquiry: InquiryPayload


class WebsiteInquiryAccepted(BaseModel):
    """202 body. ``deduped`` distinguishes a replay from a fresh insert."""

    accepted: bool
    deduped: bool
    id: str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ensure_enabled() -> None:
    """503 when the feature flag is off — checked before any HMAC work."""
    if not get_settings().WEBSITE_INQUIRIES_ENABLED:
        raise HTTPException(503, "Website inquiry ingest is disabled")


async def read_bounded_body(request: Request) -> bytes:
    """Read the request body, refusing to buffer more than the cap.

    ``await request.body()` would buffer whatever an attacker sends
    before anyone could check its size, so this streams instead and
    aborts the moment the running total crosses
    :data:`MAX_BODY_BYTES`. A ``Content-Length`` that already declares
    an oversized body is rejected without reading anything at all.

    A declared length is only ever used to reject early — never to
    trust a small value — so a lying header or a chunked upload with no
    header still hits the running check.
    """
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise HTTPException(413, "Inquiry payload too large")

    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise HTTPException(413, "Inquiry payload too large")
        chunks.append(chunk)
    return b"".join(chunks)


async def _verify_signature(request: Request) -> bytes:
    """Verify ``x-neura-signature`` over the raw body; return the body.

    Never fails open: an unconfigured secret is a 503, not a bypass.

    The body is read through :func:`read_bounded_body`, so an oversized
    payload is a 413 *before* the digest is computed — we will not hash
    a gigabyte to discover we did not want it. A request with no
    signature header still 401s without reading the body at all.

    Both operands of :func:`hmac.compare_digest` are ``bytes``. Starlette
    decodes headers as latin-1, so a header carrying any byte above
    0x7F produces a non-ASCII ``str``; comparing two such ``str`` values
    raises ``TypeError`` ("comparing strings with non-ASCII characters
    is not supported") and turns junk input into a 500. Comparing bytes
    cannot raise, so junk simply fails the comparison and falls through
    to the 401 it deserves.
    """
    secret = get_settings().WEBSITE_INQUIRY_INGEST_SECRET
    if not secret:
        raise HTTPException(503, "Website inquiry ingest is not configured")
    signature_header = request.headers.get(_SIGNATURE_HEADER)
    if not signature_header:
        raise HTTPException(401, "Missing inquiry signature")
    body = await read_bounded_body(request)
    expected_hex = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    expected = f"sha256={expected_hex}"
    if not hmac.compare_digest(expected.encode(), signature_header.encode("latin-1")):
        raise HTTPException(401, "Invalid inquiry signature")
    return body


def _inquiry_repo(request: Request) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "website_inquiry_repo", None) if ctx else None
    if repo is None:
        raise HTTPException(503, "Website inquiry storage is unavailable")
    return repo


def parse_submitted_at(value: str | None) -> datetime | None:
    """Parse the advisory ``submittedAt`` into an aware ``datetime``.

    Deliberately lenient: ``submittedAt`` is send-time metadata, and
    ``received_at`` is the authoritative timestamp, so an unparseable
    value is stored as NULL rather than 422'd. Losing a lead over a
    malformed clock reading would defeat the point of the endpoint.
    """
    if not value:
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        log.warning("website_inquiry.submitted_at_unparseable", value=value[:64])
        return None
    if parsed.tzinfo is None:
        # The contract says ISO-8601 with an offset; a naive value is
        # treated as UTC rather than dropped.
        return parsed.replace(tzinfo=UTC)
    return parsed


def _clean_string(value: Any, max_length: int) -> str | None:
    """Coerce an allowlisted context value to a bounded ``str``.

    Non-strings are dropped rather than stringified: a client sending a
    dict where a string belongs is malformed, and ``str(dict)`` would
    smuggle arbitrary nesting in as text.
    """
    if not isinstance(value, str):
        return None
    trimmed = value.strip()
    if not trimmed:
        return None
    return trimmed[:max_length]


def sanitize_context(raw: Any) -> dict[str, Any]:
    """Allowlist, bound, and size-cap the client-controlled ``context``.

    Unknown keys are dropped. Every surviving value is a bounded string
    (or, for ``attribution``, a flat dict of bounded strings), so the
    result is structurally depth-2 by construction — a client cannot
    smuggle deep nesting past the allowlist even before the byte cap
    applies.
    """
    if not isinstance(raw, dict):
        return {}

    out: dict[str, Any] = {}
    for key, max_length in _CONTEXT_STRING_KEYS.items():
        cleaned = _clean_string(raw.get(key), max_length)
        if cleaned is not None:
            out[key] = cleaned

    attribution_raw = raw.get("attribution")
    if isinstance(attribution_raw, dict):
        attribution: dict[str, str] = {}
        for key in _ATTRIBUTION_KEYS:
            cleaned = _clean_string(attribution_raw.get(key), _ATTRIBUTION_VALUE_MAX)
            if cleaned is not None:
                attribution[key] = cleaned
        if attribution:
            out["attribution"] = attribution

    # Belt-and-braces byte cap. The per-value bounds already keep a
    # well-formed context around 10 KB, so this only fires on a
    # pathological payload; shed the least load-bearing keys first
    # rather than dropping the whole object and losing attribution.
    for key in _CONTEXT_SHED_ORDER:
        if len(json.dumps(out).encode()) <= MAX_CONTEXT_BYTES:
            break
        out.pop(key, None)
    if len(json.dumps(out).encode()) > MAX_CONTEXT_BYTES:
        return {}
    return out


# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------


@website_inquiry_router.post(
    "/webhook/website-inquiry",
    response_model=WebsiteInquiryAccepted,
    status_code=202,
    include_in_schema=False,
)
async def ingest_website_inquiry(request: Request) -> WebsiteInquiryAccepted:
    """Store one marketing-site inquiry; 202 only after the row commits.

    The 202 body's ``deduped`` flag is how the website distinguishes a
    successful first delivery from a replay of the same ``requestId``:
    ``INSERT ... ON CONFLICT (request_id) DO NOTHING RETURNING id``
    returns nothing on conflict, so we re-select the existing row's id
    and answer ``deduped=true`` with the *same* id. A retry after a
    timeout is therefore indistinguishable, from the lead's point of
    view, from a clean first delivery.
    """
    _ensure_enabled()
    body = await _verify_signature(request)

    try:
        parsed = json.loads(body)
    except ValueError as exc:
        raise HTTPException(400, "Malformed JSON body") from exc

    # Strip NUL bytes and lone UTF-16 surrogates from the decoded
    # payload BEFORE pydantic sees it. Both are reachable from the real
    # website: its client-side `.slice(0, 4000)` truncation can cut an
    # emoji in half and leave a trailing lone high surrogate. Pydantic
    # rejects such a string, and its ValidationError echoes the input
    # back — which then makes Starlette's JSONResponse.render raise
    # UnicodeEncodeError, converting an orderly 422 into a 500 on the
    # store-of-record route. Sanitizing first means the lead is simply
    # accepted with the unpaired half dropped.
    parsed = sanitize_pg_text(parsed)

    try:
        envelope = WebsiteInquiryEnvelope.model_validate(parsed)
    except ValidationError as exc:
        raise HTTPException(422, detail=exc.errors(include_url=False)) from exc

    inquiry = envelope.inquiry
    context = sanitize_context(inquiry.context)
    repo = _inquiry_repo(request)

    inserted_id = await repo.insert_inquiry(
        request_id=envelope.request_id,
        form_type=inquiry.form_type,
        name=inquiry.name,
        work_email=inquiry.work_email.strip().lower(),
        company=inquiry.company,
        systems=inquiry.systems,
        topic=inquiry.topic,
        message=inquiry.message,
        context=context,
        submitted_at=parse_submitted_at(envelope.submitted_at),
    )
    deduped = inserted_id is None
    if deduped:
        inserted_id = await repo.get_id_by_request_id(envelope.request_id)
        if inserted_id is None:
            # The row vanished between the conflicting INSERT and this
            # SELECT (a manual delete, realistically). Answer 5xx so the
            # website retries rather than recording a lost lead as sent.
            raise HTTPException(503, "Inquiry could not be stored")

    log.info(
        "website_inquiry.ingested",
        request_id=envelope.request_id,
        form_type=inquiry.form_type,
        deduped=deduped,
        inquiry_id=inserted_id,
    )
    return WebsiteInquiryAccepted(accepted=True, deduped=deduped, id=str(inserted_id))


# ---------------------------------------------------------------------------
# Read surface — GET /api/website-inquiries
# ---------------------------------------------------------------------------


class WebsiteInquiryListItem(BaseModel):
    """One row of the dashboard's inquiries table.

    The PostHog links are derived server-side rather than assembled in
    the browser: the project id and app host are config, and the
    fallback rules (stored replay URL vs. constructed one, URL-encoding
    the distinct id) are exactly the kind of thing that drifts when two
    codebases each own half of it.
    """

    id: str
    request_id: str
    form_type: str
    name: str
    work_email: str
    company: str
    systems: str | None = None
    topic: str | None = None
    message: str | None = None
    processing_status: str
    received_at: datetime
    submitted_at: datetime | None = None
    page_path: str | None = None
    referrer: str | None = None
    attribution: dict[str, str] = Field(default_factory=dict)
    posthog_replay_url: str | None = None
    posthog_person_url: str | None = None
    has_snapshot: bool = False


class WebsiteInquiryDetail(WebsiteInquiryListItem):
    """One inquiry in full, including the PostHog interaction snapshot."""

    context: dict[str, Any] = Field(default_factory=dict)
    posthog_snapshot: dict[str, Any] | None = None
    posthog_snapshot_at: datetime | None = None
    created_at: datetime


class WebsiteInquiryListResponse(BaseModel):
    """Offset-paginated envelope.

    ``next_offset`` is ``None`` when the page is the last one, so the
    UI's "Load more" reads exactly like the ``next_cursor`` contract the
    other list endpoints use. ``total`` is what the cursor endpoints
    cannot provide and what a lead table actually wants — the volume
    here is a marketing form's, so the extra ``COUNT(*)`` is cheap.
    """

    inquiries: list[WebsiteInquiryListItem]
    total: int
    limit: int
    offset: int
    next_offset: int | None = None


def _posthog_app_host() -> str:
    """Origin for PostHog *app* links.

    ``POSTHOG_API_HOST`` (``https://us.posthog.com``) doubles as the app
    host on PostHog Cloud, so there is no second setting to keep in
    sync.
    """
    return get_settings().POSTHOG_API_HOST.rstrip("/")


def _stored_replay_url(context: dict[str, Any], app_host: str) -> str | None:
    """Return the stored replay URL only if it is safe to render.

    ``context.posthogReplayUrl`` is client-supplied. It is allowlisted
    and length-bounded at ingest, but nothing there constrains the
    *scheme* or *host* — and this value ends up in an ``href`` a
    salesperson clicks. A ``javascript:`` URL would be stored XSS and an
    off-host ``https://`` URL would be a phishing hop with our chrome
    around it. So the stored value is honoured only when it parses as
    an ``http(s)`` URL on the configured PostHog origin; anything else
    falls through to the constructed link.
    """
    raw = context.get("posthogReplayUrl")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = urlparse(raw)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https"):
        return None
    expected = urlparse(app_host)
    if parsed.netloc.lower() != expected.netloc.lower():
        return None
    return raw


def posthog_links(context: Any) -> tuple[str | None, str | None]:
    """Derive ``(replay_url, person_url)`` from a stored ``context``.

    Both are ``None`` when the context carries no usable id — the
    website only attaches PostHog ids when the visitor's analytics are
    loaded, so a missing id is normal, not an error.
    """
    if not isinstance(context, dict):
        return (None, None)

    app_host = _posthog_app_host()
    project_id = get_settings().POSTHOG_PROJECT_ID

    replay_url = _stored_replay_url(context, app_host)
    session_id = context.get("posthogSessionId")
    if replay_url is None and isinstance(session_id, str) and session_id:
        replay_url = f"{app_host}/project/{project_id}/replay/{quote(session_id, safe='')}"

    person_url = None
    distinct_id = context.get("posthogDistinctId")
    if isinstance(distinct_id, str) and distinct_id:
        person_url = f"{app_host}/project/{project_id}/person/{quote(distinct_id, safe='')}"

    return (replay_url, person_url)


def _attribution(context: dict[str, Any]) -> dict[str, str]:
    raw = context.get("attribution")
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if isinstance(v, str)}


def _list_item_fields(row: dict[str, Any]) -> dict[str, Any]:
    """Shared projection for the list and detail shapes."""
    context = row.get("context")
    if not isinstance(context, dict):
        context = {}
    replay_url, person_url = posthog_links(context)
    page_path = context.get("pagePath")
    referrer = context.get("referrer")
    return {
        "id": str(row["id"]),
        "request_id": str(row["request_id"]),
        "form_type": row["form_type"],
        "name": row["name"],
        "work_email": row["work_email"],
        "company": row["company"],
        "systems": row.get("systems"),
        "topic": row.get("topic"),
        "message": row.get("message"),
        "processing_status": row["processing_status"],
        "received_at": row["received_at"],
        "submitted_at": row.get("submitted_at"),
        "page_path": page_path if isinstance(page_path, str) else None,
        "referrer": referrer if isinstance(referrer, str) else None,
        "attribution": _attribution(context),
        "posthog_replay_url": replay_url,
        "posthog_person_url": person_url,
        "has_snapshot": _has_snapshot(row),
    }


def _has_snapshot(row: dict[str, Any]) -> bool:
    """Whether this inquiry carries a PostHog snapshot.

    The list query computes ``(posthog_snapshot IS NOT NULL) AS
    has_snapshot`` in the database rather than selecting the blob (see
    ``WebsiteInquiryRepository.list_inquiries``), so the column is
    present there and the JSONB is not. The detail query does the
    reverse. Accept either.
    """
    if "has_snapshot" in row:
        return bool(row["has_snapshot"])
    return row.get("posthog_snapshot") is not None


def _to_list_item(row: dict[str, Any]) -> WebsiteInquiryListItem:
    return WebsiteInquiryListItem(**_list_item_fields(row))


def _to_detail(row: dict[str, Any]) -> WebsiteInquiryDetail:
    context = row.get("context")
    if not isinstance(context, dict):
        context = {}
    snapshot = row.get("posthog_snapshot")
    return WebsiteInquiryDetail(
        **_list_item_fields(row),
        context=context,
        posthog_snapshot=snapshot if isinstance(snapshot, dict) else None,
        posthog_snapshot_at=row.get("posthog_snapshot_at"),
        created_at=row["created_at"],
    )


@website_inquiries_router.get("", response_model=WebsiteInquiryListResponse)
async def list_website_inquiries(
    request: Request,
    limit: int = Query(default=DEFAULT_LIST_LIMIT, ge=1, le=MAX_LIST_LIMIT),
    offset: int = Query(default=0, ge=0, le=MAX_LIST_OFFSET),
    status: str | None = Query(default=None, description="processing_status filter"),
    form_type: Literal["demo", "contact"] | None = Query(default=None),
) -> WebsiteInquiryListResponse:
    """Newest-first page of inquiries, with PostHog links derived.

    Ordering is ``received_at DESC, id DESC``, served by
    ``ix_website_inquiries_received_at`` (migration ``069``), which is
    declared on exactly that key pair so the page is a walk rather than
    a sort. The ``id`` tiebreak makes the ordering total: without it an
    offset page can repeat or skip a row that shares a timestamp with
    its neighbour.
    """
    if status is not None and status not in PROCESSING_STATUSES:
        raise HTTPException(422, f"Unknown status: {status!r}")

    repo = _inquiry_repo(request)
    rows, total = await repo.list_inquiries(
        limit=limit,
        offset=offset,
        processing_status=status,
        form_type=form_type,
    )
    next_offset = offset + len(rows) if offset + len(rows) < total else None
    return WebsiteInquiryListResponse(
        inquiries=[_to_list_item(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
        next_offset=next_offset,
    )


@website_inquiries_router.get("/{inquiry_id}", response_model=WebsiteInquiryDetail)
async def get_website_inquiry(request: Request, inquiry_id: str) -> WebsiteInquiryDetail:
    """One inquiry in full, including ``posthog_snapshot``.

    A malformed id is a 404, not a 500: ``id`` is a ``uuid`` column, so
    binding a non-UUID string would raise ``DataError`` inside asyncpg.
    An id that cannot exist is indistinguishable, to a caller, from one
    that does not.
    """
    try:
        uuid.UUID(inquiry_id)
    except ValueError as exc:
        raise HTTPException(404, "Inquiry not found") from exc

    repo = _inquiry_repo(request)
    row = await repo.get(inquiry_id)
    if row is None:
        raise HTTPException(404, "Inquiry not found")
    return _to_detail(row)
