---
doc_id: docs.index
title: "Neura \u2014 Documentation Index"
section: docs
type: index
doc_kind: encyclopedia_index
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Di\xE1taxis landing page \u2014 human-facing entry router for the Neura docs tree."
machine_summary: "Di\xE1taxis landing page \u2014 human-facing entry router for the Neura docs tree."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- docs-governance
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/index.md
  html: docs/index.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - docs-overhaul Phase 1 scaffold
  - audit findings in project 012 spec
  review_required_fields:
  - owners
  - systems
  - related_docs
  - human_summary
  - machine_summary
changelog:
- date: '2026-05-23'
  author: docs-overhaul-polish
  change_type: updated
  summary: Phase 3 polish — added agent-FAQ navigation table covering ~26 cross-quadrant questions.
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

# Neura — Documentation Index

> **Companion HTML:** [index.html](index.html)
>
> Diátaxis landing page for human and agent readers. The agent-facing entry
> point for navigating this tree is [CLAUDE.md](CLAUDE.md).

## Quadrants

| Quadrant | Where | What |
|---|---|---|
| **Reference** | [`api/`](api/), [`encyclopedia/`](encyclopedia/), [`reference/`](reference/) | Look up a fact — route shapes, schema tables, flow definitions, MCP tools |
| **How-to** | [`runbooks/`](runbooks/) | Accomplish a task — deploy, rollback, rotate secrets, run E2E |
| **Explanation** | [`architecture/`](architecture/) | Understand the system — request lifecycle, agent backends, MCP transport |
| **Decisions** | [`decisions/`](decisions/) | Why the system is the way it is — ADRs in MADR format |

## Other surfaces

- [`projects/`](projects/) — per-initiative specs and changelogs (postgres cutover, agent workbench, design system, mobile-first, observability, orchestrator, streaming, compliance)
- [`integrations/`](integrations/) — drop-in snippets for consumed MCP servers
- [`pr/`](pr/) — pull request retrospectives

## Project 012 — Documentation Overhaul

This entire tree was reshaped under [project 012](projects/012-documentation-overhaul/spec.md). PR1 (the present commit history) scaffolded the structure; PR2-PR6 fill bodies; PR7 polishes and rebuilds the agent index.

## For agents

Read [CLAUDE.md](CLAUDE.md) for filing rules and navigation. Use the docs CLI to retrieve docs by id:

```bash
uv run neura docs plan "<task>" --format json
uv run neura docs explain <doc_id> --format json
uv run neura docs read <doc_id> --format json
```

## FAQ — common navigation questions

The `_agent/questions.v1.json` file already maps every system and every doc to ordered doc_id lists. This FAQ surfaces the most frequent cross-quadrant questions agents ask before changing the system. Each row is hand-authored.

| Question | Read in order |
|---|---|
| How do I deploy to production? | `runbooks.production-deploy` → `runbooks.production-rollback` → `architecture.deployment` |
| How do I roll back a bad deploy? | `runbooks.production-rollback` → `runbooks.production-deploy` |
| What agent backends does neura support? | `architecture.agent-backends` → `decisions.0002-agent-backend-choice` → `reference.agents.claude-sdk` → `reference.agents.claude-cli` → `reference.agents.codex` |
| How does multi-tenancy work? | `decisions.0005-postgres-with-rls-for-multitenancy` → `architecture.tenant-context-propagation` → `runbooks.rls-verification` |
| How do I rotate secrets? | `runbooks.secret-rotation` → `decisions.0014-infisical-secrets-management` → `runbooks.infisical-railway-sync` |
| How do I run mobile E2E tests? | `runbooks.mobile-e2e-execution` → `projects.004-mobile-first` → `runbooks.agent-e2e-testing` |
| How do I debug a Langfuse trace? | `runbooks.langfuse-debugging` → `architecture.observability` → `decisions.0007-langfuse-observability-and-chat-feedback` → `projects.009-langfuse-integration` |
| How does the flow runner work? | `architecture.flow-runner` → `encyclopedia.flows` |
| How do GitHub webhooks reach an agent? | `architecture.webhook-fanout` → `encyclopedia.webhooks` → `reference.webhooks` → `api.webhook-github` → `decisions.0016-github-app-auth-model` |
| How do I find the right ADR? | `decisions.router` |
| How do I use the docs CLI? | `runbooks.docs-cli-agent-index` → `decisions.0006-paired-md-html-docs` → `decisions.0012-three-layer-docs-schema-rule` |
| How does the design-system MCP work? | `reference.mcp.hosted-design-system` → `projects.003-design-system` → `projects.010-design-system-nested-sections` → `decisions.0010-design-system-nested-sections` → `api.design-system` |
| How do the agent-workbench MCPs work? | `reference.mcp.hosted-pr-evidence` → `reference.mcp.hosted-agent-memory` → `projects.002-agent-workbench` → `decisions.0001-agent-workbench-mcp` → `decisions.0008-cloudflare-r2-for-agent-evidence` → `runbooks.agent-workbench-r2-setup` |
| How does MCP transport work? | `architecture.mcp-transport` → `decisions.0003-mcp-transport-streamable-http` → `decisions.0009-fastmcp-mounted-inside-fastapi` → `encyclopedia.mcp` |
| How does authentication work? | `encyclopedia.auth` → `decisions.0004-better-auth-and-per-user-tokens` → `api.auth` → `api.me` |
| How does memory work? | `architecture.memory-architecture` → `encyclopedia.memory` → `reference.memory` |
| How do I create a database migration? | `runbooks.migration-rollback` → `decisions.0013-postgres-cutover-from-mysql` |
| How do I roll back a database migration? | `runbooks.migration-rollback` |
| How do I run Greptile review on a PR? | `runbooks.greptile-review-loop` |
| How do I smoke-test the MCP tools? | `runbooks.smoke-mcp-tools` |
| How do I seed a preview Postgres? | `runbooks.seed-preview-postgres` → `runbooks.railway-preview-postgres-seeding` → `runbooks.railway-preview-envs` |
| What is the org-brain stack? | `architecture.org-brain` → `encyclopedia.org-brain` |
| How do I find a project spec? | `projects.router` |
| How does Slack integration work? | `decisions.0015-slack-socket-mode-opt-in` → `encyclopedia.webhooks` → `architecture.connector-readiness` |
| Where do tool budgets come from? | `architecture.tool-budget` → `reference.tools` → `encyclopedia.tools-and-skills` |
| How is observability wired up? | `architecture.observability` → `encyclopedia.observability` → `decisions.0007-langfuse-observability-and-chat-feedback` → `projects.009-langfuse-integration` |

