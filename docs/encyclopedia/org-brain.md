---
doc_id: encyclopedia.org-brain
title: "Org Brain — Glossary"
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
human_summary: "Glossary for the org-brain — entity, edge, ingest, retrieval, autolink, identity, brainstorm, tier, visibility scope."
machine_summary: "Defines entity, edge, source_acl_state, ingest pipeline, retrieval (hybrid + RRF), autolink, identity resolution, brainstorm, tier (org/personal), visibility scope, compiled truth, timeline."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- product
systems:
- org-brain
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0005-postgres-with-rls-for-multitenancy
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.org-brain
  - architecture.tenant-context-propagation
  - architecture.connector-readiness
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/org-brain.md
  html: docs/encyclopedia/org-brain.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-architecture-author
  change_type: updated
  summary: Filled body content during Phase 2 PR3 of the docs overhaul (project 012).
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

# Org Brain — Glossary

> **Companion HTML:** [org-brain.html](org-brain.html)

Glossary for the org-brain subsystem. Architecture and full product
plan: [`org-brain.md`](../architecture/org-brain.md). Code spans
[`src/neura/entities/`][entities], [`src/neura/ingest/`][ingest],
[`src/neura/identity/`][identity], [`src/neura/autolink/`][autolink],
[`src/neura/retrieval/`][retrieval], [`src/neura/brainstorm/`][brainstorm],
[`src/neura/crons/`][crons].

## Entity

A typed node in the org-brain graph: `Person`, `Organization`,
`Meeting`, `Decision`, or `Artifact`. Stored in `entities` table with
typed JSON `properties`, plus `tier`, `tenant_id`, `visibility_scope`.

## Edge

A typed relationship between two entities. Stored in `edges` with
`source_entity_id`, `target_entity_id`, `edge_type` (e.g. `MENTIONS`,
`WORKS_AT`, `ATTENDED`), `tier`, `confidence`, `source_event_ts`,
`ingested_at`.

## Tier

`org` (default) or `personal`. Edge property. Personal-tier rows live
in `entities_personal` / `edges_personal` and require both
`app.current_tenant_id` and `app.current_owner_user_id` GUCs to read.

## Visibility scope

Per-edge ACL snapshot captured at ingest time:
`workspace`, `channel:{slack_channel_id}`, `private_dm:{user_ids}`,
`repo_collaborators:{repo_id}`, `notion_perms:{page_id}`,
`tier_personal:{user_id}`. The projection layer joins through
`source_acl_state` to filter per asker.

## Source-of-truth

The upstream system that owns canonical content. Linear is SoT for
tickets, GitHub for PRs, Notion for meeting minutes. Neura is
read-mostly; write-backs are explicit and audited.

## Compiled truth

The synthesis section above the `---` on every entity page. Current
best understanding. Rewritten on update. Generated from typed fact
rows — mostly deterministic, with LLM-touched sections (assessment,
communication style).

## Timeline

The append-only section below the `---` on every entity page.
Reverse-chronological events with date, source, what happened.
Generated from the event ledger; never rewritten.

## Connector

A configured + authenticated source from which Neura ingests events.
See [`connector-readiness.md`](../architecture/connector-readiness.md)
for live status of Slack, Linear, GitHub, Outlook, Teams, Figma,
Railway, Notion.

## Ingest pipeline

Adapter → `NormalizedEvent` → `IngestEventRepository.enqueue_event` →
`SourceEventMaterializer` → entity/edge upserts under
`with_tenant(...)`. Idempotency on `(source, source_event_id)`.

## Retrieval

Hybrid pipeline: intent classifier → multi-query expansion (Haiku) →
pgvector cosine + Postgres tsvector keyword → RRF fusion → cosine
re-rank → compiled-truth boost → backlink boost → 4-layer dedup.

## Autolink

Deterministic regex pass that extracts entity references from every
written entity page and creates typed edges via a priority cascade
(`FOUNDED → INVESTED_IN → ADVISES → WORKS_AT → MENTIONS`). Zero LLM
calls. See [`autolink/`][autolink].

## Identity resolution

The merge predicate stack in [`identity/`][identity]: alias match →
email match → Microsoft UPN match → display-name + workspace match →
admin override. First-class `aliases` JSON array on Person + Org.

## Brainstorm

The retrieval-grounded brainstorm path in [`brainstorm/`][brainstorm].
Picks the right scope (project / personal / repo), pulls hybrid-retrieval
chunks, and pipes to the agent.

## Failure modes

- **Cross-tenant leak.** Wrap with `with_tenant`; RLS fails closed.
- **Personal-tier leak into org projection.** Tier-leak canary cron
  watches projection outputs and alerts on any row carrying
  `tier=personal` in an org projection.
- **Stale ACL on Notion.** Refreshes hourly; stale window 1h.
- **Identity ambiguity.** Refuse to merge when emails/UPNs differ;
  surface in admin UI.

## References

- Architecture: [`../architecture/org-brain.md`](../architecture/org-brain.md)
- Connector readiness: [`../architecture/connector-readiness.md`](../architecture/connector-readiness.md)
- Tenant scoping: [`../architecture/tenant-context-propagation.md`](../architecture/tenant-context-propagation.md)

[entities]: ../../src/neura/entities/
[ingest]: ../../src/neura/ingest/
[identity]: ../../src/neura/identity/
[autolink]: ../../src/neura/autolink/
[retrieval]: ../../src/neura/retrieval/
[brainstorm]: ../../src/neura/brainstorm/
[crons]: ../../src/neura/crons/
