---
doc_id: docs.index
title: Neura Documentation
section: docs
type: index
doc_kind: section_index
status: maintained
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-20'
last_updated: '2026-05-20'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 30d
human_summary: Documentation hub for Neura's paired Markdown/HTML corpus, routing
  agents and reviewers to runbooks, PR archive pages, architecture plans, connector
  readiness, and docs CLI guidance.
machine_summary: >-
  Use this page to choose the right Neura document by code area: docs CLI and agent
  index, Postgres cutover, tenant context, agent workbench MCP, connector readiness,
  frontend E2E testing, PR archive, and operational runbooks.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- docs-governance
- agents
- postgres-cutover
- integrations
- agent-workbench
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - docs.docs-cli-agent-index
  - reviews.pr.index
  - design.neura-org-brain
  - runbook.agent-e2e-testing
disclosure_group: docs
source_paths:
  md: docs/index.md
  html: docs/index.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-20'
  author: codex-docs-pass
  change_type: updated
  summary: Rewrote the generated docs index into an authored codebase routing hub.
  content_changed: true
  reviewers: []
  related_pr: '153'
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, paired documentation surface, and initialized
    the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
order: 70
summary: Documentation hub for Neura's paired Markdown/HTML corpus and generated
  agent index.
---

# Neura Documentation

This is the entry point for Neura's paired documentation corpus. Use it to route
from a codebase question to the right Markdown/HTML pair before reading source.

## Start Here

| Question | Read |
|---|---|
| How do I query or rebuild the docs index? | [Neura Docs CLI and Agent Index](operations/docs-cli-agent-index.md) |
| What shipped in the Postgres cutover stack? | [Pull Request Documentation](pr/index.md) |
| How does Neura choose MySQL vs Postgres and run migrations? | [Phase 0a Cutover Plan](designs/neura-postgres-cutover.md) |
| How should tenant context be set for RLS-protected SQL? | [Neura Tenant Context Propagation](designs/neura-tenant-context-propagation.md) |
| How do I operate the Railway Postgres cutover? | [Railway Postgres Cutover Runbook](railway-postgres-cutover.md) |
| How does Agent Workbench store PR evidence and memory? | [Agent Workbench MCP ADR](decisions/0001-agent-workbench-mcp.md) |
| How should agents validate frontend changes? | [Agent End-to-End Frontend Testing](agent-e2e-testing.md) |
| Which connectors are ready or blocked? | [Neura Connector Readiness](designs/neura-connector-readiness.md) |

## Codebase Coverage Map

- **Docs platform:** `src/neura/docs_cli.py`, `.docs-pairs.yaml`, `docs/_agent/**`,
  and `tests/test_docs_cli.py`.
- **Database and cutover:** `src/neura/config.py`, `src/neura/db/connection.py`,
  `src/neura/db/sql_dialect.py`, Alembic versions, and Railway runbooks.
- **Tenant isolation:** `src/neura/db/tenant_context.py`,
  `src/neura/server/middleware.py`, org-brain RLS migrations, and tenant-context docs.
- **Agent workbench:** `src/neura/agent_workbench/**`, R2 setup docs, MCP ADR, and
  evidence/memory setup guides.
- **Connectors and integrations:** `src/neura/{linear,github,slack,notion,outlook*,figma}/**`,
  connector readiness docs, OAuth helpers, and readiness scripts.
- **Frontend validation:** frontend code, `docs/agent-e2e-testing.*`, Playwright
  harness guidance, and PR evidence expectations.

## Maintenance Rules

1. Every meaningful page has both Markdown and HTML.
2. Every new pair is registered in `.docs-pairs.yaml`.
3. Metadata uses stable `doc_id` values and typed `related_docs` edges.
4. After editing docs, run:

```bash
uv run neura docs check --format json
bash scripts/check-docs-parity.sh
uv run neura docs index build --with-embeddings --format json
uv run neura docs index check --format json
```

## Current Gaps

The current corpus is strongest for the Postgres cutover and agent-workbench
operations. It still needs more authored paired docs for design-system MCP, server
API route maps, connector implementation maps, and frontend design-system gates.
