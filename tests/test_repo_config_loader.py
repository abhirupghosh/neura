"""Tests for repository config loader (NEURA-304)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from neura.repos.config_loader import RepoConfig, load_all_configs, load_repo_config

# ---------------------------------------------------------------------------
# RepoConfig dataclass
# ---------------------------------------------------------------------------


class TestRepoConfig:
    def test_full_name(self) -> None:
        cfg = RepoConfig(owner="Org", name="repo")
        assert cfg.full_name == "Org/repo"

    def test_slug(self) -> None:
        cfg = RepoConfig(owner="Org", name="repo")
        assert cfg.slug == "Org__repo"

    def test_defaults(self) -> None:
        cfg = RepoConfig(owner="O", name="R")
        assert cfg.default_branch == "main"
        assert cfg.default_provider == "claude"
        assert cfg.auto_merge is False
        assert cfg.labels == []


# ---------------------------------------------------------------------------
# load_repo_config
# ---------------------------------------------------------------------------


class TestLoadRepoConfig:
    def test_loads_valid_yaml(self, tmp_path: Path) -> None:
        data = {
            "owner": "abhirupghosh",
            "name": "platform",
            "default_branch": "main",
            "default_provider": "claude",
            "auto_merge": False,
            "labels": ["backend", "api"],
        }
        cfg_file = tmp_path / "neura.yaml"
        cfg_file.write_text(yaml.dump(data))

        cfg = load_repo_config(cfg_file)
        assert cfg.owner == "abhirupghosh"
        assert cfg.name == "platform"
        assert cfg.default_branch == "main"
        assert cfg.default_provider == "claude"
        assert cfg.auto_merge is False
        assert cfg.labels == ["backend", "api"]

    def test_loads_with_defaults(self, tmp_path: Path) -> None:
        data = {"owner": "Org", "name": "lib"}
        cfg_file = tmp_path / "lib.yaml"
        cfg_file.write_text(yaml.dump(data))

        cfg = load_repo_config(cfg_file)
        assert cfg.default_branch == "main"
        assert cfg.default_provider == "claude"
        assert cfg.auto_merge is False
        assert cfg.labels == []

    def test_auto_merge_true(self, tmp_path: Path) -> None:
        data = {"owner": "O", "name": "R", "auto_merge": True}
        cfg_file = tmp_path / "r.yaml"
        cfg_file.write_text(yaml.dump(data))

        cfg = load_repo_config(cfg_file)
        assert cfg.auto_merge is True

    def test_raises_on_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            load_repo_config(tmp_path / "nonexistent.yaml")

    def test_raises_on_invalid_yaml_mapping(self, tmp_path: Path) -> None:
        cfg_file = tmp_path / "bad.yaml"
        cfg_file.write_text("- item1\n- item2\n")
        with pytest.raises(TypeError, match="Expected a YAML mapping"):
            load_repo_config(cfg_file)

    def test_raises_on_missing_required_field(self, tmp_path: Path) -> None:
        data = {"owner": "Org"}  # missing 'name'
        cfg_file = tmp_path / "incomplete.yaml"
        cfg_file.write_text(yaml.dump(data))
        with pytest.raises(KeyError):
            load_repo_config(cfg_file)


# ---------------------------------------------------------------------------
# load_all_configs
# ---------------------------------------------------------------------------


class TestLoadAllConfigs:
    def test_loads_all_yaml_files(self, tmp_path: Path) -> None:
        for name in ["alpha", "beta", "gamma"]:
            (tmp_path / f"{name}.yaml").write_text(yaml.dump({"owner": "O", "name": name}))

        configs = load_all_configs(tmp_path)
        assert len(configs) == 3
        names = [c.name for c in configs]
        assert "alpha" in names
        assert "beta" in names
        assert "gamma" in names

    def test_ignores_non_yaml_files(self, tmp_path: Path) -> None:
        (tmp_path / "repo.yaml").write_text(yaml.dump({"owner": "O", "name": "R"}))
        (tmp_path / "notes.txt").write_text("not yaml config")

        configs = load_all_configs(tmp_path)
        assert len(configs) == 1
        assert configs[0].name == "R"

    def test_returns_empty_for_empty_dir(self, tmp_path: Path) -> None:
        configs = load_all_configs(tmp_path)
        assert configs == []

    def test_raises_on_missing_dir(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            load_all_configs(tmp_path / "no-such-dir")

    def test_sorted_output(self, tmp_path: Path) -> None:
        # Files are loaded in sorted filename order
        (tmp_path / "z-repo.yaml").write_text(yaml.dump({"owner": "O", "name": "z"}))
        (tmp_path / "a-repo.yaml").write_text(yaml.dump({"owner": "O", "name": "a"}))

        configs = load_all_configs(tmp_path)
        assert configs[0].name == "a"
        assert configs[1].name == "z"

    def test_propagates_error_on_bad_yaml(self, tmp_path: Path) -> None:
        (tmp_path / "good.yaml").write_text(yaml.dump({"owner": "O", "name": "good"}))
        (tmp_path / "bad.yaml").write_text("- list\n- not mapping\n")
        with pytest.raises(TypeError):
            load_all_configs(tmp_path)


# ---------------------------------------------------------------------------
# Integration: load the actual repo configs shipped in the project
# ---------------------------------------------------------------------------


class TestActualRepoConfigs:
    """Verify the YAML files shipped in the repos/ directory are valid."""

    def test_load_shipped_configs(self) -> None:
        repos_dir = Path(__file__).resolve().parent.parent / "repos"
        if not repos_dir.is_dir():
            pytest.skip("repos/ directory not present at project root")

        configs = load_all_configs(repos_dir)
        assert len(configs) >= 3
        full_names = {c.full_name for c in configs}
        assert "abhirupghosh/platform" in full_names
        assert "abhirupghosh/neura-web" in full_names
        assert "abhirupghosh/neura" in full_names
