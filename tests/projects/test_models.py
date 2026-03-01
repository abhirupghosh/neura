"""Tests for the Project Pydantic model and 002 migration metadata."""

from __future__ import annotations

import importlib
import json
import uuid

import pytest
from pydantic import ValidationError

from neura.projects.models import Project


class TestProjectModel:
    """Unit tests for Project model construction and update semantics."""

    def test_create_with_valid_fields(self) -> None:
        p = Project(
            project_slug="my-project",
            linear_project_id="lin-123",
            notion_root_page_id="notion-456",
        )
        assert p.project_slug == "my-project"
        assert p.linear_project_id == "lin-123"
        assert p.notion_root_page_id == "notion-456"
        # UUID auto-generated and valid
        uuid.UUID(p.project_id)

    def test_auto_generated_uuid_is_unique(self) -> None:
        a = Project(
            project_slug="a",
            linear_project_id="lin-1",
            notion_root_page_id="not-1",
        )
        b = Project(
            project_slug="b",
            linear_project_id="lin-2",
            notion_root_page_id="not-2",
        )
        assert a.project_id != b.project_id

    def test_defaults(self) -> None:
        p = Project(
            project_slug="test",
            linear_project_id="lin-1",
            notion_root_page_id="not-1",
        )
        assert p.workspace_root == ""
        assert p.branch_name == ""
        assert p.allowed_notion_page_ids == []
        assert p.repo_bindings == []
        assert p.created_at is not None
        assert p.updated_at is not None

    # -- immutability enforcement ----------------------------------------

    def test_immutability_linear_project_id(self) -> None:
        p = Project(
            project_slug="test",
            linear_project_id="lin-123",
            notion_root_page_id="notion-456",
        )
        with pytest.raises(ValueError, match="linear_project_id is immutable"):
            p.update(linear_project_id="lin-999")

    def test_immutability_notion_root_page_id(self) -> None:
        p = Project(
            project_slug="test",
            linear_project_id="lin-123",
            notion_root_page_id="notion-456",
        )
        with pytest.raises(ValueError, match="notion_root_page_id is immutable"):
            p.update(notion_root_page_id="notion-999")

    def test_same_value_update_allowed(self) -> None:
        """Setting the same value should NOT raise."""
        p = Project(
            project_slug="test",
            linear_project_id="lin-123",
            notion_root_page_id="notion-456",
        )
        updated = p.update(linear_project_id="lin-123")
        assert updated.linear_project_id == "lin-123"

        updated2 = p.update(notion_root_page_id="notion-456")
        assert updated2.notion_root_page_id == "notion-456"

    # -- required field validation ---------------------------------------

    def test_project_slug_required(self) -> None:
        with pytest.raises(ValidationError):
            Project(
                linear_project_id="lin-123",
                notion_root_page_id="notion-456",
            )

    def test_linear_project_id_required(self) -> None:
        with pytest.raises(ValidationError):
            Project(
                project_slug="test",
                notion_root_page_id="notion-456",
            )

    def test_notion_root_page_id_required(self) -> None:
        with pytest.raises(ValidationError):
            Project(
                project_slug="test",
                linear_project_id="lin-123",
            )

    # -- update allowed fields -------------------------------------------

    def test_update_allowed_fields(self) -> None:
        p = Project(
            project_slug="test",
            linear_project_id="lin-123",
            notion_root_page_id="notion-456",
        )
        updated = p.update(project_slug="new-slug")
        assert updated.project_slug == "new-slug"
        # immutable fields unchanged
        assert updated.linear_project_id == "lin-123"
        assert updated.notion_root_page_id == "notion-456"
        # original is unmodified
        assert p.project_slug == "test"

    def test_update_workspace_root(self) -> None:
        p = Project(
            project_slug="test",
            linear_project_id="lin-1",
            notion_root_page_id="not-1",
        )
        updated = p.update(workspace_root="/opt/work")
        assert updated.workspace_root == "/opt/work"

    def test_update_branch_name(self) -> None:
        p = Project(
            project_slug="test",
            linear_project_id="lin-1",
            notion_root_page_id="not-1",
        )
        updated = p.update(branch_name="feature/foo")
        assert updated.branch_name == "feature/foo"

    def test_update_allowed_notion_page_ids(self) -> None:
        p = Project(
            project_slug="test",
            linear_project_id="lin-1",
            notion_root_page_id="not-1",
        )
        updated = p.update(allowed_notion_page_ids=["page-a", "page-b"])
        assert updated.allowed_notion_page_ids == ["page-a", "page-b"]

    # -- JSON serialization round-trip -----------------------------------

    def test_repo_bindings_json(self) -> None:
        bindings = [
            {"name": "repo1", "path": "/repos/repo1", "branch": "main"},
        ]
        p = Project(
            project_slug="test",
            linear_project_id="lin-123",
            notion_root_page_id="notion-456",
            repo_bindings=bindings,
        )
        assert p.repo_bindings == bindings
        # Verify JSON round-trip
        serialized = json.dumps(p.repo_bindings)
        assert json.loads(serialized) == bindings

    def test_model_dump_roundtrip(self) -> None:
        p = Project(
            project_slug="test",
            linear_project_id="lin-1",
            notion_root_page_id="not-1",
            repo_bindings=[{"owner": "acme", "repo": "api"}],
            allowed_notion_page_ids=["pg-1"],
        )
        data = p.model_dump()
        restored = Project(**data)
        assert restored.project_slug == p.project_slug
        assert restored.linear_project_id == p.linear_project_id
        assert restored.notion_root_page_id == p.notion_root_page_id
        assert restored.repo_bindings == p.repo_bindings
        assert restored.allowed_notion_page_ids == p.allowed_notion_page_ids


class TestProjectMigration:
    """Verify migration 002 metadata without running against a real DB."""

    def _load_migration(self):  # noqa: ANN202
        return importlib.import_module("neura.db.migrations.versions.002_add_project")

    def test_migration_revision(self) -> None:
        m = self._load_migration()
        assert m.revision == "002"
        assert m.down_revision == "001"

    def test_upgrade_and_downgrade_exist(self) -> None:
        m = self._load_migration()
        assert callable(m.upgrade)
        assert callable(m.downgrade)
