"""Tests for the hosted-documents HTTP router (:mod:`neura.server.api_documents`).

Mirrors ``tests/test_api_todos.py``: a bare FastAPI app, the auth dependency
overridden, ``request.state.user`` set by a tiny middleware, and a fake
``app.state.ctx`` carrying an in-memory ``document_repo`` + ``s3_storage`` +
``project_member_repo``. The router is gated by project RBAC, so the member
repo's ``get_role`` controls allow/deny; uploads ride the fake storage.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.db.models.user import User
from neura.server.api_auth import api_auth_dependency
from neura.server.api_documents import document_router

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeStored:
    def __init__(self, storage_key: str, size_bytes: int) -> None:
        self.storage_key = storage_key
        self.size_bytes = size_bytes
        self.checksum_sha256 = "sha-" + str(size_bytes)


class FakeStorage:
    def __init__(self) -> None:
        self.uploaded: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.blobs: dict[str, bytes] = {}

    async def upload(
        self, *, storage_key: str, data: bytes, content_type: str, public: bool
    ) -> FakeStored:
        self.uploaded.append(
            {"storage_key": storage_key, "content_type": content_type, "public": public}
        )
        self.blobs[storage_key] = data
        return FakeStored(storage_key, len(data))

    async def download(self, storage_key: str) -> bytes:
        return self.blobs.get(storage_key, b"")

    async def delete(self, storage_key: str) -> None:
        self.deleted.append(storage_key)


class FakeDocumentRepo:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self._seq = 0

    def _new_id(self) -> str:
        self._seq += 1
        return f"doc-{self._seq}"

    async def create(self, **kw: Any) -> dict[str, Any]:
        doc_id = self._new_id()
        row = {
            "id": doc_id,
            "share_token": f"tok-{self._seq}",
            "metadata": {},
            "created_at": None,
            "updated_at": None,
            **kw,
        }
        self.rows[doc_id] = row
        return dict(row)

    async def get(self, doc_id: str) -> dict[str, Any] | None:
        row = self.rows.get(doc_id)
        return dict(row) if row else None

    async def get_by_share_token(self, share_token: str) -> dict[str, Any] | None:
        for row in self.rows.values():
            if row.get("share_token") == share_token:
                return dict(row)
        return None

    async def list_for_project(self, project_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.rows.values() if r["project_id"] == project_id]

    async def update_meta(self, doc_id: str, **changes: Any) -> dict[str, Any] | None:
        row = self.rows.get(doc_id)
        if row is None:
            return None
        for k, v in changes.items():
            if k == "repo_full_name_set":
                continue
            if v is not None:
                row[k] = v
        return dict(row)

    async def delete(self, doc_id: str) -> None:
        self.rows.pop(doc_id, None)


class FakeMemberRepo:
    """Resolves a fixed role for every (project, user)."""

    def __init__(self, role: str | None) -> None:
        self.role = role

    async def get_role(self, project_id: str, user_id: str) -> str | None:
        return self.role


class UserMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, user_id: str = "u1", role: str = "agent") -> None:
        super().__init__(app)
        self.user_id = user_id
        self.role = role

    async def dispatch(self, request: Request, call_next: Callable):
        request.state.user = User(
            id=self.user_id,
            email=f"{self.user_id}@example.com",
            name=f"User {self.user_id}",
            password_hash="x",
            api_token=None,
            role=self.role,
            agent_slot=None,
            is_active=True,
            created_at=None,  # type: ignore[arg-type]
            updated_at=None,  # type: ignore[arg-type]
        )
        return await call_next(request)


def _client(
    repo: FakeDocumentRepo,
    storage: FakeStorage,
    *,
    role: str | None = "editor",
    user_id: str = "u1",
) -> TestClient:
    app = FastAPI()
    app.state.ctx = type(
        "Ctx",
        (),
        {
            "document_repo": repo,
            "s3_storage": storage,
            "project_member_repo": FakeMemberRepo(role),
        },
    )()
    app.add_middleware(UserMiddleware, user_id=user_id)
    app.dependency_overrides[api_auth_dependency] = lambda: "test-api-token"
    app.include_router(document_router)
    return TestClient(app)


_MD_FILE = ("notes.md", b"# Hello\n\nbody", "text/markdown")
_HTML_FILE = ("page.html", b"<p>hi</p>", "text/html")


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------


class TestUpload:
    def test_upload_markdown_returns_201(self) -> None:
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage)
        resp = client.post(
            "/api/documents",
            data={"project_id": "proj-1", "name": "My Notes"},
            files={"file": _MD_FILE},
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["doc_type"] == "markdown"
        assert body["name"] == "My Notes"
        assert body["share_url"]
        # The blob was stored privately (never world-readable).
        assert storage.uploaded[0]["public"] is False

    def test_reject_non_md_html_with_422(self) -> None:
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage)
        resp = client.post(
            "/api/documents",
            data={"project_id": "proj-1"},
            files={"file": ("logo.png", b"\x89PNG\r\n", "image/png")},
        )
        assert resp.status_code == 422
        assert storage.uploaded == []

    def test_empty_file_rejected_422(self) -> None:
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage)
        resp = client.post(
            "/api/documents",
            data={"project_id": "proj-1"},
            files={"file": ("empty.md", b"", "text/markdown")},
        )
        assert resp.status_code == 422

    def test_oversize_rejected_413(self, monkeypatch) -> None:
        from neura.config import get_settings

        get_settings.cache_clear()
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("DOCUMENTS_MAX_BYTES", "8")
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage)
        resp = client.post(
            "/api/documents",
            data={"project_id": "proj-1"},
            files={"file": ("big.md", b"0123456789ABCDEF", "text/markdown")},
        )
        assert resp.status_code == 413
        get_settings.cache_clear()

    def test_rbac_denied_returns_404(self) -> None:
        # A non-member (get_role -> None) is denied; not_found_on_denied -> 404.
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage, role=None)
        resp = client.post(
            "/api/documents",
            data={"project_id": "proj-secret"},
            files={"file": _MD_FILE},
        )
        assert resp.status_code == 404

    def test_viewer_cannot_upload(self) -> None:
        # Upload needs editor; a viewer role ranks below -> 404.
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage, role="viewer")
        resp = client.post(
            "/api/documents",
            data={"project_id": "proj-1"},
            files={"file": _MD_FILE},
        )
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# List / get
# ---------------------------------------------------------------------------


class TestList:
    def test_viewer_can_list(self) -> None:
        repo, storage = FakeDocumentRepo(), FakeStorage()
        # Seed two docs in proj-1 via an editor client.
        editor = _client(repo, storage, role="editor")
        editor.post("/api/documents", data={"project_id": "proj-1"}, files={"file": _MD_FILE})
        editor.post("/api/documents", data={"project_id": "proj-1"}, files={"file": _HTML_FILE})
        viewer = _client(repo, storage, role="viewer")
        resp = viewer.get("/api/documents", params={"project_id": "proj-1"})
        assert resp.status_code == 200
        assert len(resp.json()) == 2

    def test_list_rbac_denied_404(self) -> None:
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage, role=None)
        resp = client.get("/api/documents", params={"project_id": "p"})
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Rename (PATCH)
# ---------------------------------------------------------------------------


class TestPatch:
    def test_rename_updates_name(self) -> None:
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage)
        created = client.post(
            "/api/documents", data={"project_id": "proj-1"}, files={"file": _MD_FILE}
        ).json()
        resp = client.patch(f"/api/documents/{created['id']}", json={"name": "Renamed"})
        assert resp.status_code == 200
        assert resp.json()["name"] == "Renamed"

    def test_blank_name_rejected_422(self) -> None:
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage)
        created = client.post(
            "/api/documents", data={"project_id": "proj-1"}, files={"file": _MD_FILE}
        ).json()
        resp = client.patch(f"/api/documents/{created['id']}", json={"name": "   "})
        assert resp.status_code == 422

    def test_patch_unknown_doc_404(self) -> None:
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage)
        resp = client.patch("/api/documents/missing", json={"name": "x"})
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------


class TestDelete:
    def test_delete_removes_blob_and_row(self) -> None:
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage)
        created = client.post(
            "/api/documents", data={"project_id": "proj-1"}, files={"file": _MD_FILE}
        ).json()
        resp = client.delete(f"/api/documents/{created['id']}")
        assert resp.status_code == 204
        # Storage delete called with the stored key; row gone.
        assert storage.deleted == [created["storage_key"]]
        assert created["id"] not in repo.rows

    def test_delete_unknown_404(self) -> None:
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage)
        assert client.delete("/api/documents/missing").status_code == 404


# ---------------------------------------------------------------------------
# Content rendering route + CSP
# ---------------------------------------------------------------------------


class TestContent:
    def test_content_returns_html_with_csp(self) -> None:
        # Default visibility is `project` (internal) → rich, sandbox-isolated.
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage)
        created = client.post(
            "/api/documents", data={"project_id": "proj-1"}, files={"file": _MD_FILE}
        ).json()
        resp = client.get(f"/api/documents/{created['id']}/content")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/html")
        csp = resp.headers["content-security-policy"]
        # Internal docs use the sandbox CSP, not default-src 'none'.
        assert "sandbox allow-scripts" in csp
        assert "frame-ancestors 'self'" in csp
        assert "<h1>" in resp.text

    def test_internal_html_served_rich_and_isolated(self) -> None:
        # An internal (project) HTML doc keeps its <style>/<script> verbatim,
        # isolated by the sandbox CSP rather than stripped.
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage)
        rich = (
            "rich.html",
            b"<style>.x{color:red}</style><div class=x>hi</div><script>1</script>",
            "text/html",
        )
        created = client.post(
            "/api/documents", data={"project_id": "proj-1"}, files={"file": rich}
        ).json()
        resp = client.get(f"/api/documents/{created['id']}/content")
        assert resp.status_code == 200
        assert "<style>.x{color:red}</style>" in resp.text  # styles preserved
        assert "<script>1</script>" in resp.text  # scripts preserved
        csp = resp.headers["content-security-policy"]
        assert "sandbox allow-scripts" in csp
        assert "allow-same-origin" not in csp  # opaque origin → cannot reach app

    def test_public_doc_strict_csp_and_sanitized(self) -> None:
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage)
        rich = ("p.html", b"<div>safe</div><script>steal()</script>", "text/html")
        created = client.post(
            "/api/documents",
            data={"project_id": "proj-1", "visibility": "public"},
            files={"file": rich},
        ).json()
        resp = client.get(f"/api/documents/{created['id']}/content")
        assert resp.status_code == 200
        csp = resp.headers["content-security-policy"]
        assert "default-src 'none'" in csp  # public stays locked down
        assert "<script" not in resp.text.lower()  # public is sanitized

    def test_content_by_token_membership_checked(self) -> None:
        repo, storage = FakeDocumentRepo(), FakeStorage()
        editor = _client(repo, storage, role="editor")
        created = editor.post(
            "/api/documents", data={"project_id": "proj-1"}, files={"file": _MD_FILE}
        ).json()
        # A non-member hitting the token route gets 404 (no leak).
        outsider = _client(repo, storage, role=None)
        resp = outsider.get(f"/api/documents/by-token/{created['share_token']}/content")
        assert resp.status_code == 404

    def test_content_by_token_renders_for_member(self) -> None:
        repo, storage = FakeDocumentRepo(), FakeStorage()
        client = _client(repo, storage, role="viewer")
        # Seed as editor (viewer cannot upload), then read by token as viewer.
        editor = _client(repo, storage, role="editor")
        created = editor.post(
            "/api/documents", data={"project_id": "proj-1"}, files={"file": _HTML_FILE}
        ).json()
        resp = client.get(f"/api/documents/by-token/{created['share_token']}/content")
        assert resp.status_code == 200
        assert "<p>hi</p>" in resp.text
