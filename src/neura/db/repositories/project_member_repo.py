"""Repository for project membership and role checks."""

from __future__ import annotations

from typing import Literal

from neura.db.repositories.base import BaseRepository

ProjectRole = Literal["owner", "editor", "viewer"]
ROLE_RANK: dict[str, int] = {"viewer": 1, "editor": 2, "owner": 3}


class ProjectMemberRepository(BaseRepository):
    """CRUD operations for project_members."""

    TABLE = "project_members"

    async def add_member(
        self,
        *,
        project_id: str,
        user_id: str,
        role: ProjectRole,
        added_by: str,
    ) -> dict:
        """Add or update a member's role."""
        await self._execute(
            f"INSERT INTO {self.TABLE} (project_id, user_id, role, added_by) "
            "VALUES (%s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE role = VALUES(role), added_by = VALUES(added_by), "
            "added_at = CURRENT_TIMESTAMP",
            (project_id, user_id, role, added_by),
        )
        return await self.get_member(project_id, user_id) or {
            "project_id": project_id,
            "user_id": user_id,
            "role": role,
            "added_by": added_by,
        }

    async def add_member_if_not_last_owner(
        self,
        *,
        project_id: str,
        user_id: str,
        role: ProjectRole,
        added_by: str,
    ) -> dict | None:
        """Add or update a member unless it would demote the last owner."""
        async with self._transaction() as (_, cur):
            await cur.execute(
                f"SELECT role FROM {self.TABLE} WHERE project_id = %s AND user_id = %s FOR UPDATE",
                (project_id, user_id),
            )
            target = await cur.fetchone()

            if target and target["role"] == "owner" and role != "owner":
                await cur.execute(
                    f"SELECT user_id FROM {self.TABLE} WHERE project_id = %s AND role = 'owner' "
                    "FOR UPDATE",
                    (project_id,),
                )
                owners = await cur.fetchall()
                if len(owners) <= 1:
                    return None

            await cur.execute(
                f"INSERT INTO {self.TABLE} (project_id, user_id, role, added_by) "
                "VALUES (%s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE role = VALUES(role), added_by = VALUES(added_by), "
                "added_at = CURRENT_TIMESTAMP",
                (project_id, user_id, role, added_by),
            )

        return await self.get_member(project_id, user_id) or {
            "project_id": project_id,
            "user_id": user_id,
            "role": role,
            "added_by": added_by,
        }

    async def get_member(self, project_id: str, user_id: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE project_id = %s AND user_id = %s",
            (project_id, user_id),
        )
        return rows[0] if rows else None

    async def get_role(self, project_id: str, user_id: str) -> str | None:
        row = await self.get_member(project_id, user_id)
        return str(row["role"]) if row else None

    async def has_role(self, project_id: str, user_id: str, min_role: str) -> bool:
        role = await self.get_role(project_id, user_id)
        return bool(role and ROLE_RANK.get(role, 0) >= ROLE_RANK[min_role])

    async def list_members(self, project_id: str) -> list[dict]:
        return await self._execute(
            f"SELECT pm.project_id, pm.user_id, pm.role, pm.added_by, pm.added_at, "
            "u.email, u.name "
            f"FROM {self.TABLE} pm "
            "JOIN users u ON u.id = pm.user_id "
            "WHERE pm.project_id = %s "
            "ORDER BY FIELD(pm.role, 'owner', 'editor', 'viewer'), u.name, u.email",
            (project_id,),
        )

    async def list_project_ids_for_user(self, user_id: str) -> list[str]:
        rows = await self._execute(
            f"SELECT project_id FROM {self.TABLE} WHERE user_id = %s",
            (user_id,),
        )
        return [str(row["project_id"]) for row in rows]

    async def count_owners(self, project_id: str) -> int:
        rows = await self._execute(
            f"SELECT COUNT(*) AS count FROM {self.TABLE} WHERE project_id = %s AND role = 'owner'",
            (project_id,),
        )
        return int(rows[0]["count"]) if rows else 0

    async def remove_member_if_not_last_owner(self, project_id: str, user_id: str) -> bool:
        async with self._transaction() as (_, cur):
            await cur.execute(
                f"SELECT role FROM {self.TABLE} WHERE project_id = %s AND user_id = %s FOR UPDATE",
                (project_id, user_id),
            )
            target = await cur.fetchone()
            if not target:
                return False

            if target["role"] == "owner":
                await cur.execute(
                    f"SELECT user_id FROM {self.TABLE} WHERE project_id = %s AND role = 'owner' "
                    "FOR UPDATE",
                    (project_id,),
                )
                owners = await cur.fetchall()
                if len(owners) <= 1:
                    return False

            await cur.execute(
                f"DELETE FROM {self.TABLE} WHERE project_id = %s AND user_id = %s",
                (project_id, user_id),
            )
            return cur.rowcount > 0

    async def remove_member(self, project_id: str, user_id: str) -> None:
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE project_id = %s AND user_id = %s",
            (project_id, user_id),
        )
