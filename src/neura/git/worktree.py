"""Git worktree management for agent isolation."""

from __future__ import annotations

import asyncio
import logging
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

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

    async def create_worktree(self, branch_name: str) -> Path:
        """Create a new worktree checked out at *branch_name*."""
        wt_name = f"{branch_name}-{uuid.uuid4().hex[:8]}"
        wt_path = self._worktrees_path / wt_name
        self._worktrees_path.mkdir(parents=True, exist_ok=True)
        if await self._branch_exists(branch_name):
            await self._run_git(
                "-C", str(self._bare_path), "worktree", "add", str(wt_path), branch_name,
            )
        else:
            await self._run_git(
                "-C", str(self._bare_path), "worktree", "add", "-b", branch_name, str(wt_path),
            )
        logger.info("Created worktree at %s for branch %s", wt_path, branch_name)
        return wt_path

    async def create_for_task(self, task: CodingTask) -> Path:
        """Create a worktree for a coding task.

        Creates branch: feat/{issue_id}-{slug}
        """
        slug = task.title.lower().replace(" ", "-")[:30]
        branch_name = task.branch_name or f"feat/{task.issue_id or task.task_id}-{slug}"
        return await self.create_worktree(branch_name)

    async def remove_worktree(self, wt_path: Path) -> None:
        """Remove a worktree by its path."""
        wt_path = wt_path.resolve()
        await self._run_git(
            "-C", str(self._bare_path), "worktree", "remove", "--force", str(wt_path)
        )
        if wt_path.exists():
            shutil.rmtree(wt_path)
        logger.info("Removed worktree at %s", wt_path)

    async def list_worktrees(self) -> list[WorktreeInfo]:
        """List all worktrees associated with the bare clone."""
        stdout = await self._run_git(
            "-C", str(self._bare_path), "worktree", "list", "--porcelain"
        )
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

    async def _branch_exists(self, branch_name: str) -> bool:
        try:
            await self._run_git(
                "-C", str(self._bare_path),
                "rev-parse", "--verify", f"refs/heads/{branch_name}",
            )
            return True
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
    async def _run_git(*args: str) -> str:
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
