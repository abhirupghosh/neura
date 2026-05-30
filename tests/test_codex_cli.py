"""Tests for the ``neura codex`` CLI (Project 015 P2 / NEURA-639).

Exercises argument parsing, local auth.json validation, the consent gate,
and request dispatch with ``httpx`` patched — no real network. Verifies the
CLI reads ``$CODEX_HOME`` and honors ``--auth-file``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from neura.codex import cli


def _args(**kw: Any) -> argparse.Namespace:
    base: dict[str, Any] = {
        "api_url": "https://api.example.com",
        "token": "tok-123",
        "auth_file": None,
        "yes": True,
    }
    base.update(kw)
    return argparse.Namespace(**base)


def _valid_auth() -> dict[str, Any]:
    return {
        "auth_mode": "chatgpt",
        "tokens": {
            "access_token": "a",
            "refresh_token": "r",
            "account_id": "acct-1",
        },
        "last_refresh": "2026-05-20T10:00:00Z",
    }


def _mock_response(status_code: int = 200, payload: dict[str, Any] | None = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload or {"connected": True, "account_id": "acct-1"}
    resp.text = ""
    return resp


class TestAuthPathResolution:
    def test_explicit_auth_file_wins(self) -> None:
        assert cli._codex_auth_path("/tmp/x/auth.json") == Path("/tmp/x/auth.json")

    def test_codex_home_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CODEX_HOME", "/custom/codex")
        assert cli._codex_auth_path(None) == Path("/custom/codex/auth.json")

    def test_default_home(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("CODEX_HOME", raising=False)
        assert cli._codex_auth_path(None) == Path.home() / ".codex" / "auth.json"


class TestConnect:
    def test_missing_file_errors(self, tmp_path: Path) -> None:
        args = _args(auth_file=str(tmp_path / "nope.json"))
        assert cli._run_connect(args) == 1

    def test_non_chatgpt_rejected_locally(self, tmp_path: Path) -> None:
        path = tmp_path / "auth.json"
        path.write_text(json.dumps({"auth_mode": "apikey"}))
        args = _args(auth_file=str(path))
        # No httpx call should happen — validation fails first.
        with patch("httpx.request") as mock_req:
            assert cli._run_connect(args) == 1
            mock_req.assert_not_called()

    def test_happy_path_posts_with_consent(self, tmp_path: Path) -> None:
        path = tmp_path / "auth.json"
        path.write_text(json.dumps(_valid_auth()))
        args = _args(auth_file=str(path))
        with patch("httpx.request", return_value=_mock_response()) as mock_req:
            assert cli._run_connect(args) == 0
        method, url = mock_req.call_args.args
        assert method == "POST"
        assert url == "https://api.example.com/api/codex/credentials"
        body = mock_req.call_args.kwargs["json"]
        assert body["consent"] is True
        assert body["auth_json"]["auth_mode"] == "chatgpt"
        headers = mock_req.call_args.kwargs["headers"]
        assert headers["Authorization"] == "Bearer tok-123"

    def test_consent_prompt_abort(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        path = tmp_path / "auth.json"
        path.write_text(json.dumps(_valid_auth()))
        args = _args(auth_file=str(path), yes=False)
        monkeypatch.setattr("builtins.input", lambda _: "n")
        with patch("httpx.request") as mock_req:
            assert cli._run_connect(args) == 1
            mock_req.assert_not_called()


class TestStatusDisconnect:
    def test_status_get(self) -> None:
        with patch("httpx.request", return_value=_mock_response()) as mock_req:
            assert cli.run_codex_command(_args(codex_command="status")) == 0
        assert mock_req.call_args.args[0] == "GET"

    def test_disconnect_delete(self) -> None:
        payload = {"connected": False, "revoked": True}
        with patch("httpx.request", return_value=_mock_response(payload=payload)) as mock_req:
            assert cli.run_codex_command(_args(codex_command="disconnect")) == 0
        assert mock_req.call_args.args[0] == "DELETE"

    def test_missing_token_errors(self) -> None:
        with pytest.raises(SystemExit):
            cli.run_codex_command(_args(codex_command="status", token=""))

    def test_http_error_status_returns_1(self) -> None:
        resp = _mock_response(status_code=401, payload={"detail": "bad token"})
        with patch("httpx.request", return_value=resp):
            assert cli.run_codex_command(_args(codex_command="status")) == 1
