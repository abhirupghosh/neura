"""Repository for the projects table."""

from __future__ import annotations

import uuid

from neura.db.repositories.base import BaseRepository, _validate_column_names


class ProjectRepository(BaseRepository):
    """CRUD operations for the projects table."""

    TABLE = "projects"

    async def get(self, project_id: str) -> dict | None:
        """Fetch a project by ID."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE project_id = %s",
            (project_id,),
        )
        return rows[0] if rows else None

    async def get_by_slug(self, project_slug: str) -> dict | None:
        """Fetch a project by slug."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE project_slug = %s",
            (project_slug,),
        )
        return rows[0] if rows else None

    async def list_all(self) -> list[dict]:
        """List all projects ordered by creation date."""
        return await self._execute(f"SELECT * FROM {self.TABLE} ORDER BY created_at DESC")

    async def list_for_user(self, user_id: str) -> list[dict]:
        """List projects the user can access through project_members."""
        return await self._execute(
            f"SELECT p.* FROM {self.TABLE} p "
            "JOIN project_members pm ON pm.project_id = p.project_id "
            "WHERE pm.user_id = %s "
            "ORDER BY p.created_at DESC",
            (user_id,),
        )

    async def create(
        self,
        *,
        project_slug: str,
        name: str = "",
        description: str = "",
        linear_project_id: str = "",
        linear_team_id: str = "",
        notion_root_page_id: str = "",
        workspace_root: str = "",
        branch_name: str = "",
    ) -> dict:
        """Create a new project."""
        project_id = str(uuid.uuid4())
        await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(project_id, project_slug, name, description, "
            "linear_project_id, linear_team_id, "
            "notion_root_page_id, workspace_root, branch_name) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                project_id,
                project_slug,
                name or project_slug,
                description,
                linear_project_id,
                linear_team_id,
                notion_root_page_id,
                workspace_root,
                branch_name,
            ),
        )
        created = await self.get(project_id)
        return created or {
            "project_id": project_id,
            "project_slug": project_slug,
            "linear_project_id": linear_project_id,
            "linear_team_id": linear_team_id,
        }

    async def create_with_integrations(
        self,
        *,
        project_slug: str,
        name: str = "",
        description: str = "",
        linear_project_id: str = "",
        linear_team_id: str = "",
        workspace_root: str = "",
        branch_name: str = "",
        integrations: list[
            tuple[str, str] | tuple[str, str, str | None] | tuple[str, str, str | None, str | None]
        ],
        owner_user_id: str | None = None,
    ) -> str:
        """Atomically create a project and its integrations.

        Args:
            integrations: List of ``(integration_type, config_json)``,
                ``(integration_type, config_json, label)``, or
                ``(integration_type, config_json, label,
                notion_token_encrypted)`` tuples. Optional trailing elements
                may be omitted for back-compat. Multiple bindings of the same
                type are permitted (multi-binding, ADR 0026).

        Returns:
            The new project_id.
        """
        project_id = str(uuid.uuid4())
        async with self._transaction() as (_conn, cur):
            await cur.execute(
                f"INSERT INTO {self.TABLE} "
                "(project_id, project_slug, name, description, "
                "linear_project_id, linear_team_id, "
                "notion_root_page_id, workspace_root, branch_name) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    project_id,
                    project_slug,
                    name or project_slug,
                    description,
                    linear_project_id,
                    linear_team_id,
                    "",
                    workspace_root,
                    branch_name,
                ),
            )
            for entry in integrations:
                itype, config_json = entry[0], entry[1]
                label = entry[2] if len(entry) > 2 else None
                notion_token_encrypted = entry[3] if len(entry) > 3 else None
                integration_id = str(uuid.uuid4())
                if notion_token_encrypted is None:
                    await cur.execute(
                        "INSERT INTO project_integrations "
                        "(id, project_id, integration_type, config, label) "
                        "VALUES (%s, %s, %s, %s, %s)",
                        (integration_id, project_id, itype, config_json, label),
                    )
                else:
                    await cur.execute(
                        "INSERT INTO project_integrations "
                        "(id, project_id, integration_type, config, label, "
                        "notion_token_encrypted) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        (
                            integration_id,
                            project_id,
                            itype,
                            config_json,
                            label,
                            notion_token_encrypted,
                        ),
                    )
            if owner_user_id:
                await cur.execute(
                    "INSERT INTO project_members "
                    "(project_id, user_id, role, added_by) "
                    "VALUES (%s, %s, 'owner', %s)",
                    (project_id, owner_user_id, owner_user_id),
                )
        return project_id

    async def update(self, project_id: str, **fields: object) -> dict | None:
        """Update a project. Returns updated row or None if not found."""
        _validate_column_names(fields.keys())
        existing = await self.get(project_id)
        if not existing:
            return None

        set_parts = []
        values: list[object] = []
        for col, val in fields.items():
            set_parts.append(f"{col}=%s")
            values.append(val)

        if not set_parts:
            return existing

        values.append(project_id)
        await self._execute(
            f"UPDATE {self.TABLE} SET {', '.join(set_parts)} WHERE project_id=%s",
            tuple(values),
        )
        return await self.get(project_id)

    async def delete(self, project_id: str) -> None:
        """Delete a project."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE project_id = %s",
            (project_id,),
        )
