"""Bare-clone management for target repositories."""

from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

_GITHUB_BASE = "https://github.com"


class RepoManager:
    """Manages bare clones of target repositories.

    Bare clones are stored under ``base_path`` keyed by a slug derived from
    the repo URL so that multiple repos can coexist.
    """

    def __init__(self, base_path: Path) -> None:
        self._base_path = base_path
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # URL-based API (original interface, kept for backward compatibility)
    # ------------------------------------------------------------------

    async def ensure_clone(self, repo_url: str) -> Path:
        """Clone *repo_url* as a bare repo if it doesn't exist yet."""
        clone_path = self._clone_path(repo_url)
        with self._lock:
            if clone_path.exists():
                logger.debug("Bare clone already exists at %s", clone_path)
                return clone_path
            clone_path.parent.mkdir(parents=True, exist_ok=True)
        await self._run_git("clone", "--bare", repo_url, str(clone_path))
        logger.info("Created bare clone at %s", clone_path)
        return clone_path

    async def fetch_latest(self, repo_url: str) -> None:
        """Fetch the latest refs for an existing bare clone."""
        clone_path = self._clone_path(repo_url)
        if not clone_path.exists():
            raise FileNotFoundError(f"No bare clone at {clone_path}")
        await self._run_git("-C", str(clone_path), "fetch", "--all", "--prune")
        logger.info("Fetched latest for %s", clone_path)

    async def get_default_branch(self, repo_url: str) -> str:
        """Return the default branch name (e.g. ``main``) for the repo."""
        clone_path = self._clone_path(repo_url)
        if not clone_path.exists():
            raise FileNotFoundError(f"No bare clone at {clone_path}")
        stdout = await self._run_git(
            "-C", str(clone_path), "symbolic-ref", "--short", "HEAD"
        )
        return stdout.strip()

    def _clone_path(self, repo_url: str) -> Path:
        """Derive a filesystem-safe directory name from a repo URL."""
        slug = repo_url.rstrip("/").rsplit("/", 1)[-1]
        if slug.endswith(".git"):
            slug = slug[:-4]
        return self._base_path / f"{slug}.git"

    # ------------------------------------------------------------------
    # Multi-repo API keyed by owner/name (NEURA-305)
    # ------------------------------------------------------------------

    async def ensure_repo_clone(self, owner: str, name: str) -> Path:
        """Clone the GitHub repo ``owner/name`` as a bare clone if absent.

        The bare clone is stored at ``<base_path>/<owner>__<name>.git``.
        If it already exists, a ``git fetch origin`` is performed instead.

        Returns:
            Path to the bare clone directory.
        """
        clone_path = self._repo_clone_path(owner, name)
        with self._lock:
            if clone_path.exists():
                logger.debug("Bare clone exists, fetching: %s", clone_path)
                # Release the lock before the async fetch
                need_fetch = True
            else:
                need_fetch = False
                clone_path.parent.mkdir(parents=True, exist_ok=True)

        if need_fetch:
            await self._run_git("-C", str(clone_path), "fetch", "origin")
            logger.info("Fetched latest for %s/%s", owner, name)
        else:
            repo_url = f"{_GITHUB_BASE}/{owner}/{name}.git"
            await self._run_git("clone", "--bare", repo_url, str(clone_path))
            logger.info("Created bare clone for %s/%s at %s", owner, name, clone_path)

        return clone_path

    async def fetch_repo_latest(self, owner: str, name: str) -> None:
        """Fetch the latest refs from origin for the ``owner/name`` bare clone.

        Raises:
            FileNotFoundError: If the bare clone has not been created yet.
        """
        clone_path = self._repo_clone_path(owner, name)
        if not clone_path.exists():
            raise FileNotFoundError(
                f"No bare clone for {owner}/{name} at {clone_path}"
            )
        await self._run_git("-C", str(clone_path), "fetch", "origin")
        logger.info("Fetched origin for %s/%s", owner, name)

    def _repo_clone_path(self, owner: str, name: str) -> Path:
        """Return the path to the bare clone for ``owner/name``."""
        return self._base_path / f"{owner}__{name}.git"

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------

    @staticmethod
    async def _run_git(*args: str) -> str:
        """Run a git command and return its stdout."""
        proc = await asyncio.create_subprocess_exec(
            "git", *args,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(
                f"git {' '.join(args)} failed (rc={proc.returncode}): {stderr.decode()}"
            )
        return stdout.decode()
