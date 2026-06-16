---
doc_id: projects.027-multi-tenancy-and-hermes.decision-readiness
title: "027. Unified Neura Intelligence Decision Readiness"
section: projects
type: decision-readiness
doc_kind: project_note
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-06-16'
last_updated: '2026-06-16'
last_reviewed_at: null
review_due_at: '2026-06-22'
review_cadence: 7d
human_summary: Decision packet for the remaining human approvals in the unified Neura intelligence PR.
machine_summary: Summarizes the current Neura-native Slack, web, and API evidence for schedule adoption and memory data-residency approvals, without exposing backing provider names in product surfaces.
source_of_truth: markdown_frontmatter
audiences:
- engineer
- architect
- reviewer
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
  - projects.027-multi-tenancy-and-hermes.execution-log
  governed_by:
  - decisions.0014-infisical-secrets-management
  - decisions.0026-multi-binding-project-integrations
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: project
---

# 027. Unified Neura Intelligence Decision Readiness

This packet centralizes the remaining human decisions for PR #289. The implemented product surface stays Neura-native: Slack, web, and API labels say Knowledge, Memory, Activity, Briefs, Automations, Review Queue, Data Map, Schedule Ownership, and Memory Access. Backing implementation names remain out of product copy.

## Current Readiness

| Decision | Current product state | Default posture in PR #289 | Approval needed |
|---|---|---|---|
| Schedule adoption | Neura can classify visible schedules as Neura controlled, observed only, adoption candidate, or needs review. | Read-only observation. Do not migrate or create Neura-owned automation rows automatically. | Decide which adoption-candidate schedules, if any, should become Neura-owned automation rows. |
| Memory data residency | Neura can report credential provisioning, timeout posture, audit trail wiring, and data-residency readiness. | Credential and policy status paths remain default-off and metadata-only; memory answers remain default-off and sanitized/provider-neutral, but can return answer text and citations when enabled. Data residency remains `needs_review`. | Approve what memory answer/context data may persist in Neura versus stay remote. |

## Evidence Map

| Surface | Schedule adoption evidence | Memory policy evidence |
|---|---|---|
| API | `GET /api/knowledge/schedules` returns summary counts plus `next_review`. | `GET /api/knowledge/memory/credentials` returns policy requirements plus `policy_summary`. |
| Slack | `schedules` renders controlled, adoption-candidate, needs-review, observed-only counts plus next review. | `memory credentials` renders policy readiness and next review for admins when credential controls are enabled. |
| Web | `/intelligence` Schedule Ownership panel renders the same summary and next-review cue. | `/intelligence` Memory Access panel renders policy readiness when the credential-control feature is enabled. |
| Audit | Schedule run controls use safe schedule keys and metadata-only control events. | Web and Slack credential controls record metadata-only control events after successful admin actions. |

## Decision 1: Schedule Adoption

Recommended default for this PR: keep adoption read-only. Do not migrate external schedules into Neura-owned automation rows automatically.

Rationale:

- Current schedule reconciliation is strong enough to identify adoption candidates, duplicate matches, and needs-review rows.
- Automatic adoption would change the source of authority for scheduled work and could duplicate jobs that are already running elsewhere.
- The current control plane can still show schedule coverage, run safe controllable Neura schedules, and block ambiguous rows without owning every observed schedule.

Approve adoption only when these are explicitly decided:

- Which visible schedules become Neura-owned automation rows.
- Whether Neura should pause or retire the old schedule after adoption.
- Whether adoption should be a one-time migration, an admin action in `/intelligence`, or a Slack admin command.
- Which audit event should prove the adoption happened.

Implementation posture until approval:

- Keep `adoption_candidate` as review metadata.
- Keep run/pause/resume restricted to safe schedule keys that resolve to unambiguous Neura-controlled rows.
- Keep observed-only and needs-review rows non-mutating.

## Decision 2: Memory Data Residency

Recommended default for this PR: keep memory access metadata-only and mark data residency as `needs_review` until the persistence boundary is approved.

Rationale:

- Credential storage is encrypted and metadata-only status is available, but answer/context persistence is a separate privacy boundary.
- The memory answer path has explicit timeout posture and provider-neutral response shaping, but raw external context should not be assumed safe to store.
- Slack and web already expose enough readiness information for an admin to see that credential provisioning and audit wiring are separate from data residency approval.

Approve production memory persistence only when these are explicitly decided:

- Whether Neura may persist memory answers, citations, retrieved context snippets, or only metadata.
- Whether stored memory-derived data is user-scoped, organization-scoped, or both.
- Retention period and deletion behavior for persisted memory-derived records.
- Whether audit logs may include memory query intent metadata.

Implementation posture until approval:

- Keep `data_residency` as `needs_review`.
- Keep memory credential controls admin-only and default-off.
- Keep credential and policy outputs metadata-only and provider-neutral.
- Treat enabled memory answers as user-visible content, not metadata-only status.
- Keep secrets, token URLs, client secrets, scopes, prompts, local paths, raw provider payloads, and implementation names out of product responses.

## Review Checklist

- Confirm the Schedule Ownership panel and Slack `schedules` output are sufficient for deciding adoption candidates.
- Confirm the Memory Access panel and Slack `memory credentials` output are sufficient for approving or rejecting memory persistence.
- If either decision needs product UI beyond metadata summaries, add it as a separate flagged slice after PR #289 review.
- Do not mark the unified intelligence goal complete until both decisions are either approved or explicitly deferred with owner/date.
