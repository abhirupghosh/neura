---
doc_id: api.agent-orchestrator
title: Agent Orchestrator Router - board overlays
section: api
type: api-route
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-06-02'
last_updated: '2026-06-02'
last_reviewed_at: '2026-06-02'
review_due_at: '2026-07-02'
review_cadence: 90d
human_summary: Reference for project, ticket, and team board overlay endpoints used by the agent-orchestrator Kanban surfaces.
machine_summary: Documents /api/projects/{id}/board, /api/tickets/{id}/board, /api/teams/board, and /api/teams/{id}/board; board detail endpoints support view=summary and limit to omit heavy Linear issue descriptions and cap polling payloads.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- linear
- agent-orchestrator
- payload-efficiency
related_docs:
  implements: []
  depends_on:
  - api.linear
  - api.projects
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.017-react-score-and-page-efficiency
disclosure_group: reference
source_paths:
  md: docs/api/agent-orchestrator.md
  html: docs/api/agent-orchestrator.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - src/neura/server/api_agent_orchestrator.py
  review_required_fields:
  - owners
changelog:
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Documented board limit support used by frontend polling hooks.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: created
  summary: Documented board overlay endpoints and summary payload mode.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Agent Orchestrator Router - board overlays

> **Companion HTML:** [agent-orchestrator.html](agent-orchestrator.html)

The agent-orchestrator board endpoints combine cached Linear issues with
agent activity overlays such as claims, latest progress, open questions,
linked repositories, and recent learnings.

## Routes

| Route | Query | Payload note |
|---|---|---|
| `GET /api/projects/{project_id}/board` | `view=summary`, `limit` optional | Project-scoped flat issue list with overlays. Summary mode uses projected Linear issue rows where available and omits issue descriptions. |
| `GET /api/tickets/{linear_issue_id}/board` | `view=summary`, `limit` optional | Parent ticket plus child issues with overlays. Summary mode uses projected parent/child rows where available and omits descriptions. |
| `GET /api/teams/board` | none | Team picker list with issue counts. Uses an aggregate query when the repository supports it. |
| `GET /api/teams/{team_id}/board` | `view=summary`, `limit` optional | Root issues for a Linear team with child counts and overlays. Summary mode uses projected root rows where available and omits descriptions. |

## Summary mode

Use `view=summary` for polling board surfaces. It preserves the overlay shape and
legacy nullable overlay fields while trimming heavy Linear issue descriptions from
card payloads. Detail drawer and timeline calls should continue to use full-detail
endpoints when the UI needs long issue text.

The frontend polling hooks request `limit=100` for project, ticket, and team
board summary views. The cap keeps 15-second polling payloads bounded while
preserving the legacy default for callers that need the full board.

## Failure modes

- `401` - auth missing.
- `403` - project/team not visible to caller.
- `404` - project, ticket, or team cache row not found where required.
- `503` - orchestrator database pool unavailable.

## Source

- [`src/neura/server/api_agent_orchestrator.py`](../../src/neura/server/api_agent_orchestrator.py)
