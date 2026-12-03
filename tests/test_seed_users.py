"""Tests for seed_users migration and management script."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _load_module(name: str, path: Path) -> object:
    """Load a Python module by file path (works for files starting with digits)."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_MIGRATIONS_DIR = (
    Path(__file__).resolve().parent.parent / "src" / "neura" / "db" / "migrations" / "versions"
)
_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"


class TestSeedUsersMigration:
    """005_seed_users seeds only the env-configured bootstrap admin."""

    def _load(self) -> object:
        return _load_module("_seed_005", _MIGRATIONS_DIR / "005_seed_users.py")

    def test_no_users_without_bootstrap_env(self, monkeypatch) -> None:
        monkeypatch.delenv("NEURA_BOOTSTRAP_ADMIN_EMAIL", raising=False)
        monkeypatch.delenv("NEURA_BOOTSTRAP_ADMIN_PASSWORD", raising=False)
        assert self._load()._bootstrap_users() == []

    def test_email_without_password_seeds_nothing(self, monkeypatch) -> None:
        monkeypatch.setenv("NEURA_BOOTSTRAP_ADMIN_EMAIL", "admin@example.com")
        monkeypatch.delenv("NEURA_BOOTSTRAP_ADMIN_PASSWORD", raising=False)
        assert self._load()._bootstrap_users() == []

    def test_bootstrap_admin_from_env(self, monkeypatch) -> None:
        monkeypatch.setenv("NEURA_BOOTSTRAP_ADMIN_EMAIL", " admin@example.com ")
        monkeypatch.setenv("NEURA_BOOTSTRAP_ADMIN_PASSWORD", "s3cret-pass")
        mod = self._load()
        [user] = mod._bootstrap_users()
        assert user["email"] == "admin@example.com"
        assert user["password"] == "s3cret-pass"
        assert user["role"] == "admin"
        assert user["id"] == mod._ADMIN_ID

    def test_hash_produces_bcrypt(self) -> None:
        assert self._load()._hash("test-password").startswith("$2b$")

    def test_revision_chain(self) -> None:
        mod = self._load()
        assert mod.revision == "005"
        assert mod.down_revision == "004"


class TestSeedScript:
    """scripts/seed_users.py reads the same bootstrap admin from the environment."""

    def _load(self) -> object:
        return _load_module("_seed_script", _SCRIPTS_DIR / "seed_users.py")

    def test_hash_password_returns_bcrypt(self) -> None:
        assert self._load().hash_password("test").startswith("$2b$")

    def test_seed_users_requires_bootstrap_env(self, monkeypatch) -> None:
        import pytest

        monkeypatch.delenv("NEURA_BOOTSTRAP_ADMIN_EMAIL", raising=False)
        monkeypatch.delenv("NEURA_BOOTSTRAP_ADMIN_PASSWORD", raising=False)
        with pytest.raises(SystemExit):
            self._load().seed_users()

    def test_seed_users_matches_migration(self, monkeypatch) -> None:
        monkeypatch.setenv("NEURA_BOOTSTRAP_ADMIN_EMAIL", "admin@example.com")
        monkeypatch.setenv("NEURA_BOOTSTRAP_ADMIN_PASSWORD", "s3cret-pass")
        script = self._load().seed_users()
        migration = _load_module("_seed_005_check", _MIGRATIONS_DIR / "005_seed_users.py")
        assert [u["email"] for u in script] == [u["email"] for u in migration._bootstrap_users()]
