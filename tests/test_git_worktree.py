"""Tests for WorktreeManager."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from neura.git.worktree import WorktreeManager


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
        result = await mgr.create_worktree("feature-a")
        wt_path = result["worktree_path"]
        assert wt_path.exists()
        assert (wt_path / "README.md").exists()
        assert result["branch"] == "feature-a"
        assert result["base_commit"]
        assert result["base_branch"]

    async def test_create_worktree_existing_branch(self, bare_clone, wt_base):
        mgr = WorktreeManager(bare_clone, wt_base)
        result = await mgr.create_worktree("main")
        wt_path = result["worktree_path"]
        assert wt_path.exists()
        assert (wt_path / "README.md").exists()

    async def test_remove_worktree(self, bare_clone, wt_base):
        mgr = WorktreeManager(bare_clone, wt_base)
        result = await mgr.create_worktree("to-remove")
        wt_path = result["worktree_path"]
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
        result = await mgr.create_worktree("info-test")
        wt_path = result["worktree_path"]
        wts = await mgr.list_worktrees()
        match = [wt for wt in wts if wt.path == wt_path]
        assert len(match) == 1
        assert match[0].commit
        assert "info-test" in match[0].branch

    async def test_cleanup_stale(self, bare_clone, wt_base):
        mgr = WorktreeManager(bare_clone, wt_base)
        result = await mgr.create_worktree("stale-test")
        wt_path = result["worktree_path"]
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
        raw = (
            "worktree /tmp/bare.git\nHEAD abc123\nbranch refs/heads/main\n\n"
            "worktree /tmp/wt/feat\nHEAD def456\nbranch refs/heads/feat\n"
        )
        result = WorktreeManager._parse_worktree_list(raw)
        assert len(result) == 2
        assert result[1].path == Path("/tmp/wt/feat")
        assert result[1].commit == "def456"


# ---------------------------------------------------------------------------
# Per-repo worktree API (NEURA-305)
# ---------------------------------------------------------------------------


@pytest.fixture
def multi_repo_setup(tmp_path: Path):
    """Set up a bare clone at the owner__name.git path convention."""
    source = tmp_path / "source"
    _init_repo(source)
    # The bare clone lives under <bare_base_parent>/Org__myrepo.git
    bare_base_parent = tmp_path / "bare"
    bare_base_parent.mkdir()
    bare = bare_base_parent / "Org__myrepo.git"
    _git("clone", "--bare", str(source), str(bare), cwd=str(tmp_path))
    wt_base = tmp_path / "worktrees"
    wt_base.mkdir()
    return bare_base_parent, wt_base


class TestWorktreeManagerPerRepo:
    """Tests for create_for_repo and list_worktrees_for_repo."""

    async def test_create_for_repo_new_branch(self, multi_repo_setup):
        bare_base_parent, wt_base = multi_repo_setup
        # We need bare_path to point to a dummy; create_for_repo constructs
        # its own path using bare_path.parent
        bare_path = bare_base_parent / "Org__myrepo.git"
        mgr = WorktreeManager(bare_path, wt_base)
        result = await mgr.create_for_repo("Org", "myrepo", "feature-x")
        wt_path = result["worktree_path"]
        assert wt_path.exists()
        assert (wt_path / "README.md").exists()
        # Should be under the per-repo directory
        assert "Org__myrepo" in str(wt_path)
        assert result["branch"] == "feature-x"
        assert "base_commit" in result
        assert "base_branch" in result

    async def test_create_for_repo_existing_branch(self, multi_repo_setup):
        bare_base_parent, wt_base = multi_repo_setup
        bare_path = bare_base_parent / "Org__myrepo.git"
        mgr = WorktreeManager(bare_path, wt_base)
        result = await mgr.create_for_repo("Org", "myrepo", "main")
        wt_path = result["worktree_path"]
        assert wt_path.exists()
        assert (wt_path / "README.md").exists()

    async def test_list_worktrees_for_repo(self, multi_repo_setup):
        bare_base_parent, wt_base = multi_repo_setup
        bare_path = bare_base_parent / "Org__myrepo.git"
        mgr = WorktreeManager(bare_path, wt_base)

        # Create two worktrees
        await mgr.create_for_repo("Org", "myrepo", "feat-1")
        await mgr.create_for_repo("Org", "myrepo", "feat-2")

        paths = await mgr.list_worktrees_for_repo("Org", "myrepo")
        assert len(paths) == 2
        assert all(p.is_dir() for p in paths)

    async def test_list_worktrees_for_repo_empty(self, multi_repo_setup):
        _, wt_base = multi_repo_setup
        bare_path = Path("/dummy")  # Not used for listing
        mgr = WorktreeManager(bare_path, wt_base)
        paths = await mgr.list_worktrees_for_repo("NoSuch", "repo")
        assert paths == []

    async def test_create_for_repo_directory_structure(self, multi_repo_setup):
        """Verify the directory layout: worktrees/<owner>__<name>/<branch>-<uuid>."""
        bare_base_parent, wt_base = multi_repo_setup
        bare_path = bare_base_parent / "Org__myrepo.git"
        mgr = WorktreeManager(bare_path, wt_base)
        result = await mgr.create_for_repo("Org", "myrepo", "my-branch")
        wt_path = result["worktree_path"]
        assert wt_path.parent == wt_base / "Org__myrepo"
        assert wt_path.name.startswith("my-branch-")
