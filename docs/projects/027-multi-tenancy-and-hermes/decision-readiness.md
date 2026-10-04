---
doc_id: projects.027-multi-tenancy-and-hermes.decision-readiness
title: 027. Unified Neura Intelligence Decision Readiness
section: projects
type: decision-readiness
doc_kind: project_note
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-06-16'
last_updated: '2026-06-19'
last_reviewed_at: '2026-06-19'
review_due_at: '2026-06-22'
review_cadence: 7d
human_summary: 'Decision packet recording the resolved human approvals (schedule adoption, memory data
  residency) for the unified Neura intelligence work in PR #289.'
machine_summary: Summarizes the Neura-native Slack, web, and API evidence for approved schedule adoption
  and memory data residency, without exposing backing provider names in product surfaces.
source_of_truth: markdown_frontmatter
generated_from: null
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
  related_to:
  - projects.027-multi-tenancy-and-hermes.meeting-content-model
  - projects.027-multi-tenancy-and-hermes.rollout-readiness
disclosure_group: project
source_paths:
  md: docs/projects/027-multi-tenancy-and-hermes/decision-readiness.md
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
- date: '2026-06-16'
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

# 027. Unified Neura Intelligence Decision Readiness

This packet records the human decisions for PR #289. The implemented product surface stays Neura-native: Slack, web, and API labels say Knowledge, Memory, Activity, Briefs, Automations, Review Queue, Data Map, Schedule Ownership, and Memory Access. Backing implementation names remain out of product copy.

For the compact reviewer/operator map from those decisions to rollout evidence and remaining gates, read [rollout-readiness.md](rollout-readiness.md).

For the remaining meeting transcript, meeting-note, decision, and action-item body persistence approval, read [meeting-content-model.md](meeting-content-model.md).

## Current Readiness

| Decision | Current product state | Default posture in PR #289 | Approved follow-up posture |
|---|---|---|---|
| Schedule adoption | Neura can classify visible schedules as Neura controlled, observed only, adoption candidate, or needs review. | Approved to migrate adoption-candidate schedules into Neura-owned automation rows. | Flagged adoption and handoff paths are implemented; adopted rows become runnable only after handoff validates exactly one Neura execution row. |
| Memory data residency | Neura can report credential provisioning, timeout posture, audit trail wiring, and data-residency readiness. | Approved Neura residency boundary: large files/artifacts may reside in Neura-hosted S3; structured records, metadata, indexes, citations, audit state, and smaller normalized content may reside in Neura DBs. | Keep secrets encrypted, preserve provenance, apply retention policy, and keep product surfaces provider-neutral. |

## Evidence Map

| Surface | Schedule adoption evidence | Memory policy evidence |
|---|---|---|
| API | `GET /api/knowledge/schedules` returns summary counts plus `next_review`. | `GET /api/knowledge/memory/credentials` returns policy requirements plus `policy_summary`. |
| Slack | `schedules` renders controlled, adoption-candidate, needs-review, observed-only counts plus next review. | `memory credentials` renders policy readiness and next review for admins when credential controls are enabled. |
| Web | `/intelligence` Schedule Ownership panel renders the same summary and next-review cue. | `/intelligence` Memory Access panel renders policy readiness when the credential-control feature is enabled. |
| Audit | Schedule run controls use safe schedule keys and metadata-only control events. | Web and Slack credential controls record metadata-only control events after successful admin actions. |

## Decision 1: Schedule Adoption

Decision: adoption-candidate schedules should migrate into Neura-owned automation rows.

Rationale:

- Current schedule reconciliation is strong enough to identify adoption candidates, duplicate matches, and needs-review rows.
- Migration should make Neura the owner for approved adoption candidates while keeping observed-only and needs-review rows non-mutating.
- The migration path must preserve provenance and audit evidence so duplicate or external schedules can be retired deliberately.

Implementation requirements:

- Create Neura-owned automation rows for adoption candidates behind a feature flag or explicit admin control.
- Preserve source schedule provenance and do not expose raw automation identifiers in product copy.
- Keep observed-only and needs-review rows non-mutating.
- Record a metadata-only audit event proving adoption.

Implementation posture:

- Keep `adoption_candidate` as migration metadata until the row is adopted through `NEURA_SCHEDULE_ADOPTION_ENABLED`.
- Keep adopted rows paused and marked execution-handoff pending until the runtime owner is configured through `NEURA_SCHEDULE_HANDOFF_ENABLED`.
- Resolve run/pause/resume to the validated execution row, never to the hidden adoption marker.
- Keep run/pause/resume restricted to safe schedule keys that resolve to unambiguous runnable Neura-controlled rows.
- Keep observed-only and needs-review rows non-mutating.

## Decision 2: Memory Data Residency

Decision: Neura data residency is approved for the unified intelligence layer.

Rationale:

- Large files and artifacts may reside in Neura-hosted S3.
- Structured records, metadata, indexes, citations, audit state, and smaller normalized content may reside in Neura DBs.
- Secrets stay encrypted, provenance stays attached, retention policy applies, and product surfaces stay provider-neutral.

Implementation requirements:

- Mark data residency readiness as `ready` in the metadata-only policy checklist.
- Keep credential controls admin-only and default-off.
- Keep secrets, token URLs, client secrets, scopes, prompts, local paths, raw provider payloads, and implementation names out of product responses.
- Preserve provenance on persisted memory-derived records and apply the platform retention policy.

Implementation posture:

- Keep `data_residency` as `ready`.
- Keep memory credential controls admin-only and default-off.
- Keep credential and policy outputs metadata-only and provider-neutral.
- Treat enabled memory answers as user-visible content, not metadata-only status.
- Keep secrets, token URLs, client secrets, scopes, prompts, local paths, raw provider payloads, and implementation names out of product responses.

## Review Checklist

- Confirm the schedule adoption migration path creates only Neura-owned rows for adoption candidates and records provenance.
- Confirm the schedule handoff path keeps marker rows hidden and resolves controls only to the validated execution row.
- Confirm the Memory Access panel and Slack `memory credentials` output show data residency as ready once credential controls are enabled.
- Confirm the operator activation evidence packet in `docs/runbooks/unified-intelligence-activation.md` is completed for the rollout window before enabling mutable production controls.
- Keep any additional adoption UI behind feature flags.
- Keep adopted-row execution disabled unless `NEURA_SCHEDULE_HANDOFF_ENABLED` and schedule controls are explicitly enabled.
