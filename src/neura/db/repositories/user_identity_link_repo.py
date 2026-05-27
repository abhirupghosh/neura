"""Repository for the ``user_identity_links`` table (project 014, Phase 4a).

Mirrors the raw-SQL / ``BaseRepository._execute`` pattern used by
:mod:`neura.db.repositories.automation_repo`. See the migration
header (``042_user_identity_links``) and
``docs/projects/014-automations/spec.md`` §Resolution of open questions
item 2 for the canonical column definitions and the lifecycle this
table is part of.

Test plan (covered in ``tests/test_user_identity_link_repo.py``):

* ``link`` round-trips all columns and returns the materialized row,
  with ``verified_at`` set to ``CURRENT_TIMESTAMP`` (the link flow is
  single-shot: confirm in UI → row lands verified).
* ``link`` re-running for the same ``(user_id, provider)`` is an
  upsert — the existing row's ``external_id`` / ``external_email``
  refresh, and ``verified_at`` is bumped to now.
* ``get_for_user`` returns the link or ``None`` for an unknown pair.
* ``lookup_by_external`` finds the row by ``(provider, external_id)``
  for the Phase 4b fan-out resolver path.
* ``list_for_provider`` honours ``LIMIT`` and orders by
  ``created_at DESC``.
* ``verify`` flips ``verified_at`` to ``CURRENT_TIMESTAMP`` and is
  idempotent.
* ``unlink`` is a delete by ``(user_id, provider)``.
"""

from __future__ import annotations

from typing import Any

from neura.db.repositories.base import BaseRepository


class UserIdentityLinkRepository(BaseRepository):
    """CRUD operations for the ``user_identity_links`` table."""

    TABLE = "user_identity_links"

    async def link(
        self,
        *,
        user_id: str,
        provider: str,
        external_id: str,
        external_email: str | None = None,
    ) -> dict[str, Any]:
        """Insert or refresh the link for ``(user_id, provider)``.

        Today the Phase 4a UI flow is single-shot — confirm in
        ``/settings/identities`` → row lands fully verified — so this
        method sets ``verified_at = CURRENT_TIMESTAMP`` on insert.
        Re-running for the same ``(user_id, provider)`` is an upsert
        that refreshes ``external_id`` / ``external_email`` and bumps
        ``verified_at`` to now: the user explicitly re-linked, so the
        most recent confirmation wins.

        Returns the materialized row.
        """
        rows = await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(user_id, provider, external_id, external_email, verified_at) "
            "VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP) "
            "ON CONFLICT (user_id, provider) DO UPDATE SET "
            "  external_id = EXCLUDED.external_id, "
            "  external_email = EXCLUDED.external_email, "
            "  verified_at = CURRENT_TIMESTAMP "
            "RETURNING *",
            (user_id, provider, external_id, external_email),
        )
        return dict(rows[0]) if rows else {}

    async def get_for_user(
        self,
        user_id: str,
        provider: str,
    ) -> dict[str, Any] | None:
        """Fetch the link for a specific ``(user_id, provider)`` pair."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE user_id = %s AND provider = %s",
            (user_id, provider),
        )
        return dict(rows[0]) if rows else None

    async def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        """List every identity link for a single Neura user.

        Powers the ``GET /api/identities`` route — the settings page
        renders one row per provider the user has linked.
        """
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE user_id = %s ORDER BY created_at DESC",
            (user_id,),
        )
        return [dict(r) for r in rows]

    async def lookup_by_external(
        self,
        provider: str,
        external_id: str,
    ) -> dict[str, Any] | None:
        """Reverse lookup — find the Neura user behind a provider person id.

        Powers the Phase 4b fan-out resolver: it iterates the Notion
        attendee list and asks "which Neura user owns this person
        UUID?" Returns ``None`` if no Neura user has linked that
        identity yet — the resolver logs a warning and skips the
        person.
        """
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE provider = %s AND external_id = %s",
            (provider, external_id),
        )
        return dict(rows[0]) if rows else None

    async def list_for_provider(
        self,
        provider: str,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """List every linked identity for a provider, newest first.

        Used by admin tooling / bulk health-checks; not on the request
        path. Hard cap at ``limit`` rows so a future runaway caller
        can't drag the whole table into memory.
        """
        capped = max(1, min(int(limit), 500))
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE provider = %s ORDER BY created_at DESC LIMIT %s",
            (provider, capped),
        )
        return [dict(r) for r in rows]

    async def verify(self, link_id: str) -> None:
        """Stamp ``verified_at = CURRENT_TIMESTAMP`` on the named row.

        Idempotent — re-verifying an already-verified row simply moves
        the timestamp forward. Today every row is verified at insert
        time (see :meth:`link`); this method exists so a future
        async-confirmation flow can land cleanly without a schema
        change.
        """
        await self._execute(
            f"UPDATE {self.TABLE} SET verified_at = CURRENT_TIMESTAMP WHERE id = %s",
            (link_id,),
        )

    async def unlink(self, user_id: str, provider: str) -> None:
        """Delete the link for ``(user_id, provider)``.

        Idempotent — deleting a nonexistent link is a no-op.
        """
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE user_id = %s AND provider = %s",
            (user_id, provider),
        )
