---
doc_id: decisions.0002-agent-backend-choice
title: 0002. Agent Backend Choice (Claude SDK / Claude CLI / Codex / OpenRouter proxy)
section: decisions
type: adr
doc_kind: adr_madr
status: superseded
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-10-04'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Neura runs four agent backends side-by-side — Claude Agent SDK (default
  for tool-using flows), Claude CLI (interactive subprocess for sub-agents), Codex
  App Server (OAuth-required tools), and a local OpenRouter proxy that rewrites Anthropic-format
  tool results so any OpenRouter-routed Claude model can call Anthropic-style MCP
  tools.
machine_summary: Four-backend strategy for agent execution. ClaudeSDKProvider is the
  default for coding tasks via the providers registry; ClaudeCLIAgent (anthropic-claude-code
  subprocess) handles streaming sub-agents inside flows; CodexProvider handles tasks
  needing OAuth-bearer providers; OpenRouterProxy is mounted in main.py to translate
  Anthropic-shaped tool results to OpenAI-shaped strings so Claude-via-OpenRouter
  accepts Anthropic MCP tool calls.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- agents
- mcp
- openrouter
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by:
  - decisions.0029-vercel-ai-gateway-gpt6
  related_to:
  - decisions.0003-mcp-transport-streamable-http
  - decisions.0011-prd-to-pr-orchestrator-subprocess
disclosure_group: decisions
source_paths:
  md: docs/decisions/0002-agent-backend-choice.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: Marked superseded by ADR-0029 (Vercel AI Gateway, GPT-6 catalog); body kept as history.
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
- date: '2026-05-23'
  author: docs-overhaul-adr-author
  change_type: created
  summary: Authored ADR body — four-backend strategy (Claude SDK / Claude CLI / Codex
    / OpenRouter proxy) with per-backend dispatch rules and the OpenRouter tool-result
    translation rationale.
  content_changed: true
  reviewers: []
  related_pr: null
order: 20
summary: Architecture decision — Neura runs four agent backends (Claude SDK, Claude
  CLI, Codex, OpenRouter proxy) chosen per task class.
---

# 0002. Agent Backend Choice (Claude SDK / Claude CLI / Codex / OpenRouter proxy)

- Status: superseded — by [ADR-0029](0029-vercel-ai-gateway-gpt6.md): every Neura LLM call
  now goes through the Vercel AI Gateway with a two-model GPT-6 catalog, and the OpenRouter proxy,
  Claude SDK, Claude CLI and Codex backends described below no longer exist. The record below is
  kept as history.
- Decision date: 2025-12 (initial backend landing); ratified retroactively 2026-05-23
- Deciders: @abhirup
- Historical ticket: none (predates ticket tracking)

## Context

Neura's agent platform must execute coding tasks across heterogeneous task classes — PR review (streaming, tool-heavy), interactive Slack mentions (low-latency, mostly text), PRD-driven autonomous runs (long-running subprocess, durable stream-json log), and browser-driven E2E tests (Playwright wrapper). No single agent runtime covers all four well:

- The **Claude Agent SDK** is the most ergonomic Python API for tool-using agents but locks the caller to the Anthropic API surface and requires Anthropic-format tool results (array of content blocks).
- The **Claude CLI** (`anthropic-claude-code` shipped as a Node binary) exposes the streaming Claude experience as a subprocess, which is the only way to get true bidirectional streaming inside a FastAPI request without a long-lived WebSocket.
- **Codex (App Server)** handles tasks that need OAuth-bearer providers (GitHub App tokens scoped to one repo, Slack user tokens) — the SDK has no per-call credential override.
- **OpenRouter** routes Claude models at a discount and gives us model-agnostic fallback, but its OpenAI-compatible API does not accept Anthropic-format tool results.

The forcing constraint: every backend must be able to call the same MCP tool surface ([ADR-0003](0003-mcp-transport-streamable-http.md)). Multi-backend tool-call compatibility is the load-bearing requirement; cost and latency are secondary.

## Decision

Run all four backends side-by-side, selected per task class via the providers registry in [`src/neura/agents/providers/registry.py`][providers-registry]. The default coding-task provider is the Claude Agent SDK. A local OpenRouter proxy sits between the SDK and OpenRouter, rewriting tool result payloads so the OpenAI-shaped wire format accepts Anthropic-shaped tool returns.

### §1 — Claude Agent SDK as the default coding backend

`ClaudeSDKProvider` ([`src/neura/agents/providers/claude_sdk_provider.py`][claude-sdk-provider]) is the default in `PROVIDER_CLASSES` and the value of `DEFAULT_PROVIDER`. It wraps `ClaudeCLIAgent` internally because the SDK's Python interface and the CLI subprocess share message shape (the SDK is "Claude Code" packaged as a callable library). Used for:

- PR review flow (`flows/pr_review.py`).
- Coding task flow (`flows/coding_task.py`).
- Slack @mention flow when no per-call OAuth credentials are needed.

### §2 — Claude CLI for streaming sub-agents

`ClaudeCLIAgent` ([`src/neura/agents/claude_cli.py`][claude-cli]) is exposed directly when a flow needs to stream incremental output to a Slack thread or a Server-Sent Events channel without buffering. The CLI's `stream-json` mode emits one JSON object per agent turn over stdout, which the orchestrator parses in [`agents/cli/orchestrator.py`][cli-orch]. Used for:

- Slack chat-harness streaming (`slack/chat_harness.py`).
- PRD-to-PR orchestrator subprocess ([ADR-0011](0011-prd-to-pr-orchestrator-subprocess.md)).

### §3 — Codex for OAuth-required tasks

`CodexProvider` ([`src/neura/agents/providers/codex_provider.py`][codex-provider]) handles tasks that must run with a per-call credential that does not live in environment variables — GitHub App installation tokens scoped to one repository, Slack bot tokens scoped to one workspace. Codex's per-request credential plumbing avoids leaking long-lived secrets into the SDK's global config. Used for:

- GitHub App-authenticated PR operations ([ADR-0016](0016-github-app-auth-model.md)).
- Slack token-scoped workspace operations when the SDK would otherwise see only `SLACK_BOT_TOKEN`.

### §4 — OpenRouter proxy for tool-result translation

`OpenRouterProxy` ([`src/neura/agents/openrouter_proxy.py`][openrouter-proxy]) is a local FastAPI sub-app mounted in [`src/neura/main.py`][main-py] at `/proxy/openrouter`. It intercepts the Anthropic-shaped tool result blocks the SDK emits (an array of `{"type": "tool_result", "content": [{"type": "text", "text": "…"}]}` blocks) and rewrites the content list to a plain string so OpenRouter's OpenAI-compatible endpoint accepts the request. Used for:

- Every Claude-via-OpenRouter call (cost-optimized model routing, fallback between `anthropic/claude-sonnet-*` and `anthropic/claude-opus-*`).
- The proxy is the only path between Neura and OpenRouter — direct OpenRouter calls bypassing the proxy will fail on the first tool turn.

### §5 — Per-task selection rule

The registry helper `select_provider_for_task(task, repo_default, global_default)` resolves the provider in three steps:

1. The task's explicit `provider` field (set by the flow if a specific backend is required).
2. Per-repo default (from `repository_settings.default_provider` in the DB, if set).
3. The global `DEFAULT_PROVIDER` = `claude-sdk`.

No agent backend selection happens implicitly in business code — every call goes through the registry.

## Consequences

### Positive

- Four backends cover the four task-class quadrants (streaming, OAuth-scoped, tool-heavy, cost-optimized) without one backend being asked to do something it's bad at.
- The OpenRouter proxy isolates one well-defined translation concern (Anthropic ↔ OpenAI tool-result shape) — the rest of the codebase calls the SDK uniformly.
- Per-call credential isolation via Codex eliminates a class of "the SDK saw the wrong token" bugs that long-lived global env vars create.

### Negative

- Four backends means four bug surfaces, four sets of timeout/retry tuning, and four version pins to keep current.
- The OpenRouter proxy is a runtime dependency on a local FastAPI sub-app — proxy down means the SDK can still talk to Anthropic directly but loses cost-optimized routing.
- The Claude CLI's `stream-json` is an undocumented format; minor `anthropic-claude-code` updates have broken parsing in the past (see commit `60be4aa` for the most recent fix). The orchestrator must defensively handle unknown message types.

### Neutral

- The four-backend strategy is not a permanent commitment. If the Anthropic API gains per-call OAuth credentials and OpenRouter accepts native Anthropic tool-result shape, §3 and §4 can collapse into §1.

## Alternatives considered

1. **SDK-only.** Rejected because (a) no per-call OAuth credential plumbing, (b) no `stream-json` for sub-agent streaming, (c) bypasses OpenRouter cost optimization.
2. **CLI-only.** Rejected because subprocess management at scale (PR review queue under load) is heavier than the SDK's in-process model. Also: every SDK consumer would need to round-trip through subprocess stdin/stdout.
3. **OpenRouter-only (no Anthropic direct).** Rejected because the tool-result translation cost is per-call (every tool turn) and Anthropic-direct is faster on the happy path. Also: OpenRouter does not yet expose Anthropic's batch API for cheap retrospective runs.

## Implementation outline

1. `src/neura/agents/providers/` defines the provider protocol (`base.py`) and four implementations. The registry (`registry.py`) maps task → provider class.
2. `src/neura/agents/claude_cli.py` runs `anthropic-claude-code` as a subprocess and parses `stream-json` output.
3. `src/neura/agents/claude_agent_sdk_backend.py` wraps the Anthropic SDK call, routes outbound HTTP through the OpenRouter proxy when `OPENROUTER_API_KEY` is set.
4. `src/neura/agents/openrouter_proxy.py` is the FastAPI sub-app mounted at `/proxy/openrouter`. Lifespan shutdown in [`main.py`][main-py] cancels pending streams.
5. Codex integration lives in `src/neura/agents/codex_app_server.py` — a long-running subprocess that accepts task descriptors over JSON-RPC.
6. Tests at `tests/agents/test_provider_registry.py`, `tests/test_openrouter_proxy.py` cover dispatch and translation correctness.

## Open questions

- Should the OpenRouter proxy become a separate process to survive Neura restarts gracefully? Currently it shares the FastAPI lifespan, which means a Neura restart drops in-flight proxy streams. Tracked as a follow-up — no production incident has forced the move yet.
- Codex's stability under sustained PR-review load is undersized — we have ~50 PR reviews/day, which the SDK handles comfortably; Codex has only been tested in PRD-runner scenarios.

[providers-registry]: ../../src/neura/agents/providers/registry.py
[claude-sdk-provider]: ../../src/neura/agents/providers/claude_sdk_provider.py
[claude-cli]: ../../src/neura/agents/claude_cli.py
[cli-orch]: ../../src/neura/agents/cli/orchestrator.py
[codex-provider]: ../../src/neura/agents/providers/codex_provider.py
[openrouter-proxy]: ../../src/neura/agents/openrouter_proxy.py
[main-py]: ../../src/neura/main.py
