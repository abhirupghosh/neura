---
doc_id: decisions.0025-hosted-documents
title: 0025 — Hosted documents with an origin-isolated public share service
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-06-14'
last_updated: '2026-06-14'
last_reviewed_at: '2026-06-14'
review_due_at: '2027-06-14'
review_cadence: 365d
human_summary: Users and agents upload markdown or HTML documents to a project and share them internally
  or publicly; public documents are served from a separate cookieless origin so hostile HTML cannot reach
  the authenticated app.
machine_summary: ADR-0025. Project-scoped document rows in the main DB with bytes in S3, visibility project|public
  and a share_token; rendering goes through neura.documents.render (markdown-it-py html=False, nh3 sanitization,
  strict CSP default-src 'none'); public documents are served by the origin-isolated neura.share.app (Railway
  neura-share, share.neura.abhirupghosh.com).
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- documents
- share-service
- security
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by:
  - runbooks.share-service
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: overview
source_paths:
  md: docs/decisions/0025-hosted-documents.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - document body
  - git history
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
  - last_reviewed_at
changelog:
- date: '2026-06-14'
  author: abhirup
  change_type: created
  summary: Created document (date from git history).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-03'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Completed frontmatter to the DocMetadata contract when the HTML twin registry was removed;
    metadata is inferred and needs human review.
  content_changed: false
  reviewers: []
  related_pr: '407'
---

# 0025 — Hosted documents with an origin-isolated public share service

- Status: accepted
- Date: 2026-06-14
- Deciders: Abhirup Ghosh

## Context

We want users (via the dashboard) and agents (via MCP) to upload a markdown or
HTML document, tie it to a Neura **project**, name it, and get a **shareable
link** — with both an internal (members-only) and a fully public sharing mode.

Two forces shaped the design:

1. **Hosting arbitrary user HTML is the highest-risk surface in the product.**
   A document served same-origin as the authenticated app is an XSS / session-
   theft / phishing vector: a single working `<script>` could read the app's
   cookies or call its API as the viewer.
2. Neura already has the building blocks — S3/MinIO blob storage
   (`S3Storage`), bearer-auth MCP servers (the `todo_mcp` main-DB pattern),
   project RBAC (`require_project_role_for_request`), and a repo→project link
   (the `github_prs` cache). We should reuse, not reinvent.

## Decision

**Documents are project-scoped rows in the main app DB**, with raw bytes in the
existing S3 bucket. A document has a `visibility` of `project` (default) or
`public`, and a high-entropy `share_token`.

**Rendering is a single trust boundary** (`neura.documents.render`): markdown is
rendered with `markdown-it-py` (`html=False`), uploaded HTML is sanitized with
`nh3` (ammonia — strips `<script>`, `on*` handlers, `javascript:`/`data:` URLs,
iframes, forms), and the result is framed in a self-contained page served with a
strict `Content-Security-Policy` (`default-src 'none'`). Sanitization + CSP are
two independent layers.

**Public documents are served by a separate, origin-isolated service**
(`neura.share.app` → Railway `neura-share` → `share.neura.abhirupghosh.com`). Running on a
distinct origin is the third layer: even a script that defeated sanitization +
CSP runs on a cookieless domain and cannot touch the main app. The share
service shares the DB (read) and S3 bucket but mounts none of the app's routes
and requires no auth — it serves only `public` rows; a `project` row resolves to
the same 404 body as an unknown token (no existence leak).

**Project documents stay auth-gated**, served same-origin by the main app at
`/api/documents/{id}/content` (sanitized + CSP, `frame-ancestors 'self'`),
embedded by the dashboard `/d/{token}` viewer in a sandboxed iframe.

**Agent-native parity:** a `/mcp/docs` MCP server exposes
`upload_document` / `list_documents` / `get_document` /
`set_document_visibility` / `delete_document`, each requiring a per-user bearer
and enforcing the **same project RBAC** as the dashboard (editor to write,
viewer to read) — the MCP surface cannot bypass project permissions. The caller
passes `repo` (owner/name), resolved to a project via `github_prs`, or an
explicit `project_id`.

## Consequences

- One bucket, two visibility modes, three defense layers for the public path.
- Flipping a doc `project ↔ public` is a metadata write — no re-upload, no new
  identifier (the `share_token` is minted up front for both modes).
- A new Railway service (`neura-share`) is required; it reuses the root
  `Dockerfile` with start command `uvicorn neura.share.app:app` and
  `NEURA_SKIP_ALEMBIC=1`. See `docs/runbooks/share-service.md`.
- `markdown-it-py` + `nh3` are new runtime dependencies.
- Future: truly public links could later get their own auth/expiry/password
  options; the `visibility` enum and `share_token` leave room without a schema
  rewrite.

## Alternatives considered

- **Serve everything same-origin, sanitize only.** Rejected: one sanitizer bug
  = app-session compromise. The separate origin is cheap insurance.
- **Reuse the generic `files` table / `/api/files`.** Rejected: documents need
  rendering, a share token, visibility semantics, and a repo tie — a distinct
  table keeps `files` simple and the access model explicit.
- **Store docs in the agent_workbench (R2) schema** (repo-keyed). Rejected: the
  product decision is project-scoped with project RBAC, which lives in the main
  DB next to `projects` / `project_members`.
