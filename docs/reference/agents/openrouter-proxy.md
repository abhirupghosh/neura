---
doc_id: reference.agents.openrouter-proxy
title: OpenRouter Proxy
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
human_summary: OpenRouter proxy — exposes a thin OpenAI-compatible chat surface over
  OpenRouter, used by the chat backend when a non-Claude/non-Codex model is requested.
machine_summary: OpenRouterProxy in src/neura/agents/openrouter_proxy.py; sanitizes
  incoming messages (_sanitize_messages, _flatten_content_block); forwards to OpenRouter
  with OPENROUTER_API_KEY.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- agents
- openrouter
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0002-agent-backend-choice
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/reference/agents/openrouter-proxy.md
  html: docs/reference/agents/openrouter-proxy.html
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

# OpenRouter Proxy

> **Companion HTML:** [openrouter-proxy.html](openrouter-proxy.html)

`OpenRouterProxy` in [`src/neura/agents/openrouter_proxy.py`][src] forwards
OpenAI-style chat-completions to OpenRouter. Used by the chat backend when the
user picks a model not native to the Claude SDK or Codex backends.

## Class

```python
class OpenRouterProxy:
    async def chat_completion(self, request: dict) -> dict: ...
```

## Behavior

- `_sanitize_messages` flattens nested content blocks (vision parts, tool results)
  into the simpler OpenRouter wire format.
- `_flatten_content_block` reduces a list-of-dict content block to a single text
  or image part where possible.
- Forwards over HTTP with `OPENROUTER_API_KEY` (see [config](../config.md)).
- Returns the OpenAI-compatible response payload.

## When to use

- Models not in Claude/Codex offerings (Mistral, Llama, etc.).
- Lightweight chat where SDK overhead is unnecessary.

## Failure modes

- Missing `OPENROUTER_API_KEY` — raises at construct time.
- Upstream OpenRouter error — surfaces as the proxied response with the upstream HTTP status.
- Vision content not flattenable — falls through with a text-only stand-in.

## Related

- [Chat backend (`/api/chats`)](../../api/chats.md)

[src]: ../../../src/neura/agents/openrouter_proxy.py

