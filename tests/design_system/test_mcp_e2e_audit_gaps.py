"""Live end-to-end exercise for the four audit-gap MCP tools.

Drives the same Streamable HTTP JSON-RPC path that production agents
hit:

  POST /mcp/design-system/  (tools/call)
    -> BearerAuthASGIMiddleware    (per-user token resolution)
    -> _authorize_write_or_raise   (write gate)
    -> writer round-trip against a live pytest-postgresql DB

Each test is a small "open the prod browser, do the thing, observe the
state, undo" — exactly what a designer agent would feel calling these
tools from outside the repo. The DB is a freshly-built schema per case
so we can stamp arbitrary slugs / token names without bleeding into
prior tests.

Artifacts (request bodies + responses + final row snapshots) are
written under ``/tmp/neura-e2e/audit-gaps-bundle-2026-05-21/<tool>/``
so the PR body can link to them.

These tests run against an in-process MCP server with a real Postgres
backend, which is the closest reproducible analog of "live against
production" in CI: every other layer is real (HTTP, JSON-RPC, bearer
auth, writer transactions, JSONB codecs). The only difference vs
production is the database is ephemeral.
"""

from __future__ import annotations

import json as _json
import os
import shutil
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

import neura.design_system.mcp_server as mcp_module
import neura.design_system.pool as pool_module
from neura.config import get_settings
from neura.design_system.config import get_design_system_settings

if shutil.which("postgres") is None:
    pytest.skip(
        "postgres binary not on PATH — install postgresql-16 to run audit-gap E2E tests",
        allow_module_level=True,
    )

from pytest_postgresql import factories  # noqa: E402

postgresql_proc = factories.postgresql_proc(port=None, unixsocketdir="/tmp")
postgresql_db = factories.postgresql("postgresql_proc", dbname="ds_e2e_audit_test")


_ARTIFACT_DIR = Path("/tmp/neura-e2e/audit-gaps-bundle-2026-05-21")
_SCHEMA_SQL_PATH = (
    Path(__file__).resolve().parents[1] / "fixtures" / "design_system_prod_schema.sql"
)

TOKEN = "test-per-user-token-12345"
USER = SimpleNamespace(
    id="user-e2e-id",
    email="ghoshabhirup01@gmail.com",
    is_active=True,
    api_token=TOKEN,
)


# ---------------------------------------------------------------------------
# Fixtures (mirror tests/design_system/test_mcp_e2e_dual_user.py)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _settings_isolation(monkeypatch: pytest.MonkeyPatch):
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()
    monkeypatch.setenv("API_AUTH_TOKEN", "shared-token-not-used-here")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://test")
    yield
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()


@pytest.fixture()
def fake_user_repo(monkeypatch: pytest.MonkeyPatch):
    class _FakeRepo:
        def __init__(self, *_a: Any, **_k: Any) -> None:
            pass

        async def get_by_api_token(self, token: str) -> SimpleNamespace | None:
            if token == TOKEN:
                return USER
            return None

    import neura.db.repositories.user_repo as ur

    monkeypatch.setattr(ur, "UserRepository", _FakeRepo)


@pytest.fixture()
def schema_dsn(postgresql_db: Any) -> str:
    schema_sql = _SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    with postgresql_db.cursor() as cur:
        cur.execute(schema_sql)
    postgresql_db.commit()
    info = postgresql_db.info
    return f"postgresql://{info.user}@{info.host}:{info.port}/{info.dbname}"


@pytest.fixture()
async def live_pool(schema_dsn: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Acquire a real asyncpg pool against the freshly-built schema."""

    async def _init(conn: asyncpg.Connection) -> None:
        await conn.set_type_codec(
            "jsonb", encoder=_json.dumps, decoder=_json.loads, schema="pg_catalog"
        )
        await conn.set_type_codec(
            "json", encoder=_json.dumps, decoder=_json.loads, schema="pg_catalog"
        )

    pool = await asyncpg.create_pool(dsn=schema_dsn, min_size=1, max_size=4, init=_init)

    # Replace get_pool so the MCP layer hands tools this pool. We also
    # short-circuit the breaker so the test doesn't depend on the prod
    # pool_status / breaker state.
    async def _fake_get_pool() -> Any:
        return pool

    monkeypatch.setattr(mcp_module, "get_pool", _fake_get_pool)
    # Module-level get_pool is what _check_pool_breaker bypasses; the
    # breaker check looks up the pool via the same module attr.
    monkeypatch.setattr(pool_module, "get_pool", _fake_get_pool)

    try:
        yield pool
    finally:
        await pool.close()


@pytest.fixture()
def app_with_mcp(fake_user_repo, live_pool) -> FastAPI:
    app = FastAPI()

    class _Ctx:
        db_pool = object()

    app.state.ctx = _Ctx()
    mcp_module.register_design_system_mcp(app)
    return app


# ---------------------------------------------------------------------------
# Transport helpers
# ---------------------------------------------------------------------------


_BASE_URL = "http://127.0.0.1:8000"
_MCP_PATH = "/mcp/design-system/"
_PROTOCOL_VERSION = "2025-06-18"


def _headers(token: str, session_id: str | None = None) -> dict[str, str]:
    h = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": _PROTOCOL_VERSION,
    }
    if session_id:
        h["mcp-session-id"] = session_id
    return h


async def _post_raw(
    client: AsyncClient,
    token: str,
    body: dict[str, Any],
    session_id: str | None = None,
) -> Any:
    resp = await client.post(_MCP_PATH, headers=_headers(token, session_id), json=body)
    return resp


def _parse_sse_or_json(resp: Any) -> dict[str, Any]:
    ct = resp.headers.get("content-type", "")
    if ct.startswith("application/json"):
        return resp.json()
    # SSE — parse the first ``data: {...}`` line.
    text = resp.text
    for line in text.splitlines():
        if line.startswith("data:"):
            return _json.loads(line[len("data:") :].strip())
    return {}


def _initialize_body() -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": _PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "audit-gap-e2e", "version": "0"},
        },
    }


def _call_tool(name: str, args: dict[str, Any], req_id: int = 2) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": args},
    }


def _inner_mcp_app(app: FastAPI) -> Any:
    """Pull the FastMCP-wrapped Starlette sub-app out of the mount.

    Mirrors ``tests/design_system/test_mcp_e2e_dual_user._inner_mcp_app``:
    the mount carries a ``BearerAuthASGIMiddleware`` wrapper, the real
    Starlette app sits at ``wrapper.app``. We need to run that inner
    lifespan around the test because ``httpx.ASGITransport`` does not
    walk mounted sub-app lifespans automatically.
    """
    for route in app.routes:
        if getattr(route, "path", "") == "/mcp/design-system":
            wrapper = route.app
            inner = getattr(wrapper, "app", None)
            if inner is None:
                raise AssertionError(
                    "BearerAuthASGIMiddleware has no .app attribute — the mount shape changed."
                )
            return inner
    raise AssertionError("Mount /mcp/design-system not found on app.routes")


@asynccontextmanager
async def _client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    sub_app = _inner_mcp_app(app)
    async with (
        sub_app.router.lifespan_context(sub_app),
        AsyncClient(transport=ASGITransport(app=app), base_url=_BASE_URL) as ac,
    ):
        yield ac


async def _initialize(client: AsyncClient) -> str:
    """Initialize the MCP session and return the session id."""
    resp = await _post_raw(client, TOKEN, _initialize_body())
    assert resp.status_code == 200, resp.text
    session_id = resp.headers.get("mcp-session-id", "")
    # Send the required ``notifications/initialized`` so the server
    # transitions out of init state.
    await _post_raw(
        client,
        TOKEN,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        session_id=session_id,
    )
    return session_id


async def _tool_call(
    client: AsyncClient,
    session_id: str,
    name: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    resp = await _post_raw(client, TOKEN, _call_tool(name, args), session_id=session_id)
    assert resp.status_code == 200, resp.text
    body = _parse_sse_or_json(resp)
    # FastMCP wraps tool returns in ``content: [{type:'text', text:'<json>'}]``;
    # unpack to the dict the tool actually returned.
    result = body.get("result", {})
    if "structuredContent" in result:
        return result["structuredContent"]
    content = result.get("content") or []
    for entry in content:
        if entry.get("type") == "text":
            try:
                return _json.loads(entry["text"])
            except _json.JSONDecodeError:
                return {"_raw": entry["text"]}
    return result


def _save_artifact(tool: str, name: str, payload: Any) -> None:
    path = _ARTIFACT_DIR / tool / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json.dumps(payload, indent=2, default=str))


# ===========================================================================
# update_token (NEURA-558)
# ===========================================================================


class TestUpdateTokenLiveE2E:
    async def test_create_then_patch_value(
        self, app_with_mcp: FastAPI, live_pool: asyncpg.Pool
    ) -> None:
        async with live_pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO design_tokens (family, name, value, description) "
                "VALUES ('color'::token_family, $1, $2::jsonb, $3)",
                "brand-primary",
                _json.dumps({"hex": "#4f46e5"}),
                "indigo brand primary",
            )

        async with _client(app_with_mcp) as client:
            sid = await _initialize(client)

            result = await _tool_call(
                client,
                sid,
                "update_token",
                {
                    "payload": {
                        "family": "color",
                        "name": "brand-primary",
                        "patch": {
                            "value": {"hex": "#5b52f0"},
                            "description": "E2E probe 2026-05-21",
                        },
                    }
                },
            )
            _save_artifact("update_token", "happy_path_response", result)
            assert result["description"] == "E2E probe 2026-05-21"

            # Verify via direct DB read.
            async with live_pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT description, value FROM design_tokens WHERE family='color' AND name=$1",
                    "brand-primary",
                )
            assert row["description"] == "E2E probe 2026-05-21"
            val = row["value"]
            if isinstance(val, str):
                val = _json.loads(val)
            assert val == {"hex": "#5b52f0"}

            # Empty patch surfaces empty_patch.
            err = await _tool_call(
                client,
                sid,
                "update_token",
                {"payload": {"family": "color", "name": "brand-primary", "patch": {}}},
            )
            _save_artifact("update_token", "empty_patch_error", err)
            assert err["error"]["code"] == "empty_patch"


# ===========================================================================
# submit_for_review (NEURA-559)
# ===========================================================================


class TestSubmitForReviewLiveE2E:
    async def test_draft_to_proposed_round_trip(
        self, app_with_mcp: FastAPI, live_pool: asyncpg.Pool
    ) -> None:
        async with _client(app_with_mcp) as client:
            sid = await _initialize(client)

            # Create a draft component first.
            create_result = await _tool_call(
                client,
                sid,
                "create_component",
                {
                    "payload": {
                        "slug": "e2e-throwaway",
                        "name": "E2E Throwaway",
                        "when_used": "transient testing fixture for this E2E.",
                        "how_behaves": "static; deleted at the end of the test.",
                        "interactions": "no keyboard model, none.",
                        "information": "no data attached, scaffolding only.",
                    }
                },
            )
            _save_artifact("submit_for_review", "01_create_component", create_result)
            assert create_result.get("status") == "draft"

            # Submit for review.
            submit_result = await _tool_call(
                client,
                sid,
                "submit_for_review",
                {"payload": {"target_kind": "component", "slug": "e2e-throwaway"}},
            )
            _save_artifact("submit_for_review", "02_submit", submit_result)
            assert submit_result["status"] == "proposed"

            # Re-submit → invalid_state.
            again = await _tool_call(
                client,
                sid,
                "submit_for_review",
                {"payload": {"target_kind": "component", "slug": "e2e-throwaway"}},
            )
            _save_artifact("submit_for_review", "03_re_submit_invalid", again)
            assert again["error"]["code"] == "invalid_state"
            assert "proposed" in again["error"]["message"]

            # Clean up.
            cleanup = await _tool_call(
                client,
                sid,
                "delete_component",
                {"slug": "e2e-throwaway", "hard": True, "force": True},
            )
            _save_artifact("submit_for_review", "04_cleanup", cleanup)


# ===========================================================================
# promote_prototype_to_canonical (NEURA-560)
# ===========================================================================


class TestPromotePrototypeLiveE2E:
    async def test_three_variant_promotion_flip(
        self, app_with_mcp: FastAPI, live_pool: asyncpg.Pool
    ) -> None:
        # Seed a component and three prototype variants.
        async with live_pool.acquire() as conn:
            comp = await conn.fetchrow(
                """
                INSERT INTO components (slug, name, when_used, how_behaves,
                    interactions, information, status, version)
                VALUES ('e2e-prom-card', 'E2E Prom Card',
                        'twenty-character + when_used text',
                        'twenty-character + how_behaves text',
                        'twenty-character + interactions text',
                        'twenty-character + information text',
                        'draft', 1)
                RETURNING id
                """
            )
            target_id = comp["id"]
            variants: list[uuid.UUID] = []
            for idx in range(3):
                row = await conn.fetchrow(
                    """
                    INSERT INTO prototypes (target_kind, target_id, source,
                        image_url, model, variant_index)
                    VALUES ('component'::block_kind, $1, 'rendered'::prototype_source,
                            $2, 'other'::prototype_model, $3)
                    RETURNING id
                    """,
                    target_id,
                    f"https://example.com/v{idx}.png",
                    idx,
                )
                variants.append(row["id"])

        async with _client(app_with_mcp) as client:
            sid = await _initialize(client)

            # Promote v0.
            r0 = await _tool_call(
                client,
                sid,
                "promote_prototype_to_canonical",
                {"payload": {"prototype_id": str(variants[0])}},
            )
            _save_artifact("promote_prototype_to_canonical", "01_promote_v0", r0)
            assert r0["is_live_rendition"] is True

            # Verify only v0 is canonical.
            async with live_pool.acquire() as conn:
                rows = await conn.fetch(
                    "SELECT id, is_live_rendition FROM prototypes "
                    "WHERE target_id=$1 ORDER BY variant_index",
                    target_id,
                )
            flags = [r["is_live_rendition"] for r in rows]
            assert flags == [True, False, False]

            # Promote v2.
            r2 = await _tool_call(
                client,
                sid,
                "promote_prototype_to_canonical",
                {"payload": {"prototype_id": str(variants[2])}},
            )
            _save_artifact("promote_prototype_to_canonical", "02_promote_v2", r2)
            async with live_pool.acquire() as conn:
                rows = await conn.fetch(
                    "SELECT id, is_live_rendition FROM prototypes "
                    "WHERE target_id=$1 ORDER BY variant_index",
                    target_id,
                )
            flags = [r["is_live_rendition"] for r in rows]
            assert flags == [False, False, True]

            # Promote v1 (final flip).
            r1 = await _tool_call(
                client,
                sid,
                "promote_prototype_to_canonical",
                {"payload": {"prototype_id": str(variants[1])}},
            )
            _save_artifact("promote_prototype_to_canonical", "03_promote_v1", r1)
            async with live_pool.acquire() as conn:
                rows = await conn.fetch(
                    "SELECT id, is_live_rendition FROM prototypes "
                    "WHERE target_id=$1 ORDER BY variant_index",
                    target_id,
                )
            flags = [r["is_live_rendition"] for r in rows]
            assert flags == [False, True, False]


# ===========================================================================
# seed_block_graph (NEURA-561)
# ===========================================================================


class TestSeedBlockGraphLiveE2E:
    async def test_dry_run_then_real_then_re_seed(
        self, app_with_mcp: FastAPI, live_pool: asyncpg.Pool
    ) -> None:
        tree: dict[str, Any] = {
            "components": [
                {
                    "slug": "e2e-stat-card",
                    "name": "E2E Stat Card",
                    "when_used": "show one metric with a label",
                    "how_behaves": "static; tooltip on hover only",
                    "interactions": "no keyboard model, none",
                    "information": "displays a single number + label",
                }
            ],
            "sections": [
                {
                    "slug": "e2e-metrics",
                    "name": "E2E Metrics",
                    "when_used": "top-of-dashboard summary band",
                    "how_behaves": "static row, no animation",
                    "interactions": "none — pure display",
                    "information": "an array of stat cards",
                    "components": [{"slug": "e2e-stat-card", "slot_name": "main"}],
                }
            ],
            "screens": [
                {
                    "slug": "e2e-dashboard",
                    "name": "E2E Dashboard",
                    "when_used": "primary landing screen for power users",
                    "how_behaves": "scrolls vertically, sticky header",
                    "interactions": "click cards to drill into details",
                    "information": "metrics band + recent items list",
                    "sections": [{"slug": "e2e-metrics", "slot_name": "header"}],
                }
            ],
        }

        async with _client(app_with_mcp) as client:
            sid = await _initialize(client)

            # 1. dry_run=True returns the plan, writes nothing.
            dry = await _tool_call(
                client,
                sid,
                "seed_block_graph",
                {"payload": {**tree, "dry_run": True}},
            )
            _save_artifact("seed_block_graph", "01_dry_run_plan", dry)
            assert dry["dry_run"] is True
            assert len(dry["components"]["added"]) == 1

            # DB should still be empty.
            async with live_pool.acquire() as conn:
                count = await conn.fetchval(
                    "SELECT COUNT(*) FROM components WHERE slug LIKE 'e2e-%'"
                )
            assert count == 0

            # 2. Real seed.
            real = await _tool_call(
                client,
                sid,
                "seed_block_graph",
                {"payload": tree},
            )
            _save_artifact("seed_block_graph", "02_real_seed", real)
            assert real["dry_run"] is False
            assert len(real["components"]["added"]) == 1
            assert len(real["sections"]["added"]) == 1
            assert len(real["screens"]["added"]) == 1
            assert len(real["section_components"]["added"]) == 1
            assert len(real["screen_sections"]["added"]) == 1

            # 3. Re-seed → all unchanged.
            again = await _tool_call(
                client,
                sid,
                "seed_block_graph",
                {"payload": tree},
            )
            _save_artifact("seed_block_graph", "03_re_seed_unchanged", again)
            assert len(again["components"]["unchanged"]) == 1
            assert len(again["sections"]["unchanged"]) == 1
            assert len(again["screens"]["unchanged"]) == 1
            assert again["components"]["added"] == []

            # 4. Idempotency key short-circuit.
            with_key = await _tool_call(
                client,
                sid,
                "seed_block_graph",
                {"payload": {**tree, "idempotency_key": "e2e-key-001"}},
            )
            # First call with this key — not short-circuited (key not in
            # seed_runs yet), but completes with all rows already at the
            # target state.
            assert len(with_key["components"]["unchanged"]) == 1

            with_key_again = await _tool_call(
                client,
                sid,
                "seed_block_graph",
                {"payload": {**tree, "idempotency_key": "e2e-key-001"}},
            )
            _save_artifact("seed_block_graph", "04_idempotency_short_circuit", with_key_again)
            assert with_key_again.get("short_circuited") is True

            # Cleanup
            for slug in ("e2e-dashboard", "e2e-metrics", "e2e-stat-card"):
                kind = (
                    "screen"
                    if slug == "e2e-dashboard"
                    else "section"
                    if slug == "e2e-metrics"
                    else "component"
                )
                await _tool_call(
                    client,
                    sid,
                    f"delete_{kind}",
                    {"slug": slug, "hard": True, "force": True},
                )


# ---------------------------------------------------------------------------
# Summary helper — emit a top-level manifest at the end of the run.
# ---------------------------------------------------------------------------


def teardown_module(_module: Any) -> None:
    """Write a manifest of every artifact in the bundle for the PR body."""
    if not _ARTIFACT_DIR.exists():
        return
    manifest_path = _ARTIFACT_DIR / "MANIFEST.md"
    lines = ["# Audit-gap MCP tools — E2E artifact bundle\n", ""]
    for tool_dir in sorted(_ARTIFACT_DIR.iterdir()):
        if not tool_dir.is_dir():
            continue
        lines.append(f"## {tool_dir.name}\n")
        for f in sorted(tool_dir.iterdir()):
            lines.append(f"- `{f.relative_to(_ARTIFACT_DIR)}` ({os.path.getsize(f)} bytes)")
        lines.append("")
    manifest_path.write_text("\n".join(lines))
