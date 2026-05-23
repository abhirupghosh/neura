"""End-to-end MCP authentication for two distinct Better Auth users.

The complementary unit tests in :mod:`tests.design_system.test_mcp_server`
exercise ``_classify_bearer`` and the auth middleware in isolation. This
file drives the same code paths over a **real** Streamable HTTP exchange —
JSON-RPC ``initialize`` + ``tools/list`` + ``tools/call`` against the
mounted MCP sub-app through :class:`httpx.ASGITransport` — and asserts
that:

1. Two clients can each authenticate with their own per-user
   ``users.api_token`` and successfully list / invoke read tools.
2. The structured ``design_system_mcp.auth`` / ``design_system_mcp.tool``
   logs distinguish the two callers by ``client_id=user:<uuid>``.
3. A bogus token returns 401 with the structured error envelope.
4. A token belonging to an inactive user is rejected and emits a
   ``reason=inactive_user`` log line.
5. The shared ``API_AUTH_TOKEN`` keeps working (regression) and is
   tagged ``client_id=tok:<12 hex>`` instead of ``user:<uuid>``.

The MCP server's session manager is started for the test via
``async with mcp.session_manager.run()`` because :func:`httpx.ASGITransport`
does NOT run mounted sub-app lifespans automatically.

We also pin the base URL to ``http://127.0.0.1:8000`` because the
FastMCP transport enables DNS-rebinding protection by default and only
accepts ``Host: 127.0.0.1:*`` / ``localhost:*`` / ``[::1]:*``.

No network. No DB. ~5s total runtime.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

import neura.design_system.mcp_server as mcp_module
from neura.config import get_settings
from neura.design_system.config import get_design_system_settings

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


SHARED_TOKEN = "secret-shared"
TOKEN_A = "TOKEN_A_per_user"
TOKEN_B = "TOKEN_B_per_user"

USER_A = SimpleNamespace(
    id="user-a-id",
    email="abhirup.ghosh@abhirupghosh.com",
    is_active=True,
    api_token=TOKEN_A,
)
USER_B = SimpleNamespace(
    id="user-b-id",
    email="jordan.lee@example.com",
    is_active=True,
    api_token=TOKEN_B,
)


@pytest.fixture(autouse=True)
def _settings_isolation(monkeypatch: pytest.MonkeyPatch):
    """Deterministic settings — shared token set, no .env contamination."""
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()
    monkeypatch.setenv("API_AUTH_TOKEN", SHARED_TOKEN)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://test")
    yield
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()


class _RecordingLogger:
    """Drop-in replacement for the module's structlog logger.

    Captures ``info`` and ``warning`` events as ``(event, fields)`` tuples
    so the test can grep the auth + tool stream without coupling to
    structlog's stdlib bridge / pytest ``caplog``.
    """

    def __init__(self) -> None:
        self.records: list[tuple[str, dict[str, Any]]] = []

    def info(self, event: str, **fields: Any) -> None:
        self.records.append((event, fields))

    def warning(self, event: str, **fields: Any) -> None:
        self.records.append((event, fields))

    def exception(self, event: str, **fields: Any) -> None:  # pragma: no cover
        self.records.append((event, fields))

    def auth_events(self) -> list[dict[str, Any]]:
        return [f for e, f in self.records if e == "design_system_mcp.auth"]

    def tool_events(self) -> list[dict[str, Any]]:
        return [f for e, f in self.records if e == "design_system_mcp.tool"]


@pytest.fixture()
def recording_logger(monkeypatch: pytest.MonkeyPatch) -> _RecordingLogger:
    """Replace ``mcp_server.logger`` with a list-backed recorder."""
    rec = _RecordingLogger()
    monkeypatch.setattr(mcp_module, "logger", rec)
    return rec


@pytest.fixture()
def fake_user_repo(monkeypatch: pytest.MonkeyPatch):
    """Patch :class:`UserRepository` to resolve our two users by token.

    Returns the underlying ``users`` registry so individual tests can
    toggle ``is_active`` for the "revoked user" case without re-patching.
    """
    users: dict[str, SimpleNamespace] = {
        TOKEN_A: USER_A,
        TOKEN_B: USER_B,
    }

    class _FakeRepo:
        def __init__(self, *_a: Any, **_k: Any) -> None:
            pass

        async def get_by_api_token(self, token: str) -> SimpleNamespace | None:
            user = users.get(token)
            # Mirror the production filter: ``get_by_api_token`` only
            # returns active users. Inactive ones look like cache misses.
            if user is None:
                return None
            if not getattr(user, "is_active", False):
                return None
            return user

    import neura.db.repositories.user_repo as ur

    monkeypatch.setattr(ur, "UserRepository", _FakeRepo)
    return users


@pytest.fixture()
def app_with_mcp(fake_user_repo, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """A FastAPI app with the MCP server mounted AND a bootstrap ``ctx.db_pool``.

    The DB pool is just a truthy sentinel — the real ``UserRepository`` is
    swapped via ``fake_user_repo`` so the lookup never dereferences it.
    """
    app = FastAPI()

    class _Ctx:
        db_pool = object()  # truthy sentinel; never touched

    app.state.ctx = _Ctx()
    mcp_module.register_design_system_mcp(app)

    # Stub the design-system pool so any tool call short-circuits cleanly.
    # ``is_closing`` is plain sync ``False`` (audit item #3).
    fake_pool = SimpleNamespace(
        is_closing=lambda: False,
        # Used by /health which we never call here, but keep it well-shaped.
        fetchval=AsyncMock(return_value=1),
    )

    async def _fake_get_pool() -> object:
        return fake_pool

    monkeypatch.setattr(mcp_module, "get_pool", _fake_get_pool)

    # Stub the one tool we actually drive end-to-end (``list_token_families``)
    # so it never hits Postgres.
    repo = AsyncMock()
    repo.list_families = AsyncMock(return_value=["color", "spacing", "radius"])

    def _fake_tokens_repo(_pool: Any) -> Any:
        return repo

    monkeypatch.setattr(mcp_module, "TokensRepo", _fake_tokens_repo)

    return app


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


# DNS-rebinding protection in FastMCP only accepts 127.0.0.1:* / localhost:*.
_BASE_URL = "http://127.0.0.1:8000"
_MCP_PATH = "/mcp/design-system/"
_PROTOCOL_VERSION = "2025-06-18"


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": _PROTOCOL_VERSION,
    }


def _initialize_body(req_id: int = 1, client_name: str = "neura-e2e-test") -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "initialize",
        "params": {
            "protocolVersion": _PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": client_name, "version": "0"},
        },
    }


def _list_tools_body(req_id: int = 2) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/list",
        "params": {},
    }


def _call_tool_body(
    name: str,
    arguments: dict[str, Any] | None = None,
    req_id: int = 3,
) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}},
    }


async def _post(
    client: AsyncClient,
    token: str,
    body: dict[str, Any],
) -> tuple[int, dict[str, Any]]:
    """POST a JSON-RPC body and return ``(status_code, parsed_json_or_empty)``."""
    resp = await client.post(_MCP_PATH, headers=_headers(token), json=body)
    if resp.headers.get("content-type", "").startswith("application/json"):
        return resp.status_code, resp.json()
    return resp.status_code, {}


@asynccontextmanager
async def _live_mcp_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Start the FastMCP sub-app lifespan and yield an :class:`AsyncClient`.

    ``httpx.ASGITransport`` does NOT run mounted sub-app lifespans, so we
    open the inner Starlette lifespan manually around the test body.
    Without this the FastMCP session manager's anyio task group never
    starts and every JSON-RPC POST returns HTTP 500 with
    ``RuntimeError: Task group is not initialized``.
    """
    sub_app = _inner_mcp_app(app)
    async with (
        sub_app.router.lifespan_context(sub_app),
        AsyncClient(transport=ASGITransport(app=app), base_url=_BASE_URL) as client,
    ):
        yield client


# ===========================================================================
# Tests
# ===========================================================================


class TestDualUserMCPSession:
    """Drive the MCP sub-app over a real Streamable HTTP JSON-RPC exchange."""

    async def test_user_a_initialize_and_list_tools(
        self,
        app_with_mcp: FastAPI,
        recording_logger: _RecordingLogger,
    ) -> None:
        """User A: ``initialize`` + ``tools/list`` succeed; auth log is
        tagged with ``user:user-a-id`` and ``auth_method=user_token``.
        """
        async with _live_mcp_client(app_with_mcp) as client:
            status, body = await _post(client, TOKEN_A, _initialize_body(req_id=1))
            assert status == 200, body
            assert body["jsonrpc"] == "2.0"
            assert body["id"] == 1
            assert body["result"]["protocolVersion"] == _PROTOCOL_VERSION
            assert body["result"]["serverInfo"]["name"] == "neura-design-system"
            assert "tools" in body["result"]["capabilities"]

            status, body = await _post(client, TOKEN_A, _list_tools_body(req_id=2))
            assert status == 200, body
            assert body["id"] == 2
            tools = body["result"]["tools"]
            tool_names = [t["name"] for t in tools]
            # 26 read + 21 write + 7 delete + 4 remove + 2 introspection +
            # 1 refresh = 62 tools (migration 007 adds 3 block_code reads —
            # the audit-dropped get_block_code_by_id is no longer registered —
            # + 1 block_code write; migration 008 adds 3 shotgun reads +
            # 2 shotgun writes; NEURA-557 adds set_children; NEURA-558/559/560/561
            # add update_token, submit_for_review,
            # promote_prototype_to_canonical, seed_block_graph). The write /
            # delete / remove / refresh tools are advertised here even though
            # they require a per-user token at call time; tool-listing is
            # open to all authenticated callers.
            assert len(tools) == 62, f"expected 62 tools, got {len(tools)}: {tool_names}"
            # Spot-check a representative slice across the surface.
            assert {
                "search_components",
                "get_component",
                "list_token_families",
                "search_schema_docs",
                "create_component",
                "create_action",
                "add_flow_flow",
                "list_actions",
                "get_action",
                "fetch_docs",
                "list_block_schemas",
            }.issubset(set(tool_names))

        # Auth log should carry user-A identity, not the shared-token form.
        accepted_a = [e for e in recording_logger.auth_events() if e.get("user_id") == USER_A.id]
        assert accepted_a, f"no accepted auth log for user A; saw: {recording_logger.auth_events()}"
        first = accepted_a[0]
        assert first["result"] == "accepted"
        assert first["auth_method"] == "user_token"
        assert first["email"] == USER_A.email
        assert first["user_id"] == "user-a-id"
        # No shared-token tag should appear for these calls.
        assert not any(
            "tok:" in str(e.get("client_id", "")) for e in recording_logger.auth_events()
        )

    async def test_user_b_initialize_and_list_tools(
        self,
        app_with_mcp: FastAPI,
        recording_logger: _RecordingLogger,
    ) -> None:
        """User B mirrors User A but resolves to ``user-b-id``."""
        async with _live_mcp_client(app_with_mcp) as client:
            status, body = await _post(client, TOKEN_B, _initialize_body(req_id=10))
            assert status == 200
            assert body["id"] == 10
            assert body["result"]["serverInfo"]["name"] == "neura-design-system"

            status, body = await _post(client, TOKEN_B, _list_tools_body(req_id=11))
            assert status == 200
            assert body["id"] == 11
            # 26 read + 21 write + 7 delete + 4 remove + 2 introspection +
            # 1 refresh = 62 tools advertised (migration 007 adds 3
            # block_code reads + 1 block_code write; migration 008 adds
            # 3 shotgun reads + 2 shotgun writes; NEURA-557 + NEURA-558/559/
            # 560/561 add 5 more writes).
            assert len(body["result"]["tools"]) == 62

        accepted_b = [e for e in recording_logger.auth_events() if e.get("user_id") == USER_B.id]
        assert accepted_b
        ev = accepted_b[0]
        assert ev["result"] == "accepted"
        assert ev["auth_method"] == "user_token"
        assert ev["email"] == USER_B.email
        # User A's identity must NOT appear in this run.
        assert not any(e.get("user_id") == USER_A.id for e in recording_logger.auth_events())

    async def test_user_a_and_b_alternating_no_cross_contamination(
        self,
        app_with_mcp: FastAPI,
        recording_logger: _RecordingLogger,
    ) -> None:
        """Alternate user A and user B requests over the same client and
        prove the auth + tool logs identify each request independently.
        """
        async with _live_mcp_client(app_with_mcp) as client:
            # A: initialize → call list_token_families
            s, b = await _post(client, TOKEN_A, _initialize_body(req_id=101))
            assert s == 200 and b["id"] == 101
            s, b = await _post(
                client,
                TOKEN_A,
                _call_tool_body("list_token_families", req_id=102),
            )
            assert s == 200 and b["id"] == 102
            _assert_tool_result_ok(b, expect_payload=["color", "spacing", "radius"])

            # B: initialize → call list_token_families
            s, b = await _post(client, TOKEN_B, _initialize_body(req_id=201))
            assert s == 200 and b["id"] == 201
            s, b = await _post(
                client,
                TOKEN_B,
                _call_tool_body("list_token_families", req_id=202),
            )
            assert s == 200 and b["id"] == 202
            _assert_tool_result_ok(b, expect_payload=["color", "spacing", "radius"])

            # A again → still user A, not B
            s, b = await _post(
                client,
                TOKEN_A,
                _call_tool_body("list_token_families", req_id=103),
            )
            assert s == 200 and b["id"] == 103

        # We made three tool calls: A, B, A. The @_instrumented decorator
        # emits one ``design_system_mcp.tool`` event per call with the
        # caller's client_id baked in.
        tool_events = recording_logger.tool_events()
        assert len(tool_events) == 3, (
            f"expected 3 tool events, got {len(tool_events)}: {tool_events}"
        )
        ids_in_order = [e["client_id"] for e in tool_events]
        assert ids_in_order == [
            f"user:{USER_A.id}",
            f"user:{USER_B.id}",
            f"user:{USER_A.id}",
        ], ids_in_order
        # Every tool call succeeded for its own user.
        assert all(e["success"] is True for e in tool_events)
        # Tool name correctly propagated for observability.
        assert {e["tool"] for e in tool_events} == {"list_token_families"}

    async def test_bogus_token_returns_401(
        self,
        app_with_mcp: FastAPI,
        recording_logger: _RecordingLogger,
    ) -> None:
        """A never-issued token gets a 401 + structured error and no tool list.

        We send a fully-formed ``initialize`` to prove the auth gate fires
        before the JSON-RPC layer even sees the body.
        """
        async with _live_mcp_client(app_with_mcp) as client:
            resp = await client.post(
                _MCP_PATH,
                headers=_headers("DEADBEEF"),
                json=_initialize_body(req_id=999),
            )
            assert resp.status_code == 401
            body = resp.json()
            # Structured error envelope (audit item #4)
            assert body["error"]["category"] == "client"
            assert body["error"]["code"] == "unauthorized"
            # No JSON-RPC ``result`` should be present.
            assert "result" not in body
            # WWW-Authenticate exposes the realm.
            assert "Bearer" in resp.headers.get("WWW-Authenticate", "")

        denied = [e for e in recording_logger.auth_events() if e.get("result") == "denied"]
        assert denied, "auth-denied log not emitted"
        assert denied[0]["reason"] == "invalid"

    async def test_revoked_user_is_rejected_with_inactive_user_reason(
        self,
        app_with_mcp: FastAPI,
        recording_logger: _RecordingLogger,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A user row exists but ``is_active=False`` must NOT authenticate.

        We bypass the production ``get_by_api_token`` filter so the auth
        path reaches the defensive ``if not is_active`` branch inside
        ``_classify_bearer``, which emits ``reason=inactive_user``.
        """
        revoked = SimpleNamespace(
            id="user-c-revoked",
            email="ex.employee@abhirupghosh.com",
            is_active=False,
            api_token="TOKEN_C_revoked",
        )

        class _RawRepo:
            def __init__(self, *_a: Any, **_k: Any) -> None:
                pass

            async def get_by_api_token(self, token: str) -> SimpleNamespace | None:
                # Intentionally returns the inactive row so we exercise
                # the defensive ``is_active=False`` reject branch.
                return revoked if token == "TOKEN_C_revoked" else None

        import neura.db.repositories.user_repo as ur

        monkeypatch.setattr(ur, "UserRepository", _RawRepo)

        async with _live_mcp_client(app_with_mcp) as client:
            resp = await client.post(
                _MCP_PATH,
                headers=_headers("TOKEN_C_revoked"),
                json=_initialize_body(req_id=42),
            )
            assert resp.status_code == 401
            body = resp.json()
            assert body["error"]["code"] == "unauthorized"

        # The defensive branch in ``_classify_bearer`` emits a
        # ``reason=inactive_user`` warning BEFORE the middleware logs
        # the ``reason=invalid`` denial. We assert the inactive_user log.
        inactive_events = [
            e for e in recording_logger.auth_events() if e.get("reason") == "inactive_user"
        ]
        assert inactive_events, (
            f"no inactive_user log emitted; saw: {recording_logger.auth_events()}"
        )
        ev = inactive_events[0]
        assert ev["result"] == "denied"
        assert ev["auth_method"] == "user_token"
        assert ev["user_id"] == revoked.id
        assert ev["email"] == revoked.email

    async def test_shared_token_still_works_and_uses_tok_client_id(
        self,
        app_with_mcp: FastAPI,
        recording_logger: _RecordingLogger,
    ) -> None:
        """Regression: the shared ``API_AUTH_TOKEN`` keeps working and the
        tool log carries ``client_id=tok:<12 hex>``, NOT ``user:<uuid>``.
        """
        async with _live_mcp_client(app_with_mcp) as client:
            s, b = await _post(client, SHARED_TOKEN, _initialize_body(req_id=501))
            assert s == 200
            assert b["id"] == 501
            assert b["result"]["serverInfo"]["name"] == "neura-design-system"

            s, b = await _post(
                client,
                SHARED_TOKEN,
                _call_tool_body("list_token_families", req_id=502),
            )
            assert s == 200 and b["id"] == 502
            _assert_tool_result_ok(b, expect_payload=["color", "spacing", "radius"])

        tool_events = recording_logger.tool_events()
        assert tool_events, "tool log missing for shared-token call"
        ev = tool_events[-1]
        # ``tok:<12 hex>`` shape — assert prefix and exact length, not hash bytes.
        cid = ev["client_id"]
        assert isinstance(cid, str)
        assert cid.startswith("tok:"), f"expected tok: prefix, got {cid!r}"
        assert len(cid) == len("tok:") + 12, f"client_id wrong length: {cid!r}"
        # Hex-only after the prefix (sanity, no brittle exact match on the digest).
        hex_part = cid[len("tok:") :]
        int(hex_part, 16)  # raises if not pure hex
        # Crucially, the shared path must NOT advertise a Better-Auth user.
        assert not cid.startswith("user:")
        assert ev["success"] is True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _inner_mcp_app(app: FastAPI) -> Any:
    """Pull the FastMCP-wrapped ASGI sub-app out of the mount.

    ``register_design_system_mcp`` mounts the bearer-auth-wrapped MCP
    sub-app at ``/mcp/design-system``. The middleware's ``self.app``
    points at the Starlette app whose ``lifespan_context`` starts the
    FastMCP session manager. We need to run that lifespan around the
    test, because ``httpx.ASGITransport`` does not run mounted sub-app
    lifespans automatically.
    """
    for route in app.routes:
        if getattr(route, "path", "") == "/mcp/design-system":
            wrapper = route.app  # BearerAuthASGIMiddleware
            inner = getattr(wrapper, "app", None)
            if inner is None:
                raise AssertionError(
                    "BearerAuthASGIMiddleware has no .app attribute — the mount shape changed."
                )
            return inner
    raise AssertionError("Mount /mcp/design-system not found on app.routes")


def _assert_tool_result_ok(body: dict[str, Any], *, expect_payload: Any) -> None:
    """Assert a JSON-RPC ``tools/call`` response carries the expected tool result.

    FastMCP returns tool results in two parallel forms:
    1. ``result.structuredContent`` — the typed payload. For a list-returning
       tool this is ``{"result": [...]}``; for a dict-returning tool it's
       the dict itself. This is what new MCP clients should consume.
    2. ``result.content`` — a list of human-readable ``{type, text}`` parts
       (one per scalar/list-item for backward compatibility).

    We assert against ``structuredContent`` since it's the canonical
    representation and not coupled to FastMCP's text-formatting choices.
    """
    assert "result" in body, f"no result in tool response: {body}"
    result = body["result"]
    # Per audit item #4 our tool errors live as a JSON-serialised error
    # envelope inside ``content``, never as ``isError=True``. So this
    # guard catches surprise paths.
    assert result.get("isError") is not True, f"tool reported isError: {result}"
    structured = result.get("structuredContent")
    assert structured is not None, f"no structuredContent in tool response: {result}"
    # FastMCP wraps non-dict returns under a single ``result`` key.
    payload = structured.get("result", structured) if isinstance(structured, dict) else structured
    assert payload == expect_payload, f"payload mismatch: got {payload!r}, want {expect_payload!r}"
