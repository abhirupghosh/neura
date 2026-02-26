"""Bare-clone management for target repositories."""

from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path

logger = logging.getLogger(__name__)


class RepoManager:
    """Manages bare clones of target repositories.

    Bare clones are stored under ``base_path`` keyed by a slug derived from
    the repo URL so that multiple repos can coexist.
    """

    def __init__(self, base_path: Path) -> None:
        self._base_path = base_path
        self._lock = threading.Lock()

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
