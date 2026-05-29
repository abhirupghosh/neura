"""Tests for the sandbox provider layer (Project 015 P1).

Two contracts under test:

* **Importability** — ``neura.sandbox`` and its provider modules import cleanly
  with *no* Modal creds / ``modal`` package interaction at module load
  (``modal`` is imported lazily inside methods).
* **``ModalSandboxProvider.run_session``** — with the in-sandbox call boundary
  (:func:`run_codex_in_sandbox`) mocked, it maps a raw result dict onto a
  :class:`SandboxRunResult`; non-``codex`` runtimes short-circuit to an
  ``ok=False`` result without touching Modal.

The provider runs Modal remotely through ``modal.App(...).function(...)`` and a
``with app.run():`` block; we monkeypatch the lazily-imported ``modal`` module
so no real Modal call happens, and assert the in-sandbox body's return is mapped
through faithfully.
"""

from __future__ import annotations

import sys
import types
from typing import Any

import pytest
from pydantic import ValidationError

from neura.config import Settings
from neura.sandbox import (
    ModalSandboxProvider,
    OrchestratorClient,
    OrchestratorClientError,
    SandboxConfig,
    SandboxProvider,
    SandboxRunResult,
)
from neura.sandbox.providers import modal as modal_provider


def _settings() -> Settings:
    return Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test-secret")


def _config(runtime: str = "codex", **overrides: Any) -> SandboxConfig:
    base: dict[str, Any] = {
        "repo_full_name": "abhirupghosh/neura",
        "branch": "neura/code-session-abcd1234",
        "runtime": runtime,
        "actor_user_id": "user-1",
        "prompt": "Add a test.",
    }
    base.update(overrides)
    return SandboxConfig(**base)


class TestImportability:
    def test_package_reexports_present(self) -> None:
        # The package root must re-export the full provider surface.
        assert SandboxProvider is not None
        assert ModalSandboxProvider is not None
        assert OrchestratorClient is not None
        assert OrchestratorClientError is not None
        assert SandboxConfig is not None
        assert SandboxRunResult is not None

    def test_no_modal_at_module_load(self) -> None:
        # Importing the provider module must not import ``modal`` eagerly.
        assert "modal" not in modal_provider.__dict__
        # Constructing the provider needs no creds and no modal package.
        provider = ModalSandboxProvider(settings=_settings())
        assert isinstance(provider, SandboxProvider)


class TestSandboxConfigModel:
    def test_defaults_and_extra_forbidden(self) -> None:
        cfg = _config()
        assert cfg.runtime == "codex"
        assert cfg.github_token is None
        assert cfg.codex_auth_json is None
        with pytest.raises(ValidationError):  # extra="forbid"
            SandboxConfig(
                repo_full_name="a/b",
                branch="b",
                actor_user_id="u",
                prompt="p",
                bogus="x",
            )


class TestRunSession:
    async def test_unsupported_runtime_short_circuits(self) -> None:
        provider = ModalSandboxProvider(settings=_settings())
        result = await provider.run_session(_config(runtime="opencode"))
        assert result.ok is False
        assert result.branch == "neura/code-session-abcd1234"
        assert "not supported" in (result.error or "")

    async def test_codex_run_maps_raw_dict_to_result(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}

        # The in-sandbox body return value, mirroring run_codex_in_sandbox.
        raw = {
            "ok": True,
            "error": None,
            "events": [{"type": "thread.started"}, {"type": "turn.completed"}],
            "last_message": "done",
            "diff_stat": " 1 file changed",
            "pr_url": "https://github.com/x/y/pull/1",
            "cost_usd": 0.42,
        }

        fake_modal = _build_fake_modal(captured, raw)
        monkeypatch.setitem(sys.modules, "modal", fake_modal)

        provider = ModalSandboxProvider(settings=_settings())
        result = await provider.run_session(
            _config(github_token="ght", codex_auth_json='{"tokens": {}}')
        )

        assert isinstance(result, SandboxRunResult)
        assert result.ok is True
        assert result.pr_url == "https://github.com/x/y/pull/1"
        assert result.diff_stat == " 1 file changed"
        assert [e["type"] for e in result.events] == ["thread.started", "turn.completed"]
        assert result.last_message == "done"
        assert result.cost_usd == 0.42
        # The in-sandbox body received the brokered creds + repo coordinates.
        assert captured["kwargs"]["repo_url"].endswith("abhirupghosh/neura.git")
        assert captured["kwargs"]["github_token"] == "ght"
        assert captured["kwargs"]["auth_json"] == '{"tokens": {}}'

    async def test_codex_runtime_failure_surfaces_as_not_ok(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        raw = {
            "ok": False,
            "error": "codex exec exited 1: boom",
            "events": [],
            "last_message": "",
            "diff_stat": "",
            "pr_url": None,
        }
        fake_modal = _build_fake_modal({}, raw)
        monkeypatch.setitem(sys.modules, "modal", fake_modal)

        provider = ModalSandboxProvider(settings=_settings())
        result = await provider.run_session(_config())
        assert result.ok is False
        assert result.error == "codex exec exited 1: boom"

    async def test_modal_infra_error_returns_structured_result(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A provider/infra failure (modal unreachable) must NOT raise — it maps
        # to ok=False with an error string.
        fake_modal = types.ModuleType("modal")

        class _Image:
            @staticmethod
            def debian_slim(**_: Any) -> Any:
                raise RuntimeError("modal unreachable")

        fake_modal.Image = _Image  # type: ignore[attr-defined]

        class _App:
            def __init__(self, *_: Any, **__: Any) -> None:
                pass

        fake_modal.App = _App  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "modal", fake_modal)

        provider = ModalSandboxProvider(settings=_settings())
        result = await provider.run_session(_config())
        assert result.ok is False
        assert "modal sandbox error" in (result.error or "")


def _build_fake_modal(captured: dict[str, Any], raw: dict[str, Any]) -> types.ModuleType:
    """Construct a fake ``modal`` module whose remote call returns ``raw``.

    Mirrors the provider's usage: ``modal.Image.debian_slim(...).apt_install(...)
    .run_commands(...)`` then ``modal.App(name).function(image=, timeout=)(fn)``
    yielding an object with ``.remote.aio(**kwargs)`` invoked inside
    ``with app.run():``.
    """
    fake_modal = types.ModuleType("modal")

    class _Image:
        def apt_install(self, *_: Any) -> _Image:
            return self

        def run_commands(self, *_: Any) -> _Image:
            return self

        @staticmethod
        def debian_slim(**_: Any) -> _Image:
            return _Image()

    class _RunCtx:
        def __enter__(self) -> _RunCtx:
            return self

        def __exit__(self, *_: Any) -> bool:
            return False

    class _Remote:
        async def aio(self, **kwargs: Any) -> dict[str, Any]:
            captured["kwargs"] = kwargs
            return raw

    class _Function:
        remote = _Remote()

    class _App:
        def __init__(self, *_: Any, **__: Any) -> None:
            pass

        def function(self, **_: Any):  # noqa: ANN202 - returns a decorator
            def _decorator(_fn: Any) -> _Function:
                return _Function()

            return _decorator

        def run(self) -> _RunCtx:
            return _RunCtx()

    fake_modal.Image = _Image  # type: ignore[attr-defined]
    fake_modal.App = _App  # type: ignore[attr-defined]
    return fake_modal
