---
doc_id: architecture.memory-architecture
title: "Memory Architecture"
section: architecture
type: system
doc_kind: architecture_detail
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Architecture of chat/repo/user memory stores — scoped facade, read/write paths, retrieval, writeback."
machine_summary: "MemoryStore facade routes by MemoryScope enum (USER/CHAT/REPO) to ChatMemoryStore (Redis+Postgres), UserMemoryStore (Postgres), RepoMemoryStore (Postgres). Loader composes scope-merged context for ChatAgent. Retrieval uses pgvector embeddings; writeback persists at conversation boundary."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- architecture
- memory
related_docs:
  implements: []
  depends_on:
  - architecture.overview
  governed_by:
  - decisions.0005-postgres-with-rls-for-multitenancy
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.memory
  - architecture.agent-backends
  - architecture.tenant-context-propagation
recommended_next_docs:
- encyclopedia.memory
- architecture.agent-backends
disclosure_group: reference
source_paths:
  md: docs/architecture/memory-architecture.md
  html: docs/architecture/memory-architecture.html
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
order: 7
summary: "Architecture of chat/repo/user memory stores — read/write paths, summarization, retrieval."
---

# Memory Architecture

> **Companion HTML:** [memory-architecture.html](memory-architecture.html)

Per NEURA-301, Neura's memory is a unified facade (`MemoryStore`) over
three scope-specific backends. Chat memory is short-lived and
Redis-cached with a Postgres archive; user and repo memory are
durable in Postgres. All three pass through `pgvector` for similarity
retrieval. Tenant scoping is enforced by RLS per
[ADR-0005][adr5] — the loader always wraps reads in `with_tenant`.

## Components

| Component | Source | Purpose |
|---|---|---|
| `MemoryScope` enum | [`memory/store.py`][store] | `USER` / `CHAT` / `REPO`. |
| `MemoryStore` facade | [`memory/store.py`][store] | Unified `get` / `put` / `search` — delegates to scope-specific store. |
| `ChatMemoryStore` | [`memory/chat_memory.py`][chat] | Redis-cached (`channel:thread_ts` key) with Postgres archive for durability. |
| `UserMemoryStore` | [`memory/user_memory.py`][user] | Per-user (`user_id`) permanent Postgres rows. |
| `RepoMemoryStore` | [`memory/repo_memory.py`][repo] | Per `(owner, repo)` permanent Postgres rows. |
| `MemoryLoader` | [`memory/loader.py`][loader] | Composes scope-merged context for the prompt assembler — pulls user + chat + repo summaries in one pass. |
| `MemoryRetrieval` | [`memory/retrieval.py`][retrieval] | pgvector cosine search against `memory_chunks` rows, scoped to (scope, key). |
| `MemoryWriteback` | [`memory/writeback.py`][writeback] | Persists assistant-extracted facts back to the appropriate scope at conversation end. |
| `MemoryTypes` | [`memory/types.py`][types] | Pydantic models: `MemoryEntry`, `MemoryChunk`, `RetrievalResult`. |

## Data flow

```
ChatAgent.run
  │
  ▼
MemoryLoader.load(user_id, channel, thread_ts, repo=…)
  │
  ├─► MemoryStore.get(scope=USER, key=user_id)
  ├─► MemoryStore.get(scope=CHAT, key="<channel>:<thread_ts>")
  └─► MemoryStore.get(scope=REPO, key="owner/repo")
                │            │            │
                ▼            ▼            ▼
       UserMemoryStore  ChatMemoryStore  RepoMemoryStore
                │            │            │
                │      (Redis hit?)       │
                │            │   ▼        │
                │            │  Postgres  │
                ▼            ▼            ▼
            Postgres (memory_entries table, RLS-scoped by tenant_id)
                │
                ▼
       MemoryRetrieval.search(scope, key, query_embedding)
                │
                ▼
       pgvector cosine over memory_chunks (HNSW index)
                │
                ▼
PromptAssembler.merge(scope_summaries + retrieved chunks)

(at turn end)
ChatAgent.extract_facts → MemoryWriteback.persist(scope, key, facts)
```

## Lifecycle

1. **Construction** — `bootstrap.create_app_context` instantiates each
   scope store with the shared `DatabasePool` (and Redis for `ChatMemoryStore`).
   `MemoryStore(user_store=..., chat_store=..., repo_store=...)` composes them.
2. **Read path** — `MemoryLoader.load` issues parallel `gather` calls to
   the three stores. Cache hits return immediately; misses fall through
   to Postgres.
3. **Retrieval** — Within each scope, `MemoryRetrieval` runs pgvector
   cosine search against the chunks table. Top-k bounded; rows scoped
   by `(scope, key, tenant_id)`.
4. **Write path** — At turn-end (`ChatAgent.run` exit), extracted facts
   are batched into a single `MemoryWriteback.persist(scope, key,
   entries)` call. Each entry's embedding is computed and the row +
   chunk insert runs inside a tenant transaction.
5. **Eviction** — Chat memory has a TTL (typical: 24h Redis, 90d
   Postgres archive). User and repo memory are permanent unless
   explicitly purged via `AdminPurgeRepository`.

## Failure modes

- **Tenant context missing → empty memory.** Reads outside a
  `with_tenant` block return zero rows under RLS. Loader always wraps;
  but direct test-time calls to a store without the wrapper return `[]`.
  Mitigation: integration tests cover the wrapped path.
- **Embedding drift.** When the embedding model changes, old chunks
  become incompatible. Store per-chunk `model` + `model_version`;
  retrieval filters by current model. Migration triggers a reindex.
- **Redis unavailable for chat memory.** `ChatMemoryStore` falls back to
  direct Postgres reads with degraded latency. Logged as
  `memory.chat.redis_fallback`.
- **Cross-scope leakage on chat key collision.** Two threads with the
  same `channel:thread_ts` (impossible in practice — `thread_ts` is
  unique within a workspace) would collide. Defensive: key always
  includes workspace prefix when set.
- **Writeback during user cancel.** A canceled turn shouldn't write
  partial facts. Mitigation: writeback runs in the same task that
  emitted the final assistant message, only if it completed.

## Configuration

| Setting | Source | Default | Purpose |
|---|---|---|---|
| `REDIS_URL` | env | `redis://localhost:6379` | Chat memory cache. |
| `EMBEDDING_MODEL` | env | `text-embedding-3-large` | Vector model for chunks. |
| `MEMORY_TOP_K` | env | `8` | Retrieval candidate count per scope. |
| `CHAT_MEMORY_TTL_SECONDS` | env | `86400` | Redis TTL for chat memory cache. |

## Governing decisions

- [ADR-0005 — Postgres + RLS for multi-tenancy][adr5]

## References

- Encyclopedia: [`../encyclopedia/memory.md`](../encyclopedia/memory.md)
- Tenant scoping: [`tenant-context-propagation.md`](tenant-context-propagation.md)

[store]: ../../src/neura/memory/store.py
[chat]: ../../src/neura/memory/chat_memory.py
[user]: ../../src/neura/memory/user_memory.py
[repo]: ../../src/neura/memory/repo_memory.py
[loader]: ../../src/neura/memory/loader.py
[retrieval]: ../../src/neura/memory/retrieval.py
[writeback]: ../../src/neura/memory/writeback.py
[types]: ../../src/neura/memory/types.py
[adr5]: ../decisions/0005-postgres-rls.md
