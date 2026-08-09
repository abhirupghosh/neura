"""FastAPI route for marketing-site inquiry ingest (project 030).

One route:

* ``POST /webhook/website-inquiry`` — HMAC-auth sink for the
  abhirupghosh.com demo / contact forms. No ``/api`` prefix and no bearer
  auth (the shared HMAC secret is the credential), so the website can
  post to it directly. ``include_in_schema=False`` keeps a
  machine-to-machine route out of the public OpenAPI surface.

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
from datetime import UTC, datetime
from typing import Any, Literal

import structlog
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from neura.config import get_settings
from neura.db.pg_text import sanitize_pg_text

log = structlog.get_logger(__name__)

website_inquiry_router = APIRouter(tags=["website-inquiries"])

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
