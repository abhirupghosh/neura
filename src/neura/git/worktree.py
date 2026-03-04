"""Git worktree management for agent isolation."""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from neura.agents.providers.base import CodingTask

logger = logging.getLogger(__name__)


@dataclass
class WorktreeInfo:
    """Metadata about a single worktree."""

    path: Path
    branch: str
    commit: str


class WorktreeManager:
    """Creates and manages git worktrees so each agent runs in isolation."""

    def __init__(self, bare_path: Path, worktrees_path: Path) -> None:
        self._bare_path = bare_path
        self._worktrees_path = worktrees_path
        self._locks: dict[str, asyncio.Lock] = {}
        self._lock_guard = asyncio.Lock()

    async def _get_lock(self, key: str) -> asyncio.Lock:
        """Return a per-worktree lock, creating one if needed."""
        async with self._lock_guard:
            if key not in self._locks:
                self._locks[key] = asyncio.Lock()
            return self._locks[key]

    @staticmethod
    def sanitize_branch_name(raw: str) -> str:
        """Normalise *raw* into a valid, URL-safe git branch name.

        Rules:
        - Lowercase, spaces replaced with hyphens.
        - Strip characters outside ``[a-z0-9/._-]``.
        - Collapse consecutive hyphens into one.
        - Max 100 characters.
        - Strip leading/trailing hyphens and slashes.
        - Returns ``"branch"`` as fallback if result is empty.
        """
        name = raw.lower().replace(" ", "-")
        name = re.sub(r"[^a-z0-9/._-]", "", name)
        name = re.sub(r"-{2,}", "-", name)
        name = name[:100]
        name = name.strip("-/")
        return name or "branch"

    # ------------------------------------------------------------------
    # Original (single-repo) API
    # ------------------------------------------------------------------

    async def create_worktree(self, branch_name: str) -> dict[str, Any]:
        """Create a new worktree checked out at *branch_name*.

        Returns:
            A dict with keys ``worktree_path`` (:class:`~pathlib.Path`),
            ``branch`` (str), ``base_commit`` (str), and
            ``base_branch`` (str).
        """
        branch_name = self.sanitize_branch_name(branch_name)
        lock = await self._get_lock(branch_name)

        async with lock:
            await self._ensure_repo_has_commits(self._bare_path)

            # Capture base state before creating the worktree.
            base_commit = (
                await self._run_git("-C", str(self._bare_path), "rev-parse", "HEAD")
            ).strip()
            try:
                base_branch = (
                    await self._run_git(
                        "-C",
                        str(self._bare_path),
                        "symbolic-ref",
                        "--short",
                        "HEAD",
                    )
                ).strip()
            except RuntimeError:
                base_branch = "HEAD"

            wt_name = f"{branch_name}-{uuid.uuid4().hex[:8]}"
            wt_path = self._worktrees_path / wt_name
            self._worktrees_path.mkdir(parents=True, exist_ok=True)

            if await self._branch_exists(branch_name):
                await self._run_git(
                    "-C",
                    str(self._bare_path),
                    "worktree",
                    "add",
                    str(wt_path),
                    branch_name,
                )
            else:
                await self._run_git(
                    "-C",
                    str(self._bare_path),
                    "worktree",
                    "add",
                    "-b",
                    branch_name,
                    str(wt_path),
                )

        logger.info("Created worktree at %s for branch %s", wt_path, branch_name)
        return {
            "worktree_path": wt_path,
            "branch": branch_name,
            "base_commit": base_commit,
            "base_branch": base_branch,
        }

    async def create_for_task(self, task: CodingTask) -> dict[str, Any]:
        """Create a worktree for a coding task.

        Creates branch: feat/{issue_id}-{slug}

        Returns:
            Same dict as :meth:`create_worktree`.
        """
        slug = task.title.lower().replace(" ", "-")[:30]
        branch_name = task.branch_name or f"feat/{task.issue_id or task.task_id}-{slug}"
        return await self.create_worktree(branch_name)

    async def remove_worktree(self, wt_path: Path) -> None:
        """Remove a worktree by its path.

        Tolerates already-removed directories and git bookkeeping
        errors so callers never need to guard against missing paths.
        """
        wt_path = wt_path.resolve()
        key = str(wt_path)
        lock = await self._get_lock(key)

        async with lock:
            try:
                await self._run_git(
                    "-C",
                    str(self._bare_path),
                    "worktree",
                    "remove",
                    "--force",
                    str(wt_path),
                )
            except RuntimeError:
                logger.warning(
                    "git worktree remove failed for %s — falling back to rmtree",
                    wt_path,
                )

            if wt_path.exists():
                shutil.rmtree(wt_path)

        # Clean up the per-key lock entry.
        async with self._lock_guard:
            self._locks.pop(key, None)

        logger.info("Removed worktree at %s", wt_path)

    async def list_worktrees(self) -> list[WorktreeInfo]:
        """List all worktrees associated with the bare clone."""
        stdout = await self._run_git("-C", str(self._bare_path), "worktree", "list", "--porcelain")
        return self._parse_worktree_list(stdout)

    async def cleanup_stale(self) -> int:
        """Prune worktree bookkeeping for directories that no longer exist."""
        before = await self.list_worktrees()
        await self._run_git("-C", str(self._bare_path), "worktree", "prune")
        after = await self.list_worktrees()
        pruned = len(before) - len(after)
        if pruned:
            logger.info("Pruned %d stale worktree(s)", pruned)
        return pruned

    # ------------------------------------------------------------------
    # Multi-repo worktree API (NEURA-305)
    # ------------------------------------------------------------------

    async def create_for_repo(self, owner: str, name: str, branch: str) -> dict[str, Any]:
        """Create a worktree for a specific ``owner/name`` repository.

        Worktrees are placed under ``<worktrees_path>/<owner>__<name>/<branch>-<uuid>``.
        The bare clone is resolved using the ``{owner}__{name}.git`` convention
        established by :class:`RepoManager`.

        Args:
            owner: Repository owner (e.g. ``abhirupghosh``).
            name: Repository name (e.g. ``platform``).
            branch: Branch to check out (created if it does not exist).

        Returns:
            A dict with keys ``worktree_path``, ``branch``, ``base_commit``,
            and ``base_branch``, consistent with :meth:`create_worktree`.
        """
        bare_path = self._bare_path.parent / f"{owner}__{name}.git"
        repo_wt_dir = self._worktrees_path / f"{owner}__{name}"
        repo_wt_dir.mkdir(parents=True, exist_ok=True)

        # Capture base state.
        base_commit = (await self._run_git("-C", str(bare_path), "rev-parse", "HEAD")).strip()
        try:
            base_branch = (
                await self._run_git(
                    "-C",
                    str(bare_path),
                    "symbolic-ref",
                    "--short",
                    "HEAD",
                )
            ).strip()
        except RuntimeError:
            base_branch = "HEAD"

        wt_name = f"{branch}-{uuid.uuid4().hex[:8]}"
        wt_path = repo_wt_dir / wt_name

        if await self._branch_exists_in(bare_path, branch):
            await self._run_git(
                "-C",
                str(bare_path),
                "worktree",
                "add",
                str(wt_path),
                branch,
            )
        else:
            await self._run_git(
                "-C",
                str(bare_path),
                "worktree",
                "add",
                "-b",
                branch,
                str(wt_path),
            )
        logger.info("Created worktree for %s/%s at %s (branch=%s)", owner, name, wt_path, branch)
        return {
            "worktree_path": wt_path,
            "branch": branch,
            "base_commit": base_commit,
            "base_branch": base_branch,
        }

    async def list_worktrees_for_repo(self, owner: str, name: str) -> list[Path]:
        """List worktree directories for a specific ``owner/name`` repository.

        Returns:
            A list of paths to existing worktree directories.
        """
        repo_wt_dir = self._worktrees_path / f"{owner}__{name}"
        if not repo_wt_dir.exists():
            return []
        return sorted(p for p in repo_wt_dir.iterdir() if p.is_dir())

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    async def _ensure_repo_has_commits(bare_path: Path) -> None:
        """Create an initial empty commit if the repo has no commits yet.

        Uses git plumbing commands so it works in bare repositories
        (where ``git commit`` is unavailable).
        """
        try:
            await WorktreeManager._run_git("-C", str(bare_path), "rev-parse", "HEAD")
        except RuntimeError:
            logger.info(
                "Empty repository detected — creating initial commit in %s",
                bare_path,
            )
            # Create an empty tree, then a commit pointing to it.
            tree_hash = (
                await WorktreeManager._run_git("-C", str(bare_path), "mktree", input_data="")
            ).strip()
            commit_hash = (
                await WorktreeManager._run_git(
                    "-C",
                    str(bare_path),
                    "commit-tree",
                    tree_hash,
                    "-m",
                    "Initial commit",
                )
            ).strip()
            await WorktreeManager._run_git(
                "-C",
                str(bare_path),
                "update-ref",
                "HEAD",
                commit_hash,
            )

    async def _branch_exists(self, branch_name: str) -> bool:
        return await self._branch_exists_in(self._bare_path, branch_name)

    @staticmethod
    async def _branch_exists_in(bare_path: Path, branch_name: str) -> bool:
        try:
            proc = await asyncio.create_subprocess_exec(
                "git",
                "-C",
                str(bare_path),
                "rev-parse",
                "--verify",
                f"refs/heads/{branch_name}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await proc.communicate()
            return proc.returncode == 0
        except RuntimeError:
            return False

    @staticmethod
    def _parse_worktree_list(raw: str) -> list[WorktreeInfo]:
        """Parse ``git worktree list --porcelain`` output."""
        worktrees: list[WorktreeInfo] = []
        path = branch = commit = None
        for line in raw.splitlines():
            if line.startswith("worktree "):
                path = Path(line.split(" ", 1)[1])
            elif line.startswith("HEAD "):
                commit = line.split(" ", 1)[1]
            elif line.startswith("branch "):
                branch = line.split(" ", 1)[1]
            elif line == "" and path is not None:
                worktrees.append(WorktreeInfo(path=path, branch=branch or "", commit=commit or ""))
                path = branch = commit = None
        if path is not None:
            worktrees.append(WorktreeInfo(path=path, branch=branch or "", commit=commit or ""))
        return worktrees

    @staticmethod
    async def _run_git(*args: str, input_data: str | None = None) -> str:
        proc = await asyncio.create_subprocess_exec(
            "git",
            *args,
            stdin=asyncio.subprocess.PIPE if input_data is not None else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdin_bytes = input_data.encode() if input_data is not None else None
        stdout, stderr = await proc.communicate(input=stdin_bytes)
        if proc.returncode != 0:
            raise RuntimeError(
                f"git {' '.join(args)} failed (rc={proc.returncode}): {stderr.decode()}"
            )
        return stdout.decode()
