---
doc_id: projects.027-multi-tenancy-and-hermes.rollout-readiness
title: 027. Unified Neura Intelligence Rollout Readiness
section: projects
type: rollout-readiness
doc_kind: project_note
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-06-19'
last_updated: '2026-06-19'
last_reviewed_at: '2026-06-19'
review_due_at: '2026-06-22'
review_cadence: 7d
human_summary: 'Reviewer-facing readiness map for PR #289: what the unified Neura intelligence work implements,
  what is flag-gated, what proof production activation needs, and what is deferred.'
machine_summary: Maps the unified Neura intelligence goal to implemented web, Slack, API, memory, source-refresh,
  schedule, data-residency, deployment, and evidence gates, with explicit remaining blockers.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- architect
- reviewer
- operator
systems:
- neura-intelligence
- slack-control
- source-ingestion
- automation
- memory
related_docs:
  implements: []
  depends_on:
  - projects.027-multi-tenancy-and-hermes.discovery
  - projects.027-multi-tenancy-and-hermes.decision-readiness
  - projects.027-multi-tenancy-and-hermes.meeting-content-model
  - projects.027-multi-tenancy-and-hermes.execution-log
  - runbooks.unified-intelligence-activation
  governed_by:
  - decisions.0014-infisical-secrets-management
  - decisions.0026-multi-binding-project-integrations
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: project
source_paths:
  md: docs/projects/027-multi-tenancy-and-hermes/rollout-readiness.md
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
- date: '2026-06-19'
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

# 027. Unified Neura Intelligence Rollout Readiness

This note is the short reviewer map for PR #289. It answers what is implemented, what is only enabled by flags, what proof is required before production activation, and what remains deferred.

The product contract is provider-neutral: Neura owns the interface for Knowledge, Memory, Activity, Sources, Review Queue, Briefs, Automations, Schedule Ownership, Data Map, and Memory Access. Backing implementation names are allowed in internal engineering docs only; they must not appear in user-facing web or Slack surfaces.

## Goal Traceability

| Goal | Implemented in PR #289 | Activation gate | Remaining action |
|---|---|---|---|
| Unified web interface for intelligence and knowledge | `/intelligence` dashboard covers status, sources, data map, activity, review, conversations, reasoning, briefs, schedules, source refresh, and memory access. | `NEURA_INTELLIGENCE_ENABLED`, endpoint preflight, frontend checks. | Enable read-only first and verify product-copy guard in the deployment evidence packet. |
| Slack control of Neura data operations | `/neura` command path routes exact control commands through the feature-flagged Slack control flow. | `NEURA_SLACK_CONTROL_ENABLED`, mapped admin identity, non-admin denial check. | Configure Slack app command routing and capture admin/non-admin smoke evidence. |
| Memory answers through Neura | `POST /api/knowledge/memory/query`, Slack memory ask, web memory ask, MCP-backed provider wiring, and encrypted memory credential storage. | `NEURA_MEMORY_QUERY_ENABLED`, memory MCP server/tool settings, `NEURA_MEMORY_CREDENTIALS_ENABLED` when using stored credentials. | Provision production credentials through Infisical or the encrypted credential API, then require the memory credential preflight. |
| Source ingestion parity for the first internal rollout | Worker-backed manual source refresh exists for GitHub, Linear, selected-page Notion, Slack access metadata, Calendar events, and meeting metadata. | `AUTOMATIONS_ENABLED`, `NEURA_SLACK_SOURCE_REFRESH_ENABLED`, source-refresh readiness checks, result evidence. | Create explicit Neura-owned `source_refresh` rows and run bounded parity refreshes with count/status/provenance result evidence. |
| Schedule ownership and migration | Schedule reconciliation, adoption markers, and handoff to exactly one validated execution target are implemented. | `NEURA_SCHEDULE_RECONCILIATION_ENABLED`, `NEURA_SCHEDULE_ADOPTION_ENABLED`, `NEURA_SCHEDULE_HANDOFF_ENABLED`. | Review adoption candidates, adopt deliberately, create exact execution targets, then run the schedule-adoption-complete gate. |
| Data residency for Neura-owned intelligence records | Approved boundary is encoded in the activation runbook and readiness checks. | `--require-data-residency` plus metadata-only evidence file. | Record S3, DB storage class, retention, provenance, credential encryption, and provider-neutral surface proof in the rollout packet. |
| Production deployment confidence | GitHub Actions gates cover docs, lint, tests, GitNexus impact, frontend accessibility, and mobile E2E. Recent follow-up pushes show Railway `neura-api`, `neura-frontend`, and `neura-worker` no-op/success when watched paths are unchanged, while `neura-share` still deploys and fails. Use live PR checks and status contexts as the source of truth for the active head. | PR checks plus `deployment_status` evidence. | Keep the gate on all required Railway services. The remaining `neura-share` failure still needs Railway project logs or operator evidence; from this VM `gh` exposes only the failed status context, not the build/runtime log cause. |

## Slack Control Coverage

| Area | Supported controls | Boundary |
|---|---|---|
| Status and discovery | `status`, `sources`, `activity`, `admin controls` | Read-only, metadata-only, no source payloads. |
| Data map | `data` | Shows Neura-owned storage/control boundaries, not provider internals. |
| Memory | `memory`, `memory:<question>`, `ask memory:<question>`, `memory credentials`, `revoke memory credentials` | Answers are timeout-wrapped and sanitized; credential commands are admin-only and never accept secret values through Slack. |
| Review queue | Review item summary and exact approve/dismiss controls | Owner/admin-scoped metadata actions; no raw prompts or source payloads in Slack output. |
| Sources | `refresh source:<key>` and all-source refresh controls | Queues only registered Neura source-refresh rows; responses omit automation ids, run ids, and raw source content. |
| Schedules | `schedules`, `adopt schedule:<key>`, `handoff schedule:<key>`, `run/pause/resume schedule:<key>` | Adoption and handoff are explicit admin actions; run controls resolve only to unambiguous validated Neura execution rows. |

## Evidence Required Before Activation

| Evidence | Required for | Source |
|---|---|---|
| Authenticated read-only preflight | Read-only web/API/Slack rollout | `scripts/check-unified-intelligence-readiness.py --json` |
| Credential sync evidence | Any memory, source-refresh, or service credential rollout | Metadata-only `credential-sync-evidence.json` in the rollout workspace. |
| Deployment status evidence | Production service readiness | Metadata-only `deployment-status-evidence.json`; include `neura-share` only when required. |
| Schedule adoption evidence | Migrating observed schedules into Neura ownership | `schedule_adoption_complete` preflight plus schedule ownership summary. |
| Source-refresh result evidence | Proving worker-backed source parity | Metadata-only `source-refresh-results-evidence.json` with count/status/provenance proof. |
| Data-residency evidence | Persisting approved Neura intelligence records | Metadata-only `data-residency-evidence.json`. |
| Human Slack smoke | Control-plane usability and authorization | Admin command names, non-admin denial, timestamps, no payload text or secrets. |

## Deferred Or Operator-Owned

- Full meeting transcripts, meeting-note bodies, decision records, and action-item body persistence remain deferred until the [meeting-content-model.md](meeting-content-model.md) approval questions are answered.
- Briefs, Knowledge, and Operations may appear in source coverage and schedule ownership, but their `source_refresh` rows stay `metadata_only` until worker-backed execution adapters exist.
- External scheduler retirement is not automated by this PR. Keep original schedules active until a human explicitly retires them after Neura handoff evidence is complete.
- Production credential values are not committed and are not copied into the PR. They must be provisioned through Infisical or the encrypted credential store.
- Multi-tenant rollout is out of scope for the current internal-only activation. The existing discovery and ADR work remain the productization reference.
- All required Railway services must be green or intentionally no-op before rollout. Recent follow-up pushes have reduced the live Railway blocker back to `neura-share`: `neura-api`, `neura-frontend`, and `neura-worker` report no-op/success when watched paths are unchanged, while `neura-share` still deploys and fails. That failure remains an external deployment evidence gap until an operator verifies the live Railway logs, service variables, config-as-code path, and watch-pattern behavior. Do not treat this note as the source of truth for later PR heads; use the live PR checks and the `deployment_status` evidence packet.

## Recommended Activation Sequence

1. Fix or verify `neura-share` Railway config-as-code path only if share is required for this rollout.
2. Merge or deploy PR #289 after GitHub checks and review gates are clean.
3. Sync Infisical/Railway settings and provision memory/source credentials without printing secret values.
4. Enable read-only intelligence and Slack control flags, then run authenticated preflight.
5. Enable memory readiness and credential controls, then require memory credential evidence.
6. Enable schedule visibility, review adoption candidates, adopt approved rows, and turn adoption off after the batch.
7. Create exact execution target rows, enable handoff, and hand off one low-risk schedule first.
8. Enable source-refresh controls only after registered rows, schedule ownership, worker deployment, and bounded source scopes are proven.
9. Run the full activation preflight with credential, deployment, schedule, source-refresh result, and data-residency evidence.
10. Keep rollback flags ready and disable write paths before read-only surfaces if any SEV-1 boundary is violated.
