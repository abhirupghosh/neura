"""Auto-link a Notion person to a Neura user on first sign-in.

Replaces the manual ``/api/identities/notion/begin`` + ``/notion/verify``
click-through with an implicit lookup at the moment the auth layer
first materialises a row in the Neura ``users`` table for a Better
Auth identity.

Design goals:

1. **Never block sign-in.** The whole pipeline is wrapped in
   ``try/except``. A Notion outage / misconfigured token / ambiguous
   match must NOT surface to the auth path — at worst we log a
   warning and skip the link. The Phase 4b fan-out resolver will fall
   back to its no-match warning if the row never lands.
2. **Idempotent.** Re-running for the same user is a no-op when the
   repo upsert (``UserIdentityLinkRepository.link``) refreshes the
   row. Safe to call from a retry path.
3. **Cheap.** A workspace scan iterates pages of 100 users with a
   hard ceiling (``_NOTION_USER_SCAN_MAX_PAGES``) to bound the
   request loop even against a misbehaving Notion. Neura's
   workspace is well under one page today.
4. **No frontend** — the public surface is one async function the
   auth code calls fire-and-forget via ``asyncio.create_task``. There
   is no HTTP route, no UI, no per-user OAuth.

The matching logic is intentionally the same shape as the deleted
``/notion/begin`` route: case-insensitive email compare against
``person.email`` for entries of ``type == "person"`` (bots have no
email). Ambiguous (>1) matches are treated as no-op rather than
guessing, so a Notion-side duplicate doesn't silently link the wrong
person.
"""

from __future__ import annotations

from typing import Any, Protocol

import structlog

from neura.notion import NotionClient, NotionError

log = structlog.get_logger(__name__)

# Defensive bound on the workspace scan. Real Neura workspaces are
# O(10²-10³) people; this is multiple orders of magnitude of headroom
# against a misconfigured Notion that paginates forever.
_NOTION_USER_SCAN_MAX_PAGES = 50


class _IdentityLinkRepo(Protocol):
    """Structural type for the repo the auto-linker needs.

    Matches :class:`neura.db.repositories.user_identity_link_repo.UserIdentityLinkRepository`
    so a stub double in tests doesn't have to subclass it.
    """

    async def link(
        self,
        *,
        user_id: str,
        provider: str,
        external_id: str,
        external_email: str | None = None,
    ) -> dict[str, Any]: ...


async def _find_notion_person_by_email(
    client: NotionClient,
    email: str,
) -> list[dict[str, Any]]:
    """Scan the Notion workspace for users whose ``person.email`` matches.

    Returns the list of matches (typically zero or one). Pagination
    is bounded by :data:`_NOTION_USER_SCAN_MAX_PAGES`.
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


async def auto_link_notion_identity(
    *,
    user_id: str,
    email: str | None,
    identity_repo: _IdentityLinkRepo | None,
    notion_token: str | None,
    client_factory: Any | None = None,
) -> dict[str, Any] | None:
    """Look up ``email`` in the Notion workspace and write an identity link.

    This is the public entrypoint the auth layer calls fire-and-forget
    after creating a fresh Neura users row for a Better Auth identity.

    Parameters:

    * ``user_id`` — the Neura users.id of the freshly-created row.
    * ``email`` — the user's email forwarded from Better Auth. The
      function no-ops if this is empty / missing.
    * ``identity_repo`` — the user_identity_link repo from app ctx. A
      ``None`` value means the repo isn't wired in this deployment
      (e.g. DB is down) and we silently skip.
    * ``notion_token`` — the org-wide ``NOTION_TOKEN`` from settings.
      A ``None`` / empty value means Notion isn't configured and we
      silently skip.
    * ``client_factory`` — test seam. When provided, called with the
      token to construct the client; otherwise we instantiate
      :class:`NotionClient` directly.

    Returns the materialised link row on a successful single match,
    ``None`` on any no-op (missing inputs / no match / ambiguous /
    upstream failure). The function never raises.
    """
    if not user_id or not email or identity_repo is None or not notion_token:
        log.debug(
            "notion.auto_link.skip_missing_input",
            user_id=user_id,
            has_email=bool(email),
            has_repo=identity_repo is not None,
            has_token=bool(notion_token),
        )
        return None

    factory = client_factory or NotionClient
    try:
        client = factory(token=notion_token)
    except Exception:  # pragma: no cover — NotionClient only raises on empty token
        log.warning("notion.auto_link.client_init_failed", user_id=user_id, exc_info=True)
        return None

    try:
        matches = await _find_notion_person_by_email(client, email)
    except NotionError as exc:
        log.warning(
            "notion.auto_link.upstream_error",
            user_id=user_id,
            status=exc.status_code,
        )
        return None
    except Exception:
        # Catch-all guard: network blip, asyncio cancellation in the
        # background task, etc. must not surface to the auth path.
        log.warning("notion.auto_link.unexpected_error", user_id=user_id, exc_info=True)
        return None

    if not matches:
        log.info("notion.auto_link.no_match", user_id=user_id, email=email)
        return None
    if len(matches) > 1:
        log.warning(
            "notion.auto_link.ambiguous_match",
            user_id=user_id,
            email=email,
            match_count=len(matches),
        )
        return None

    match = matches[0]
    external_id = match.get("id")
    if not isinstance(external_id, str) or not external_id:
        log.warning("notion.auto_link.match_missing_id", user_id=user_id, email=email)
        return None

    try:
        row = await identity_repo.link(
            user_id=user_id,
            provider="notion",
            external_id=external_id,
            external_email=email,
        )
    except Exception:
        log.warning("notion.auto_link.repo_write_failed", user_id=user_id, exc_info=True)
        return None

    log.info(
        "notion.auto_link.linked",
        user_id=user_id,
        external_id=external_id,
        email=email,
    )
    return row or None
