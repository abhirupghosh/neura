---
doc_id: reference.flows.project-construct
title: Project Construct Flow
section: reference
type: module
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: ProjectConstructFlow — creates a new Neura project, scaffolds the Notion
  workspace, wires integrations.
machine_summary: ProjectConstructFlow in src/neura/flows/project_construct.py; called
  by /api/projects POST OR the PRD orchestrator; writes project rows + Notion scaffold
  + project manifest.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- flows
- projects
- notion
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.projects
  - encyclopedia.db.project-integrations
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.projects
disclosure_group: reference
source_paths:
  md: docs/reference/flows/project-construct.md
  html: docs/reference/flows/project-construct.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-reference-author
  change_type: updated
  summary: Authored content during Phase 2 of docs overhaul.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
---

# Project Construct Flow

> **Companion HTML:** [project_construct.html](project_construct.html)

`ProjectConstructFlow` lives in [`src/neura/flows/project_construct.py`][src]. It implements `FlowDefinition.run` and is
dispatched by `webhook_fanout` or the orchestrator when its `event_filter` matches a
`NormalizedEvent`.

## Trigger

Called from `POST /api/projects` (when integrations seeds include scaffold flags), OR by the PRD orchestrator when materializing a new initiative.

## Inputs

`NormalizedEvent` with project name, description, Linear team, Slack channel, GitHub repos.

## Steps

1. Allocate the `projects` row + insert membership for the creating user as owner.
2. Materialize `project_integrations` rows for each provider seed.
3. Scaffold the Notion workspace via `scaffold_notion_project` (creates the project page + sub-pages).
4. Write a local `ProjectManifest` with `RepoBinding` entries.
5. Return `FlowResult` with outputs.project_id, outputs.notion_page_id.

## Outputs

`FlowResult` with outputs.project_id, outputs.notion_page_id, outputs.manifest_path.

## Failure modes

- Notion scaffold fails — project row + memberships kept; admin can retry the scaffold.
- Integration seed invalid — flow aborts and rolls back the project row.

## Related

- [Projects API](../../api/projects.md)

[src]: ../../../src/neura/flows/project_construct.py

