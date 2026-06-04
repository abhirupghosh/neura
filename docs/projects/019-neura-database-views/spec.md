---
doc_id: projects.019-neura-database-views
title: "019 - Neura Database Views"
section: projects
type: spec
doc_kind: project_spec
status: draft
sync_mode: manual
owners:
  - team: product-engineering
    name: null
created_at: '2026-06-04'
last_updated: '2026-06-04'
last_reviewed_at: '2026-06-04'
review_due_at: '2026-07-04'
review_cadence: 30d
human_summary: Discovery draft for a Notion-like Neura database and saved-view primitive, with telemetry plus code/CLI/browser harness runs as the v1 proving surface and project-shared access resolved only through project_members.
machine_summary: "V1 proving surface: telemetry sessions/events/facts, code_sessions/code_session_events, agent_sessions/agent_actions, and browser_test_runs as execution records. A Neura database can span multiple backing tables/resources. Saved views persist filters, sorts, groups, display columns, and layout preferences; personal and project-shared scopes are required, with project-shared reads/writes gated only by project_members. Defaults are inferred from source schemas and user-adjustable per view. User-added fields are Neura-only annotations. Source-owned fields require typed write-through adapters; v1 harness/telemetry evidence is read-only except annotations. Browser run rows are in scope, but the browser test definition/project asset model is explicitly deferred."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
  - engineer
  - agent
  - designer
systems:
  - frontend
  - database
  - telemetry
  - agents
  - browser-testing
  - projects
  - authorization
related_docs:
  implements: []
  depends_on:
    - projects.015-background-coding-harness
    - docs.architecture.coding-harness
    - projects.018-app-surface-simplification
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
    - projects.014-automations
    - projects.016-neura-todo-layer
    - encyclopedia.db.browser-test-runs
recommended_next_docs:
  - docs.architecture.coding-harness
  - projects.018-app-surface-simplification
  - encyclopedia.db.browser-test-runs
disclosure_group: project
source_paths:
  md: docs/projects/019-neura-database-views/spec.md
  html: docs/projects/019-neura-database-views/spec.html
metadata_quality:
  state: needs_human_review
  inferred_from:
    - user direction on 2026-06-04
    - static inspection of telemetry, code-session, CLI-session, browser-run, project-member, and code-telemetry sources on 2026-06-04
    - product research into Notion database views and Linear custom views on 2026-06-04
  review_required_fields:
    - final product approval for the database primitive
    - project resolution design for telemetry and browser runs
    - API naming and storage schema decision
    - human-facing HTML companion artifact
changelog:
  - date: '2026-06-04'
    author: codex-gpt-5
    change_type: created
    summary: Created discovery draft for the Neura database/saved-view primitive after multi-agent schema, UX, authz, and annotation discovery.
    content_changed: true
    reviewers: []
    related_pr: null
order: 19
summary: Discovery draft for a Notion-like Neura database and saved-view primitive, with telemetry plus code/CLI/browser harness runs as the v1 proving surface and project-shared access resolved only through project_members.
---

# 019 - Neura Database Views

> **Companion HTML:** not generated yet. This file is the agent-facing Markdown source.
> **Prior inventory:** [018 - App Surface Simplification Inventory](../018-app-surface-simplification/app-surface-inventory.md)

## Purpose

Define the v1 shape of a platform-wide Neura database primitive before implementation starts.

The goal is to simplify the frontend by replacing many bespoke list pages with one shared database surface that can render resource-specific views. The first proving surface is telemetry plus harness runs.

## Locked User Decisions

These are not open for an implementation agent to reinterpret.

| Decision | Required behavior |
|---|---|
| A Neura database can include multiple backing tables/resources. | Agents, repos, tickets, issues, todos, telemetry, and run records are resource families under one frontend/database primitive, not necessarily one SQL table. |
| V1 proving surface is telemetry plus harness runs. | V1 covers telemetry and execution records for code, CLI, and browser runs. |
| Harness runs are execution records. | A harness run is a durable execution/evidence row. A saved view over runs is dynamic query state, not a run snapshot. |
| Access resolves through project members only. | Project-shared access must be authorized via `project_members` membership and role checks. Do not use GitHub repo access, Linear access, org-global membership, or source-system permissions as a substitute for Neura project membership. |
| V1 scopes are personal and project-shared. | Personal views are visible only to the owner. Project-shared views are visible only to members of the target project. |
| Personal overrides cover filters, sorts, and groups. | A project-shared view has a shared baseline. Each user can override filters, sort stack, grouping, and display columns locally. |
| Common columns are settable per view for a specific user. | The field catalog provides defaults, but each user can choose which common columns appear in a view. |
| Initial default columns are inferred from table schemas. | First-load column sets must be generated from the source fields and normalized execution-field heuristics, then editable. |
| User-added fields are Neura-only annotations. | Custom fields created in the database UI do not mutate source tables. They attach as Neura annotation fields to a resource identity. |
| User-edited source-owned fields write through to the source system. | Source-owned editable fields need explicit typed write-through adapters. For v1 telemetry and harness evidence, source fields are read-only unless a write adapter is explicitly implemented. |
| Telemetry repo attribution comes from `code/code-telemetry`. | Repo/project resolution for telemetry should use the code-telemetry cwd resolver/uploader pipeline, not ad-hoc frontend inference. |
| Browser tests are later. | Browser run execution rows are in scope for v1 harness runs. The browser test definition model, test authoring UX, and project asset model are deferred. |

## Implementation Decisions For V1

These decisions close the implementation checkpoint for the first proving slice.

| Decision | V1 choice | Rationale |
|---|---|---|
| Saved-view row API shape | Use route-scoped endpoints for persisted views: list/create personal views under `/api/database-views`, list/create project-shared views under `/api/projects/{project_id}/database-views`, and execute a saved view with `/api/database-views/{saved_view_id}/rows`. Ad-hoc queries use `/api/database-rows/query`. | Avoids the existing `view=summary|full` projection collision and keeps saved-view identity distinct from transient query state. |
| Saved-view storage shape | Store saved views in a first-class `database_saved_views` table. The row owns `scope`, optional `project_id`, optional `owner_user_id`, selected resource families, filter tree, sort stack, grouping config, display config, layout, and metadata. | Keeps shared baselines durable and queryable without creating static row membership. JSON config is acceptable for live query/display state; source rows remain in source tables. |
| Personal override storage | Store overrides in a sidecar `database_saved_view_overrides` table keyed by `(saved_view_id, user_id)`. Overrides can replace filters, sorts, grouping, layout, and display config. Resetting an override deletes the sidecar row. | Avoids write contention on project-shared baseline rows and gives each member a deterministic local layer. |
| Telemetry repo-to-project materialization | Materialize row-to-project resolution in a generic `database_resource_project_links` table keyed by `(resource_family, resource_id, project_id)`. Telemetry links are produced by the code-telemetry cwd/repo resolver and then matched to Neura project GitHub integrations. Existing rows may be backfilled only when repo matching is unambiguous. | Project-shared views need deterministic server-side filtering. Read-time frontend inference is not acceptable for authorization. |
| Minimal browser-run project association | Add a nullable `project_id` to `browser_test_runs` as execution-row scope only. Do not add browser test definition ownership or browser test project assets in this milestone. Project-shared browser-run rows require `browser_test_runs.project_id = requested project_id`. | This exposes execution records without committing to the later browser test product model. Null project ids stay out of project-shared views. |
| Project-shared mutation role | Require `editor` or `owner` to create, update, or delete project-shared saved views and project-scoped annotation fields. `viewer` can read project-shared views and create personal overrides. | Matches existing project role semantics: viewers can consume shared project data, editors can mutate shared project configuration, owners retain membership control. |
| Annotation projection shape | Treat annotation fields as catalog fields with stable slugs `annotation:{field_id}`. The human slug remains annotation metadata, not query identity. Row responses project values in both `row.values["annotation:{field_id}"]` for filtering/sorting/display and `row.annotations[field_id]` for detail UIs. | Field ids are globally stable, avoid collisions across personal/project annotations, and let saved-view overrides reference annotations without mutating source-owned evidence tables. |
| Lazy evidence loading shape | Keep list rows compact. Evidence-heavy payloads load through `/api/database-rows/{resource_family}/{resource_id}/evidence`, optionally scoped by `project_id` for project-shared reads. | Avoids pushing full event payloads, screenshots, reports, and action logs into every table query while retaining server-side project isolation. |

Adjacent choices for this slice:

- Annotation fields are supported for top-level execution rows in v1: `telemetry_session`, `code_session`, `agent_session`, and `browser_run`. Event/action row annotations are deferred until the detail-drawer UX proves they are useful.
- Telemetry aggregates are backing facts for computed fields and summary layouts, not first-class saved-view row identities in v1. Annotate the underlying execution rows instead.
- Source writeback adapters remain out of the harness proving slice. Telemetry and harness evidence source fields are read-only unless an explicit lifecycle API already owns the mutation.

## External Product Model

Research inputs:

- Notion separates databases/data sources from views. A view persists layout, filters, sort, group, and visible properties over live records.
- Notion filters are composable and property-aware. Different layouts expose layout-specific display options.
- Linear custom views are durable workspaces over live issue/resource filters, with saved display settings and personal/team contexts.

Neura should borrow the durable "view as live query configuration" model, not a static snapshot model.

## Terms

| Term | Definition |
|---|---|
| Neura database | A user-facing collection workspace that can include one or more resource families backed by different source tables or systems. |
| Resource family | A typed set of records with a source identity and field catalog, such as telemetry sessions, code sessions, CLI sessions, browser runs, todos, repositories, or tickets. |
| Field catalog | The typed registry of fields available for filters, sorting, grouping, display, validation, and edit policy for a resource family. |
| Common column | A normalized display field that can map across multiple resource families, such as status, repo, project, started time, duration, cost, error, or evidence links. |
| Saved view | A named, persisted query/display configuration over one or more resource families. It stores filters, sorts, groups, layout, and display columns. It never stores static membership. |
| Personal override | A user-local override of a shared view's filters, sorts, groups, layout, or display columns. |
| Annotation field | A Neura-owned custom field attached to a resource identity. It is editable in Neura and does not write to the source system. |
| Source-owned field | A field owned by an external/source system or immutable evidence table. It is read-only unless a typed write-through adapter exists. |
| Harness run | A code, CLI, or browser execution record with status, timestamps, provenance, evidence, artifacts, and error state. |

## Current Source Inventory

### Authorization

Project access already has a canonical source:

| Source | Relevant files | Notes |
|---|---|---|
| `project_members` table | `src/neura/db/migrations/versions/024_project_members.py`, `src/neura/db/repositories/project_member_repo.py` | Composite primary key `(project_id, user_id)` with roles `owner`, `editor`, `viewer`. |
| Project role dependency | `src/neura/server/dependencies.py`, `src/neura/server/api_projects.py`, `src/neura/server/api_projects_members.py` | Existing route helpers already gate project reads/writes through membership. |

V1 project-shared views must use the same membership path. If a row cannot be resolved to a Neura project, it must not appear in a project-shared view.

### Telemetry

| Resource family | Source fields | Relevant files | V1 posture |
|---|---|---|---|
| Telemetry sessions | `id`, `user_id`, `device_id`, `tool`, `external_session_id`, `started_at`, `last_event_at`, `cwd`, `repo_owner`, `repo_name`, `branch`, `base_commit`, `created_at` | `src/neura/db/models/telemetry.py`, `src/neura/db/migrations/versions/053_telemetry_ingestion.py`, `src/neura/server/api_telemetry.py` | Read-only source fields plus Neura annotations. Project-shared visibility requires project resolution from repo attribution. |
| Telemetry events | `id`, `session_id`, `seq`, `idempotency_key`, `type`, `payload`, `occurred_at`, `ingested_at` | `src/neura/db/models/telemetry.py`, `src/neura/server/api_telemetry.py` | Append-only evidence. Display as event rows or nested session drill-downs. |
| Telemetry facts/aggregates | Session/event/parallelism/transition facts and CAGGs | `src/neura/db/migrations_telemetry/versions/`, `src/neura/server/schemas/telemetry_agg.py`, `src/neura/db/repositories/telemetry_agg_repo.py`, `frontend/src/lib/api/telemetry-agg.ts` | Read-only analytical backing for default views. Do not conflate aggregate views with saved-view identity. |
| Telemetry UI composer state | `primitive`, dimensions, window, bucket, viz, filters | `frontend/src/lib/composer.ts`, `frontend/src/lib/api/telemetry.ts` | Existing local/URL state is a useful UX reference, not the platform-wide persistence layer. |
| Repo attribution pipeline | cwd, remote URL, repo slug, branch, commit | `/home/abhirup/code/code-telemetry/internal/cwdresolver/resolver.go`, `/home/abhirup/code/code-telemetry/internal/cwdresolver/git.go` | Use this pipeline to produce stable repo/project linkage. |

### Harness Runs

| Resource family | Source fields | Relevant files | V1 posture |
|---|---|---|---|
| Code sessions | `id`, `actor_user_id`, `trigger_source`, `linear_issue_id`, `repo_full_name`, `branch`, `runtime`, `status`, `sandbox_id`, `snapshot_id`, `claim_token`, `pr_url`, `model_config`, `cost_usd`, `error`, timestamps | `src/neura/db/models/code_session.py`, `src/neura/db/migrations/versions/050_code_session.py`, `src/neura/db/repositories/code_session_repo.py` | In scope. Execution record. Source fields read-only except explicit lifecycle APIs. Annotation fields allowed. |
| Code session events | `id`, `session_id`, `seq`, `type`, `payload`, `ts` | `src/neura/db/models/code_session.py`, `src/neura/db/repositories/code_session_repo.py` | In scope as event drill-down/evidence. |
| CLI sessions | `agent_sessions` base fields plus `agent_session_id`, `tool`, `base_commit`, `base_branch`, `exit_code`, `total_cost_usd`, `duration_ms`, `mcp_config_path`, `resume_count`, nullable `project_id` | `src/neura/db/migrations/versions/001_initial_schema.py`, `src/neura/db/migrations/versions/003_cli_orchestrator_fields.py`, `src/neura/db/migrations/versions/018_project_scope_fks.py`, `src/neura/db/repositories/sessions.py` | In scope. Existing `project_id` can support project-shared reads when present. |
| CLI actions | `session_id`, `action_type`, `tool_name`, summaries, token counts, `duration_ms`, `error`, `created_at` | `src/neura/db/migrations/versions/001_initial_schema.py`, `src/neura/db/repositories/actions.py` | In scope as nested evidence/activity rows. |
| Browser runs | `id`, `test_id`, `status`, `trigger`, `trigger_source`, `video_path`, `screenshots_json`, `report_json`, `error_message`, `duration_ms`, `session_id`, timestamps | `src/neura/db/migrations/versions/002_browser_testing.py`, `src/neura/server/api_browser_tests.py`, `docs/encyclopedia/db/browser-test-runs.md` | In scope as execution records. Project-shared browser run views need a minimal project association before exposure; browser test definitions are deferred. |

### Explicitly Out Of V1

| Surface | Reason |
|---|---|
| Browser test authoring and browser test project asset model | User said browser tests will be figured later. Only execution records belong in v1. |
| Automation runs as harness runs | User narrowed harness runs v1 to code, CLI, and browsers. Automations can join the database primitive later. |
| Full universal resource coverage | Agents, repos, tickets, issues, todos, and automations should be compatible with the model, but they are not required for the first proving surface. |
| Org-wide views | V1 scopes are personal and project-shared. |
| Source writeback adapters for all resources | Required conceptually, but telemetry and harness run evidence should ship read-only source fields plus annotations. |
| Static saved-view membership | Saved views are live dynamic predicates. |

## V1 Resource Matrix

| Resource | Backing tables/sources | Identity key | Project resolution | Editable in source? | Annotation support |
|---|---|---|---|---|---|
| Telemetry session | `telemetry_sessions` | `telemetry_session:{id}` | Resolve repo via code-telemetry cwd/repo attribution, then map repo to a Neura project. | No. Evidence fields are read-only. | Yes. |
| Telemetry event | `telemetry_events` | `telemetry_event:{id}` | Inherits from parent telemetry session. | No. Append-only evidence. | Yes, if event-level annotation is approved. |
| Telemetry aggregate | telemetry fact/CAGG sources | Deterministic query key | Resolve through contributing repo/project filters. | No. Computed. | No in v1; annotate underlying sessions/events instead. |
| Code session | `code_sessions` | `code_session:{id}` | Resolve `repo_full_name` or linked issue to project membership. | Lifecycle writes only through existing harness APIs. | Yes. |
| Code event | `code_session_events` | `code_session_event:{id}` | Inherits from parent code session. | No. Append-only evidence. | Yes, if event-level annotation is approved. |
| CLI session | `agent_sessions` | `agent_session:{id}` | Prefer existing `project_id`; fallback repo mapping only if approved. | Existing session lifecycle APIs only. | Yes. |
| CLI action | `agent_actions` | `agent_action:{id}` | Inherits from parent CLI session. | No. Evidence/activity row. | Yes, if action-level annotation is approved. |
| Browser run | `browser_test_runs` | `browser_run:{id}` | Needs minimal project association independent of full browser test redesign. | Run lifecycle writes only through browser-run APIs. | Yes. |

Security invariant: project-shared queries must start from allowed `project_id` values for the current user and then join/filter source rows. They must not retrieve broad source rows and filter client-side.

## Default Field Catalog

The field catalog is the contract between backend validation and the frontend database component.

Each field needs:

- `slug`: stable field key used in filters/display config.
- `label`: display label.
- `resource_family`: resource family or `common`.
- `value_type`: text, number, bool, datetime, enum, json, relation, url, duration, currency, or artifact list.
- `source_path`: source table/column or computed path.
- `filter_ops`: allowed operators.
- `sort_allowed`: whether the field can sort.
- `group_allowed`: whether the field can group.
- `display_default`: default visibility for first load.
- `edit_policy`: `readonly`, `annotation`, or `source_writeback`.
- `project_scope_required`: whether the field can appear in project-shared views only after project resolution.

### Common Execution Columns

These are the first cross-resource columns for telemetry plus harness runs.

| Common column | Type | Example mappings | Default |
|---|---|---|---|
| `resource` | enum | telemetry session, code session, CLI session, browser run | Visible |
| `name_or_id` | text | external session id, code session id, browser run id | Visible |
| `project` | relation | resolved Neura project | Visible in project-shared views |
| `repo` | relation/text | `repo_owner` + `repo_name`, `repo_full_name`, CLI repo fields | Visible |
| `tool_or_runtime` | enum | telemetry `tool`, code `runtime`, CLI `tool`, browser trigger/runtime label | Visible |
| `status` | enum | code status, CLI status, browser run status, computed telemetry health | Visible |
| `started_or_created_at` | datetime | `started_at` or `created_at` | Visible |
| `finished_or_last_event_at` | datetime | `finished_at`, `completed_at`, `last_event_at` | Visible |
| `duration_ms` | duration | CLI/browser stored duration, code computed duration, telemetry computed duration | Visible |
| `cost_usd` | currency | code `cost_usd`, CLI `total_cost_usd` | Hidden by default unless present |
| `tokens` | number | CLI action token totals, telemetry token events | Hidden by default |
| `error` | json/text | code `error`, CLI action `error`, browser `error_message` | Visible when non-empty |
| `evidence_links` | artifact list | PR URL, video path, screenshots, report, event drill-down | Visible |

### Resource Defaults

| Resource family | First-load columns |
|---|---|
| Telemetry sessions | `tool`, `external_session_id`, `repo`, `branch`, `started_at`, `last_event_at`, `base_commit`, `event_count`, `last_event_type` |
| Telemetry events | `seq`, `type`, `occurred_at`, `session_id`, `payload_summary`, `payload_mode` |
| Code sessions | `repo_full_name`, `linear_issue_id`, `runtime`, `status`, `branch`, `created_at`, `started_at`, `finished_at`, `cost_usd`, `pr_url`, `error` |
| Code session events | `seq`, `type`, `ts`, `payload_summary`, `session_id` |
| CLI sessions | `agent_session_id`, `tool`, `status`, `repo`, `branch_name`, `base_commit`, `created_at`, `duration_ms`, `total_cost_usd`, `exit_code` |
| CLI actions | `action_type`, `tool_name`, `created_at`, `duration_ms`, `tokens_in`, `tokens_out`, `error` |
| Browser runs | `test_id`, `status`, `trigger`, `trigger_source`, `created_at`, `started_at`, `completed_at`, `duration_ms`, `error_message`, `video_path`, `screenshots` |

Computed defaults such as `event_count`, `last_event_type`, `payload_summary`, and computed durations must be marked as computed in the field catalog and backed by server-side query logic, not client-only derivation for project-shared views.

## Saved View Behavior

### Required Layers

Each saved view persists four independent layers:

| Layer | Required behavior |
|---|---|
| Filters | Nested AND/OR predicate tree over fields allowed by the selected resource families. |
| Sorts | Ordered sort stack, applied in order. |
| Grouping | Primary group and optional subgroup when the selected layout supports it. |
| Display | Layout and per-field visibility/order/width preferences. |

The saved view returns live records. A record enters or leaves the view because it satisfies current predicates.

### Required Scopes

| Scope | Visibility | Mutation | Overrides |
|---|---|---|---|
| Personal | Owner only. | Owner only. | The view itself is personal; no separate override required. |
| Project-shared | Users with a row in `project_members` for the project. | Minimum role is an implementation decision; use existing project role helper. | Each project member can override filters, sorts, groups, layout, and display columns locally. |

Storage decision: personal overrides use a sidecar table keyed by saved view and user. The behavior remains locked; shared baselines are not mutated by user-local overrides.

### API Naming Constraint

Existing Neura APIs already use `view=summary|full` as a projection selector in several places. Saved view identity should therefore avoid overloading a generic `view` query parameter.

API decision: use route-scoped endpoints for saved-view identity and rows. Do not overload `view=summary|full`; use `/api/database-views/{saved_view_id}/rows` for saved views and `/api/database-rows/query` for transient queries.

## Frontend Component Requirements

The component should feel closer to a Notion database than to a generic admin table.

| Capability | V1 expectation |
|---|---|
| Multi-resource table | One table can show telemetry sessions, code sessions, CLI sessions, and browser runs using common columns. |
| Resource-specific fields | When a view includes only one resource family, expose resource-specific fields in filters and display properties. |
| Field picker | Show common fields first, then resource-family fields, then annotation fields. |
| View tabs/sidebar | Personal and project-shared views should be clearly separated. |
| Filter builder | Field-aware operators and values. Later filters should be aware of selected resource families and currently applied constraints. |
| Sort builder | Ordered stack with clear priority. |
| Group builder | Group by status, repo, tool/runtime, project, or time bucket where supported. |
| Display properties | Toggle visibility, order, width, and compactness per view/user. |
| Inline annotation columns | Users can add Neura-only fields and edit cells after validation. |
| Source read-only affordance | Source-owned read-only cells should be visibly non-editable without feeling disabled as data. |
| Evidence drill-down | Rows open a right panel or detail surface for events, payloads, videos, screenshots, PRs, and errors. |

V1 layouts:

- Required: table.
- Allowed later: list, board, timeline, calendar, gallery, chart, feed, dashboard.

Kanban/board should wait until the table model proves field catalogs, saved views, project access, and annotation fields.

## Backend Requirements

### Field Validation

Backend validation must reject:

- filters against fields not allowed for the selected resource family;
- sort/group fields not marked sortable/groupable;
- annotation writes that fail the annotation field schema;
- source-owned writes without a registered source write-through adapter;
- project-shared queries where any row cannot be resolved to the requested project through `project_members`;
- browser run project-shared exposure before a minimal project association exists.

### Query Execution

V1 query execution should be server-side for project-shared views.

Implementation agents should preserve these invariants:

- Authorize the project first through `project_members`.
- Constrain rows by project before returning them.
- Apply filters/sorts/groups server-side where the data source is shared.
- Return display metadata and rows together enough for the frontend to render consistent columns.
- Keep payload-heavy evidence fields lazy-loaded or summarized in table rows.

### Annotation Fields

Annotation fields need a sidecar model that can attach to any supported resource identity.

Minimum conceptual shape:

| Concept | Required fields |
|---|---|
| Annotation field definition | `id`, `scope`, `project_id` or `owner_user_id`, `resource_family`, `slug`, `label`, `value_type`, validation config, created/updated metadata |
| Annotation value | `field_id`, `resource_family`, `resource_id`, `value`, created/updated metadata |

This is a conceptual requirement, not a final table design. The implementation must still choose row shape, indexes, uniqueness, and migration details explicitly.

### Source Writeback

Source writeback is a future capability for source-owned fields such as tickets, issues, todos linked to external systems, or repository metadata.

Rules:

- A source-owned field is read-only unless a write adapter exists.
- Write adapters must validate values before calling the source API.
- Source API mutation must be the source of truth; local cache updates follow successful source mutation.
- Telemetry events, telemetry sessions, code session events, CLI actions, and browser run evidence are read-only evidence in v1.

## Project Resolution Requirements

Project-shared access depends on deterministic row-to-project resolution.

| Resource | Current state | Required for project-shared v1 |
|---|---|---|
| CLI sessions | `agent_sessions.project_id` exists and is nullable. | Include rows with matching `project_id`; decide whether repo fallback is allowed separately. |
| Code sessions | `repo_full_name` and optional `linear_issue_id` exist. | Map repo or issue to a Neura project before showing in project-shared views. |
| Telemetry sessions | `repo_owner`, `repo_name`, `cwd`, branch, and base commit exist; code-telemetry can resolve cwd to repo slug/remote. | Persist or derive a stable repo-to-project mapping from the code-telemetry pipeline before project-shared exposure. |
| Browser runs | Browser run has `test_id` and run metadata; project association is not present in the run row today. | Add a minimal project association for runs or derive one through an approved parent relation before project-shared exposure. Full browser test modeling remains deferred. |

If project resolution fails, the row can appear only in personal views where existing user ownership rules allow it.

## Delivery Plan

1. Build the field catalog for telemetry sessions/events, code sessions/events, CLI sessions/actions, and browser runs.
2. Define the normalized row contract for the shared table component.
3. Implement project resolution for code sessions, telemetry sessions, and CLI sessions; define the minimal browser run project association needed for project-shared run views.
4. Persist personal and project-shared saved views with personal overrides for filters, sorts, groups, layout, and display columns.
5. Render the v1 table component against telemetry and code/CLI/browser execution records.
6. Add Neura-only annotation field definitions and values for the v1 resources.
7. Add evidence drill-downs for events, payloads, PRs, browser videos/screenshots, and errors.

## Verification Plan

Backend tests:

- Field catalog rejects invalid filters, sorts, groups, and display fields per resource.
- Non-project members cannot read or mutate project-shared views.
- Project-shared queries never return unresolved or cross-project rows.
- Personal overrides take precedence without mutating the shared baseline.
- Source-owned telemetry and harness evidence fields reject direct edits.
- Annotation fields validate type and scope.

Frontend tests:

- First load shows inferred defaults for each resource family.
- Users can toggle common columns per view.
- Personal overrides persist filters, sorts, groups, and display columns.
- Project-shared and personal views are visually separated.
- Evidence drill-downs lazy-load payload-heavy data.

Manual QA:

- Create a personal telemetry view filtered to one repo.
- Create a project-shared harness-runs view filtered to failed runs.
- Override grouping locally without changing the project-shared default.
- Verify a non-member cannot retrieve the project-shared view or rows.
- Verify browser run rows stay out of project-shared views until project association is present.

## Open Questions

These remain after the v1 checkpoint above.

1. Should personal overrides on project-shared views be resettable from the UI in v1, or only by deleting local preferences through the API?
2. Which telemetry aggregate summaries should the first table expose as computed columns versus detail-panel metrics?
3. Should source-writeback adapters ship in the same milestone for ticket/issue/todo resources, or remain a separate project after the harness proving surface?

## Implementation Guardrails

- Do not create a single universal SQL table for every resource without a separate architecture decision.
- Do not expose project-shared rows before project resolution is deterministic and tested.
- Do not use source-system permissions as Neura project access.
- Do not make saved views static row sets.
- Do not overload the existing `view` projection query parameter for saved-view identity.
- Do not let annotation fields mutate source-owned evidence tables.
- Do not pull browser test authoring into v1.
