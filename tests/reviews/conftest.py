"""Review-test fixtures shared by every WP's tests under tests/reviews."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _webhook_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings() requires GITHUB_WEBHOOK_SECRET; review tests build it implicitly."""
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
