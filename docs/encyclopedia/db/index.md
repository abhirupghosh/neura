---
doc_id: encyclopedia.db.index
title: Database — Index
section: encyclopedia
type: concept
doc_kind: encyclopedia_concept
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Master index of database tables, grouped by domain. Links to per-table
  reference docs with columns, FKs, indexes, RLS posture, and governing ADRs.
machine_summary: Master index of database tables, grouped by domain (auth/projects/chats/artifacts/agents/browser-testing/org-brain/meetings);
  links to per-table reference docs.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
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
  md: docs/encyclopedia/db/index.md
  html: docs/encyclopedia/db/index.html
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

# Database — Index

> **Companion HTML:** [index.html](index.html)

Master index of database tables in `neura`. One row per table, grouped by
domain. Each row links to the per-table reference doc which carries column lists,
foreign keys, indexes, RLS posture, and governing ADR.

## TL;DR

- Migrations live in [`src/neura/db/migrations/versions/`][migrations].
- ORM models live in [`src/neura/db/models/`][models] (incomplete — many tables are
  raw-SQL-only today, see [`encyclopedia/db/users.md`](users.md) and
  [`encyclopedia/db/conversation-messages.md`](conversation-messages.md) for shipped models).
- Postgres is the runtime DB; SQLite is supported in tests only.
- Tenant-scoped tables (org-brain) are RLS-protected per [ADR-0005](../../decisions/0005-postgres-rls.md).

## Auth + users

| Table | Purpose |
|---|---|
| [`users`](users.md) | Authoritative user records (bcrypt hash, rotating api_token, role, agent_slot). |
| [`user_linear_tokens`](user-linear-tokens.md) | Per-user Linear OAuth tokens. |
| [`user_slack_tokens`](user-slack-tokens.md) | Per-user Slack OAuth tokens. |
| [`user_devin_tokens`](user-devin-tokens.md) | Per-user Devin tokens. |
| [`user_chatgpt_tokens`](user-chatgpt-tokens.md) | Per-user OpenAI/Codex tokens. |
| [`user_github_tokens`](user-github-tokens.md) | Per-user GitHub OAuth tokens (deprecated by GitHub App). |
| [`linear_oauth_config`](linear-oauth-config.md) | Admin OAuth client config for Linear. |
| [`slack_oauth_config`](slack-oauth-config.md) | Admin OAuth client config for Slack. |
| [`github_app_config`](github-app-config.md) | Registered GitHub App credentials (singleton). |
| [`github_app_installations`](github-app-installations.md) | GitHub App installation registry. |
| [`user_github_installations`](user-github-installations.md) | Per-user binding to a primary installation. |
| [`github_oauth_config`](github-oauth-config.md) | (Dropped — superseded by github_app_config.) |

## Projects

| Table | Purpose |
|---|---|
| [`projects`](projects.md) | Project records with owner + optional Linear team binding. |
| [`project_members`](project-members.md) | Membership rows (project_id, user_id, role). |
| [`project_integrations`](project-integrations.md) | Per-project provider bindings (Linear team, Slack channel, GitHub repo). |
| [`linear_teams`](linear-teams.md) | Local cache of Linear teams. |
| [`linear_workflow_states`](linear-workflow-states.md) | Local cache of Linear workflow states. |
| [`linear_issues`](linear-issues.md) | Local cache of Linear issues + webhook snapshots. |

## Chats + artifacts

| Table | Purpose |
|---|---|
| [`conversations`](conversations.md) | Top-level chat sessions. |
| [`conversation_messages`](conversation-messages.md) | Append-only messages with Langfuse trace/span IDs. |
| [`conversation_message_feedback`](conversation-message-feedback.md) | Per-message up/down feedback. |
| [`artifacts`](artifacts.md) | Canvases, code blocks, files emitted by agents. |
| [`llm_usage_events`](llm-usage-events.md) | Per-call LLM usage (tokens, cost, latency, Langfuse IDs). |

## Agents + orchestration

| Table | Purpose |
|---|---|
| [`agent_sessions`](agent-sessions.md) | Per-run session metadata (tool, branch, worktree, cost). |
| [`agent_actions`](agent-actions.md) | Append-only audit trail of tool calls + file edits. |
| [`memories`](memories.md) | Scoped persistent memory rows. |
| [`tool_definitions`](tool-definitions.md) | Registered tool catalog with budget metadata. |
| [`skills`](skills.md) | Discovered SKILL.md package registry. |
| [`tasks`](tasks.md) | Orchestrator-tracked work items. |
| [`repositories`](repositories.md) | Configured repos for webhook routing. |

## Browser testing

| Table | Purpose |
|---|---|
| [`browser_tests`](browser-tests.md) | Browser-test definitions. |
| [`browser_test_credentials`](browser-test-credentials.md) | Per-user encrypted credentials. |
| [`browser_test_runs`](browser-test-runs.md) | Run history with artifact pointers. |

## Org-brain (tenant-scoped, RLS-protected)

| Table | Purpose |
|---|---|
| [`entities`](entities.md) | Canonical entities (person/org/repo/identity). |
| [`entities_personal`](entities-personal.md) | Per-user private entity mirror. |
| [`edges`](edges.md) | Typed edges between canonical entities. |
| [`edges_personal`](edges-personal.md) | Per-user private edges. |
| [`entity_audit_log`](entity-audit-log.md) | Append-only audit trail for entity writes. |
| [`person_identifier`](person-identifier.md) | Identifier rows resolving to canonical persons. |
| [`projection_dependency`](projection-dependency.md) | Projection dependency graph. |
| [`ambiguous_reference`](ambiguous-reference.md) | Unresolved references queue. |
| [`retrieval_audit_log`](retrieval-audit-log.md) | Append-only retrieval query log. |
| [`source_acl_state`](source-acl-state.md) | Per-source ACL replication state. |
| [`redactions`](redactions.md) | Per-tenant redaction rules + applied redactions. |
| [`fact_schema`](fact-schema.md) | Typed-fact schema registry. |
| [`typed_facts`](typed-facts.md) | Facts attached to entities. |
| [`ingest_events`](ingest-events.md) | Append-only ingestion event log. |
| [`enrich_queue`](enrich-queue.md) | Async enrichment queue. |

## Meetings

| Table | Purpose |
|---|---|
| [`meeting_user_preferences`](meeting-user-preferences.md) | Per-user meeting brief preferences. |
| [`meeting_brief_deliveries`](meeting-brief-deliveries.md) | Per-meeting brief delivery log. |

## Conventions

- **Postgres only in production**; SQLite used in tests via the `_pg_or_sqlite` shims.
- **RLS** is on tenant-scoped tables; the application sets `app.tenant_id` per request.
- **Timestamps** are `DateTime NOT NULL` with `created_at / updated_at`; `updated_at`
  is maintained by a Postgres trigger installed in many migrations (`install_updated_at_trigger`).
- **Migrations are forward-only** in production; rollback paths exist but are typically
  not exercised on prod data.

## References

- [Postgres + RLS for multi-tenancy (ADR-0005)](../../decisions/0005-postgres-rls.md)
- [Langfuse observability (ADR-0007)](../../decisions/0007-langfuse-observability.md)
- [Design-system schema v2 (ADR-0010)](../../decisions/0010-design-system-schema-v2.md) — separate Postgres database.

[migrations]: ../../../src/neura/db/migrations/versions/
[models]: ../../../src/neura/db/models/

