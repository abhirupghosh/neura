"""Tests for WorktreeManager."""
from __future__ import annotations
import shutil
import subprocess
from pathlib import Path
import pytest
from runners.git.worktree import WorktreeInfo, WorktreeManager

def _git(*args: str, cwd: str) -> None:
    subprocess.run(("git", *args), cwd=cwd, capture_output=True, check=True)

def _init_repo(path: Path) -> None:
    path.mkdir(exist_ok=True)
    cwd = str(path)
    _git("init", cwd=cwd)
    _git("symbolic-ref", "HEAD", "refs/heads/main", cwd=cwd)
    _git("config", "user.email", "test@test.com", cwd=cwd)
    _git("config", "user.name", "Test", cwd=cwd)
    (path / "README.md").write_text("hello")
    _git("add", ".", cwd=cwd)
    _git("commit", "-m", "init", cwd=cwd)

@pytest.fixture
def bare_clone(tmp_path: Path) -> Path:
    source = tmp_path / "source"
    _init_repo(source)
    bare = tmp_path / "bare.git"
    _git("clone", "--bare", str(source), str(bare), cwd=str(tmp_path))
    return bare

@pytest.fixture
def wt_base(tmp_path: Path) -> Path:
    d = tmp_path / "worktrees"
    d.mkdir()
    return d

class TestWorktreeManager:
    async def test_create_worktree_new_branch(self, bare_clone, wt_base):
        mgr = WorktreeManager(bare_clone, wt_base)
        wt_path = await mgr.create_worktree("feature-a")
        assert wt_path.exists()
        assert (wt_path / "README.md").exists()

    async def test_create_worktree_existing_branch(self, bare_clone, wt_base):
        mgr = WorktreeManager(bare_clone, wt_base)
        wt_path = await mgr.create_worktree("main")
        assert wt_path.exists()
        assert (wt_path / "README.md").exists()

    async def test_remove_worktree(self, bare_clone, wt_base):
        mgr = WorktreeManager(bare_clone, wt_base)
        wt_path = await mgr.create_worktree("to-remove")
        assert wt_path.exists()
        await mgr.remove_worktree(wt_path)
        assert not wt_path.exists()

    async def test_list_worktrees(self, bare_clone, wt_base):
        mgr = WorktreeManager(bare_clone, wt_base)
        await mgr.create_worktree("list-test")
        wts = await mgr.list_worktrees()
        assert len(wts) >= 2
        branches = [wt.branch for wt in wts]
        assert any("list-test" in b for b in branches)

    async def test_list_worktrees_returns_info(self, bare_clone, wt_base):
        mgr = WorktreeManager(bare_clone, wt_base)
        wt_path = await mgr.create_worktree("info-test")
        wts = await mgr.list_worktrees()
        match = [wt for wt in wts if wt.path == wt_path]
        assert len(match) == 1
        assert match[0].commit
        assert "info-test" in match[0].branch

    async def test_cleanup_stale(self, bare_clone, wt_base):
        mgr = WorktreeManager(bare_clone, wt_base)
        wt_path = await mgr.create_worktree("stale-test")
        shutil.rmtree(wt_path)
        pruned = await mgr.cleanup_stale()
        assert pruned >= 1

    def test_parse_worktree_list_empty(self):
        assert WorktreeManager._parse_worktree_list("") == []

    def test_parse_worktree_list_single(self):
        raw = "worktree /tmp/bare.git\nHEAD abc123\nbranch refs/heads/main\n\n"
        result = WorktreeManager._parse_worktree_list(raw)
        assert len(result) == 1
        assert result[0].path == Path("/tmp/bare.git")
        assert result[0].commit == "abc123"
        assert result[0].branch == "refs/heads/main"

    def test_parse_worktree_list_multiple(self):
        raw = "worktree /tmp/bare.git\nHEAD abc123\nbranch refs/heads/main\n\nworktree /tmp/wt/feat\nHEAD def456\nbranch refs/heads/feat\n"
        result = WorktreeManager._parse_worktree_list(raw)
        assert len(result) == 2
        assert result[1].path == Path("/tmp/wt/feat")
        assert result[1].commit == "def456"
