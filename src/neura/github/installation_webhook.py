"""Process GitHub App ``installation`` and ``installation_repositories`` webhooks.

These events arrive on the existing ``/webhook/github`` endpoint. We dispatch
them through this module so the App's installation table stays in sync with
GitHub's source of truth.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import structlog

logger = structlog.get_logger(__name__)


async def process_installation_event(
    payload: dict[str, Any],
    installations_repo: Any,
) -> None:
    """Handle an ``installation`` webhook payload.

    Actions handled:
      - ``created`` / ``new_permissions_accepted``: upsert the installation row
      - ``deleted``: delete the installation row (CASCADE removes user links)
      - ``suspend``: set ``suspended_at = now``
      - ``unsuspend``: clear ``suspended_at``
    """
    action = payload.get("action", "")
    install = payload.get("installation") or {}
    installation_id = install.get("id")
    if not installation_id:
        logger.warning("github_app.installation_event_missing_id", action=action)
        return

    if action == "deleted":
        await installations_repo.delete(installation_id=int(installation_id))
        logger.info(
            "github_app.installation_deleted",
            installation_id=installation_id,
        )
        return

    account = install.get("account") or {}
    base_kwargs: dict[str, Any] = {
        "installation_id": int(installation_id),
        "account_login": account.get("login", "") or "",
        "account_type": account.get("type", "") or "",
        "account_id": int(account.get("id") or 0),
        "repository_selection": install.get("repository_selection", "") or "",
        "permissions": install.get("permissions") or {},
    }

    if action == "suspend":
        base_kwargs["suspended_at"] = datetime.now(UTC)
    elif action == "unsuspend":
        base_kwargs["suspended_at"] = None
    elif action in ("created", "new_permissions_accepted"):
        # Preserve existing suspension state if a row already exists; default None.
        existing = None
        try:
            existing = await installations_repo.get(int(installation_id))
        except Exception:
            logger.debug(
                "github_app.installation_existing_lookup_failed",
                installation_id=installation_id,
                exc_info=True,
            )
        if existing and existing.get("suspended_at"):
            base_kwargs["suspended_at"] = existing.get("suspended_at")
        else:
            base_kwargs["suspended_at"] = None
    else:
        # Unknown action — still upsert so we don't drift, but flag it.
        logger.info(
            "github_app.installation_event_unknown_action",
            action=action,
            installation_id=installation_id,
        )
        base_kwargs["suspended_at"] = None

    await installations_repo.upsert(**base_kwargs)
    logger.info(
        "github_app.installation_upserted",
        action=action,
        installation_id=installation_id,
        account_login=account.get("login"),
    )


async def process_installation_repositories_event(
    payload: dict[str, Any],
) -> None:
    """Handle an ``installation_repositories`` webhook payload.

    For now we only log — repo selection is re-queried at request time via
    ``GET /installation/repositories``, so we don't track it separately.
    """
    install = payload.get("installation") or {}
    installation_id = install.get("id")
    action = payload.get("action", "")
    added = payload.get("repositories_added") or []
    removed = payload.get("repositories_removed") or []
    logger.info(
        "github_app.installation_repositories_changed",
        installation_id=installation_id,
        action=action,
        added=len(added),
        removed=len(removed),
    )
