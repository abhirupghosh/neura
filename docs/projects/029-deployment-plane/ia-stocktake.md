---
doc_id: projects.029-deployment-plane.ia-stocktake
title: 029 — Post-cleanup stock-take + engineering ops IA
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
human_summary: Stock-take of the product surface left after the deployment-plane cleanup, and the proposed
  engineering-ops information architecture, companion to the interactive mockups.
machine_summary: 'Project 029 IA stock-take: current global nav (project picker, chat, todos, repositories,
  sales, transcripts, library, settings) and project tabs with their routes, what each really does, and
  the proposed engineering-ops IA; companion to docs/projects/029-deployment-plane/mockups/index.html.'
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
  supersedes: []
  superseded_by: []
  related_to:
  - projects.029-deployment-plane.spec
disclosure_group: project
source_paths:
  md: docs/projects/029-deployment-plane/ia-stocktake.md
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

# Post-cleanup stock-take + engineering ops IA

Companion to interactive mockups: [`mockups/index.html`](./mockups/index.html).

## What exists today (product-visible)

### Global nav (sidebar)

| Item | Route | Reality |
|------|-------|---------|
| Project picker | → `/projects/:id/issues` | Multi-repo containers (ADR-0026) |
| Chat | `/chat` | Personal agent chat |
| Todos | `/todos` | Personal commitment layer |
| Repositories | `/repos` | Org-wide PR firehose (not project-scoped) |
| Sales | `/sales` | **Vertical 2** — roster / enrich runs |
| Transcripts | `/transcripts` | Agent session telemetry / analytics |
| Library | `/library` | User-scoped artifact library |
| Settings | `/settings` | Slack/GitHub + API keys / MCP |

**Not in nav but still routed:** `/tasks` (stub), `/workspaces`, admin purge, PR companion (`/pr/r/:owner/:repo/:n`), fixtures.

### Project tabs

Issues · PRs · Chat · Library · Docs · Members · Settings

Default land: **Issues**.

### Deep product: PR Companion

Canonical PR unit: diff, checks, conversation, stack, related links, readiness. This is the right place to attach deploy + observability chips.

### Backend already useful for deploy plane

- GitHub webhooks + issue/PR cache
- Hookdeck gateway (028) — preview fan-out, signature trust
- `RailwayGraphQLDeployClient` — list deployments by project/env/service (polling client kept; brain path removed)
- Project integrations model (github / slack / notion; extend for railway / vercel / sentry)
- Workbench MCP artifacts on `(repo, pr)`

---

## Remove

| Item | Why |
|------|-----|
| `/tasks` | Stub only; Issues replaced it |
| Orphan `/workspaces` if unused in prod | Unclear product; confuses “project” |
| Project **Members** as top-level tab | Low traffic; belongs under Settings |
| Dual **Library + Docs** tabs | Same mental bucket: “stuff attached to work” |
| Global nav equal weight for Sales | Sales is vertical 2 — group, don’t co-mingle eng KPIs |

## Consolidate

| Today | Tomorrow |
|-------|----------|
| Library + Documents | **Artifacts** with filters: MCP evidence · hosted docs · uploads |
| Project settings sections | Single **Bindings** list: GitHub, Railway, Vercel, Sentry, Better Stack, Slack, Notion |
| Home = project grid only | **Ops home**: attention queue + project health cards (still lists projects) |
| Repos vs project PRs | Keep both: Repos = firehose; Project PRs = scoped. Cross-link “view in project” |

## Cross-link (high leverage)

1. **PR Companion ↔ Deploy** — chips + Deploys subpanel (Railway preview URL, Vercel preview, health).
2. **PR ↔ Issues** — already partial; make issue references first-class chips.
3. **PR ↔ Feed event** — every Hookdeck/GitHub/Railway event deep-links to companion.
4. **PR ↔ Artifacts** — workbench evidence already keyed by repo/PR.
5. **Project card → failing provider** — one click to binding or PR that broke deploy.
6. **Transcripts → PR/repo** when session metadata has it (eng-adjacent, not a second brain).

---

## Inferring Railway / Vercel for a project + PR

### Source of truth

`project_integrations` (or equivalent) with:

```text
type: railway | vercel | sentry | betterstack | …
external_ids: { project_id, optional service_ids[] / team_id }
config: { preview_name_pattern?, production_env? }
```

### Inference pipeline (suggest → confirm)

| Signal | Railway | Vercel |
|--------|---------|--------|
| GitHub repos on Neura project | Match services that deploy those repos (API + naming) | Match Vercel project `link.repo` / git resource |
| Token-scoped list | `RailwayGraphQLDeployClient` / projects list | Vercel `GET /v9/projects` |
| Preview envs | Env name `*-pr-{n}` (already in Hookdeck activation) | Deployment `meta.githubCommitRef` / PR number |
| PR join | `owner/repo` + `pr_number` + head SHA | Same |
| Hookdeck | Connection `gh-preview-pr-N` → preview host | Optional Vercel webhook via Hookdeck later |
| GitHub Deployments API | Supplementary | Supplementary |

**Do not** invent joins only from fuzzy name match in production UI without confirmation.

### PR-level deploy status algorithm

```text
given pr (owner, repo, number, head_sha):
  project = project_containing_repo(owner/repo)
  for binding in project.deploy_bindings:
    candidates = provider.list_deployments(binding, since=pr.updated_at)
    match where:
      env/name ~ pr number OR meta.branch == head_ref OR sha == head_sha
    expose: status, url, provider, last_transition_at
```

---

## Hookdeck as central feed

Hookdeck already sits in front of GitHub (and can front others). Neura should:

1. **Normalize** every delivery into `ops_events` (or Redis Stream per 028 console work):  
   `id, project_id?, provider, kind, severity, subject_ref (pr|issue|deploy|incident), payload_ref, occurred_at`
2. **Fan-in providers**: GitHub (now), Railway webhooks or poll→event, Vercel webhooks, Sentry webhooks, Better Stack incidents.
3. **UI**: global **Feed** + embed “latest N” on ops home and project overview.
4. **Reliability stays in Hookdeck** (retries, signatures); Neura is the productized view + ACL by project membership.

---

## Observability (Sentry, Better Stack, …)

Same pattern as deploys:

- Binding on project
- Events into feed
- On PR Companion: “issues for this release/SHA”
- Never a top-level “Sentry app” inside Neura

---

## Vertical split

| Vertical | Home question | Nav |
|----------|---------------|-----|
| **1 Eng ops** | What is broken or waiting on engineering? | Projects, Feed, Repos, Chat, Todos, Transcripts |
| **2 Sales ops** | What accounts need research / outreach state? | Sales (own IA inside) |

Shared: Settings, auth, maybe Library. No mixed dashboards.

---

## Suggested build order (UI)

1. Delete stubs; merge Library+Docs → Artifacts; Members → Settings  
2. Project Bindings UI + Railway suggest/confirm (reuse client)  
3. PR Companion Deploys panel (Railway previews first)  
4. Feed v0 (GitHub + Hookdeck delivery log normalized)  
5. Ops home attention strip  
6. Vercel binding + Sentry binding  
7. Better Stack / more providers as chips only  

---

## Mockups

Open [`mockups/index.html`](./mockups/index.html) in a browser (5 screens + this IA summary embedded).
