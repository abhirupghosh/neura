"""Tests for API authentication and rate limiting (NEURA-310)."""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest

from neura.server.api_auth import RateLimiter, verify_api_token


class TestVerifyApiToken:
    def test_returns_true_when_auth_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When API_AUTH_TOKEN is empty, all tokens are accepted."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test")
        monkeypatch.setenv("API_AUTH_TOKEN", "")
        from neura.config import Settings

        settings = Settings()
        with patch(
            "neura.server.api_auth._get_api_auth_token",
            return_value=settings.API_AUTH_TOKEN,
        ):
            assert verify_api_token("any-token") is True
            assert verify_api_token("") is True

    def test_returns_true_for_matching_token(self) -> None:
        """Correct token returns True."""
        with patch("neura.server.api_auth._get_api_auth_token", return_value="secret-token"):
            assert verify_api_token("secret-token") is True

    def test_returns_false_for_wrong_token(self) -> None:
        """Wrong token returns False."""
        with patch("neura.server.api_auth._get_api_auth_token", return_value="secret-token"):
            assert verify_api_token("wrong-token") is False

    def test_returns_false_for_empty_token_when_configured(self) -> None:
        """Empty token is rejected when a secret is configured."""
        with patch("neura.server.api_auth._get_api_auth_token", return_value="secret-token"):
            assert verify_api_token("") is False


class TestRateLimiter:
    def test_allows_under_limit(self) -> None:
        """Requests under the limit are allowed."""
        limiter = RateLimiter(max_requests=5, window_seconds=60)
        for _ in range(5):
            assert limiter.is_allowed("key1") is True

    def test_rejects_over_limit(self) -> None:
        """Requests exceeding the limit are rejected."""
        limiter = RateLimiter(max_requests=3, window_seconds=60)
        for _ in range(3):
            assert limiter.is_allowed("key1") is True
        assert limiter.is_allowed("key1") is False

    def test_different_keys_are_independent(self) -> None:
        """Each key has its own counter."""
        limiter = RateLimiter(max_requests=2, window_seconds=60)
        assert limiter.is_allowed("key1") is True
        assert limiter.is_allowed("key1") is True
        assert limiter.is_allowed("key1") is False
        # key2 should still be allowed
        assert limiter.is_allowed("key2") is True
        assert limiter.is_allowed("key2") is True

    def test_window_expiry_resets_counter(self) -> None:
        """Timestamps older than the window are pruned."""
        limiter = RateLimiter(max_requests=2, window_seconds=1)
        assert limiter.is_allowed("key1") is True
        assert limiter.is_allowed("key1") is True
        assert limiter.is_allowed("key1") is False

        # Manually age all timestamps past the window
        aged = time.monotonic() - 2.0
        limiter._hits["key1"] = [aged, aged]

        assert limiter.is_allowed("key1") is True

    def test_reset_single_key(self) -> None:
        """Resetting a single key clears only that key."""
        limiter = RateLimiter(max_requests=1, window_seconds=60)
        assert limiter.is_allowed("key1") is True
        assert limiter.is_allowed("key1") is False
        limiter.reset("key1")
        assert limiter.is_allowed("key1") is True

    def test_reset_all_keys(self) -> None:
        """Resetting without a key clears everything."""
        limiter = RateLimiter(max_requests=1, window_seconds=60)
        assert limiter.is_allowed("a") is True
        assert limiter.is_allowed("b") is True
        assert limiter.is_allowed("a") is False
        assert limiter.is_allowed("b") is False
        limiter.reset()
        assert limiter.is_allowed("a") is True
        assert limiter.is_allowed("b") is True
