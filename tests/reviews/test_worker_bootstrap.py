"""Standalone consumer authentication and startup failure cleanup."""

import asyncio
from types import SimpleNamespace

import pytest

from neura.config import Settings
from neura.errors import CredentialDecryptionError
from neura.github import app_auth, crypto
from neura.reviews import handlers, worker


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "setup", "run", "auth"])
async def test_worker_uses_database_app_credentials_and_cleans_up(monkeypatch, failure):
    settings = Settings(
        _env_file=None,
        GITHUB_WEBHOOK_SECRET="test-webhook",
        GITHUB_APP_ID="",
        GITHUB_APP_PRIVATE_KEY="",
    )
    monkeypatch.setattr("neura.config.get_settings", lambda: settings)
    monkeypatch.setattr(app_auth, "get_settings", lambda: settings)
    monkeypatch.setenv("REVIEW_RUNNER", "remote")
    monkeypatch.setattr(crypto, "decrypt_token", lambda value: "test-private-key")
    pool = SimpleNamespace(connected=False, disconnected=False, queries=0)

    async def connect():
        pool.connected = True

    async def disconnect():
        pool.disconnected = True

    async def execute(query, args=()):
        pool.queries += 1
        assert pool.connected and not pool.disconnected
        assert "github_app_config" in query
        if failure == "auth":
            return []
        return [{"app_id": "test-app-id", "private_key": "test-ciphertext"}]

    pool.connect, pool.disconnect, pool.execute = connect, disconnect, execute
    monkeypatch.setattr("neura.db.connection.DatabasePool", lambda **kw: pool)
    monkeypatch.setattr(asyncio.get_running_loop(), "add_signal_handler", lambda *args: None)
    seen = []

    def poster(**kw):
        if failure == "setup":
            raise RuntimeError("setup failure")
        return object()

    monkeypatch.setattr(handlers, "build_poster", poster)
    constructed = []

    class Consumer:
        def __init__(self, **kw):
            constructed.append(True)
            assert kw["runner"].__class__.__name__ == "RemoteRunnerBridge"
            assert kw["reaper"] is None

        exit_code = 0

        def stop(self):
            pass

        async def run_forever(self):
            seen.append(await app_auth.load_app_credentials())
            if failure == "run":
                raise RuntimeError("run failure")

    monkeypatch.setattr(worker, "ReviewWorker", Consumer)
    app_auth.set_config_repo_getter(None)
    try:
        if failure == "auth":
            with pytest.raises(CredentialDecryptionError, match="GITHUB_APP_ID is not configured"):
                await worker._main()
        elif failure:
            with pytest.raises(RuntimeError, match=f"{failure} failure"):
                await worker._main()
        else:
            await worker._main()
        assert pool.disconnected
        if failure == "auth":
            assert not constructed
        assert seen == (
            [] if failure in {"setup", "auth"} else [("test-app-id", "test-private-key")]
        )
        # Shutdown must not leave an auth getter referring to a disconnected pool.
        before = pool.queries
        with pytest.raises(CredentialDecryptionError, match="GITHUB_APP_ID is not configured"):
            await app_auth.load_app_credentials()
        assert pool.queries == before
    finally:
        app_auth.set_config_repo_getter(None)
