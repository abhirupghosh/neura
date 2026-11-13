"""Review-test fixtures shared by every WP's tests under tests/reviews."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.reviews.helpers import make_review_inputs


@pytest.fixture(autouse=True)
def _webhook_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings() requires GITHUB_WEBHOOK_SECRET; review tests build it implicitly."""
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")


@pytest.fixture(scope="session")
def review_inputs_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("review-inputs")
    make_review_inputs(root)
    return root


@pytest.fixture(autouse=True)
def _review_inputs(monkeypatch: pytest.MonkeyPatch, review_inputs_root: Path) -> None:
    """``RunnerBridge`` requires the image's baked pack inputs; tests get a small copy."""
    monkeypatch.setenv("NEURA_REVIEW_INPUTS", str(review_inputs_root))
