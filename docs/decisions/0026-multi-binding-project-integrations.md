---
doc_id: decisions.0026-multi-binding-project-integrations
title: 0026 — Multi-binding project integrations with full fan-out and no primary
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
human_summary: A Neura project can bind any number of GitHub repos, Linear projects, Notion workspaces,
  and Slack channels; every binding gets full fan-out and none is primary.
machine_summary: ADR-0026. Migration 058 drops UNIQUE (project_id, integration_type) on project_integrations
  for a non-unique index and adds an optional label column; project_integrations rows become the single
  source of truth, the legacy single-value columns on projects stay nullable for back-compat, and ProjectIntegrationRepository
  gains list_by_type.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- projects
- integrations
- database
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: overview
source_paths:
  md: docs/decisions/0026-multi-binding-project-integrations.md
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

# 0026 — Multi-binding project integrations with full fan-out and no primary

- Status: accepted
- Date: 2026-06-14
- Deciders: Abhirup Ghosh

## Context

A Neura **project** binds to external integrations — GitHub repos, Linear
projects/teams, Notion workspaces, Slack channels. Until now the data model
enforced **exactly one binding of each type per project**:

- `project_integrations` had a `UNIQUE (project_id, integration_type)` index
  (migration `017`), so a project could hold one GitHub repo, one Linear
  project, one Notion workspace.
- The CRUD API rejected a second binding of any type with a `409`, blocked
  deleting the "last" Linear/GitHub binding with a `400`, and `create_project`
  accepted at most one Linear + one GitHub binding.
- Downstream readers assumed the singular shape: the Linear board read
  `project.linear_project_id` / `linear_team_id`; `load_project_context` kept
  only the last Linear/GitHub config it saw in a loop; the GitHub PR sync and
  the coding harness resolved a single repo.

Real projects span multiple repos (frontend + backend + infra), multiple
Linear teams, and multiple Slack channels. The one-per-type model forced users
to create several Neura projects for what is conceptually one project, and split
their board/PR views across them.

Two legacy surfaces complicate the picture:

1. The `projects` table still carries single-value columns
   (`linear_project_id`, `linear_team_id`, `notion_root_page_id`,
   `allowed_notion_page_ids`) that many readers historically trusted.
2. Per-binding identity matters for the UI (a settings screen must address
   "the frontend repo" vs "the backend repo" individually).

## Decision

**A project binds to N integrations of each type, with full fan-out and no
"primary" binding.** `project_integrations` rows become the single source of
truth.

### Schema (migration `058`)

- Drop the `UNIQUE (project_id, integration_type)` index; replace it with a
  **non-unique** index of the same name/columns so the "all bindings of type X
  for project P" lookup stays index-backed while N rows per pair are permitted.
- Add a nullable `label VARCHAR(200)` — an optional per-binding display name
  (e.g. "Frontend repo"). When empty the UI falls back to the config's natural
  identifier (`repo_full_name`, `workspace_name`, `channel_name`, …).
- **Keep** the legacy single-value columns on `projects`, nullable, for
  back-compat during the deprecation window (see below). They are no longer the
  source of truth.

### Repository + config layer

- `ProjectIntegrationRepository` gains `list_by_type(project_id, type)` and the
  batch `list_by_types_for_projects(...)`. `get_by_type` is retained but
  documented as deprecated (returns the oldest binding).
- A `SlackIntegrationConfig` joins the discriminated union, and
  `list_{github,linear,notion,slack}_integrations` helpers return every typed
  binding for a project.

### API contract (this is the stable contract two UI PRs build on)

- `POST /api/projects/` accepts **lists**: `github_repos`, `linear_bindings`,
  `notion_workspaces`, `slack_channels` (each entry may carry a `label`).
  Legacy single-value fields are accepted as back-compat shims (folded in as one
  extra binding).
- `POST /api/projects/{id}/integrations` no longer rejects a second binding of
  the same type, accepts `slack`, and accepts a `label`.
- `DELETE /api/projects/{id}/integrations/{int_id}` no longer guards the "last"
  Linear/GitHub binding — any binding may be removed, including the last.
- Responses: `IntegrationResponse` gains `project_id` + `label`;
  `ProjectResponse` gains `integrations_by_type` (the flat `integrations` list
  grouped by type). The top-level `linear_project_id` / `linear_team_id` become
  **deprecated mirrors** of the first Linear binding.

### Fan out every downstream reader (rewire now, not later)

- **GitHub webhook → project** already fanned out via
  `list_projects_for_github_repo`; unchanged. **PR cache sync** now walks ALL
  linked repos: `GitHubRepoSync.sync_repo(project_id, repo_full_name)` is the
  per-repo unit, `sync_project` iterates every binding, and the project-create
  backfill resolves a GitHub App client per repo owner.
- **Linear board / list / sync** aggregate across every binding: merged
  workflow states (de-duped by id), pooled issues, and `LinearSyncService`
  syncs each `(linear_project_id, linear_team_id)` pair. The
  agent-orchestrator project board pools issues across all bindings too.
- **`ProjectContext`** accumulates `linear_bindings` + `github_repo_names` for
  every binding; the singular fields remain as first-binding mirrors. The
  `ProjectToolGate` scope checks allow ANY bound Linear project / GitHub repo.
- **Coding harness** picks a repo among a project's bindings: an explicit
  `repo_full_name` wins; with exactly one bound repo it is used; with several
  and no explicit pick a clear ambiguity error is surfaced (no guessing); with
  no resolvable project binding it falls back to `CODING_HARNESS_DEFAULT_REPO`.
- **Slack** gains a `slack` binding type. Meeting-action and admin endpoints
  that take an explicit target team/project are unchanged — those are caller
  selections, not reads of a project's single binding.

## Consequences

**Positive**

- One Neura project models a real multi-repo / multi-team project; board and PR
  views unify across all bindings.
- The API + typed TS client (`CreateProjectInput`, `AddIntegrationInput`,
  `integrations_by_type`) is a stable contract two UI PRs build on independently.
- No reader silently trusts a stale single column; the canonical source is the
  `project_integrations` rows.

**Negative / trade-offs**

- Cross-binding pagination on the Linear list endpoint is approximate for the
  multi-binding case (over-fetch each scope at offset 0, pool, slice). The
  single-binding common case stays exact (offset/limit pushed to the repo).
- A project can now have **zero** bindings of a type; UI must handle the empty
  state rather than assuming one Linear + one GitHub.
- Linear `attach`/`create` still runs before the DB transaction, so a created
  Linear project can be orphaned if the insert fails (pre-existing V1 trade-off,
  now multiplied by N bindings). Saga/compensation remains a future concern.

## Deprecation path for the legacy single-value columns

The `projects` columns `linear_project_id`, `linear_team_id`,
`notion_root_page_id`, `allowed_notion_page_ids` are **kept nullable** and are
**no longer written as the source of truth** (create stamps the first linear
binding's ids onto them only as a back-compat mirror). Removal is staged:

1. **Now (this ADR):** rows become canonical; readers fan out over rows;
   columns are mirror-only and `ProjectResponse.linear_*` is marked deprecated.
2. **Next:** confirm via logs/grep that no reader reads the columns directly
   (the fan-out helpers `_resolve_linear_scopes` / `ProjectContext` already
   prefer rows). Stop populating the mirror on create.
3. **Later:** a follow-up migration drops the columns once a release has shipped
   with zero column reads, after which `ProjectResponse.linear_*` can be
   removed from the API and the TS `Project` type.
