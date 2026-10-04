---
doc_id: projects.029-deployment-plane.vision-pipelines
title: 029 — Project pipelines (basic IA)
section: projects
type: design_note
doc_kind: design_note
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-08-06'
last_updated: '2026-08-06'
last_reviewed_at: '2026-08-06'
review_due_at: '2026-11-04'
review_cadence: 90d
human_summary: 'Basic product shape for v1: each project gets a CodePipeline-style pipeline view of delivery
  stages with per-stage status, an optional canary stage, and a small control strip, not split by vendor.'
machine_summary: 'Project 029 pipelines IA for v1 UI, superseding the control-room/Floor direction: horizontal
  delivery stages with idle/running/succeeded/failed status, explicit canary stage, retry/promote/open-run
  controls only when wired, sources (GitHub, Railway, Sentry) as metadata under a unified stage.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- architect
- agent
systems:
- frontend
- projects
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes:
  - projects.029-deployment-plane.vision-control-room
  superseded_by: []
  related_to:
  - projects.029-deployment-plane.spec
disclosure_group: project
source_paths:
  md: docs/projects/029-deployment-plane/vision-pipelines.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - existing frontmatter
  - document body
  - git history
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
  - last_reviewed_at
changelog:
- date: '2026-08-06'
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

# Project pipelines — basic product shape

Supersedes the earlier “control room / multi-room Floor” direction for **v1 UI**.

## What we are building

For each **project** (set of repos + bindings), a **pipeline view** in the spirit of Amazon CodePipeline / console pipelines:

- Horizontal **stages** for the delivery path (not a board of tickets, not a feed wall)
- Clear **status per stage** (idle / running / succeeded / failed)
- **Canary** as an explicit stage when configured
- A small **control** strip (retry, promote, open latest run — only when wired)
- **Not split by vendor** (no GitHub tab vs Railway tab vs Sentry tab). Sources are metadata under a unified stage or error.

## Chrome

**Tabbed project chrome** (same shell, switch views):

| Tab | Purpose |
|-----|---------|
| **Pipeline** | Default. Stage strip + latest run + canary/prod status |
| **Work** | Issues **and** PRs together (issues primary, PRs adjacent/linked) |
| **Errors** | One list: failing checks, deploy fails, Sentry, uptime — with metadata |
| **Chat** | Project chat (keep; already good and durable) |

Optional later: Settings as a tab or gear. No Feed-as-home. No multi-lane “agenting” board in v1.

## Work tab (issues + PRs)

- **Issues up top / primary list** — open work
- **PRs linked or second list** — same page, not a separate mental app
- Row click → detail (comments, linked PR, later: agent chats/transcripts for that issue/PR when ingestion is solid)
- Dive deeper only on demand; list stays scannable

## Errors tab

Single stream, **not** per-provider pages:

```text
severity · stage · title · when · subject (PR # / issue # / service) · deep link
```

Providers (GitHub check, Railway, Sentry, …) appear as **metadata chips**, not navigation.

## Pipeline stages (v1 suggestion)

Minimal default path (hide stages with no binding):

1. **Source** — latest commit / open PR heads on bound repos  
2. **Verify** — CI / checks for the active PR or main  
3. **Preview** — PR environment(s)  
4. **Canary** — if project has canary env/service  
5. **Production** — prod deploy status  
6. **Health** — post-deploy signal (errors/uptime), still one stage not a Sentry app  

Control center = **selected stage detail + actions** under the strip (Amazon-style: click stage → execution detail), not a separate product.

## What we keep from today

- Project as multi-repo container  
- Chat (project + personal)  
- PR Companion for **deep PR** (diff/comments) linked from Work / Pipeline  
- Existing integrations as data behind stages  

## What we drop from prior mockups (for now)

- Company-wide social Feed as primary UX  
- Multi-lane “motion board”  
- Dense agent control room on home  
- Split-by-source settings-as-navigation  

Agent sandboxes, MCP evidence, transcripts-on-issue can attach **into Work detail and Pipeline stage detail** later without changing the chrome.

## Start basic

Almost nobody uses the product daily. Ship:

1. Tabbed project shell  
2. Static/wired Pipeline strip (even if some stages “unbound”)  
3. Work = issues + PRs list  
4. Errors = unified empty-capable list  
5. Chat unchanged  

Polish inference, canaries, and transcript attach after the shell is habitual.

Mockup: [`mockups/pipelines.html`](./mockups/pipelines.html)
