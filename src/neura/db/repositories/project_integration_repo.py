"""Repository for the project_integrations table."""

from __future__ import annotations

import uuid

import structlog

from neura.db.repositories.base import BaseRepository

log = structlog.get_logger(__name__)


class ProjectIntegrationRepository(BaseRepository):
    """CRUD operations for the project_integrations table."""

    TABLE = "project_integrations"

    async def get_by_id(self, integration_id: str) -> dict | None:
        """Fetch a single integration by ID."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (integration_id,),
        )
        return rows[0] if rows else None

    async def get_by_project(self, project_id: str) -> list[dict]:
        """Fetch all integrations for a project."""
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE project_id = %s ORDER BY created_at",
            (project_id,),
        )

    async def get_by_type(
        self,
        project_id: str,
        integration_type: str,
    ) -> dict | None:
        """Fetch the *first* integration of a type for a project.

        .. deprecated:: multi-binding
            A project may now hold N integrations of the same type. This
            helper returns the oldest one (``ORDER BY created_at``) and is
            kept only for legacy callers that still assume one-per-type.
            New code should use :meth:`list_by_type` and fan out.
        """
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE project_id = %s AND integration_type = %s "
            "ORDER BY created_at LIMIT 1",
            (project_id, integration_type),
        )
        return rows[0] if rows else None

    async def list_by_type(
        self,
        project_id: str,
        integration_type: str,
    ) -> list[dict]:
        """Fetch *all* integrations of a type for a project (multi-binding).

        Ordered by ``created_at`` so the oldest binding is first — callers
        that need a deterministic "default" (e.g. when exactly one exists)
        can take ``[0]`` without re-sorting.
        """
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE project_id = %s AND integration_type = %s "
            "ORDER BY created_at",
            (project_id, integration_type),
        )

    async def list_by_types_for_projects(
        self,
        project_ids: list[str],
        integration_type: str,
    ) -> list[dict]:
        """Batch-load every integration of a type across multiple projects.

        Avoids the N+1 of calling :meth:`list_by_type` per project. Rows are
        ordered by ``project_id, created_at`` so the caller can group them.
        """
        if not project_ids:
            return []
        placeholders = ", ".join(["%s"] * len(project_ids))
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            f"WHERE integration_type = %s AND project_id IN ({placeholders}) "
            "ORDER BY project_id, created_at",
            (integration_type, *project_ids),
        )

    async def get_by_project_ids(
        self,
        project_ids: list[str],
    ) -> list[dict]:
        """Batch-load integrations for multiple projects (N+1 fix)."""
        if not project_ids:
            return []
        placeholders = ", ".join(["%s"] * len(project_ids))
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            f"WHERE project_id IN ({placeholders}) "
            "ORDER BY project_id, created_at",
            tuple(project_ids),
        )

    async def create(
        self,
        project_id: str,
        integration_type: str,
        config: str,
        label: str | None = None,
        notion_token_encrypted: str | None = None,
    ) -> dict:
        """Create a new integration. ``config`` is a JSON string.

        ``label`` is an optional, human-friendly per-binding display name
        (e.g. "Frontend repo"). Multiple bindings of the same type per
        project are permitted (multi-binding, ADR 0026).
        """
        integration_id = str(uuid.uuid4())
        if notion_token_encrypted is None:
            await self._execute(
                f"INSERT INTO {self.TABLE} "
                "(id, project_id, integration_type, config, label) "
                "VALUES (%s, %s, %s, %s, %s)",
                (integration_id, project_id, integration_type, config, label),
            )
        else:
            await self._execute(
                f"INSERT INTO {self.TABLE} "
                "(id, project_id, integration_type, config, label, notion_token_encrypted) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    integration_id,
                    project_id,
                    integration_type,
                    config,
                    label,
                    notion_token_encrypted,
                ),
            )
        created = await self.get_by_id(integration_id)
        return created or {
            "id": integration_id,
            "project_id": project_id,
            "integration_type": integration_type,
            "config": config,
            "label": label,
            "notion_token_encrypted": notion_token_encrypted,
        }

    async def update(
        self,
        integration_id: str,
        config: str,
        label: str | None = None,
        notion_token_encrypted: str | None = None,
    ) -> dict | None:
        """Update an integration's config (and optionally its label).

        ``label`` is only written when an explicit value is passed; ``None``
        leaves the existing label untouched (pass an empty string to clear).
        ``notion_token_encrypted`` is written only when passed; ``None``
        preserves any existing encrypted credential.
        Returns the updated row or ``None`` when the id does not exist.
        """
        existing = await self.get_by_id(integration_id)
        if not existing:
            return None
        assignments = ["config = %s"]
        values: list[object] = [config]
        if label is not None:
            assignments.append("label = %s")
            values.append(label)
        if notion_token_encrypted is not None:
            assignments.append("notion_token_encrypted = %s")
            values.append(notion_token_encrypted)
        values.append(integration_id)
        await self._execute(
            f"UPDATE {self.TABLE} SET {', '.join(assignments)} WHERE id = %s",
            tuple(values),
        )
        return await self.get_by_id(integration_id)

    async def delete(self, integration_id: str) -> None:
        """Delete a single integration by ID."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE id = %s",
            (integration_id,),
        )

    async def delete_by_project(self, project_id: str) -> None:
        """Delete all integrations for a project."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE project_id = %s",
            (project_id,),
        )
