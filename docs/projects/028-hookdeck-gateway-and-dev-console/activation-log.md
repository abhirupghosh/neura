---
doc_id: projects.028-hookdeck-gateway-and-dev-console.activation-log
title: 028. Activation Log — Hookdeck Gateway
section: projects
type: log
doc_kind: project_log
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-08-04'
last_updated: '2026-08-04'
last_reviewed_at: '2026-08-04'
review_due_at: '2026-11-04'
review_cadence: 90d
human_summary: Chronological record of the project-028 phase-1 activation — what was provisioned, verified,
  and cut over, with the evidence for each step.
machine_summary: Activation log for the Hookdeck gateway (project 028 phase 1). Records PR merges (305/306/307),
  Hookdeck source/connection setup, secret provisioning, prod trust-path verification, GitHub App webhook
  URL cutover, and the preview fan-out E2E validation.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- operator
systems:
- ops
- webhooks
related_docs:
  implements:
  - projects.028-hookdeck-gateway-and-dev-console.spec
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.hookdeck-preview-webhooks
disclosure_group: project
source_paths:
  md: docs/projects/028-hookdeck-gateway-and-dev-console/activation-log.md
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
changelog:
- date: '2026-08-04'
  author: claude-code
  change_type: created
  summary: Activation log created; doubles as the E2E validation PR for the preview fan-out.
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

# 028 Activation Log — Hookdeck Gateway (Phase 1)

All times 2026-08-04 UTC.

| Time | Step | Evidence |
|------|------|----------|
| ~22:08 | PR #305 merged (trust path, workflow, runbook); Railway deployed all four services green | commit `db56e5bd`, GitHub commit statuses |
| ~22:30 | Hookdeck configured via API: source `github` (`src_z244xyp1nl85wa`), connection `github-prod` → prod `/webhook/github` | Hookdeck API |
| ~22:34 | `HOOKDECK_API_KEY` set as Actions secret | `gh secret list` |
| ~22:43 | `RAILWAY_PROJECT_ID` recovered from the project-scoped `RAILWAY_TOKEN` and set as Actions secret | Railway GraphQL `projectToken` query |
| ~22:5x | `HOOKDECK_SIGNATURE_SECRET` + `HOOKDECK_API_KEY` written to Infisical prod; sync to Railway confirmed harmless (`/health` ok) | Infisical CLI |
| ~23:0x | **Prod trust path verified**: synthetic ping signed with the gateway secret → `200` (was `403` pre-sync) | manual probe |
| ~23:08 | PR #306 merged: `OUTBOUND_DRY_RUN` auto-enforced on preview services before any connection is wired | — |
| ~23:12 | PR #307 merged: Hookdeck API calls send a real `User-Agent` (Cloudflare 1010 fix, BUG-003) + `workflow_dispatch` trigger; fix validated by its own `closed` workflow run | run `30959224565` |
| ~23:13 | **GitHub App webhook URL cut over** to `https://hkdk.events/z244xyp1nl85wa`; real deliveries (the #307 merge burst) flowed GitHub → Hookdeck → prod, 100% first-attempt `SUCCESSFUL` | Hookdeck events API |
| ~23:52 | Workspace-scoped `RAILWAY_API_TOKEN` set as Actions secret (project-scoped token could not see preview envs) | `gh secret list` |
| 23:53 | **Preview fan-out E2E**: workflow run `30961476641` discovered `neura-pr-308`, set `OUTBOUND_DRY_RUN` on neura-api + neura-worker (with redeploys), created `gh-preview-pr-308` → the preview's `/webhook/github` — every script step green on first live run | run log |
| 23:5x | Live delivery into the preview verified (this commit's `synchronize` event) — the phase-1 exit criterion | Hookdeck events API |

## Outstanding

- Rotate `HOOKDECK_API_KEY`, `HOOKDECK_SIGNATURE_SECRET`, and `RAILWAY_API_TOKEN` (all transited chat during activation). The signing-secret roll is zero-downtime via `x-hookdeck-signature-2`.
- Clean up stale Railway preview environments observed during activation (`neura-pr-195/200/216/226`).
- Phase 2+: Linear + MS Graph sources, replay via standing preview-slot connections, Slack events decision — see the spec.
