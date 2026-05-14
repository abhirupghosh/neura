"""Tests for ``neura.design_system.config``."""

from __future__ import annotations

import pytest

from neura.design_system.config import (
    DesignSystemSettings,
    get_design_system_settings,
)


@pytest.fixture(autouse=True)
def _clear_design_system_settings_cache():
    get_design_system_settings.cache_clear()
    yield
    get_design_system_settings.cache_clear()


class TestDesignSystemSettings:
    """Tests for the module-scoped settings model."""

    def test_defaults_are_empty_when_env_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Both fields default to empty strings when the env vars are unset."""
        monkeypatch.delenv("DESIGN_SYSTEM_DATABASE_URL", raising=False)
        monkeypatch.delenv("DESIGN_SYSTEM_STORYBOOK_URL", raising=False)
        settings = DesignSystemSettings(_env_file=None)
        assert settings.DESIGN_SYSTEM_DATABASE_URL == ""
        assert settings.DESIGN_SYSTEM_STORYBOOK_URL == ""

    def test_database_url_property_is_none_when_empty(self) -> None:
        """The ``database_url`` property collapses empty strings to ``None``."""
        settings = DesignSystemSettings(_env_file=None)
        assert settings.database_url is None

    def test_storybook_url_property_is_none_when_empty(self) -> None:
        """The ``storybook_url`` property collapses empty strings to ``None``."""
        settings = DesignSystemSettings(_env_file=None)
        assert settings.storybook_url is None

    def test_explicit_values_are_read(self) -> None:
        """Explicit constructor values populate both properties."""
        settings = DesignSystemSettings(
            _env_file=None,
            DESIGN_SYSTEM_DATABASE_URL="postgres://reader:secret@host:5432/ds",
            DESIGN_SYSTEM_STORYBOOK_URL="https://storybook.example.com",
        )
        assert settings.database_url == "postgres://reader:secret@host:5432/ds"
        assert settings.storybook_url == "https://storybook.example.com"

    def test_extra_env_vars_are_ignored(self) -> None:
        """The model has ``extra='ignore'`` so unrelated kwargs do not raise."""
        # Should not raise even when an unknown field is passed.
        settings = DesignSystemSettings(_env_file=None, SOME_OTHER_VAR="x")  # type: ignore[call-arg]
        assert settings.database_url is None


class TestGetDesignSystemSettings:
    """Tests for the cached singleton accessor."""

    def test_returns_same_instance_when_called_repeatedly(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``get_design_system_settings`` is lru-cached, returning a singleton."""
        monkeypatch.delenv("DESIGN_SYSTEM_DATABASE_URL", raising=False)
        monkeypatch.delenv("DESIGN_SYSTEM_STORYBOOK_URL", raising=False)
        first = get_design_system_settings()
        second = get_design_system_settings()
        assert first is second

    def test_reads_env_vars(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Env vars are honored by the cached factory."""
        monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://x")
        monkeypatch.setenv("DESIGN_SYSTEM_STORYBOOK_URL", "https://s.example")
        settings = get_design_system_settings()
        assert settings.database_url == "postgres://x"
        assert settings.storybook_url == "https://s.example"
