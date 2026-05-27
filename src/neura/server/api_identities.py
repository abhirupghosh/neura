"""FastAPI routes for the user identity-link surface (project 014, Phase 4a).

Routes (all under ``/api/identities``, bearer-auth + rate-limit):

* ``GET    /api/identities`` — list the current user's identity links.
* ``POST   /api/identities/notion/begin`` — server-side email match
  against the connected Notion workspace. Returns the candidate
  person id (or ``null`` + a clear error message if no match).
* ``POST   /api/identities/notion/verify`` — confirms the match and
  writes the link row via :class:`UserIdentityLinkRepository`.
* ``DELETE /api/identities/notion`` — unlink the current user's Notion
  identity.

Locked decisions for this slice (Phase 4a, NEURA-615):

1. **Notion auth = workspace token** (no per-user OAuth). The flow
   uses the org-wide ``NOTION_TOKEN`` (Infisical ``prod/NOTION_TOKEN``,
   surfaced by :func:`neura.config.get_settings`) and matches by
   email server-side. A future per-user OAuth integration would
   register a new ``provider`` value (e.g. ``'notion_user_oauth'``)
   on the same table and add a parallel begin/verify pair — no schema
   change required.
2. **Per-user scope only** — no admin override. Each user can only
   read / write their own links. Admin bulk-import is a future-phase
   nice-to-have per the Phase 4 spec (§Resolution of open questions
   item 2).
3. **Single-shot verify** — the ``begin`` response carries the matched
   ``external_id`` directly; ``verify`` accepts it back, the repo
   stamps ``verified_at = now`` on insert. The two-step shape is kept
   so the UI can show a "yes that's me" confirmation between the
   server-side match and the row write.

This module is intentionally thin: all business logic lives in the
repo + the Notion client (:meth:`NotionClient.list_users`). The route
layer enforces auth, formats responses, and translates upstream
errors into HTTP semantics.
"""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from neura.config import get_settings
from neura.notion import NotionClient, NotionError
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

log = structlog.get_logger(__name__)

identities_router = APIRouter(
    prefix="/api/identities",
    tags=["identities"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# Pagination guard for the Notion workspace scan — defensive against a
# Notion-side runaway response. Real workspaces are O(10²-10³) users so
# this is multiple orders of magnitude of headroom.
_NOTION_USER_SCAN_MAX_PAGES = 50


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class IdentityLinkResponse(BaseModel):
    """One identity link row exposed over the API."""

    id: str
    provider: str
    external_id: str
    external_email: str | None = None
    verified_at: str | None = None
    created_at: str | None = None


class NotionBeginResponse(BaseModel):
    """Outcome of the server-side email match against the Notion workspace.

    ``matched`` is ``True`` when the workspace contains exactly one
    person with the user's email. ``external_id`` + ``external_name``
    are populated only on a match; otherwise ``message`` carries the
    human-readable reason ("no match", "ambiguous", "user has no email
    on file").
    """

    matched: bool
    external_id: str | None = None
    external_email: str | None = None
    external_name: str | None = None
    message: str | None = None


class NotionVerifyRequest(BaseModel):
    external_id: str = Field(min_length=1, max_length=128)
    external_email: str | None = Field(default=None, max_length=255)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ctx(request: Request) -> Any:
    return getattr(request.app.state, "ctx", None)


def _identity_repo(request: Request) -> Any:
    repo = getattr(_ctx(request), "user_identity_link_repo", None)
    if repo is None:
        raise HTTPException(503, "Identity link repo not available")
    return repo


def _request_user(request: Request) -> Any:
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(401, "Not authenticated")
    return user


def _user_attr(user: Any, key: str) -> Any:
    if isinstance(user, dict):
        return user.get(key)
    return getattr(user, key, None)


def _user_id(user: Any) -> str:
    uid = _user_attr(user, "id")
    if not isinstance(uid, str) or not uid:
        raise HTTPException(401, "Authenticated user has no id")
    return uid


def _user_email(user: Any) -> str | None:
    email = _user_attr(user, "email")
    return email if isinstance(email, str) and email else None


def _row_to_response(row: dict[str, Any]) -> IdentityLinkResponse:
    """Coerce a repo row into the API response shape.

    Timestamps are passed through as ISO strings so the response is
    JSON-serializable regardless of whether asyncpg returned a
    ``datetime`` or the test double returned a string.
    """
    verified_at = row.get("verified_at")
    created_at = row.get("created_at")
    return IdentityLinkResponse(
        id=str(row.get("id", "")),
        provider=str(row.get("provider", "")),
        external_id=str(row.get("external_id", "")),
        external_email=row.get("external_email"),
        verified_at=verified_at.isoformat() if hasattr(verified_at, "isoformat") else verified_at,
        created_at=created_at.isoformat() if hasattr(created_at, "isoformat") else created_at,
    )


def _build_notion_client() -> NotionClient:
    """Construct a Notion client bound to the org-wide workspace token.

    Raises 503 when ``NOTION_TOKEN`` is not configured — the identity
    link flow is a no-op without a workspace token to scan.
    """
    token = get_settings().NOTION_TOKEN
    if not token:
        raise HTTPException(503, "Notion workspace token is not configured")
    return NotionClient(token=token)


async def _find_notion_person_by_email(
    client: NotionClient,
    email: str,
) -> list[dict[str, Any]]:
    """Scan the Notion workspace for users whose person.email matches.

    Returns the list of matches (typically zero or one). Pagination is
    bounded by :data:`_NOTION_USER_SCAN_MAX_PAGES` so a misconfigured
    Notion workspace can't pin the request loop.
    """
    needle = email.strip().lower()
    matches: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(_NOTION_USER_SCAN_MAX_PAGES):
        page = await client.list_users(page_size=100, start_cursor=cursor)
        for u in page.get("results", []):
            if u.get("type") != "person":
                continue
            candidate = u.get("email")
            if isinstance(candidate, str) and candidate.strip().lower() == needle:
                matches.append(u)
        if not page.get("has_more"):
            break
        cursor = page.get("next_cursor")
        if not cursor:
            break
    return matches


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@identities_router.get("", response_model=list[IdentityLinkResponse])
async def list_identities(request: Request) -> list[IdentityLinkResponse]:
    """List every identity link belonging to the authenticated user."""
    user = _request_user(request)
    user_id = _user_id(user)
    repo = _identity_repo(request)
    rows = await repo.list_for_user(user_id)
    return [_row_to_response(r) for r in rows]


@identities_router.post(
    "/notion/begin",
    response_model=NotionBeginResponse,
)
async def begin_notion_link(request: Request) -> NotionBeginResponse:
    """Match the authenticated user's email against the Notion workspace.

    Returns ``matched=False`` (with a ``message``) when:

    * The user has no email on file (proxy-forwarded identity is
      sparse).
    * Notion is unreachable / misconfigured (5xx from upstream → 503).
    * The workspace has zero people with that email.
    * The workspace has more than one person with that email
      (ambiguous; the user must resolve manually — out of scope for
      v1, we surface a clear message).

    Returns ``matched=True`` with the candidate person's ``id`` /
    ``email`` / ``name`` when exactly one match is found. The frontend
    confirms the match and follows up with :func:`verify_notion_link`.
    """
    user = _request_user(request)
    email = _user_email(user)
    if not email:
        return NotionBeginResponse(
            matched=False,
            message="Your account has no email on file; cannot match a Notion person.",
        )

    client = _build_notion_client()
    try:
        matches = await _find_notion_person_by_email(client, email)
    except NotionError as exc:
        log.warning("identities.notion.upstream_error", status=exc.status_code, email=email)
        raise HTTPException(502, "Notion workspace lookup failed") from exc

    if not matches:
        return NotionBeginResponse(
            matched=False,
            external_email=email,
            message=(f"No Notion person with email {email} was found in the connected workspace."),
        )
    if len(matches) > 1:
        return NotionBeginResponse(
            matched=False,
            external_email=email,
            message=(
                f"Found {len(matches)} Notion people with email {email}; "
                "ambiguous match. Resolve duplicates in Notion and retry."
            ),
        )
    match = matches[0]
    return NotionBeginResponse(
        matched=True,
        external_id=str(match.get("id", "")),
        external_email=email,
        external_name=match.get("name"),
    )


@identities_router.post(
    "/notion/verify",
    response_model=IdentityLinkResponse,
    status_code=201,
)
async def verify_notion_link(
    payload: NotionVerifyRequest,
    request: Request,
) -> IdentityLinkResponse:
    """Persist the Notion link the user confirmed on the begin step.

    The frontend sends back the ``external_id`` from the ``begin``
    response unchanged. The route writes the link via
    :meth:`UserIdentityLinkRepository.link`, which is upsert-shaped:
    re-running for the same Neura user is idempotent and refreshes
    ``external_id`` / ``external_email`` to the latest values.
    """
    user = _request_user(request)
    user_id = _user_id(user)
    repo = _identity_repo(request)
    # Prefer the user's session email over whatever the client sent so
    # the audit column reflects the same identity the auth layer saw.
    audit_email = _user_email(user) or payload.external_email
    row = await repo.link(
        user_id=user_id,
        provider="notion",
        external_id=payload.external_id,
        external_email=audit_email,
    )
    if not row:
        raise HTTPException(500, "Identity link write returned no row")
    return _row_to_response(row)


@identities_router.delete("/notion", status_code=204)
async def unlink_notion(request: Request) -> None:
    """Remove the authenticated user's Notion identity link.

    Idempotent — deleting a nonexistent link is a no-op.
    """
    user = _request_user(request)
    user_id = _user_id(user)
    repo = _identity_repo(request)
    await repo.unlink(user_id, "notion")
