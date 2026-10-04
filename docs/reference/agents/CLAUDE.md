---
doc_id: reference.agents.router
title: Reference — Agents
section: reference
type: index
doc_kind: encyclopedia_index
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-10-04'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Agent router for docs/reference/agents/. Indexes per-backend reference
  docs.
machine_summary: Agent router for docs/reference/agents/. Indexes per-backend reference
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
  md: docs/reference/agents/CLAUDE.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: openrouter-proxy.md replaced by llm-gateway.md.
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
# Reference — Agent Backends

> **Read when:** an agent or engineer needs to navigate or file work under `docs/reference/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
| [claude-cli.md](claude-cli.md) | Reference for the Claude CLI agent backend — subprocess invocation with stream-j | draft |
| [claude-sdk.md](claude-sdk.md) | Reference for the Claude SDK agent backend — async streaming, tool calls, MCP in | draft |
| [codex.md](codex.md) | Reference for the Codex agent backend — OpenAI Codex CLI via subprocess. | draft |
| [llm-gateway.md](llm-gateway.md) | Reference for the Vercel AI Gateway client and the GPT-6 model catalog — request options, cost, errors. | current |
| [registry.md](registry.md) | Reference for the agent registry — discovers `.claude/agents/*.md` definitions a | draft |
| [session-manager.md](session-manager.md) | Reference for the agent session manager — lifecycle, state persistence, worktree | draft |

## Filing rules

- One `.md` per agent backend in `src/neura/agents/`.
- Documents capabilities, configuration, lifecycle, concurrency model, failure modes.

## Related

- [Reference root](../CLAUDE.md)
- [Architecture agent-backends](../../architecture/agent-backends.md)

