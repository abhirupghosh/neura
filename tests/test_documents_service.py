"""Tests for :mod:`neura.documents.service` -- the pure helpers shared by the
dashboard API, the ``/mcp/docs`` server, and the public share service.

Covers format inference (extension + content-type + the ``None`` reject path),
storage-key composition, share-link building across visibility + base-URL
states, and the fetch->render pipeline against a fake storage object.
"""

from __future__ import annotations

import re

import pytest

from neura.documents.service import (
    CONTENT_TYPE,
    infer_doc_type,
    load_and_render,
    load_and_render_response,
    make_storage_key,
    safe_name,
    share_url,
)


class TestInferDocType:
    @pytest.mark.parametrize(
        "filename",
        [".md", ".markdown", ".mdown", ".mkd"],
    )
    def test_markdown_extensions(self, filename: str) -> None:
        assert infer_doc_type(f"notes{filename}", None) == "markdown"

    @pytest.mark.parametrize("filename", [".html", ".htm"])
    def test_html_extensions(self, filename: str) -> None:
        assert infer_doc_type(f"page{filename}", None) == "html"

    def test_extension_case_insensitive(self) -> None:
        assert infer_doc_type("README.MD", None) == "markdown"
        assert infer_doc_type("Index.HTML", None) == "html"

    def test_markdown_content_type_fallback(self) -> None:
        assert infer_doc_type("noext", "text/markdown") == "markdown"
        assert infer_doc_type("noext", "text/x-markdown") == "markdown"
        assert infer_doc_type("noext", "application/markdown") == "markdown"

    def test_html_content_type_fallback(self) -> None:
        assert infer_doc_type("noext", "text/html") == "html"
        assert infer_doc_type("noext", "application/xhtml+xml") == "html"

    def test_content_type_with_charset_param(self) -> None:
        assert infer_doc_type("noext", "text/html; charset=utf-8") == "html"

    def test_extension_wins_over_content_type(self) -> None:
        # .md extension beats a text/html content-type.
        assert infer_doc_type("notes.md", "text/html") == "markdown"

    def test_unknown_extension_returns_none(self) -> None:
        assert infer_doc_type("image.png", None) is None
        assert infer_doc_type("image.png", "image/png") is None

    def test_none_inputs_return_none(self) -> None:
        assert infer_doc_type(None, None) is None

    def test_canonical_content_type_map(self) -> None:
        assert CONTENT_TYPE["markdown"] == "text/markdown; charset=utf-8"
        assert CONTENT_TYPE["html"] == "text/html; charset=utf-8"


class TestSafeName:
    def test_sanitizes_unsafe_chars(self) -> None:
        assert safe_name("my file (1).md") == "my_file_1_.md"

    def test_strips_leading_trailing_separators(self) -> None:
        assert safe_name("__weird__") == "weird"
        assert safe_name("...dots...") == "dots"

    def test_empty_falls_back_to_document(self) -> None:
        assert safe_name("") == "document"
        assert safe_name("///") == "document"

    def test_caps_length_at_200(self) -> None:
        out = safe_name("a" * 500)
        assert len(out) == 200

    def test_preserves_safe_chars(self) -> None:
        assert safe_name("doc-1.2_final.md") == "doc-1.2_final.md"


class TestMakeStorageKey:
    def test_prefix_and_segments(self) -> None:
        key = make_storage_key("proj-123", "my doc.md")
        assert key.startswith("documents/")
        parts = key.split("/")
        # documents/{project}/{uuid}/{safe_name}
        assert parts[0] == "documents"
        assert parts[1] == "proj-123"
        assert re.fullmatch(r"[0-9a-f]{32}", parts[2])
        assert parts[3] == "my_doc.md"

    def test_uuid_makes_each_key_unique(self) -> None:
        k1 = make_storage_key("p", "same.md")
        k2 = make_storage_key("p", "same.md")
        assert k1 != k2

    def test_project_and_filename_sanitized(self) -> None:
        key = make_storage_key("proj/../x", "../../etc/passwd")
        # Path separators are neutralized, so no traversal is possible: the
        # key has exactly four slash-delimited segments and the user-supplied
        # project/filename segments carry no "/".
        parts = key.split("/")
        assert parts[0] == "documents"
        assert len(parts) == 4
        assert "/" not in parts[1]  # sanitized project segment
        assert "/" not in parts[3]  # sanitized filename segment
        # The filename slashes collapsed to underscores -> "etc_passwd".
        assert parts[3] == "etc_passwd"


class TestShareUrl:
    def test_public_uses_public_docs_base(self) -> None:
        row = {"visibility": "public", "share_token": "tok123"}
        url = share_url(
            row, public_docs_base="https://share.neura.abhirupghosh.com", app_base="https://app.x"
        )
        assert url == "https://share.neura.abhirupghosh.com/tok123"

    def test_public_strips_trailing_slash(self) -> None:
        row = {"visibility": "public", "share_token": "tok123"}
        url = share_url(row, public_docs_base="https://share.x/", app_base="")
        assert url == "https://share.x/tok123"

    def test_project_uses_app_base_with_d_prefix(self) -> None:
        row = {"visibility": "project", "share_token": "tok123"}
        url = share_url(
            row, public_docs_base="https://share.x", app_base="https://app.abhirupghosh.com"
        )
        assert url == "https://app.abhirupghosh.com/d/tok123"

    def test_public_relative_fallback_when_base_empty(self) -> None:
        row = {"visibility": "public", "share_token": "tok123"}
        url = share_url(row, public_docs_base="", app_base="")
        assert url == "/tok123"

    def test_project_relative_fallback_when_base_empty(self) -> None:
        row = {"visibility": "project", "share_token": "tok123"}
        url = share_url(row, public_docs_base="", app_base="")
        assert url == "/d/tok123"

    def test_missing_visibility_treated_as_project(self) -> None:
        row = {"share_token": "tok"}
        url = share_url(row, public_docs_base="https://s", app_base="https://a")
        assert url == "https://a/d/tok"


class _FakeStorage:
    """An object exposing async ``download(storage_key) -> bytes``."""

    def __init__(self, payload: bytes) -> None:
        self._payload = payload
        self.downloaded_key: str | None = None

    async def download(self, storage_key: str) -> bytes:
        self.downloaded_key = storage_key
        return self._payload


class TestLoadAndRender:
    async def test_renders_markdown_full_page(self) -> None:
        storage = _FakeStorage(b"# Title\n\n**bold**")
        row = {
            "storage_key": "documents/p/abc/notes.md",
            "name": "My Notes",
            "doc_type": "markdown",
        }
        html = await load_and_render(storage, row)
        assert storage.downloaded_key == "documents/p/abc/notes.md"
        assert "<title>My Notes</title>" in html
        assert "<h1>" in html
        assert "<strong>bold</strong>" in html

    async def test_renders_html_and_sanitizes(self) -> None:
        storage = _FakeStorage(b"<p>ok</p><script>evil()</script>")
        row = {"storage_key": "k", "name": "doc", "doc_type": "html"}
        html = await load_and_render(storage, row)
        assert "<p>ok</p>" in html
        assert "<script" not in html

    async def test_response_internal_html_rich_sandboxed(self) -> None:
        storage = _FakeStorage(b"<style>.a{}</style><script>go()</script><div>hi</div>")
        row = {"storage_key": "k", "name": "doc", "doc_type": "html", "visibility": "project"}
        html, headers = await load_and_render_response(storage, row, frame_ancestors="'self'")
        assert "<script>go()</script>" in html and "<style>.a{}</style>" in html
        assert "sandbox allow-scripts" in headers["Content-Security-Policy"]

    async def test_response_public_html_sanitized_strict(self) -> None:
        storage = _FakeStorage(b"<div>hi</div><script>go()</script>")
        row = {"storage_key": "k", "name": "doc", "doc_type": "html", "visibility": "public"}
        html, headers = await load_and_render_response(storage, row, frame_ancestors="'none'")
        assert "<script" not in html.lower()
        assert "default-src 'none'" in headers["Content-Security-Policy"]

    async def test_missing_name_falls_back_to_document_title(self) -> None:
        storage = _FakeStorage(b"# x")
        row = {"storage_key": "k", "name": None, "doc_type": "markdown"}
        html = await load_and_render(storage, row)
        assert "<title>Document</title>" in html
