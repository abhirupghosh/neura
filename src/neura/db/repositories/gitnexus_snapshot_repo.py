"""Repository for nightly GitNexus snapshots (one row per owner/name)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import upsert_sql

_COLS = (
    "repo_full_name, indexed_at, last_commit, stats, clusters, processes, created_at, updated_at"
)


def _decode(row: dict) -> dict:
    for key in ("stats", "clusters", "processes"):
        value = row.get(key)
        if isinstance(value, str):
            try:
                row[key] = json.loads(value)
            except (json.JSONDecodeError, TypeError):
                row[key] = {} if key == "stats" else []
        elif value is None:
            row[key] = {} if key == "stats" else []
    return row


class GitnexusSnapshotRepository(BaseRepository):
    """CRUD for ``gitnexus_snapshots``."""

    TABLE = "gitnexus_snapshots"

    async def get(self, repo_full_name: str) -> dict | None:
        rows = await self._execute(
            f"SELECT {_COLS} FROM {self.TABLE} WHERE repo_full_name = %s",
            (repo_full_name,),
        )
        return _decode(dict(rows[0])) if rows else None

    async def upsert(
        self,
        *,
        repo_full_name: str,
        indexed_at: datetime,
        last_commit: str | None,
        stats: dict[str, Any],
        clusters: list[dict[str, Any]],
        processes: list[dict[str, Any]],
    ) -> dict:
        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=[
                "repo_full_name",
                "indexed_at",
                "last_commit",
                "stats",
                "clusters",
                "processes",
            ],
            conflict_columns=["repo_full_name"],
            update_columns=["indexed_at", "last_commit", "stats", "clusters", "processes"],
            dialect=self._dialect,
        )
        sql = sql + ", updated_at = CURRENT_TIMESTAMP"
        await self._execute(
            sql,
            (
                repo_full_name,
                indexed_at,
                last_commit,
                json.dumps(stats),
                json.dumps(clusters),
                json.dumps(processes),
            ),
        )
        row = await self.get(repo_full_name)
        return row or {
            "repo_full_name": repo_full_name,
            "indexed_at": indexed_at,
            "last_commit": last_commit,
            "stats": stats,
            "clusters": clusters,
            "processes": processes,
        }
