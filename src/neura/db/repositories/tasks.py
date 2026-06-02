"""Task repository.

CRUD plus project-scoped queries and Linear-sync helpers. All write paths
go through :class:`~neura.db.repositories.base.BaseRepository._execute`
with parameterised SQL. Column names supplied via ``**fields`` are
whitelisted against :data:`_ALLOWED_UPDATE_COLUMNS` before being
interpolated into the ``UPDATE`` set list — never trust the caller to
hand us a safe identifier.

The Linear-sync helpers (``set_sync_state``, ``upsert_by_linear_issue_id``,
``get_by_linear_issue_id``, ``delete_by_linear_issue_id``) are added in
the foundation PR but only wired through routes in PR 2 and the sync
module in PR 4. They live here so the schema, repo, and sync logic share
one mental model — when the sync module needs to mirror a Linear webhook
into the local row, it calls one method instead of stitching INSERT and
UPDATE together at the call site.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from neura.db.repositories.base import BaseRepository, _validate_column_names
from neura.db.sql_dialect import upsert_sql

# Columns the API layer is allowed to set via ``update`` / ``upsert``.
# This is a deliberate allow-list: it is the only thing standing between
# an unsafe ``**fields`` kwarg and a ``UPDATE tasks SET <whatever>``
# string. Adding new columns here is an explicit decision.
_ALLOWED_UPDATE_COLUMNS: frozenset[str] = frozenset(
    {
        "title",
        "description",
        "status",
        "assignee",
        "assignee_email",
        "assignee_linear_user_id",
        "priority",
        "labels_json",
        "status_detail",
        "linear_workflow_state_id",
        "linear_workflow_state_type",
    }
)

# Columns the Linear-sync upsert path is allowed to set in addition to
# the standard update columns. Sync state writes happen via
# ``set_sync_state`` exclusively; upsert needs to populate Linear-side
# identifying fields when first mirroring an issue.
_ALLOWED_UPSERT_EXTRA_COLUMNS: frozenset[str] = frozenset(
    {
        "id",
        "project_id",
        "linear_issue_id",
        "linear_issue_identifier",
        "linear_url",
        "sync_status",
        "sync_error_message",
        "linear_synced_at",
        "source",
        "source_id",
    }
)


class TaskRepository(BaseRepository):
    """CRUD operations for tasks table."""

    TABLE = "tasks"
    _SUMMARY_COLUMNS = "id, title, description, status, assignee, updated_at"

    async def create(self, task_id: str, **kwargs: Any) -> dict:
        _validate_column_names(kwargs.keys())
        cols = ["id", *list(kwargs.keys())]
        placeholders = ", ".join(["%s"] * len(cols))
        col_names = ", ".join(cols)
        await self._execute(
            f"INSERT INTO {self.TABLE} ({col_names}) VALUES ({placeholders})",
            (task_id, *kwargs.values()),
        )
        return {"id": task_id, **kwargs}

    async def get(self, task_id: str) -> dict | None:
        rows = await self._execute(f"SELECT * FROM {self.TABLE} WHERE id = %s", (task_id,))
        return rows[0] if rows else None

    async def update_status(self, task_id: str, status: str) -> None:
        await self._execute(
            f"UPDATE {self.TABLE} SET status = %s WHERE id = %s",
            (status, task_id),
        )

    async def list_by_repo(self, repo_owner: str, repo_name: str) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE repo_owner = %s AND repo_name = %s ORDER BY created_at DESC",
            (repo_owner, repo_name),
        )

    async def list_pending(self) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE status = 'pending' ORDER BY priority ASC, created_at ASC"
        )

    # ------------------------------------------------------------------
    # Project-scoped queries
    # ------------------------------------------------------------------

    async def list_by_project(
        self,
        project_id: str,
        *,
        status: str | None = None,
        include_canceled: bool = False,
        page: int = 1,
        per_page: int = 50,
        offset: int | None = None,
    ) -> tuple[list[dict], int]:
        """Return ``(rows, total)`` for one project.

        ``include_canceled=False`` (default) filters out rows whose
        denormalised Linear workflow-state type is ``canceled``. Rows
        that have never been synced (``linear_workflow_state_type IS
        NULL``) are always returned regardless of the toggle.
        """
        if page < 1:
            raise ValueError(f"page must be >= 1, got {page}")
        if per_page < 1:
            raise ValueError(f"per_page must be >= 1, got {per_page}")
        if offset is None:
            offset = (page - 1) * per_page
        elif offset < 0:
            raise ValueError(f"offset must be >= 0, got {offset}")

        # Always include rows where the Linear state is NULL (purely
        # local tasks). The canceled filter only excludes rows that have
        # actually been mirrored to a 'canceled' Linear state.
        where = ["project_id = %s"]
        args: list[Any] = [project_id]
        if not include_canceled:
            where.append(
                "(linear_workflow_state_type IS NULL OR linear_workflow_state_type <> 'canceled')"
            )
        if status is not None:
            where.append("status = %s")
            args.append(status)

        where_sql = " AND ".join(where)
        count_rows = await self._execute(
            f"SELECT COUNT(*) AS c FROM {self.TABLE} WHERE {where_sql}",
            tuple(args),
        )
        total = int(count_rows[0]["c"]) if count_rows else 0

        list_args = (*args, per_page, offset)
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE {where_sql} "
            "ORDER BY created_at DESC LIMIT %s OFFSET %s",
            list_args,
        )
        return rows, total

    async def list_summaries_by_project(
        self,
        project_id: str,
        *,
        status: str | None = None,
        include_canceled: bool = False,
        page: int = 1,
        per_page: int = 50,
        offset: int | None = None,
    ) -> tuple[list[dict], int]:
        """Return card summary rows for one project without full task payloads."""
        if page < 1:
            raise ValueError(f"page must be >= 1, got {page}")
        if per_page < 1:
            raise ValueError(f"per_page must be >= 1, got {per_page}")
        if offset is None:
            offset = (page - 1) * per_page
        elif offset < 0:
            raise ValueError(f"offset must be >= 0, got {offset}")

        where = ["project_id = %s"]
        args: list[Any] = [project_id]
        if not include_canceled:
            where.append(
                "(linear_workflow_state_type IS NULL OR linear_workflow_state_type <> 'canceled')"
            )
        if status is not None:
            where.append("status = %s")
            args.append(status)

        where_sql = " AND ".join(where)
        count_rows = await self._execute(
            f"SELECT COUNT(*) AS c FROM {self.TABLE} WHERE {where_sql}",
            tuple(args),
        )
        total = int(count_rows[0]["c"]) if count_rows else 0

        list_args = (*args, per_page, offset)
        rows = await self._execute(
            f"SELECT {self._SUMMARY_COLUMNS} FROM {self.TABLE} WHERE {where_sql} "
            "ORDER BY created_at DESC LIMIT %s OFFSET %s",
            list_args,
        )
        return rows, total

    # ------------------------------------------------------------------
    # Generic update / delete
    # ------------------------------------------------------------------

    async def update(self, task_id: str, **fields: Any) -> dict | None:
        """Update whitelisted columns on a task. Unknown columns are dropped.

        ``updated_at`` is bumped to ``NOW()`` so the kanban can stably
        order recently-edited rows on top. Returns the refreshed row, or
        ``None`` if no row matched.
        """
        clean = {k: v for k, v in fields.items() if k in _ALLOWED_UPDATE_COLUMNS}
        if not clean:
            return await self.get(task_id)

        # Defence in depth: even though every key was matched against
        # the whitelist literal, run the identifier shape check too.
        _validate_column_names(clean.keys())
        set_sql = ", ".join(f"{col} = %s" for col in clean)
        args = (*clean.values(), task_id)
        await self._execute(
            f"UPDATE {self.TABLE} SET {set_sql}, updated_at = NOW() WHERE id = %s",
            args,
        )
        return await self.get(task_id)

    async def delete(self, task_id: str) -> bool:
        """Delete a task. Returns True iff a row was removed."""
        before = await self.get(task_id)
        if before is None:
            return False
        await self._execute(f"DELETE FROM {self.TABLE} WHERE id = %s", (task_id,))
        return True

    # ------------------------------------------------------------------
    # Linear-sync helpers
    # ------------------------------------------------------------------

    async def get_by_linear_issue_id(self, linear_issue_id: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE linear_issue_id = %s",
            (linear_issue_id,),
        )
        return rows[0] if rows else None

    async def upsert_by_linear_issue_id(
        self,
        linear_issue_id: str,
        *,
        project_id: str,
        **fields: Any,
    ) -> dict:
        """Insert or update a task keyed by Linear issue UUID.

        The unique constraint ``uq_tasks_linear_issue_id`` is the
        conflict target. Unknown ``fields`` are silently dropped to stay
        consistent with :meth:`update`; the caller is expected to pass
        the projected payload from the Linear webhook adapter.

        Returns the post-write row.
        """
        allowed = _ALLOWED_UPDATE_COLUMNS | _ALLOWED_UPSERT_EXTRA_COLUMNS
        clean = {k: v for k, v in fields.items() if k in allowed}
        clean.pop("linear_issue_id", None)
        clean.pop("project_id", None)
        # ``id`` is required on INSERT but we never want the caller to
        # update it on conflict — drop it from the update set.
        new_id = clean.pop("id", None)

        existing = await self.get_by_linear_issue_id(linear_issue_id)
        if existing is None:
            # First-time mirror — fabricate a row id if the caller did
            # not supply one. The task id is opaque to Linear so any
            # 36-char UUID is fine; we just need it to be unique.
            import uuid

            task_id = new_id or uuid.uuid4().hex

            insert_cols = [
                "id",
                "project_id",
                "linear_issue_id",
                *clean.keys(),
            ]
            update_cols = [
                "project_id",
                *clean.keys(),
            ]
            _validate_column_names(insert_cols)
            sql = upsert_sql(
                table=self.TABLE,
                insert_columns=insert_cols,
                conflict_columns=["linear_issue_id"],
                update_columns=update_cols,
                dialect=self._dialect,
            )
            args = (task_id, project_id, linear_issue_id, *clean.values())
            await self._execute(sql, args)
        else:
            # Existing row — funnel through ``update`` so the same
            # whitelist + updated_at bump applies. ``project_id`` is
            # part of the upsert key path but not in the update
            # whitelist, so set it directly when it actually changed.
            if existing.get("project_id") != project_id:
                await self._execute(
                    f"UPDATE {self.TABLE} SET project_id = %s WHERE id = %s",
                    (project_id, existing["id"]),
                )
            if clean:
                await self.update(existing["id"], **clean)

        row = await self.get_by_linear_issue_id(linear_issue_id)
        # ``row`` must exist now — the upsert just wrote it.
        assert row is not None
        return row

    async def set_sync_state(
        self,
        task_id: str,
        *,
        sync_status: str,
        error_message: str | None = None,
        linear_issue_id: str | None = None,
        linear_issue_identifier: str | None = None,
        linear_url: str | None = None,
        linear_workflow_state_id: str | None = None,
        linear_workflow_state_type: str | None = None,
        linear_synced_at: datetime | None = None,
    ) -> None:
        """Atomically update the Linear-sync state of one task.

        ``sync_error_message`` is **always** rewritten — supply ``None``
        on a successful sync to clear a previously recorded error. The
        Linear identity columns are only touched when their argument is
        not ``None`` so the caller can patch sync state without losing
        the existing issue mapping.
        """
        sets = ["sync_status = %s", "sync_error_message = %s"]
        args: list[Any] = [sync_status, error_message]
        if linear_issue_id is not None:
            sets.append("linear_issue_id = %s")
            args.append(linear_issue_id)
        if linear_issue_identifier is not None:
            sets.append("linear_issue_identifier = %s")
            args.append(linear_issue_identifier)
        if linear_url is not None:
            sets.append("linear_url = %s")
            args.append(linear_url)
        if linear_workflow_state_id is not None:
            sets.append("linear_workflow_state_id = %s")
            args.append(linear_workflow_state_id)
        if linear_workflow_state_type is not None:
            sets.append("linear_workflow_state_type = %s")
            args.append(linear_workflow_state_type)
        if linear_synced_at is not None:
            sets.append("linear_synced_at = %s")
            args.append(linear_synced_at)

        args.append(task_id)
        await self._execute(
            f"UPDATE {self.TABLE} SET {', '.join(sets)}, updated_at = NOW() WHERE id = %s",
            tuple(args),
        )

    async def delete_by_linear_issue_id(self, linear_issue_id: str) -> bool:
        existing = await self.get_by_linear_issue_id(linear_issue_id)
        if existing is None:
            return False
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE linear_issue_id = %s",
            (linear_issue_id,),
        )
        return True
