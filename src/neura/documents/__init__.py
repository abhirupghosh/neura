"""Hosted documents — project-scoped markdown / HTML upload + hosting.

A user (dashboard) or agent (``/mcp/docs``) uploads a markdown or HTML
document, ties it to a project, names it, and gets a shareable link. The raw
bytes live in S3/MinIO (``ctx.s3_storage``); :mod:`neura.documents.render`
turns them into safe HTML served behind a strict CSP.

* :mod:`neura.documents.render` — markdown→HTML, HTML sanitization, page
  shell, security headers. The single trust boundary for user content.
* :mod:`neura.documents.service` — format inference, storage keys, share
  links, the fetch+render pipeline shared by the in-app viewer, the MCP
  server, and the public share service.
* :mod:`neura.documents.mcp` — the ``/mcp/docs`` MCP write/read surface.
"""

from __future__ import annotations
