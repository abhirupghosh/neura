"""Tests for ``scripts/user-api-token.py``.

We exercise the script's three actions (list / create / revoke) against
a tiny in-memory asyncpg-style stub. No live DB required; the stub captures
SQL + parameters and replays canned results.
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
        self.next_row: dict[str, Any] | None = None
        self.row_queue: list[dict[str, Any] | None] = []
        self.fetch_rows: list[dict[str, Any]] = []
        self.fetchval_value: Any = 0

    async def fetchrow(self, sql: str, *params: Any) -> dict[str, Any] | None:
        self.calls.append((sql, params))
        self.last_sql = sql
        if self.row_queue:
            return self.row_queue.pop(0)
        return self.next_row

    async def fetch(self, sql: str, *params: Any) -> list[dict[str, Any]]:
        self.calls.append((sql, params))
        self.last_sql = sql
        return list(self.fetch_rows)

    async def fetchval(self, sql: str, *params: Any) -> Any:
        self.calls.append((sql, params))
        self.last_sql = sql
        return self.fetchval_value

    async def execute(self, sql: str, *params: Any) -> None:
        self.calls.append((sql, params))
        self.last_sql = sql

    async def close(self) -> None:
        self.closed = True


def _user_row(
    *,
    user_id: str = "uid-1",
    email: str = "abhirup.ghosh@abhirupghosh.com",
    is_active: bool = True,
) -> dict[str, Any]:
    return {"id": user_id, "email": email, "is_active": is_active}


class TestListTokens:
    @pytest.mark.asyncio
    async def test_prints_fingerprints_not_raw(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = _user_row()
        conn.fetch_rows = [
            {
                "id": "tok-1",
                "name": "Laptop",
                "fingerprint": "abcdef123456",
                "issued_at": "2026-08-14",
                "last_used_at": None,
            }
        ]
        rc = await mod.list_tokens(conn, "abhirup.ghosh@abhirupghosh.com")
        out = capsys.readouterr().out
        assert rc == 0
        assert "user_id=uid-1" in out
        assert "email=abhirup.ghosh@abhirupghosh.com" in out
        assert "status=active" in out
        assert "tokens=1" in out
        assert "fingerprint=abcdef123456" in out
        assert "api_token=" not in out

    @pytest.mark.asyncio
    async def test_prints_none_when_empty(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = _user_row(user_id="uid-2", email="x@y.com")
        conn.fetch_rows = []
        rc = await mod.list_tokens(conn, "x@y.com")
        out = capsys.readouterr().out
        assert rc == 0
        assert "tokens=<none>" in out

    @pytest.mark.asyncio
    async def test_inactive_status_surfaces(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = _user_row(user_id="uid-3", email="ex@example.com", is_active=False)
        conn.fetch_rows = []
        rc = await mod.list_tokens(conn, "ex@example.com")
        out = capsys.readouterr().out
        assert rc == 0
        assert "status=INACTIVE" in out

    @pytest.mark.asyncio
    async def test_missing_user_exits_nonzero(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = None
        rc = await mod.list_tokens(conn, "nobody@example.com")
        err = capsys.readouterr().err
        assert rc == 1
        assert "no user found" in err


class TestCreateToken:
    @pytest.mark.asyncio
    async def test_creates_and_prints_new(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = _user_row()
        conn.fetchval_value = 0
        rc = await mod.create_token(conn, "abhirup.ghosh@abhirupghosh.com", "Laptop")
        captured = capsys.readouterr()
        assert rc == 0
        insert_calls = [c for c in conn.calls if c[0].lstrip().startswith("INSERT")]
        assert len(insert_calls) == 1
        sql, params = insert_calls[0]
        assert "INSERT INTO user_api_tokens" in sql
        assert params[1] == "uid-1"
        assert params[2] == "Laptop"
        digest = params[3]
        assert len(digest) == 64
        assert "api_token=" in captured.out
        assert "fingerprint=" in captured.out
        assert "WARNING" not in captured.err

    @pytest.mark.asyncio
    async def test_create_generates_distinct_tokens(self) -> None:
        mod = _load_script()
        tokens: list[str] = []
        for _ in range(2):
            conn = _FakeConn()
            conn.next_row = _user_row(email="abhirup@x.com")
            conn.fetchval_value = 0
            await mod.create_token(conn, "abhirup@x.com", "")
            insert_calls = [c for c in conn.calls if c[0].lstrip().startswith("INSERT")]
            tokens.append(insert_calls[0][1][3])
        assert tokens[0] != tokens[1]

    @pytest.mark.asyncio
    async def test_missing_user_exits_nonzero(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = None
        rc = await mod.create_token(conn, "nope@x.com", "")
        err = capsys.readouterr().err
        assert rc == 1
        assert "no user found" in err

    @pytest.mark.asyncio
    async def test_cap_exits_nonzero(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = _user_row()
        conn.fetchval_value = 10
        rc = await mod.create_token(conn, "abhirup.ghosh@abhirupghosh.com", "")
        err = capsys.readouterr().err
        assert rc == 1
        assert "already has 10" in err
        assert not any(c[0].lstrip().startswith("INSERT") for c in conn.calls)


class TestRevokeToken:
    @pytest.mark.asyncio
    async def test_revokes_named_token(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.row_queue = [
            _user_row(),
            {
                "id": "tok-1",
                "token_hash": "a" * 64,
                "revoked_at": None,
            },
            {"api_token": None},
        ]
        rc = await mod.revoke_token(conn, "abhirup.ghosh@abhirupghosh.com", "tok-1")
        out = capsys.readouterr().out
        assert rc == 0
        update_calls = [c for c in conn.calls if c[0].lstrip().startswith("UPDATE")]
        assert any("user_api_tokens" in sql for sql, _ in update_calls)
        assert "REVOKED" in out
        assert "tok-1" in out

    @pytest.mark.asyncio
    async def test_missing_user_exits_nonzero(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.next_row = None
        rc = await mod.revoke_token(conn, "nope@x.com", "tok-1")
        err = capsys.readouterr().err
        assert rc == 1
        assert "no user found" in err

    @pytest.mark.asyncio
    async def test_missing_token_exits_nonzero(self, capsys) -> None:
        mod = _load_script()
        conn = _FakeConn()
        conn.row_queue = [_user_row(), None]
        rc = await mod.revoke_token(conn, "abhirup.ghosh@abhirupghosh.com", "missing")
        err = capsys.readouterr().err
        assert rc == 1
        assert "not found" in err


class TestCLISurface:
    """Argparse plumbing: ``--email`` required, action flags exclusive."""

    def test_email_required(self) -> None:
        mod = _load_script()
        sys_argv = sys.argv
        sys.argv = ["user-api-token.py"]
        try:
            try:
                mod.main()
            except SystemExit as exc:
                assert exc.code == 2
            else:
                raise AssertionError("main() should have exited on missing --email")
        finally:
            sys.argv = sys_argv

    def test_create_and_revoke_are_mutually_exclusive(self) -> None:
        mod = _load_script()
        sys_argv = sys.argv
        sys.argv = [
            "user-api-token.py",
            "--email",
            "x@y.com",
            "--create",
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

    def test_revoke_requires_token_id(self) -> None:
        mod = _load_script()
        sys_argv = sys.argv
        sys.argv = ["user-api-token.py", "--email", "x@y.com", "--revoke"]
        try:
            try:
                mod.main()
            except SystemExit as exc:
                assert exc.code == 2
            else:
                raise AssertionError("main() should have required --token-id")
        finally:
            sys.argv = sys_argv

    def test_dispatch_to_list_when_no_action_flag(
        self,
        monkeypatch,
    ) -> None:
        mod = _load_script()
        called: dict[str, Any] = {}

        async def _fake_list(_conn: Any, email: str) -> int:
            called["which"] = "list"
            called["email"] = email
            return 0

        async def _fake_get_connection() -> _FakeConn:
            return fake_conn

        fake_conn = _FakeConn()
        monkeypatch.setattr(mod, "list_tokens", _fake_list)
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
        assert called == {"which": "list", "email": "abhirup.ghosh@abhirupghosh.com"}

    def test_dispatch_to_create(
        self,
        monkeypatch,
    ) -> None:
        mod = _load_script()
        called: dict[str, Any] = {}

        async def _fake_create(_conn: Any, email: str, name: str) -> int:
            called["which"] = "create"
            called["email"] = email
            called["name"] = name
            return 0

        async def _fake_get_connection() -> _FakeConn:
            return fake_conn

        fake_conn = _FakeConn()
        monkeypatch.setattr(mod, "create_token", _fake_create)
        monkeypatch.setattr(mod, "get_connection", _fake_get_connection)
        sys_argv = sys.argv
        sys.argv = [
            "user-api-token.py",
            "--email",
            "u@x.com",
            "--create",
            "--name",
            "laptop",
        ]
        try:
            try:
                mod.main()
            except SystemExit as exc:
                assert exc.code == 0
        finally:
            sys.argv = sys_argv
        assert called == {"which": "create", "email": "u@x.com", "name": "laptop"}

    def test_rotate_alias_dispatches_to_create(
        self,
        monkeypatch,
    ) -> None:
        mod = _load_script()
        called: dict[str, Any] = {}

        async def _fake_create(_conn: Any, email: str, name: str) -> int:
            called["which"] = "create"
            called["email"] = email
            return 0

        async def _fake_get_connection() -> _FakeConn:
            return fake_conn

        fake_conn = _FakeConn()
        monkeypatch.setattr(mod, "create_token", _fake_create)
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
        assert called == {"which": "create", "email": "u@x.com"}
