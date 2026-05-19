"""Tests for ``scripts/user-api-token.py``.

We exercise the script's three actions (show / rotate / revoke) against
a tiny in-memory asyncpg-style stub. No live DB required; the stub captures
SQL + parameters and replays canned ``fetchrow()`` results, so we can assert
which statements ran and that the right rows were mutated.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest


def _load_module(name: str, path: Path) -> Any:
    """Load a Python module from disk by absolute path."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"


def _load_script() -> Any:
    return _load_module("_user_api_token_script", _SCRIPTS_DIR / "user-api-token.py")


class _FakeConn:
    """Minimal asyncpg-compatible connection stub."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.last_sql: str = ""
        self.closed = False
        # The next ``fetchrow()`` call returns this row.
        self.next_row: dict[str, Any] | None = None

    async def fetchrow(self, sql: str, *params: Any) -> dict[str, Any] | None:
        self.calls.append((sql, params))
        self.last_sql = sql
        return self.next_row

    async def execute(self, sql: str, *params: Any) -> None:
        self.calls.append((sql, params))
        self.last_sql = sql

    async def close(self) -> None:
        self.closed = True


class TestShowToken:
    @pytest.mark.asyncio
    async def test_prints_existing_token(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = {
            "id": "uid-1",
            "email": "abhirup.ghosh@abhirupghosh.com",
            "is_active": True,
            "api_token": "abc123",
        }
        rc = await mod.show_token(conn, "abhirup.ghosh@abhirupghosh.com")
        out = capsys.readouterr().out
        assert rc == 0
        assert "user_id=uid-1" in out
        assert "email=abhirup.ghosh@abhirupghosh.com" in out
        assert "status=active" in out
        assert "api_token=abc123" in out

    @pytest.mark.asyncio
    async def test_prints_unset_when_null(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = {
            "id": "uid-2",
            "email": "x@y.com",
            "is_active": True,
            "api_token": None,
        }
        rc = await mod.show_token(conn, "x@y.com")
        out = capsys.readouterr().out
        assert rc == 0
        assert "api_token=<unset>" in out

    @pytest.mark.asyncio
    async def test_inactive_status_surfaces(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = {
            "id": "uid-3",
            "email": "ex@example.com",
            "is_active": False,
            "api_token": "still-here",
        }
        rc = await mod.show_token(conn, "ex@example.com")
        out = capsys.readouterr().out
        assert rc == 0
        assert "status=INACTIVE" in out

    @pytest.mark.asyncio
    async def test_missing_user_exits_nonzero(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = None
        rc = await mod.show_token(conn, "nobody@example.com")
        err = capsys.readouterr().err
        assert rc == 1
        assert "no user found" in err


class TestRotateToken:
    @pytest.mark.asyncio
    async def test_rotates_and_prints_new(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = {
            "id": "uid-1",
            "email": "abhirup.ghosh@abhirupghosh.com",
            "is_active": True,
            "api_token": "old-token",
        }
        rc = await mod.rotate_token(conn, "abhirup.ghosh@abhirupghosh.com")
        captured = capsys.readouterr()
        assert rc == 0
        # Update statement ran with a non-empty token.
        update_calls = [c for c in conn.calls if c[0].lstrip().startswith("UPDATE")]
        assert len(update_calls) == 1
        sql, params = update_calls[0]
        assert "SET api_token = $1" in sql
        new_token = params[0]
        assert isinstance(new_token, str)
        assert len(new_token) == 64  # 32 hex bytes
        # The new token is what got printed.
        assert f"api_token={new_token}" in captured.out
        # The warning lives on stderr so stdout stays parseable.
        assert "WARNING" in captured.err
        assert "401" in captured.err

    @pytest.mark.asyncio
    async def test_rotation_generates_distinct_tokens(self) -> None:
        """Two consecutive rotations must produce different tokens."""
        mod = _load_script()
        tokens: list[str] = []
        for _ in range(2):
            conn = _FakeConn()
            conn.next_row = {
                "id": "uid-1",
                "email": "abhirup@x.com",
                "is_active": True,
                "api_token": None,
            }
            await mod.rotate_token(conn, "abhirup@x.com")
            update_calls = [c for c in conn.calls if c[0].lstrip().startswith("UPDATE")]
            tokens.append(update_calls[0][1][0])
        assert tokens[0] != tokens[1]

    @pytest.mark.asyncio
    async def test_missing_user_exits_nonzero(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = None
        rc = await mod.rotate_token(conn, "nope@x.com")
        err = capsys.readouterr().err
        assert rc == 1
        assert "no user found" in err


class TestRevokeToken:
    @pytest.mark.asyncio
    async def test_clears_token(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = {
            "id": "uid-1",
            "email": "abhirup.ghosh@abhirupghosh.com",
            "is_active": True,
            "api_token": "something",
        }
        rc = await mod.revoke_token(conn, "abhirup.ghosh@abhirupghosh.com")
        out = capsys.readouterr().out
        assert rc == 0
        # NULL set in UPDATE
        update_calls = [c for c in conn.calls if c[0].lstrip().startswith("UPDATE")]
        assert len(update_calls) == 1
        sql, params = update_calls[0]
        assert "SET api_token = NULL" in sql
        # No token value passed — only the id.
        assert params == ("uid-1",)
        assert "REVOKED" in out

    @pytest.mark.asyncio
    async def test_missing_user_exits_nonzero(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = None
        rc = await mod.revoke_token(conn, "nope@x.com")
        err = capsys.readouterr().err
        assert rc == 1
        assert "no user found" in err


class TestCLISurface:
    """Argparse plumbing: ``--email`` required, ``--rotate``/``--revoke``
    are mutually exclusive."""

    def test_email_required(self) -> None:
        mod = _load_script()
        sys_argv = sys.argv
        sys.argv = ["user-api-token.py"]
        try:
            try:
                mod.main()
            except SystemExit as exc:
                # argparse exits with code 2 on missing required arg.
                assert exc.code == 2
            else:
                raise AssertionError("main() should have exited on missing --email")
        finally:
            sys.argv = sys_argv

    def test_rotate_and_revoke_are_mutually_exclusive(self) -> None:
        mod = _load_script()
        sys_argv = sys.argv
        sys.argv = [
            "user-api-token.py",
            "--email",
            "x@y.com",
            "--rotate",
            "--revoke",
        ]
        try:
            try:
                mod.main()
            except SystemExit as exc:
                assert exc.code == 2
            else:
                raise AssertionError("main() should have rejected both flags")
        finally:
            sys.argv = sys_argv

    def test_dispatch_to_show_when_no_action_flag(
        self,
        monkeypatch,
    ) -> None:
        """Without ``--rotate`` / ``--revoke``, ``main`` calls ``show_token``."""
        mod = _load_script()
        called: dict[str, Any] = {}

        async def _fake_show(_conn: Any, email: str) -> int:
            called["which"] = "show"
            called["email"] = email
            return 0

        async def _fake_get_connection() -> _FakeConn:
            return fake_conn

        fake_conn = _FakeConn()
        monkeypatch.setattr(mod, "show_token", _fake_show)
        monkeypatch.setattr(mod, "get_connection", _fake_get_connection)
        sys_argv = sys.argv
        sys.argv = ["user-api-token.py", "--email", "abhirup.ghosh@abhirupghosh.com"]
        try:
            try:
                mod.main()
            except SystemExit as exc:
                assert exc.code == 0
        finally:
            sys.argv = sys_argv
        assert called == {"which": "show", "email": "abhirup.ghosh@abhirupghosh.com"}

    def test_dispatch_to_rotate(
        self,
        monkeypatch,
    ) -> None:
        mod = _load_script()
        called: dict[str, Any] = {}

        async def _fake_rotate(_conn: Any, email: str) -> int:
            called["which"] = "rotate"
            called["email"] = email
            return 0

        async def _fake_get_connection() -> _FakeConn:
            return fake_conn

        fake_conn = _FakeConn()
        monkeypatch.setattr(mod, "rotate_token", _fake_rotate)
        monkeypatch.setattr(mod, "get_connection", _fake_get_connection)
        sys_argv = sys.argv
        sys.argv = ["user-api-token.py", "--email", "u@x.com", "--rotate"]
        try:
            try:
                mod.main()
            except SystemExit as exc:
                assert exc.code == 0
        finally:
            sys.argv = sys_argv
        assert called == {"which": "rotate", "email": "u@x.com"}
