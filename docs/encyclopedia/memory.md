---
doc_id: encyclopedia.memory
title: "Memory — Glossary"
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
human_summary: "Glossary for memory — store, scope, key, TTL, cache, persistence, vector index, retrieval, writeback."
machine_summary: "Defines MemoryStore facade, MemoryScope, key conventions, Redis cache layer, Postgres persistence layer, pgvector index, retrieval top-k, writeback, embedding model versioning."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- memory
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.memory-architecture
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/memory.md
  html: docs/encyclopedia/memory.html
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

# Memory — Glossary

> **Companion HTML:** [memory.html](memory.html)

Glossary for the agent memory subsystem (NEURA-301). Code lives in
[`src/neura/memory/`][mem]. Architecture:
[`memory-architecture.md`](../architecture/memory-architecture.md).

## Memory store

The `MemoryStore` facade in [`store.py`][store]. Single object holding
references to the three scope-specific stores. Public methods take a
`scope` and route accordingly.

## Scope

The `MemoryScope` enum: `USER` / `CHAT` / `REPO`. Picks the backend and
the key shape. User and repo memory are permanent; chat memory is
Redis-cached with a Postgres archive.

## Key

The within-scope identifier. By convention:
- USER: `user_id` (UUID).
- CHAT: `"<channel>:<thread_ts>"` (Slack) or `"chat:<conversation_id>"` (HTTP chat).
- REPO: `"owner/repo"`.

## TTL

Time-to-live. Chat memory's Redis cache defaults to 24h; the Postgres
archive holds 90d. User and repo memory have no TTL; explicit purge via
`AdminPurgeRepository`.

## Cache layer

The Redis-fronted hot path for chat memory ([`chat_memory.py`][chat]).
On miss, falls through to Postgres. On Redis unavailable, falls
through silently and logs `memory.chat.redis_fallback`.

## Persistent layer

The Postgres tables backing every scope. Chat memory archives to
Postgres on the same write path; user and repo memory write directly.

## Vector index

The pgvector HNSW index on `memory_chunks.embedding`. Retrieval is
cosine similarity, top-k bounded.

## Retrieval

`MemoryRetrieval.search(scope, key, query_embedding)` in
[`retrieval.py`][mem_retrieval]. Per-scope, key-scoped, tenant-scoped.

## Top-k

The retrieval candidate count per scope. Default `MEMORY_TOP_K=8`. Each
returned chunk has `score`, `entry_id`, `model`, `model_version`.

## Writeback

`MemoryWriteback.persist(scope, key, entries)` in
[`writeback.py`][writeback]. Called at turn-end with assistant-extracted
facts; embeds and inserts within a tenant transaction.

## Embedding model

The model used to embed chunks. Pinned per chunk as
`(model, model_version)` so retrieval filters out chunks embedded
under an older model after a switchover.

## Failure modes

- **Missing tenant context.** Reads return `[]` under RLS.
- **Embedding drift.** Old chunks invisible to retrieval until reindexed.
- **Redis down.** Chat memory degrades to direct Postgres; logged.
- **Writeback during cancel.** Suppressed — only completed turns
  persist.

## References

- Architecture: [`../architecture/memory-architecture.md`](../architecture/memory-architecture.md)

[mem]: ../../src/neura/memory/
[store]: ../../src/neura/memory/store.py
[chat]: ../../src/neura/memory/chat_memory.py
[mem_retrieval]: ../../src/neura/memory/retrieval.py
[writeback]: ../../src/neura/memory/writeback.py
