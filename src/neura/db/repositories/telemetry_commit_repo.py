"""``telemetry_commits`` writes (project 033, telemetry migration 023_commits).

Idempotent upsert keyed on ``(repo, sha, user_id)``: each reporter has its own row, so
nobody can block or rewrite another user's report. A re-send fills fields the first
report lacked (``session_id``, ``branch``, ``cwd``) but never overwrites a known
value, and keeps the earliest ``committed_at``: the same commit reported by two
clones (or re-reported after a rebase kept the SHA) must not flap. ``tool`` is
upgraded from ``human`` / ``other`` to a named agent when a later report names
one, never the other way."""

from __future__ import annotations

from collections.abc import Sequence

from neura.db.repositories.base import BaseRepository
from neura.telemetry.commits import CommitRecord

_UPSERT = """
INSERT INTO telemetry_commits (
    repo, sha, user_id, tool, session_id, remote_url, branch, cwd, committed_at
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (repo, sha, user_id) DO UPDATE SET
    tool = CASE WHEN telemetry_commits.tool IN ('human', 'other')
                 AND EXCLUDED.tool NOT IN ('human', 'other')
                THEN EXCLUDED.tool ELSE telemetry_commits.tool END,
    -- tool and session move together: a session id is only taken from a report of the
    -- tool that is kept, never grafted onto another harness.
    session_id = CASE
        WHEN telemetry_commits.tool IN ('human', 'other')
         AND EXCLUDED.tool NOT IN ('human', 'other') THEN EXCLUDED.session_id
        WHEN EXCLUDED.tool = telemetry_commits.tool
        THEN coalesce(telemetry_commits.session_id, EXCLUDED.session_id)
        ELSE telemetry_commits.session_id END,
    remote_url = coalesce(telemetry_commits.remote_url, EXCLUDED.remote_url),
    branch = coalesce(telemetry_commits.branch, EXCLUDED.branch),
    cwd = coalesce(telemetry_commits.cwd, EXCLUDED.cwd),
    committed_at = least(telemetry_commits.committed_at, EXCLUDED.committed_at)
"""


class TelemetryCommitRepository(BaseRepository):
    TABLE = "telemetry_commits"

    async def upsert_many(self, records: Sequence[CommitRecord]) -> int:
        """Upsert ``records`` in order (a later duplicate enriches an earlier one exactly as a
        later delivery would); returns how many distinct commits were written."""
        for r in records:
            await self._execute(
                _UPSERT,
                (
                    r.repo,
                    r.sha,
                    r.user_id,
                    r.tool,
                    r.session_id,
                    r.remote_url,
                    r.branch,
                    r.cwd,
                    r.committed_at,
                ),
            )
        return len({(r.repo, r.sha) for r in records})
