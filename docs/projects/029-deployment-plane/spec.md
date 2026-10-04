---
doc_id: projects.029-deployment-plane.spec
title: 029 — Deployment Plane
section: projects
type: spec
doc_kind: feature_spec
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-08-05'
last_updated: '2026-08-05'
last_reviewed_at: '2026-08-05'
review_due_at: '2026-08-19'
review_cadence: 14d
human_summary: Reposition Neura as a deployment plane — multi-repo projects with GitHub Issues/PRs, MCP
  artifacts, agent chat, and Hookdeck/preview deploy status — while aggressively deleting legacy product
  surfaces (boards, design-system UI, intelligence, coding harness, automations).
machine_summary: Product-scope and cleanup series for Neura as deployment plane. First-class surfaces
  are GitHub Issues+PRs+comments, MCP workbench artifacts, multi-repo projects, agent chat, plus Hookdeck/Railway
  preview status (Vercel/Planetscale/Xata later). Keep sales, todos, transcripts, hosted docs+share. Delete
  design-system product, intelligence/org-brain, boards chrome, coding harness, browser tests, automations/briefs.
  PR0 strips global nav and project tabs only; later PRs delete packages. design_system Postgres schema
  is not dropped early; MCP unregister gated on dss write path.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- architect
- agent
systems:
- frontend
- github
- mcp
- projects
- hookdeck
related_docs:
  implements: []
  depends_on:
  - projects.028-hookdeck-gateway-and-dev-console.spec
  - projects.002-agent-workbench
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0026-multi-repo-projects
  - runbooks.railway-preview-envs
disclosure_group: project
source_paths:
  md: docs/projects/029-deployment-plane/spec.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - approved deployment-plane cleanup plan (session 019fd395)
  review_required_fields:
  - owners
  - systems
changelog:
- date: '2026-08-05'
  author: grok-build
  change_type: created
  summary: Scaffolded product-scope spec and cleanup PR series for deployment-plane repositioning; PR0
    nav strip.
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

# 029 — Deployment Plane

## Problem

Neura grew several product surfaces (Linear boards, design-system workbench, intelligence/org-brain, coding harness, automations) that compete for attention with the path that ships value: **track work on GitHub, review PRs, attach agent artifacts, see preview/deploy status.** The product should look and navigate like a deployment plane before large package deletes.

## Goal

Make Neura the **deployment plane** for Neura:

| First-class | Notes |
|-------------|--------|
| GitHub Issues + PRs + comments | Sole tracker after Linear cutover; PR Companion stays canonical PR detail |
| MCP artifacts | Workbench evidence / learnings / claims |
| Projects as multi-repo containers | ADR-0026 bindings |
| Agent chat | Personal + project |
| Deploy / preview status | Hookdeck + Railway now; Vercel / Planetscale / Xata later |

**Explicit keeps:** Sales, todos, transcripts, hosted documents + share.

**Explicit removes (later PRs):** Design system product UI/API/MCP (DB frozen), intelligence/org-brain, boards chrome, coding harness, browser tests, automations/briefs.

## Non-goals (this project / PR0)

- Mass-delete of `design_system` / intelligence / sandbox packages
- Dropping Postgres tables or Infisical secrets
- One-click env provisioning or deep Vercel/Planetscale/Xata control APIs
- Swarm coding harness revival

## Product scope (locked)

| Topic | Decision |
|--------|----------|
| Legacy treatment | **Aggressive delete** (not hide-only), ordered by risk |
| Design system DB | **Do not drop** `design_system` schema in early cleanup PRs |
| Design system MCP | Unregister only after confirming dss no longer needs Neura write MCP |
| Tracker | GitHub Issues only (Linear product already removed) |

## Cleanup series

| PR | Scope |
|----|--------|
| **PR0** | Nav strip + home redirect + this spec (routes may still 404 later) |
| PR1 | Linear/board dead wood (unmounted UI, stubs); leave `linear_*` tables |
| PR2 | Coding harness + browser tests product out; freeze DB tables |
| PR3 | Automations + briefs product out |
| PR4 | Intelligence / org-brain (sliced; careful with Notion/Slack for chat/docs) |
| PR5 | Design system product delete (gated on dss) |
| PR6 | MCP consolidation → prefer `/mcp/agent-workbench` (+ docs, todo) |
| PR7 | Optional table drops after traffic zero |

## PR0 exit criteria (this slice)

1. **Global nav** keeps Chat, Todos, Repositories, Sales, Transcripts, Library, Settings; removes Intelligence, Boards, Automations, Design System, Meetings deep-link.
2. **Project tabs** keep Issues, PRs, Chat, Library, Docs, Members, Settings; drop Board, Tasks, Sessions, Memories from the tab bar (pages remain until later PRs).
3. **Home / post-login** redirect to `/projects` (not `/memories`).
4. **Default project land** is Issues (not Board).
5. Spec exists under `docs/projects/029-deployment-plane/`.

## Build on (do not reinvent)

- GitHub Issues cache + project Issues UI
- GitHub PRs cache + PR Companion (`/pr/r/:owner/:repo/:n`)
- Workbench MCP (evidence, learnings, claims)
- Hookdeck project 028 (preview fan-out)
- Multi-repo project bindings (ADR-0026)

## Deployment plane MVP (after PR0–1)

1. Issue detail + comment writeback productized on Issues UI  
2. Artifacts panel on PR/issue from workbench MCP  
3. Preview/deploy status v0 (Railway via Hookdeck knowledge; placeholders for other platforms)

## Critical risk: design system vs dss

`design-system-schema` (dss) reads design-system Postgres at build time and historically wrote via Neura MCP. Prefer: delete Neura DS **UI** first; keep DB; gate MCP unregister on “dss still needs write MCP?”.
