"""Settings for the GitHub user-action tests: throwaway keys, test origins, no network."""

from __future__ import annotations

import pytest

from neura.config import get_settings
from neura.github import user_auth
from tests.github_user.fakes import TEST_FERNET_KEY

SHARED_TOKEN = "shared-proxy-test-token"
CLIENT_ID = "Iv1.testclientid"
CLIENT_SECRET = "fake-client-secret-placeholder"


@pytest.fixture(autouse=True)
def _github_user_settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    monkeypatch.setenv("GITHUB_TOKEN_ENCRYPTION_KEY", TEST_FERNET_KEY)
    monkeypatch.setenv("GITHUB_APP_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("GITHUB_APP_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setenv("API_AUTH_TOKEN", SHARED_TOKEN)
    monkeypatch.setenv("PROXY_IDENTITY_SIGNING_KEY", "fake-dedicated-signing-placeholder")
    monkeypatch.setenv("IDENTITY_OAUTH_PUBLIC_BASE", "https://api.neura.test")
    monkeypatch.setenv("FRONTEND_PUBLIC_URL", "https://neura.test")
    monkeypatch.setenv("REDIS_KEY_PREFIX", "")
    get_settings.cache_clear()
    user_auth.set_config_repo_getter(None)
    yield
    user_auth.set_config_repo_getter(None)
    get_settings.cache_clear()
