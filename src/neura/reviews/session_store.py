"""CLI session archives for review agents (LIVE-CONTRACT section 5).

Archives (``tar.zst`` bytes produced in the review sandbox by neura-review's
``runner/session.py``) live on the app sandbox disk under
``REVIEW_SESSION_DIR`` (default ``/var/lib/neura-review/sessions``) as
``<cli_session_id>/<turn>.tar.zst``, written atomically with mode 0600. The
``review_sessions`` row holds the path and sha256; a read whose bytes do not
match marks the session ``broken`` so the next turn rolls over (5.5).
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog

from neura.db.models.review import NewReviewSession
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.reviews.limits import rate_caps

log = structlog.get_logger(__name__)

DEFAULT_SESSION_DIR = "/var/lib/neura-review/sessions"
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class SessionArchiveError(RuntimeError):
    """An archive is missing, outside the store, or fails its checksum."""


@dataclass
class SessionStore:
    sessions_repo: Any
    root: Path | None = None
    tenant_id: str = DEFAULT_TENANT_ID

    def __post_init__(self) -> None:
        if self.root is None:
            self.root = Path(os.environ.get("REVIEW_SESSION_DIR") or DEFAULT_SESSION_DIR)

    # ------------------------------------------------------------- files

    def _path(self, cli_session_id: str, turn: int) -> Path:
        if not _SAFE_ID.match(cli_session_id) or cli_session_id in {".", ".."}:
            raise SessionArchiveError(f"unsafe session id {cli_session_id!r}")
        if turn < 0:
            raise SessionArchiveError("turn must be >= 0")
        assert self.root is not None
        return self.root / cli_session_id / f"{turn}.tar.zst"

    def write_archive(self, cli_session_id: str, turn: int, data: bytes) -> tuple[str, str]:
        path = self._path(cli_session_id, turn)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        return str(path), hashlib.sha256(data).hexdigest()

    def read_archive(self, path: str, sha256: str) -> bytes:
        assert self.root is not None
        resolved = Path(path).resolve()
        if self.root.resolve() not in resolved.parents:
            raise SessionArchiveError("archive path is outside the session store")
        try:
            data = resolved.read_bytes()
        except OSError as exc:
            raise SessionArchiveError(f"archive unreadable: {exc}") from exc
        if hashlib.sha256(data).hexdigest() != sha256:
            raise SessionArchiveError("archive checksum mismatch")
        return data

    # -------------------------------------------------------------- rows

    async def active(self, repo: str, pr_number: int) -> dict[str, Any] | None:
        return await self.sessions_repo.active(repo, pr_number, tenant_id=self.tenant_id)

    async def start(
        self,
        *,
        repo: str,
        pr_number: int,
        reviewer: str,
        cli_session_id: str,
        head_sha: str,
        archive: bytes,
        origin_run_id: str | None = None,
        context_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Turn 0 of a new session (rolls over any active one)."""
        path, digest = self.write_archive(cli_session_id, 0, archive)
        return await self.sessions_repo.start(
            NewReviewSession(
                repo=repo,
                pr_number=pr_number,
                reviewer=reviewer,  # type: ignore[arg-type]
                cli_session_id=cli_session_id,
                head_sha=head_sha,
                archive_path=path,
                archive_sha256=digest,
                origin_run_id=origin_run_id,
                context_tokens=context_tokens,
            ),
            tenant_id=self.tenant_id,
        )

    async def append_turn(
        self,
        session: dict[str, Any],
        *,
        head_sha: str,
        archive: bytes,
        context_tokens: int | None = None,
    ) -> bool:
        turn = int(session["turn"]) + 1
        path, digest = self.write_archive(session["cli_session_id"], turn, archive)
        return await self.sessions_repo.advance(
            session["id"],
            turn=turn,
            head_sha=head_sha,
            archive_path=path,
            archive_sha256=digest,
            context_tokens=context_tokens,
            tenant_id=self.tenant_id,
        )

    async def load(self, session: dict[str, Any]) -> bytes | None:
        """The active archive, or None after marking the session ``broken``."""
        try:
            return self.read_archive(session["archive_path"], session["archive_sha256"])
        except SessionArchiveError:
            log.warning("reviews.session_broken", session_id=session.get("id"), exc_info=True)
            await self.sessions_repo.set_status(session["id"], "broken", tenant_id=self.tenant_id)
            return None

    @staticmethod
    def needs_rollover(session: dict[str, Any], *, max_context: int | None = None) -> bool:
        limit = max_context if max_context is not None else rate_caps().session_max_context
        tokens = session.get("context_tokens")
        return session.get("status") != "active" or (isinstance(tokens, int) and tokens > limit)
