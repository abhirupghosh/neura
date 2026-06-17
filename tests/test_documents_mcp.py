"""Tool-level tests for ``/mcp/docs`` (:mod:`neura.documents.mcp`).

Mirrors ``tests/test_todo_mcp.py``: pull each tool's ``fn`` off a freshly
built FastMCP instance and invoke it directly, with a per-user (or shared)
auth ctx + a fake ``app.state.ctx`` (fake ``db_pool`` / ``s3_storage`` /
``project_member_repo``) stashed on the in-flight ASGI scope contextvar.

No live DB: ``db_pool.execute`` is a fake that returns programmed rows so the
repo-and-project-resolution guards can be exercised in isolation.
"""

from __future__ import annotations

import base64
import contextlib
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from neura.documents import mcp as docs_mcp
from neura.server import mcp_auth


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from neura.config import get_settings

    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("PUBLIC_DOCS_BASE_URL", "https://share.neura.abhirupghosh.com")
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://app.abhirupghosh.com")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Fakes: db pool, storage, member repo, app/scope wiring
# ---------------------------------------------------------------------------


class FakeDbPool:
    """Records queries; returns programmed rows. ``pool`` truthy to pass guards."""

    pool = object()

    def __init__(self, rows: list[dict] | None = None) -> None:
        self._rows = rows or []
        self.calls: list[tuple[str, tuple]] = []

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.calls.append((query, args))
        return self._rows


class FakeStored:
    def __init__(self, storage_key: str, size_bytes: int) -> None:
        self.storage_key = storage_key
        self.size_bytes = size_bytes
        self.checksum_sha256 = "sha"


class FakeStorage:
    def __init__(self) -> None:
        self.uploaded: list[dict[str, Any]] = []
        self.deleted: list[str] = []

    async def upload(
        self, *, storage_key: str, data: bytes, content_type: str, public: bool
    ) -> FakeStored:
        self.uploaded.append({"storage_key": storage_key, "public": public})
        return FakeStored(storage_key, len(data))

    async def delete(self, storage_key: str) -> None:
        self.deleted.append(storage_key)


class FakeMemberRepo:
    def __init__(self, role: str | None) -> None:
        self.role = role

    async def get_role(self, project_id: str, user_id: str) -> str | None:
        return self.role


class FakeDocRepoForMcp:
    """In-memory DocumentRepository stand-in used by the MCP tool bodies."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self._seq = 0

    async def create(self, **kw: Any) -> dict[str, Any]:
        self._seq += 1
        doc_id = str(uuid.uuid4())
        row = {"id": doc_id, "share_token": f"tok{self._seq}", "metadata": {}, **kw}
        self.rows[doc_id] = row
        return dict(row)

    async def get(self, doc_id: str) -> dict[str, Any] | None:
        row = self.rows.get(doc_id)
        return dict(row) if row else None

    async def list_for_project(self, project_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.rows.values() if r["project_id"] == project_id]

    async def update_meta(self, doc_id: str, **changes: Any) -> dict[str, Any] | None:
        row = self.rows.get(doc_id)
        if row is None:
            return None
        row.update({k: v for k, v in changes.items() if v is not None})
        return dict(row)

    async def delete(self, doc_id: str) -> None:
        self.rows.pop(doc_id, None)


class _FakeCtx:
    def __init__(self, *, db_pool: Any, storage: Any, member_repo: Any) -> None:
        self.db_pool = db_pool
        self.s3_storage = storage
        self.project_member_repo = member_repo


class _FakeState:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx


class _FakeApp:
    def __init__(self, ctx: Any) -> None:
        self.state = _FakeState(ctx)


@contextlib.contextmanager
def _install_scope(*, auth: dict[str, Any] | None, ctx: Any) -> Iterator[None]:
    scope: dict[str, Any] = {"app": _FakeApp(ctx)}
    if auth is not None:
        scope[mcp_auth.SCOPE_KEY_AUTH] = auth
    token = mcp_auth.current_scope_var.set(scope)
    try:
        yield
    finally:
        with contextlib.suppress(ValueError):
            mcp_auth.current_scope_var.reset(token)


def _user_auth(user_id: str = "user-1", email: str = "a@x.ai") -> dict[str, Any]:
    return {"kind": "user", "client_id": f"user:{user_id}", "user_id": user_id, "email": email}


_SHARED_AUTH = {"kind": "shared", "client_id": "tok:shared"}


@pytest.fixture()
def mcp() -> Any:
    return docs_mcp._build_mcp()


def _tool(mcp: Any, name: str) -> Any:
    for t in mcp._tool_manager.list_tools():
        if t.name == name:
            return t.fn
    raise AssertionError(f"tool not registered: {name}")


def _assert_error(result: Any, *, category: str, code: str) -> None:
    assert isinstance(result, dict), result
    assert "error" in result, result
    assert result["error"]["category"] == category, result["error"]
    assert result["error"]["code"] == code, result["error"]


def _ctx(*, db_rows=None, role="editor") -> _FakeCtx:
    return _FakeCtx(
        db_pool=FakeDbPool(db_rows),
        storage=FakeStorage(),
        member_repo=FakeMemberRepo(role),
    )


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


# ===========================================================================
# Tool surface
# ===========================================================================


class TestToolSurface:
    def test_five_tools(self, mcp: Any) -> None:
        names = {t.name for t in mcp._tool_manager.list_tools()}
        assert names == {
            "upload_document",
            "list_documents",
            "get_document",
            "set_document_visibility",
            "delete_document",
        }


# ===========================================================================
# Auth gate (shared token rejected, missing auth rejected)
# ===========================================================================


class TestAuthGate:
    async def test_shared_token_rejected_on_upload(self, mcp: Any) -> None:
        fn = _tool(mcp, "upload_document")
        with _install_scope(auth=_SHARED_AUTH, ctx=_ctx()):
            result = await fn(
                name="d", filename="d.md", content_base64=_b64(b"# x"), project_id="p"
            )
        _assert_error(result, category="client", code="write_requires_user_token")

    async def test_missing_auth_rejected(self, mcp: Any) -> None:
        fn = _tool(mcp, "list_documents")
        with _install_scope(auth=None, ctx=_ctx()):
            result = await fn(project_id="p")
        _assert_error(result, category="client", code="write_requires_user_token")


# ===========================================================================
# _resolve_project_id (zero / one / many via fake db_pool.execute)
# ===========================================================================


class TestResolveProjectId:
    async def test_explicit_project_id_short_circuits(self) -> None:
        ctx = _ctx(db_rows=[])
        pid = await docs_mcp._resolve_project_id(ctx, project_id="proj-x", repo=None)
        assert pid == "proj-x"
        # No DB query needed when project_id is given.
        assert ctx.db_pool.calls == []

    async def test_repo_one_match(self) -> None:
        ctx = _ctx(db_rows=[{"project_id": "proj-only"}])
        pid = await docs_mcp._resolve_project_id(ctx, project_id=None, repo="o/r")
        assert pid == "proj-only"

    async def test_repo_zero_matches_not_found(self) -> None:
        ctx = _ctx(db_rows=[])
        with pytest.raises(mcp_auth.MCPToolError) as exc:
            await docs_mcp._resolve_project_id(ctx, project_id=None, repo="o/r")
        assert exc.value.code == "not_found"

    async def test_repo_many_matches_ambiguous(self) -> None:
        ctx = _ctx(db_rows=[{"project_id": "p1"}, {"project_id": "p2"}])
        with pytest.raises(mcp_auth.MCPToolError) as exc:
            await docs_mcp._resolve_project_id(ctx, project_id=None, repo="o/r")
        assert exc.value.code == "ambiguous"

    async def test_neither_id_nor_repo_invalid(self) -> None:
        ctx = _ctx()
        with pytest.raises(mcp_auth.MCPToolError) as exc:
            await docs_mcp._resolve_project_id(ctx, project_id=None, repo=None)
        assert exc.value.code == "invalid_input"


# ===========================================================================
# Membership gate
# ===========================================================================


class TestMembershipGate:
    async def test_non_editor_denied_on_upload(self, mcp: Any) -> None:
        fn = _tool(mcp, "upload_document")
        # viewer cannot write -> not_found (no leak).
        with _install_scope(auth=_user_auth(), ctx=_ctx(role="viewer")):
            result = await fn(
                name="d", filename="d.md", content_base64=_b64(b"# x"), project_id="p"
            )
        _assert_error(result, category="client", code="not_found")

    async def test_non_member_denied(self, mcp: Any) -> None:
        fn = _tool(mcp, "upload_document")
        with _install_scope(auth=_user_auth(), ctx=_ctx(role=None)):
            result = await fn(
                name="d", filename="d.md", content_base64=_b64(b"# x"), project_id="p"
            )
        _assert_error(result, category="client", code="not_found")


# ===========================================================================
# upload_document validation
# ===========================================================================


class TestUploadValidation:
    async def test_happy_path(self, mcp: Any) -> None:
        fn = _tool(mcp, "upload_document")
        ctx = _ctx(role="editor")
        # The tool constructs DocumentRepository internally; swap it for the
        # in-memory fake so the happy path runs without a live DB.
        with _install_scope(auth=_user_auth(), ctx=ctx):
            result = await _upload_with_fake_repo(
                fn, name="Doc", filename="d.md", content_base64=_b64(b"# Hi"), project_id="p"
            )
        assert "error" not in result, result
        assert result["doc_type"] == "markdown"
        assert result["share_url"].startswith("https://app.abhirupghosh.com/d/")

    async def test_infer_doc_type_rejection(self, mcp: Any) -> None:
        fn = _tool(mcp, "upload_document")
        with _install_scope(auth=_user_auth(), ctx=_ctx()):
            result = await fn(
                name="d", filename="logo.png", content_base64=_b64(b"x"), project_id="p"
            )
        _assert_error(result, category="client", code="invalid_input")

    async def test_invalid_base64_rejected(self, mcp: Any) -> None:
        fn = _tool(mcp, "upload_document")
        with _install_scope(auth=_user_auth(), ctx=_ctx()):
            result = await fn(
                name="d", filename="d.md", content_base64="!!!not base64!!!", project_id="p"
            )
        _assert_error(result, category="client", code="invalid_base64")

    async def test_empty_document_rejected(self, mcp: Any) -> None:
        fn = _tool(mcp, "upload_document")
        with _install_scope(auth=_user_auth(), ctx=_ctx()):
            result = await fn(name="d", filename="d.md", content_base64=_b64(b""), project_id="p")
        _assert_error(result, category="client", code="invalid_input")

    async def test_invalid_visibility_rejected(self, mcp: Any) -> None:
        fn = _tool(mcp, "upload_document")
        with _install_scope(auth=_user_auth(), ctx=_ctx()):
            result = await fn(
                name="d",
                filename="d.md",
                content_base64=_b64(b"# x"),
                project_id="p",
                visibility="world",
            )
        _assert_error(result, category="client", code="invalid_input")

    async def test_oversize_rejected(self, mcp: Any, monkeypatch) -> None:
        from neura.config import get_settings

        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DOCUMENTS_MAX_BYTES", "4")
        get_settings.cache_clear()
        fn = _tool(mcp, "upload_document")
        with _install_scope(auth=_user_auth(), ctx=_ctx()):
            result = await fn(
                name="d",
                filename="d.md",
                content_base64=_b64(b"way too big"),
                project_id="p",
            )
        _assert_error(result, category="client", code="payload_too_large")
        get_settings.cache_clear()


# A helper that runs upload_document while swapping the constructed
# DocumentRepository for an in-memory fake (the tool builds it internally).
async def _upload_with_fake_repo(fn: Any, **kwargs: Any) -> Any:
    from unittest.mock import patch

    fake = FakeDocRepoForMcp()
    with patch.object(docs_mcp, "DocumentRepository", lambda _pool: fake):
        return await fn(**kwargs)


# ===========================================================================
# get / list / visibility / delete (with the repo swapped to in-memory)
# ===========================================================================


class TestReadAndManage:
    async def test_list_documents_viewer_ok(self, mcp: Any) -> None:
        from unittest.mock import patch

        fake = FakeDocRepoForMcp()
        await fake.create(project_id="p", name="d1", doc_type="markdown", visibility="project")
        fn = _tool(mcp, "list_documents")
        with (
            _install_scope(auth=_user_auth(), ctx=_ctx(role="viewer")),
            patch.object(docs_mcp, "DocumentRepository", lambda _pool: fake),
        ):
            result = await fn(project_id="p")
        assert result["count"] == 1
        assert result["items"][0]["share_url"]

    async def test_get_document_not_found(self, mcp: Any) -> None:
        from unittest.mock import patch

        fake = FakeDocRepoForMcp()
        fn = _tool(mcp, "get_document")
        with (
            _install_scope(auth=_user_auth(), ctx=_ctx(role="viewer")),
            patch.object(docs_mcp, "DocumentRepository", lambda _pool: fake),
        ):
            result = await fn(document_id=str(uuid.uuid4()))
        _assert_error(result, category="client", code="not_found")

    async def test_get_document_malformed_id_not_found(self, mcp: Any) -> None:
        fn = _tool(mcp, "get_document")
        with _install_scope(auth=_user_auth(), ctx=_ctx(role="viewer")):
            result = await fn(document_id="not-a-uuid")
        _assert_error(result, category="client", code="not_found")

    async def test_set_visibility_flips_public(self, mcp: Any) -> None:
        from unittest.mock import patch

        fake = FakeDocRepoForMcp()
        created = await fake.create(
            project_id="p", name="d", doc_type="markdown", visibility="project"
        )
        fn = _tool(mcp, "set_document_visibility")
        with (
            _install_scope(auth=_user_auth(), ctx=_ctx(role="editor")),
            patch.object(docs_mcp, "DocumentRepository", lambda _pool: fake),
        ):
            result = await fn(document_id=created["id"], visibility="public")
        assert result["visibility"] == "public"
        # Public docs surface on the share origin.
        assert result["share_url"].startswith("https://share.neura.abhirupghosh.com/")

    async def test_set_visibility_invalid_value(self, mcp: Any) -> None:
        from unittest.mock import patch

        fake = FakeDocRepoForMcp()
        created = await fake.create(
            project_id="p", name="d", doc_type="markdown", visibility="project"
        )
        fn = _tool(mcp, "set_document_visibility")
        with (
            _install_scope(auth=_user_auth(), ctx=_ctx(role="editor")),
            patch.object(docs_mcp, "DocumentRepository", lambda _pool: fake),
        ):
            result = await fn(document_id=created["id"], visibility="nope")
        _assert_error(result, category="client", code="invalid_input")

    async def test_delete_removes_blob_and_row(self, mcp: Any) -> None:
        from unittest.mock import patch

        fake = FakeDocRepoForMcp()
        created = await fake.create(
            project_id="p",
            name="d",
            doc_type="markdown",
            visibility="project",
            storage_key="documents/p/abc/d.md",
        )
        ctx = _ctx(role="editor")
        fn = _tool(mcp, "delete_document")
        with (
            _install_scope(auth=_user_auth(), ctx=ctx),
            patch.object(docs_mcp, "DocumentRepository", lambda _pool: fake),
        ):
            result = await fn(document_id=created["id"])
        assert result["deleted"] is True
        assert ctx.s3_storage.deleted == ["documents/p/abc/d.md"]
        assert created["id"] not in fake.rows


# ===========================================================================
# DB pool / storage unavailable
# ===========================================================================


class TestUnavailableDeps:
    async def test_missing_db_pool_is_external_error(self, mcp: Any) -> None:
        fn = _tool(mcp, "list_documents")
        ctx = _FakeCtx(db_pool=None, storage=FakeStorage(), member_repo=FakeMemberRepo("viewer"))
        with _install_scope(auth=_user_auth(), ctx=ctx):
            # repo resolution by repo name needs the pool -> db_unavailable.
            result = await fn(repo="o/r")
        _assert_error(result, category="external", code="db_unavailable")
