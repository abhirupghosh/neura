---
doc_id: encyclopedia.db.router
title: Encyclopedia — Database Tables
section: encyclopedia
type: index
doc_kind: encyclopedia_index
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-11-18'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Agent router for docs/encyclopedia/db/. Indexes per-table reference
  docs.
machine_summary: Agent router for docs/encyclopedia/db/. Indexes per-table reference
  docs.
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
  md: docs/encyclopedia/db/CLAUDE.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-11-18'
  author: claude-code
  change_type: updated
  summary: Indexed github_user_action_audit and refreshed user_github_tokens for migration 097.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-reference-author
  change_type: metadata_backfill
  summary: Flipped CLAUDE.md router to human_reviewed during Phase 2 of docs overhaul.
  content_changed: false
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
# Encyclopedia — Database Tables

> **Read when:** an agent or engineer needs to navigate or file work under `docs/encyclopedia/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
| [agent-actions.md](agent-actions.md) | Reference for the `agent_actions` table — columns, indexes, RLS posture, owning  | draft |
| [agent-sessions.md](agent-sessions.md) | Reference for the `agent_sessions` table — columns, indexes, RLS posture, owning | draft |
| [ambiguous-reference.md](ambiguous-reference.md) | Reference for the `ambiguous_reference` table — columns, indexes, RLS posture, o | draft |
| [artifacts.md](artifacts.md) | Reference for the `artifacts` table — columns, indexes, RLS posture, owning migr | draft |
| [browser-test-credentials.md](browser-test-credentials.md) | Reference for the `browser_test_credentials` table — columns, indexes, RLS postu | draft |
| [browser-test-runs.md](browser-test-runs.md) | Reference for the `browser_test_runs` table — columns, indexes, RLS posture, own | draft |
| [browser-tests.md](browser-tests.md) | Reference for the `browser_tests` table — columns, indexes, RLS posture, owning  | draft |
| [conversation-message-feedback.md](conversation-message-feedback.md) | Reference for the `conversation_message_feedback` table — columns, indexes, RLS  | draft |
| [conversation-messages.md](conversation-messages.md) | Reference for the `conversation_messages` table — columns, indexes, RLS posture, | draft |
| [conversations.md](conversations.md) | Reference for the `conversations` table — columns, indexes, RLS posture, owning  | draft |
| [edges-personal.md](edges-personal.md) | Reference for the `edges_personal` table — columns, indexes, RLS posture, owning | draft |
| [edges.md](edges.md) | Reference for the `edges` table — columns, indexes, RLS posture, owning migratio | draft |
| [enrich-queue.md](enrich-queue.md) | Reference for the `enrich_queue` table — columns, indexes, RLS posture, owning m | draft |
| [entities-personal.md](entities-personal.md) | Reference for the `entities_personal` table — columns, indexes, RLS posture, own | draft |
| [entities.md](entities.md) | Reference for the `entities` table — columns, indexes, RLS posture, owning migra | draft |
| [entity-audit-log.md](entity-audit-log.md) | Reference for the `entity_audit_log` table — columns, indexes, RLS posture, owni | draft |
| [fact-schema.md](fact-schema.md) | Reference for the `fact_schema` table — columns, indexes, RLS posture, owning mi | draft |
| [github-app-config.md](github-app-config.md) | Reference for the `github_app_config` table — columns, indexes, RLS posture, own | draft |
| [github-app-installations.md](github-app-installations.md) | Reference for the `github_app_installations` table — columns, indexes, RLS postu | draft |
| [github-user-action-audit.md](github-user-action-audit.md) | Reference for the `github_user_action_audit` table: audit of GitHub writes made as a user. | current |
| [github-oauth-config.md](github-oauth-config.md) | Reference for the `github_oauth_config` table — columns, indexes, RLS posture, o | draft |
| [ingest-events.md](ingest-events.md) | Reference for the `ingest_events` table — columns, indexes, RLS posture, owning  | draft |
| [linear-issues.md](linear-issues.md) | Reference for the `linear_issues` table — columns, indexes, RLS posture, owning  | draft |
| [linear-oauth-config.md](linear-oauth-config.md) | Reference for the `linear_oauth_config` table — columns, indexes, RLS posture, o | draft |
| [linear-teams.md](linear-teams.md) | Reference for the `linear_teams` table — columns, indexes, RLS posture, owning m | draft |
| [linear-workflow-states.md](linear-workflow-states.md) | Reference for the `linear_workflow_states` table — columns, indexes, RLS posture | draft |
| [llm-usage-events.md](llm-usage-events.md) | Reference for the `llm_usage_events` table — columns, indexes, RLS posture, owni | draft |
| [meeting-brief-deliveries.md](meeting-brief-deliveries.md) | Reference for the `meeting_brief_deliveries` table — columns, indexes, RLS postu | draft |
| [meeting-user-preferences.md](meeting-user-preferences.md) | Reference for the `meeting_user_preferences` table — columns, indexes, RLS postu | draft |
| [memories.md](memories.md) | Reference for the `memories` table — columns, indexes, RLS posture, owning migra | draft |
| [person-identifier.md](person-identifier.md) | Reference for the `person_identifier` table — columns, indexes, RLS posture, own | draft |
| [project-integrations.md](project-integrations.md) | Reference for the `project_integrations` table — columns, indexes, RLS posture,  | draft |
| [project-members.md](project-members.md) | Reference for the `project_members` table — columns, indexes, RLS posture, ownin | draft |
| [projection-dependency.md](projection-dependency.md) | Reference for the `projection_dependency` table — columns, indexes, RLS posture, | draft |
| [projects.md](projects.md) | Reference for the `projects` table — columns, indexes, RLS posture, owning migra | draft |
| [redactions.md](redactions.md) | Reference for the `redactions` table — columns, indexes, RLS posture, owning mig | draft |
| [repositories.md](repositories.md) | Reference for the `repositories` table — columns, indexes, RLS posture, owning m | draft |
| [retrieval-audit-log.md](retrieval-audit-log.md) | Reference for the `retrieval_audit_log` table — columns, indexes, RLS posture, o | draft |
| [skills.md](skills.md) | Reference for the `skills` table — columns, indexes, RLS posture, owning migrati | draft |
| [slack-oauth-config.md](slack-oauth-config.md) | Reference for the `slack_oauth_config` table — columns, indexes, RLS posture, ow | draft |
| [source-acl-state.md](source-acl-state.md) | Reference for the `source_acl_state` table — columns, indexes, RLS posture, owni | draft |
| [tasks.md](tasks.md) | Reference for the `tasks` table — columns, indexes, RLS posture, owning migratio | draft |
| [tool-definitions.md](tool-definitions.md) | Reference for the `tool_definitions` table — columns, indexes, RLS posture, owni | draft |
| [typed-facts.md](typed-facts.md) | Reference for the `typed_facts` table — columns, indexes, RLS posture, owning mi | draft |
| [user-chatgpt-tokens.md](user-chatgpt-tokens.md) | Reference for the `user_chatgpt_tokens` table — columns, indexes, RLS posture, o | draft |
| [user-devin-tokens.md](user-devin-tokens.md) | Reference for the `user_devin_tokens` table — columns, indexes, RLS posture, own | draft |
| [user-github-installations.md](user-github-installations.md) | Reference for the `user_github_installations` table — columns, indexes, RLS post | draft |
| [user-github-tokens.md](user-github-tokens.md) | Reference for the `user_github_tokens` table: per-user GitHub App user access tokens (migration 097). | current |
| [user-linear-tokens.md](user-linear-tokens.md) | Reference for the `user_linear_tokens` table — columns, indexes, RLS posture, ow | draft |
| [user-slack-tokens.md](user-slack-tokens.md) | Reference for the `user_slack_tokens` table — columns, indexes, RLS posture, own | draft |
| [users.md](users.md) | Reference for the `users` table — columns, indexes, RLS posture, owning migratio | draft |

## Filing rules

- One `.md` per table created by an Alembic migration under `src/neura/db/migrations/versions/`.
- Per-table file documents columns, indexes, RLS posture, owning migration, consuming repositories.
- Aggregate index in [index.md](index.md) groups tables by area.

## Related

- [Encyclopedia root](../CLAUDE.md)
- [Architecture overview](../../architecture/overview.md)
- [Project 012 spec](../../projects/012-documentation-overhaul/spec.md)

