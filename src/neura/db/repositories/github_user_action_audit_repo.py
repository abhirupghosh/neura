"""Audit log of GitHub write actions Neura performed as a user (``github_user_action_audit``).

One row per attempted action, success or failure, in the shape of
``sales_mcp_audit_log``. ``detail`` is non-sensitive metadata only: callers must
never pass tokens or comment bodies (record ``body_chars`` instead).
"""

from __future__ import annotations

import json
from typing import Any, Literal

from neura.db.repositories.base import BaseRepository

AuditOutcome = Literal["ok", "rejected", "error"]


class GitHubUserActionAuditRepository(BaseRepository):
    """Append-only writer for the GitHub user-action audit log."""

    TABLE = "github_user_action_audit"

    async def record(
        self,
        *,
        user_id: str,
        github_login: str | None,
        action: str,
        repo: str | None,
        pr_number: int | None,
        target: str | None,
        outcome: AuditOutcome,
        status_code: int | None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        """Append one audit row."""
        await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(user_id, github_login, action, repo, pr_number, target, outcome, status_code, "
            "detail) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)",
            (
                user_id,
                github_login,
                action,
                repo,
                pr_number,
                target,
                outcome,
                status_code,
                json.dumps(detail or {}),
            ),
        )
