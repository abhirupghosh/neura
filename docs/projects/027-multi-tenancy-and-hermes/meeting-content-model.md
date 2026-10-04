---
doc_id: projects.027-multi-tenancy-and-hermes.meeting-content-model
title: 027. Meeting Content Model Decision Packet
section: projects
type: decision-packet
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
human_summary: Decision packet for whether and how Neura may persist full meeting transcripts, notes,
  decisions, and action-item bodies.
machine_summary: Defines the pending approval boundary for meeting transcripts, meeting notes, decisions,
  and action-item bodies after PR 289's metadata-only meeting source-refresh path.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- architect
- reviewer
- operator
systems:
- neura-intelligence
- source-ingestion
- memory
- meetings
- todos
related_docs:
  implements: []
  depends_on:
  - projects.027-multi-tenancy-and-hermes.decision-readiness
  - runbooks.unified-intelligence-activation
  - encyclopedia.db.meeting-brief-deliveries
  - projects.016-neura-todo-layer
  governed_by:
  - decisions.0014-infisical-secrets-management
  - decisions.0019-automation-run-is-a-chat
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.027-multi-tenancy-and-hermes.rollout-readiness
  - projects.027-multi-tenancy-and-hermes.execution-log
disclosure_group: project
source_paths:
  md: docs/projects/027-multi-tenancy-and-hermes/meeting-content-model.md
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

# 027. Meeting Content Model Decision Packet

This packet captures the remaining human decision before Neura stores full meeting transcripts, meeting-note bodies, decision text, or action-item bodies. It does not change runtime behavior.

Current PR #289 behavior remains metadata-only for meeting source refresh:

- Meeting refresh can enqueue sanitized meeting metadata, participant/timing/lifecycle fields, source link metadata, and content-presence/count metadata.
- Meeting refresh does not persist raw meeting notes, full transcripts, action-item bodies, decision bodies, configured participant-domain values, raw provider payloads, or private Slack message text.
- Source-refresh result evidence remains count/status/provenance only.

## Decision Needed

Approve or reject the following storage model for a later flagged implementation.

| Content class | Proposed Neura storage | Scope | Default product behavior |
|---|---|---|---|
| Full transcripts and large note exports | Neura-hosted S3 artifact with DB metadata: meeting id, content type, byte length, hash, provenance, retention class, and storage pointer. | Meeting-visible users plus approved admins. | Not shown by default; used for search/retrieval only after explicit feature enablement. |
| Short normalized meeting notes and summaries | Neura DB structured records with provenance and retention metadata. | Meeting-visible users plus approved admins. | Visible as Meeting Knowledge with citations, not as raw provider payloads. |
| Decisions | Neura DB decision records with source citation pointers and optional short normalized text. | Organization-visible only when the meeting visibility policy allows it; otherwise participant-visible. | Searchable and citeable as Knowledge. |
| Action-item bodies | Suggested Neura to-dos or review items, using the existing confirm-before-action pattern. | Owner-scoped to the resolved assignee; unresolved owners stay in review. | Never auto-active unless a later explicit threshold policy is approved. |
| Embeddings, indexes, and citations | Neura DB/vector index metadata keyed to the persisted record or artifact pointer. | Same as the source record. | Retrieval may cite content without exposing storage internals. |

## Recommended Decision

Approve a two-tier model:

1. Store large full transcripts and large exported note bodies as Neura-hosted S3 artifacts, with only metadata, hashes, storage pointers, citations, provenance, and retention state in Neura DBs.
2. Store smaller normalized records in Neura DBs when they are product objects: meeting summaries, decisions, citations, indexes, and suggested action items.

Do not store raw provider payloads or raw Slack conversation bodies as a side effect of meeting source refresh. Do not store full transcripts in generic `org_brain` text fields. Retrieval should see typed records and artifact-backed citations rather than unbounded source blobs.

This fits the approved residency baseline: large files/artifacts may reside in Neura-hosted S3; structured records, metadata, indexes, citations, audit state, and smaller normalized content may reside in Neura DBs; secrets stay encrypted; provenance and retention policy apply; product surfaces stay provider-neutral.

## Required Feature Flags

Any implementation should be additive and default-off:

- `NEURA_MEETING_CONTENT_PERSISTENCE_ENABLED=false`: master gate for meeting content bodies.
- `NEURA_MEETING_TRANSCRIPT_ARTIFACTS_ENABLED=false`: allows full transcript or large note artifacts in Neura-hosted S3.
- `NEURA_MEETING_ACTION_ITEM_SUGGESTIONS_ENABLED=false`: allows extracted action items to enter the suggested to-do or review queue path.
- `NEURA_MEETING_DECISION_RECORDS_ENABLED=false`: allows normalized meeting decision records.

Meeting source refresh should remain metadata-only when these flags are off.

## Access And Privacy Rules

- Use the meeting visibility policy as the primary access boundary. In the internal-only rollout, this should start as participant-visible plus approved admins, not blanket organization-visible.
- Domain-scoped refresh remains only a fetch boundary. The configured domain values should not be persisted in result evidence or user-facing output.
- Suggested action items must be owner-scoped. If the assignee cannot be resolved to a Neura user, store only a review item until a human assigns or dismisses it.
- Product UI and Slack output must not expose provider names, local paths, raw provider payloads, storage keys, credential names, or raw source payloads.
- Deletion and retention must operate on both the DB record and any S3 artifact pointer.

## Implementation Shape

A later implementation should add a dedicated meeting-content persistence layer rather than extending the metadata-only source-refresh result row.

Recommended write path:

1. Source refresh fetches bounded meeting content only when the content feature flags are on.
2. The adapter normalizes content into typed drafts: transcript artifact, note record, decision record, suggested action item, citation.
3. The repository writes DB metadata and S3 artifacts in a transactionally safe order with compensating cleanup for failed artifact writes.
4. The materializer links normalized records to the existing meeting entity and stable provenance edges.
5. Search and memory retrieval index only the approved normalized fields and artifact citations.
6. Slack/web controls expose metadata and review actions, not raw source payloads or storage internals.

Recommended read path:

- Meeting Knowledge panel: summaries, decisions, citations, and action-item status.
- Memory/search: answer with citations to records or artifacts.
- Slack: metadata summaries and review links; no full transcript dumps.
- Admin audit: count/status/provenance plus retention state.

## Approval Questions

1. May full transcripts and large note exports persist as Neura-hosted S3 artifacts under the retention policy?
2. May normalized summaries, decisions, citations, indexes, and suggested action-item bodies persist in Neura DBs?
3. Should default meeting visibility be participant-visible plus approved admins, or organization-visible for Neura internal meetings?
4. Should suggested action items be created as to-dos immediately in `suggested` state, or should they first land in the Review Queue?
5. What retention and deletion windows apply to full transcript artifacts, normalized DB records, embeddings, indexes, citations, decisions, and suggested action-item records?
6. Is Slack message history still out of scope unless a separate explicit Slack-content decision is approved?

## Exit Criteria Before Implementation

- A human answers the approval questions above in the PR, project tracker, or a follow-up ADR.
- The activation runbook gains a machine-checkable meeting-content evidence gate before any production content persistence flag is enabled.
- The implementation plan names the exact DB tables and S3 bucket/lifecycle policy.
- Tests prove that default-off meeting refresh remains metadata-only.
- Tests prove that source-refresh result evidence never contains raw transcript text, note bodies, action-item bodies, storage keys, provider payloads, local paths, or credentials.
