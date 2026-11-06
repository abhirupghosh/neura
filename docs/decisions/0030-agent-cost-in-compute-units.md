---
doc_id: decisions.0030-agent-cost-in-compute-units
title: "0030. Coding-Agent Cost in Compute Units at List Price, Priced at Read Time"
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-10-19'
last_updated: '2026-10-20'
last_reviewed_at: '2026-10-19'
review_due_at: '2027-01-17'
review_cadence: 90d
human_summary: Coding-agent spend is measured in compute units (one CU is one US dollar at the provider's published list price). Each usage event is priced at its own model, in Python, from a code-owned table at read time rather than stored, and summed per lineage root.
machine_summary: "neura.telemetry.agent_pricing.PRICES keyed (provider, longest model prefix) -> TokenPrice per MTok (input, output, cache_read, cache_write). ProductivityRepository.agent_cost_rows sums telemetry_fact_events token columns per (family root, user, provider, COALESCE(response_model, request_model, session dominant_model)), selecting families by root-session start; cost_by_root prices them. Ingest dedupe_usage keeps each usage record at its per-field max (Claude output_tokens grows across a reply's lines). Unmatched models add unpriced_tokens, never zero cost; >50% unpriced makes a person ungradeable. Grok priced from docs.x.ai; Devin via DEVIN_USD_PER_ACU (unset until confirmed). No stored cost column."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- telemetry
- productivity
related_docs:
  implements: []
  depends_on:
  - decisions.0029-vercel-ai-gateway-gpt6
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.035-agent-efficiency-score.spec
disclosure_group: decisions
source_paths:
  md: docs/decisions/0030-agent-cost-in-compute-units.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - document body
  review_required_fields:
  - status
changelog:
- date: '2026-10-20'
  author: agent-efficiency-score
  change_type: updated
  summary: Accepted with per-event pricing, per-field-max usage dedupe, Grok list prices and the Devin ACU rate constant.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-19'
  author: agent-efficiency-score
  change_type: created
  summary: Proposed with project 035 phase 1.
  content_changed: true
  reviewers: []
  related_pr: null
order: 300
summary: Accepted. Coding-agent spend in compute units (USD at list price), each event priced at its own model at read time, per lineage root.
---

# 0030. Coding-Agent Cost in Compute Units at List Price, Priced at Read Time

## Context

The efficiency score (project 035) needs one spend number per session that compares
Claude, Codex, Grok and Devin. Employees mostly run on flat-rate subscriptions, so
invoices do not attribute cost to a session. Telemetry records token counts per usage
event (`telemetry_fact_events`) with the model that produced them, but no price.

## Decision

1. **Unit.** A compute unit (CU) is one US dollar at the provider's published standard-tier
   list price for that model and token class. It is a normaliser, not a bill.
2. **Per-event pricing.** Each usage event is priced at its own model, so a session that
   hands work to a cheaper subagent model is not priced at its dominant one. An event
   that names no model (Codex usage arrives on `token_usage` lines; the model is on
   `turn_context`) falls back to its session's dominant model. The in-session coach hook
   (agent-skills `agent-cost-coach.sh`) prices per message the same way, so the two agree.
3. **Read-time pricing.** Prices live in code (`neura.telemetry.agent_pricing.PRICES`),
   and the repository returns raw token sums per root and model. Nothing is stored, so a
   price correction needs no backfill.
4. **Counting usage once.** Claude Code repeats a reply's `usage` on every content-block
   line, and `output_tokens` grows across them. 53% of 27,310 multi-line replies in a
   sample showed this, while input and cache counts were always identical. Ingest
   (`dedupe_usage`, keyed by `gen_ai_response_id`, migration 032) keeps each record at its
   per-field maximum: later lines carry only their increase.
5. **Unpriced is explicit.** A model with no price row adds to `unpriced_tokens`. It never
   adds zero CU. A person whose tokens are more than half unpriced is graded "unknown"
   rather than scored.
6. **Grok and Devin.** Grok uses the docs.x.ai list price (prompts under 200k tokens; no
   separate cache-write rate). Devin bills Agent Compute Units: `DEVIN_USD_PER_ACU` holds
   the contract rate and is unset until confirmed, so Devin is unpriced until then. Ingest
   does not capture Grok token usage or Devin ACUs yet, so both read as unpriced today.
7. **Grain and window.** Cost is summed per lineage root (`COALESCE(lineage_root_id,
   id)`). A family is in a window when its root session started in it, and then all of
   its sessions count. Digest hours use the same rule, so the two always cover the same
   sessions.

## Alternatives

- **Price at the session's dominant model.** This was the phase-1 behaviour, now
  replaced. It overstated sessions that hand most of their tokens to a cheaper subagent
  model, and disagreed with the per-message coach.
- **Store cost in a telemetry migration.** Rejected. It freezes prices at derivation time,
  and any correction would need a re-derive.
- **Use real invoice cost.** Rejected. Flat-rate seats make the per-session marginal cost
  close to zero and can't be attributed.

## Consequences

- Claude cache writes are priced at the 1-hour rate (2x input). Claude Code writes every
  cache entry with that lifetime, so the 5-minute rate (1.25x) would undercount.
- Cost is only as good as the token columns. Rows ingested before migration 032 need
  `scripts/rederive_token_usage.py` (project 035 spec, *Token ingest fix and re-derive
  plan*).
- Reading cost from the event hypertable is heavier than reading session rollups. Volumes
  are bounded by the 30-day window and the `(session_id, occurred_at)` index. Revisit if
  the route slows.
