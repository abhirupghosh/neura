"""Git push operations for worktree-based workflows."""

from __future__ import annotations

import asyncio

import structlog

log = structlog.get_logger(__name__)

# Branches that must never be pushed to directly
PROTECTED_BRANCHES = frozenset({"main", "master", "staging", "production", "develop"})

# Transient git errors that warrant retry
_TRANSIENT_EXIT_CODES = {128}


class PushError(Exception):
    """Raised when git push fails."""


class BranchProtectionError(PushError):
    """Raised when attempting to push to a protected branch."""


async def _run_git(*args: str, cwd: str | None = None) -> str:
    """Execute a git command asynchronously.

    Returns stdout on success, raises PushError on failure.
    """
    cmd_args = ["git"]
    if cwd:
        cmd_args.extend(["-C", cwd])
    cmd_args.extend(args)

    proc = await asyncio.create_subprocess_exec(
        *cmd_args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()

    if proc.returncode != 0:
        raise PushError(
            f"git {' '.join(args)} failed (rc={proc.returncode}): "
            f"{stderr.decode().strip()}"
        )
    return stdout.decode().strip()


def _validate_branch_name(branch: str) -> None:
    """Validate branch name is not protected.

    Raises BranchProtectionError for protected branches.
    """
    # Extract the final component for comparison
    branch_base = branch.rsplit("/", 1)[-1] if "/" in branch else branch
    if (
        branch_base.lower() in PROTECTED_BRANCHES
        or branch.lower() in PROTECTED_BRANCHES
    ):
        raise BranchProtectionError(
            f"Cannot push to protected branch '{branch}'. "
            f"Protected branches: {', '.join(sorted(PROTECTED_BRANCHES))}"
        )


async def push_branch(
    worktree_path: str,
    branch: str,
    *,
    force: bool = False,
    retries: int = 3,
    backoff_base: float = 1.0,
) -> str:
    """Push a branch from a worktree to origin.

    Args:
        worktree_path: Path to the git worktree.
        branch: Target branch name on the remote.
        force: If True, uses --force-with-lease (never raw --force).
        retries: Number of retry attempts for transient failures.
        backoff_base: Base seconds for exponential backoff.

    Returns:
        Git push output on success.

    Raises:
        BranchProtectionError: If branch is protected.
        PushError: If push fails after all retries.
    """
    _validate_branch_name(branch)

    push_args = ["push", "origin", f"HEAD:{branch}"]
    if force:
        push_args.insert(1, "--force-with-lease")

    last_error: PushError | None = None
    for attempt in range(1, retries + 1):
        try:
            output = await _run_git(*push_args, cwd=worktree_path)
            log.info(
                "git_push_success",
                branch=branch,
                worktree=worktree_path,
                attempt=attempt,
            )
            return output
        except PushError as exc:
            last_error = exc
            error_msg = str(exc).lower()

            # Don't retry auth failures or rejected pushes
            if "auth" in error_msg or "permission" in error_msg:
                log.error(
                    "git_push_auth_failure",
                    branch=branch,
                    error=str(exc),
                )
                raise PushError(
                    f"Authentication failed pushing to '{branch}'. "
                    "Check SSH keys or token configuration."
                ) from exc

            if "rejected" in error_msg and not force:
                log.error(
                    "git_push_rejected",
                    branch=branch,
                    error=str(exc),
                )
                raise PushError(
                    f"Push to '{branch}' rejected (remote has new commits). "
                    "Pull and merge, or use force=True for "
                    "--force-with-lease."
                ) from exc

            if attempt < retries:
                wait = backoff_base * (2 ** (attempt - 1))
                log.warning(
                    "git_push_retry",
                    branch=branch,
                    attempt=attempt,
                    wait_seconds=wait,
                    error=str(exc),
                )
                await asyncio.sleep(wait)

    raise last_error or PushError(
        f"Push to '{branch}' failed after {retries} attempts"
    )
