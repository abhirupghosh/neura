"""A tiny git stack for the stacked-PR tests: staging <- parent (a.py) <- child (b.py)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from neura.reviews import rebase as rb

A = [f"a line {i}" for i in range(1, 31)]
B = [f"b line {i}" for i in range(1, 31)]


def git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": str(repo),
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
            "GIT_CONFIG_NOSYSTEM": "1",
        },
    )
    return out.stdout.strip()


def write(repo: Path, name: str, lines: list[str]) -> None:
    (repo / name).write_text("\n".join(lines) + "\n")


def commit(repo: Path, msg: str, **files: list[str]) -> str:
    for name, lines in files.items():
        write(repo, name.replace("__", "."), lines)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


def edit(lines: list[str], at: int, text: str) -> list[str]:
    out = list(lines)
    out[at - 1] = text
    return out


class Stack:
    """staging <- parent (a.py) <- child (b.py); the child's review saw parent...child."""

    def __init__(self, root: Path) -> None:
        self.repo = root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "staging")
        self.base0 = commit(self.repo, "base", a__py=A, b__py=B)
        git(self.repo, "checkout", "-q", "-b", "parent")
        self.parent_lines = edit(A, 5, "a parent change")
        self.parent = commit(self.repo, "parent", a__py=self.parent_lines)
        git(self.repo, "checkout", "-q", "-b", "child")
        self.child_lines = edit(B, 10, "b child change")
        self.child = commit(self.repo, "child", b__py=self.child_lines)
        self.prev = rb.ScopeRequest(prev_base=self.parent, prev_head=self.child)

    def checkout(self, ref: str) -> None:
        git(self.repo, "checkout", "-q", ref)

    def squash_parent(self) -> str:
        self.checkout("staging")
        git(self.repo, "merge", "-q", "--squash", "parent")
        return commit(self.repo, "squash parent")

    def merge_parent(self) -> str:
        self.checkout("staging")
        git(self.repo, "merge", "-q", "--no-ff", "-m", "merge parent", "parent")
        return git(self.repo, "rev-parse", "HEAD")

    def rebase_merge_parent(self) -> str:
        self.checkout("staging")
        commit(self.repo, "unrelated staging work", c__py=["c"])
        git(self.repo, "cherry-pick", self.parent)
        return git(self.repo, "rev-parse", "HEAD")

    def rebase_child_onto(self, new_base: str) -> str:
        self.checkout("child")
        git(self.repo, "rebase", "-q", "--onto", new_base, self.parent, "child")
        return git(self.repo, "rev-parse", "HEAD")
