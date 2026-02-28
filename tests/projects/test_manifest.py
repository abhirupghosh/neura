"""Tests for the project manifest reader/writer."""

from __future__ import annotations

from pathlib import Path

import pytest

from neura.projects.manifest import (
    ManifestError,
    ProjectManifest,
    RepoBinding,
    read_manifest,
    write_manifest,
)


class TestManifestRoundTrip:
    def test_write_then_read_roundtrip(self, tmp_path: Path) -> None:
        manifest = ProjectManifest(
            project_id="test-uuid-123",
            linear_project_id="lin-456",
            notion_root_page_id="notion-789",
            repos=[RepoBinding(name="repo1", path="repos/repo1", branch="main")],
            notion_sources=["page-1", "page-2"],
        )
        write_manifest(tmp_path, manifest)
        loaded = read_manifest(tmp_path)
        assert loaded.project_id == manifest.project_id
        assert loaded.linear_project_id == manifest.linear_project_id
        assert loaded.notion_root_page_id == manifest.notion_root_page_id
        assert len(loaded.repos) == 1
        assert loaded.repos[0].name == "repo1"
        assert loaded.repos[0].path == "repos/repo1"
        assert loaded.repos[0].branch == "main"
        assert loaded.notion_sources == ["page-1", "page-2"]


class TestManifestValidation:
    def test_missing_project_id_rejected(self, tmp_path: Path) -> None:
        manifest_dir = tmp_path / ".neura"
        manifest_dir.mkdir()
        (manifest_dir / "project.yaml").write_text(
            "linear_project_id: lin-123\nnotion_root_page_id: n-456\n"
        )
        with pytest.raises(ManifestError, match="project_id"):
            read_manifest(tmp_path)

    def test_missing_linear_project_id_rejected(self, tmp_path: Path) -> None:
        manifest_dir = tmp_path / ".neura"
        manifest_dir.mkdir()
        (manifest_dir / "project.yaml").write_text(
            "project_id: p-123\nnotion_root_page_id: n-456\n"
        )
        with pytest.raises(ManifestError, match="linear_project_id"):
            read_manifest(tmp_path)

    def test_invalid_yaml_raises_error(self, tmp_path: Path) -> None:
        manifest_dir = tmp_path / ".neura"
        manifest_dir.mkdir()
        (manifest_dir / "project.yaml").write_text("{{invalid yaml content!!")
        with pytest.raises(ManifestError, match="Invalid YAML"):
            read_manifest(tmp_path)

    def test_non_mapping_yaml_raises_error(self, tmp_path: Path) -> None:
        manifest_dir = tmp_path / ".neura"
        manifest_dir.mkdir()
        (manifest_dir / "project.yaml").write_text("- item1\n- item2\n")
        with pytest.raises(ManifestError, match="YAML mapping"):
            read_manifest(tmp_path)


class TestManifestDirectoryCreation:
    def test_auto_creates_neura_directory(self, tmp_path: Path) -> None:
        manifest = ProjectManifest(
            project_id="test-uuid",
            linear_project_id="lin-123",
            notion_root_page_id="notion-456",
        )
        assert not (tmp_path / ".neura").exists()
        write_manifest(tmp_path, manifest)
        assert (tmp_path / ".neura").exists()
        assert (tmp_path / ".neura" / "project.yaml").exists()

    def test_manifest_not_found(self, tmp_path: Path) -> None:
        with pytest.raises(ManifestError, match="not found"):
            read_manifest(tmp_path)
