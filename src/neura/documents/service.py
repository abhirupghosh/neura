"""Format inference, storage keys, share links, and the fetch→render pipeline.

Pure helpers shared by the three consumers of a hosted document:

* the authenticated dashboard API (:mod:`neura.server.api_documents`),
* the ``/mcp/docs`` MCP server (:mod:`neura.documents.mcp`),
* the public origin-isolated share service (:mod:`neura.share.app`).

Keeping these here (not in the route layer) means the share service can render
a document without importing any FastAPI app context.
"""

from __future__ import annotations

import re
import uuid
from typing import Literal

from neura.documents.render import render_document, render_full_page

DocType = Literal["markdown", "html"]

_MARKDOWN_EXTS = (".md", ".markdown", ".mdown", ".mkd")
_HTML_EXTS = (".html", ".htm")
_MARKDOWN_TYPES = ("text/markdown", "text/x-markdown", "application/markdown")
_HTML_TYPES = ("text/html", "application/xhtml+xml")

# Canonical content-type stored per doc_type (what the share service serves).
CONTENT_TYPE: dict[str, str] = {
    "markdown": "text/markdown; charset=utf-8",
    "html": "text/html; charset=utf-8",
}


def infer_doc_type(filename: str | None, content_type: str | None) -> DocType | None:
    """Classify an upload as ``markdown`` / ``html``, or ``None`` if neither.

    Extension wins (it's what users control); content-type is the fallback. A
    ``None`` result is the caller's signal to reject the upload — only markdown
    and HTML are hostable.
    """
    name = (filename or "").lower().strip()
    if name.endswith(_MARKDOWN_EXTS):
        return "markdown"
    if name.endswith(_HTML_EXTS):
        return "html"
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype in _MARKDOWN_TYPES:
        return "markdown"
    if ctype in _HTML_TYPES:
        return "html"
    return None


def safe_name(name: str) -> str:
    """Sanitize a user-supplied name/filename to a storage-safe segment."""
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", name or "").strip("._-") or "document"
    return base[:200]


def make_storage_key(project_id: str, filename: str) -> str:
    """Compose the S3 object key: ``documents/{project_id}/{uuid}/{safe_name}``.

    The uuid segment (independent of the document's DB id) guarantees a unique
    key per upload, so re-uploading the same filename never collides and the
    ``uq_documents_storage_key`` constraint always holds.
    """
    return f"documents/{safe_name(project_id)}/{uuid.uuid4().hex}/{safe_name(filename)}"


def share_url(row: dict, *, public_docs_base: str, app_base: str) -> str:
    """Build the shareable link for a document row.

    * ``public`` → the origin-isolated share service (``share.neura.abhirupghosh.com``):
      ``{public_docs_base}/{share_token}``.
    * ``project`` → an auth-gated dashboard viewer on the app origin:
      ``{app_base}/d/{share_token}`` (the viewer calls the membership-checked
      content endpoint and renders the doc in a sandboxed frame).

    Falls back to a relative path when a base URL is unset so the link is never
    a malformed ``None/token``.
    """
    token = row.get("share_token", "")
    if row.get("visibility") == "public":
        base = (public_docs_base or "").rstrip("/")
        return f"{base}/{token}" if base else f"/{token}"
    base = (app_base or "").rstrip("/")
    return f"{base}/d/{token}" if base else f"/d/{token}"


async def load_and_render(storage: object, row: dict) -> str:
    """Fetch a document's bytes and render the strict, sanitized full page.

    Back-compat helper that always applies the strict (public) rendering. New
    callers should prefer :func:`load_and_render_response`, which returns the
    response headers and honours the document's visibility.
    """
    raw = await storage.download(row["storage_key"])  # type: ignore[attr-defined]
    return render_full_page(
        title=row.get("name") or "Document",
        doc_type=row["doc_type"],
        raw_bytes=raw,
    )


async def load_and_render_response(
    storage: object, row: dict, *, frame_ancestors: str = "'self'"
) -> tuple[str, dict[str, str]]:
    """Fetch a document's bytes and render ``(html, headers)`` for its visibility.

    ``public`` docs are sanitized + strict-CSP; ``project`` (internal) docs are
    served rich and isolated via the sandbox CSP. See
    :func:`neura.documents.render.render_document`. ``frame_ancestors`` is set by
    the caller: the main app passes ``'self'`` (its viewer frames the doc); the
    public share service passes ``'none'``.
    """
    raw = await storage.download(row["storage_key"])  # type: ignore[attr-defined]
    return render_document(
        visibility=row.get("visibility") or "project",
        doc_type=row["doc_type"],
        title=row.get("name") or "Document",
        raw_bytes=raw,
        frame_ancestors=frame_ancestors,
    )
