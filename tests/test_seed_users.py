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
    """Test the 005_seed_users migration logic."""

    def _load(self) -> object:
        return _load_module("_seed_005", _MIGRATIONS_DIR / "005_seed_users.py")

    def test_migration_defines_three_users(self) -> None:
        mod = self._load()
        assert len(mod._USERS) == 3

    def test_migration_user_emails(self) -> None:
        mod = self._load()
        emails = {u["email"] for u in mod._USERS}
        assert emails == {
            "abhirup.ghosh@abhirupghosh.com",
            "test@abhirupghosh.com",
            "agent@abhirupghosh.com",
        }

    def test_migration_roles(self) -> None:
        mod = self._load()
        roles = {u["email"]: u["role"] for u in mod._USERS}
        assert roles["abhirup.ghosh@abhirupghosh.com"] == "admin"
        assert roles["test@abhirupghosh.com"] == "admin"
        assert roles["agent@abhirupghosh.com"] == "agent"

    def test_agent_user_has_default_slot(self) -> None:
        mod = self._load()
        agent = next(u for u in mod._USERS if u["email"] == "agent@abhirupghosh.com")
        assert agent["agent_slot"] == "default"

    def test_hash_produces_bcrypt(self) -> None:
        mod = self._load()
        h = mod._hash("test-password")
        assert h.startswith("$2b$")

    def test_each_user_has_unique_id(self) -> None:
        mod = self._load()
        ids = [u["id"] for u in mod._USERS]
        assert len(ids) == len(set(ids))

    def test_ids_are_fixed_not_random(self) -> None:
        """Fixed UUIDs ensure consistent IDs across environments."""
        mod = self._load()
        ids = [u["id"] for u in mod._USERS]
        # Reload the module and verify IDs are identical (deterministic)
        mod2 = _load_module("_seed_005_reload", _MIGRATIONS_DIR / "005_seed_users.py")
        ids2 = [u["id"] for u in mod2._USERS]
        assert ids == ids2

    def test_revision_chain(self) -> None:
        mod = self._load()
        assert mod.revision == "005"
        assert mod.down_revision == "004"


class TestSeedScript:
    """Test the scripts/seed_users.py management script."""

    def _load(self) -> object:
        return _load_module("_seed_script", _SCRIPTS_DIR / "seed_users.py")

    def test_hash_password_returns_bcrypt(self) -> None:
        mod = self._load()
        h = mod.hash_password("test")
        assert h.startswith("$2b$")

    def test_seed_users_list_has_three_entries(self) -> None:
        mod = self._load()
        assert len(mod.SEED_USERS) == 3

    def test_seed_users_emails_match_migration(self) -> None:
        script = self._load()
        migration = _load_module("_seed_005_check", _MIGRATIONS_DIR / "005_seed_users.py")
        script_emails = {u["email"] for u in script.SEED_USERS}
        migration_emails = {u["email"] for u in migration._USERS}
        assert script_emails == migration_emails
