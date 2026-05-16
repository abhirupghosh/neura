"""Skill registry -- stores, retrieves, and searches skill definitions."""

from __future__ import annotations

from pathlib import Path

import structlog

from neura.db.sql_dialect import upsert_sql
from neura.skills.loader import SkillDefinition, SkillLoader

logger = structlog.get_logger(__name__)


class SkillRegistry:
    """In-memory registry of skill definitions with fuzzy search.

    Skills can be registered manually, loaded from a directory on startup,
    or persisted to / loaded from a MySQL database.
    """

    def __init__(self) -> None:
        self._skills: dict[str, SkillDefinition] = {}
        self._loader = SkillLoader()

    # ------------------------------------------------------------------
    # Core CRUD
    # ------------------------------------------------------------------

    def register(self, skill: SkillDefinition) -> None:
        """Register a skill definition.

        If a skill with the same name already exists it is replaced (allows
        hot-reloading of skill files).

        Args:
            skill: The skill definition to register.
        """
        existed = skill.name in self._skills
        self._skills[skill.name] = skill
        logger.info(
            "skill_registry.registered",
            name=skill.name,
            replaced=existed,
        )

    def get(self, name: str) -> SkillDefinition:
        """Get a skill definition by exact name.

        Args:
            name: The skill name.

        Returns:
            The matching SkillDefinition.

        Raises:
            KeyError: If no skill with that name is registered.
        """
        if name not in self._skills:
            raise KeyError(f"Skill '{name}' not found in registry")
        return self._skills[name]

    def list_all(self) -> list[SkillDefinition]:
        """Return all registered skill definitions."""
        return list(self._skills.values())

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def search(self, query: str) -> list[SkillDefinition]:
        """Fuzzy-match skills by name, description, or triggers.

        The search is case-insensitive and returns skills where the query
        appears as a substring in any of the searchable fields.

        Args:
            query: The search string.

        Returns:
            List of matching SkillDefinitions, ordered by relevance
            (name match first, then description, then triggers).
        """
        if not query:
            return self.list_all()

        q = query.lower()
        name_matches: list[SkillDefinition] = []
        desc_matches: list[SkillDefinition] = []
        trigger_matches: list[SkillDefinition] = []

        for skill in self._skills.values():
            if q in skill.name.lower():
                name_matches.append(skill)
            elif q in skill.description.lower():
                desc_matches.append(skill)
            elif any(q in t.lower() for t in skill.triggers):
                trigger_matches.append(skill)

        return name_matches + desc_matches + trigger_matches

    # ------------------------------------------------------------------
    # Directory loading
    # ------------------------------------------------------------------

    def load_directory(self, dir_path: str | Path) -> int:
        """Scan a directory for SKILL.md files and register all found skills.

        Args:
            dir_path: Root directory to scan.

        Returns:
            Number of skills loaded.
        """
        skills = self._loader.load_from_directory(dir_path)
        for skill in skills:
            self.register(skill)
        return len(skills)

    # ------------------------------------------------------------------
    # Persistence helpers (dialect-portable: MySQL + Postgres)
    # ------------------------------------------------------------------

    async def save_to_db(self, db: object) -> int:
        """Persist all registered skills to the database.

        Args:
            db: An async database connection or pool that supports
                ``execute(query, params)``. If the object exposes a
                ``dialect`` attribute (as ``DatabasePool`` does) it is used
                to render the right upsert syntax for MySQL vs Postgres;
                otherwise MySQL syntax is emitted for backwards compat.

        Returns:
            Number of skills saved.
        """
        # Phase 1 Postgres cutover: route through ``sql_dialect.upsert_sql``
        # so the same call works against MySQL (ON DUPLICATE KEY UPDATE) and
        # Postgres (ON CONFLICT (name) DO UPDATE SET …). The check on
        # ``isinstance(dialect, str)`` guards against duck-typed test doubles
        # (e.g. ``AsyncMock``) that auto-vivify a non-string ``dialect``
        # attribute — falling back to MySQL is the historical default.
        raw_dialect = getattr(db, "dialect", "mysql")
        dialect = raw_dialect if raw_dialect in {"mysql", "postgres"} else "mysql"
        sql = upsert_sql(
            table="skills",
            insert_columns=[
                "name",
                "description",
                "version",
                "triggers",
                "tools",
                "prompt",
                "refs",
            ],
            conflict_columns=["name"],
            update_columns=[
                "description",
                "version",
                "triggers",
                "tools",
                "prompt",
                "refs",
            ],
            dialect=dialect,
        )

        count = 0
        for skill in self._skills.values():
            import json

            triggers_json = json.dumps(skill.triggers)
            tools_json = json.dumps(skill.tools)
            references_json = json.dumps(skill.references)

            await db.execute(  # type: ignore[union-attr]
                sql,
                (
                    skill.name,
                    skill.description,
                    skill.version,
                    triggers_json,
                    tools_json,
                    skill.prompt,
                    references_json,
                ),
            )
            count += 1

        logger.info("skill_registry.saved_to_db", count=count)
        return count

    async def load_from_db(self, db: object) -> int:
        """Load skills from the database into the registry.

        Args:
            db: An async database connection or pool that supports
                ``fetch(query)`` returning rows as dicts.

        Returns:
            Number of skills loaded.
        """
        import json

        rows = await db.fetch("SELECT * FROM skills")  # type: ignore[union-attr]
        count = 0
        for row in rows:
            skill = SkillDefinition(
                name=row["name"],
                description=row.get("description", ""),
                version=row.get("version", "1.0"),
                triggers=json.loads(row.get("triggers", "[]")),
                tools=json.loads(row.get("tools", "[]")),
                prompt=row.get("prompt", ""),
                references=json.loads(row.get("refs", "{}")),
            )
            self.register(skill)
            count += 1

        logger.info("skill_registry.loaded_from_db", count=count)
        return count

    # ------------------------------------------------------------------
    # Housekeeping
    # ------------------------------------------------------------------

    def clear(self) -> None:
        """Remove all registered skills. Useful for testing."""
        self._skills.clear()
