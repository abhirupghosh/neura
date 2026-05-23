---
doc_id: reference.memory
title: Memory Stores
section: reference
type: module
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Scoped persistent memory + retrieval. MemoryStore keyed by (scope_kind,
  scope_id, key); chat/repo/user-specific wrappers; loader seeds session context;
  writeback updates issue scratchpads and run journals.
machine_summary: Memory subsystem in src/neura/memory/; MemoryStore + MemoryScope
  enum (user/project/repo); chat_memory/repo_memory/user_memory wrappers; loader.load_memory
  seeds; writeback.update_issue_scratchpad and write_run_journal write at session
  end.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- agents
- memory
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.memories
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.flows.coding-task
disclosure_group: reference
source_paths:
  md: docs/reference/memory.md
  html: docs/reference/memory.html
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

# Memory

> **Companion HTML:** [memory.html](memory.html)

Scoped persistent memory for agents. Reads are cheap; writes happen at session
boundaries (writeback). Backed by the `memories` table.

## Components

| Component | Source | Purpose |
|---|---|---|
| `MemoryStore` | [`memory/store.py`][store] | DB-backed key/value store with `MemoryScope` enum. |
| `chat_memory` | [`memory/chat_memory.py`][chat] | Conversation-scoped read/write helpers. |
| `repo_memory` | [`memory/repo_memory.py`][repo] | Repo-scoped helpers (run journal, scratchpads). |
| `user_memory` | [`memory/user_memory.py`][user] | User-scoped helpers. |
| `loader` | [`memory/loader.py`][loader] | `load_memory(scope, …)` — seeds a session with relevant memory. |
| `writeback` | [`memory/writeback.py`][wb] | `update_issue_scratchpad`, `write_run_journal` — persisted at session end. |
| `retrieval` | [`memory/retrieval.py`][ret] | Search across memory rows (full-text + recency). |
| `types` | [`memory/types.py`][types] | Pydantic types for memory records. |

## Scopes

`MemoryScope` enum:

- `user` — keyed by user_id.
- `project` — keyed by project_id.
- `repo` — keyed by `(owner, name)`.

## Lifecycle

1. **Session start** — `load_memory(scope=…, scope_id=…)` returns relevant memory.
2. **Session run** — agent reads memory as system-prompt context; writes are
   buffered, not committed mid-session.
3. **Session end** — writeback flushes `update_issue_scratchpad` + `write_run_journal`.

## Persisted state

- `memories` — see [`encyclopedia.db.memories`](../encyclopedia/db/memories.md).

## Failure modes

- DB unavailable — memory reads fall back to empty; writes are lost (logged).
- Scope mismatch — `load_memory(scope='project', scope_id=None)` raises.

[store]: ../../src/neura/memory/store.py
[chat]: ../../src/neura/memory/chat_memory.py
[repo]: ../../src/neura/memory/repo_memory.py
[user]: ../../src/neura/memory/user_memory.py
[loader]: ../../src/neura/memory/loader.py
[wb]: ../../src/neura/memory/writeback.py
[ret]: ../../src/neura/memory/retrieval.py
[types]: ../../src/neura/memory/types.py

