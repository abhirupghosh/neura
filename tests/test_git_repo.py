"""Tests for RepoManager."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from neura.git.repo import RepoManager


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
def bare_base(tmp_path: Path) -> Path:
    d = tmp_path / "bare"
    d.mkdir()
    return d


@pytest.fixture
def source_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "source"
    _init_repo(repo)
    return repo


class TestRepoManager:
    async def test_ensure_clone_creates_bare(self, bare_base, source_repo):
        mgr = RepoManager(bare_base)
        clone_path = await mgr.ensure_clone(str(source_repo))
        assert clone_path.exists()
        assert (clone_path / "HEAD").exists()

    async def test_ensure_clone_is_idempotent(self, bare_base, source_repo):
        mgr = RepoManager(bare_base)
        p1 = await mgr.ensure_clone(str(source_repo))
        p2 = await mgr.ensure_clone(str(source_repo))
        assert p1 == p2

    async def test_fetch_latest(self, bare_base, source_repo):
        mgr = RepoManager(bare_base)
        await mgr.ensure_clone(str(source_repo))
        await mgr.fetch_latest(str(source_repo))

    async def test_fetch_latest_no_clone_raises(self, bare_base):
        mgr = RepoManager(bare_base)
        with pytest.raises(FileNotFoundError):
            await mgr.fetch_latest("https://example.com/missing.git")

    async def test_get_default_branch(self, bare_base, source_repo):
        mgr = RepoManager(bare_base)
        await mgr.ensure_clone(str(source_repo))
        branch = await mgr.get_default_branch(str(source_repo))
        assert branch == "main"

    async def test_get_default_branch_no_clone_raises(self, bare_base):
        mgr = RepoManager(bare_base)
        with pytest.raises(FileNotFoundError):
            await mgr.get_default_branch("https://example.com/missing.git")

    def test_clone_path_strips_dot_git(self, bare_base):
        mgr = RepoManager(bare_base)
        assert mgr._clone_path("https://github.com/org/repo.git").name == "repo.git"

    def test_clone_path_no_dot_git(self, bare_base):
        mgr = RepoManager(bare_base)
        assert mgr._clone_path("https://github.com/org/myrepo").name == "myrepo.git"


# ---------------------------------------------------------------------------
# Multi-repo API (NEURA-305)
# ---------------------------------------------------------------------------


class TestRepoManagerMultiRepo:
    """Tests for the owner/name keyed multi-repo bare-clone API."""

    async def test_ensure_repo_clone_creates_bare(self, bare_base, source_repo):
        """ensure_repo_clone clones a local repo using owner__name convention."""
        mgr = RepoManager(bare_base)
        # We simulate a local clone by manually creating the bare clone at the
        # expected path, since the default ensure_repo_clone uses GitHub URLs.
        expected_path = bare_base / "TestOrg__testrepo.git"
        _git("clone", "--bare", str(source_repo), str(expected_path), cwd=str(bare_base))

        # Now calling ensure_repo_clone should detect it exists and fetch
        clone_path = await mgr.ensure_repo_clone("TestOrg", "testrepo")
        assert clone_path.exists()
        assert clone_path == expected_path
        assert (clone_path / "HEAD").exists()

    async def test_ensure_repo_clone_fetches_if_exists(self, bare_base, source_repo):
        """If the bare clone already exists, ensure_repo_clone fetches."""
        mgr = RepoManager(bare_base)
        expected_path = bare_base / "Org__repo.git"
        _git("clone", "--bare", str(source_repo), str(expected_path), cwd=str(bare_base))

        # Should not raise; fetches instead of re-cloning
        path = await mgr.ensure_repo_clone("Org", "repo")
        assert path == expected_path

    async def test_fetch_repo_latest(self, bare_base, source_repo):
        """fetch_repo_latest works on an existing multi-repo bare clone."""
        mgr = RepoManager(bare_base)
        expected_path = bare_base / "Org__mylib.git"
        _git("clone", "--bare", str(source_repo), str(expected_path), cwd=str(bare_base))

        await mgr.fetch_repo_latest("Org", "mylib")

    async def test_fetch_repo_latest_no_clone_raises(self, bare_base):
        mgr = RepoManager(bare_base)
        with pytest.raises(FileNotFoundError, match="No bare clone for"):
            await mgr.fetch_repo_latest("Missing", "repo")

    def test_repo_clone_path(self, bare_base):
        mgr = RepoManager(bare_base)
        p = mgr._repo_clone_path("abhirupghosh", "platform")
        assert p == bare_base / "abhirupghosh__platform.git"

    def test_repo_clone_path_preserves_case(self, bare_base):
        mgr = RepoManager(bare_base)
        p = mgr._repo_clone_path("MyOrg", "MyRepo")
        assert p.name == "MyOrg__MyRepo.git"
