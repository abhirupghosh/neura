---
doc_id: projects.017-react-score-and-page-efficiency.orchestration-plan
title: "017 - Orchestration Plan"
section: projects
type: plan
doc_kind: project_plan
status: implementing
sync_mode: manual
owners:
- team: platform
created_at: '2026-06-02'
last_updated: '2026-06-02'
last_reviewed_at: '2026-06-02'
review_due_at: '2026-07-02'
review_cadence: 30d
human_summary: "Runnable orchestration plan for Project 017, covering subagent lanes for code-agent telemetry completeness, React score cleanup, top tool-class rendering, backend filtering, payload measurement, and Railway private-network validation."
machine_summary: "Project 017 orchestration plan. Current baseline: React Doctor 88/100 with 73 diagnostics. Run with specialist subagents across telemetry ingestion completeness, industry practice research, React cleanup buckets, frontend tool-class readability, backend summary/filter/cursor contracts, payload measurement, Railway private networking, and verification/docs. Production Railway mutation is gated by explicit authorization and authenticated public/private measurement evidence."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- frontend
- backend
- telemetry
- railway
- docs-governance
related_docs:
  implements:
  - projects.017-react-score-and-page-efficiency
  depends_on:
  - runbooks.railway-private-networking
  - api.linear
  - api.github-prs
  - api.agent-orchestrator
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.011-prd-orchestration
  - architecture.agent-orchestration
disclosure_group: overview
source_paths:
  md: docs/projects/017-react-score-and-page-efficiency/orchestration-plan.md
  html: docs/projects/017-react-score-and-page-efficiency/orchestration-plan.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - Project 017 implementation state on 2026-06-02
  - subagent bucket requests for telemetry, React score, payload efficiency, and Railway routing
  review_required_fields:
  - owners
  - exit_criteria_targets
changelog:
- date: '2026-06-02'
  author: codex
  change_type: created
  summary: Added the Project 017 runnable orchestration plan and goal statement.
  content_changed: true
  reviewers: []
  related_pr: null
---

# 017 - Orchestration Plan

> Companion HTML: [orchestration-plan.html](orchestration-plan.html)
>
> Run this plan from the Project 017 worktree, not the main checkout.

## Goal statement

Complete Project 017 by coordinating specialist subagents to improve code-agent telemetry completeness, preserve or raise the React Doctor baseline from 88/100, make top tool classes easier to inspect, prove smaller backend-backed payloads on telemetry/GitHub/Linear/project pages, and validate Railway private networking with authenticated public/private measurements before any production routing change.

## Operating context

| Item | Current state |
|---|---|
| Worktree | `.worktrees/llm-code-insights` |
| Branch | `feat/llm-powered-code-insights` |
| React Doctor baseline | `88/100`, `73` diagnostics, no errors |
| Payload work | Summary projections, filters, cursors, metric headers, and fixture harnesses are partially implemented |
| Railway work | Private-network runbook and measurement harness exist; production mutation is not authorized |
| Documentation | Keep `spec.md`, `spec.html`, and this plan current when baselines or exit criteria change |

## Non-negotiables

- Work only from `.worktrees/llm-code-insights`.
- Do not mutate Railway or production environment variables without explicit authorization.
- Measure before and after any routing or payload claim.
- Before editing a function, class, or method, run GitNexus impact analysis for the target symbol. Warn before HIGH or CRITICAL edits.
- Prefer small, reversible slices. Each slice needs a focused verification command and a short evidence note.
- Preserve user or concurrent-agent changes. Inspect dirty files before touching them.

## Subagent lanes

| Lane | Brief | Primary outputs | Stop condition |
|---|---|---|---|
| Telemetry ingestion auditor | Trace code-agent telemetry ingestion from webhook/event receipt through derivation, persistence, session grouping, and frontend reads. Look for dropped session IDs, overly narrow event types, missing tool normalization, and pagination gaps. | Missing-session hypotheses ranked by evidence, files/functions to inspect, proposed tests, risk notes. | Stop before schema or ingestion edits until impact analysis is run. |
| Industry practices researcher | Compare common LLM/code-agent observability patterns: session identity, span/event hierarchy, tool-call taxonomy, dedupe, idempotency, late event handling, and payload sampling. | Practice checklist mapped to local gaps and local non-goals. | No external recommendation lands without mapping to existing repo constraints. |
| React score bucket scouts | Split remaining diagnostics into accessibility, state/control flow, keys/lists, image/media, hoisting, Tailwind redundancy, and dead exports. Identify low-risk next shots. | Ranked queue with expected score impact, blast radius, tests, and skip list for CRITICAL surfaces. | Skip CRITICAL or high-blast-radius refactors unless the orchestrator explicitly promotes them. |
| Tool-class UX scout | Inspect top 10 tool-class rendering across transcript/detail/session pages. Propose chips, filters, grouping, labels, and dense scan-friendly presentation. | UI plan with route/component targets, data needed from backend, and test approach. | Do not add decorative UI or marketing copy. |
| Backend payload engineer | Add or tighten summary projections, filters, cursor/keyset pagination, and metric headers for telemetry, GitHub PRs/comments, Linear issues/boards, project tasks, and project sessions. | API/repository patch plan, query contract, and tests showing row limits and projection shape. | Stop if endpoint semantics would break existing consumers. Add compatibility path first. |
| Frontend payload engineer | Ensure pages request summary/filter/cursor forms by default and lazy-load full payload only on expansion/detail. | Fetch contract tests, UI state behavior, and before/after request shapes. | Stop if auth/session behavior or route proxy behavior changes outside Project 017 scope. |
| Railway measurement operator | Run read-only public baseline, private candidate, and comparison harnesses using capture-time readback validation. | Markdown/JSON artifacts with origin, route class, cookie/auth presence, metric headers, latency, byte counts, and rollback command. | Production `BACKEND_URL` mutation remains gated until authorization is given. |
| Verification and docs scribe | Keep the spec, HTML pair, plan, and evidence table current. Run docs check, lint, typecheck, focused tests, payload harnesses, and React Doctor after each slice. | Updated docs plus command results and residual risk list. | Stop if docs metadata or pair parity fails. |

## Execution waves

1. **Baseline refresh**
   - Run React Doctor and capture the score, diagnostic count, and top buckets.
   - Run deterministic payload fixture measurements for telemetry and non-telemetry routes.
   - Record current Railway/public measurement readiness without mutating production.

2. **Discovery fan-out**
   - Spawn telemetry ingestion, industry practice, React bucket, tool-class UX, backend payload, and frontend payload subagents in parallel.
   - Require each subagent to return: findings, files, symbol names, impact concerns, proposed tests, and a one-sentence recommended first patch.

3. **Orchestrator triage**
   - Sort findings by confidence, user value, score/payload impact, and blast radius.
   - Promote only slices with clear verification and no unbounded production risk.
   - Mark CRITICAL GitNexus targets as deferred unless user explicitly approves the risk.

4. **Implementation shots**
   - Land one small slice at a time.
   - For React cleanup, prefer low-risk diagnostics such as unused exports, stable keys, native semantics, redundant Tailwind axes, hoisted constants, and component/helper splits.
   - For payload efficiency, prefer backend filtering and summary projection first, then frontend fetch narrowing, then lazy expansion.
   - For tool-class rendering, make the first viewport scannable: top classes, counts, labels, filter chips, and compact rows.

5. **Measurement and proof**
   - Re-run focused tests for touched files.
   - Re-run React Doctor after React slices.
   - Re-run payload fixtures after backend/frontend payload slices.
   - For Railway, produce public/private comparison artifacts before proposing a cutover.

6. **Docs and handoff**
   - Update Project 017 spec frontmatter and body only when baselines, scope, or evidence changes.
   - Update this orchestration plan if the lane structure changes.
   - End with remaining blockers, exact commands run, and the next safest slice.

## Acceptance gates

| Gate | Required evidence |
|---|---|
| React quality | React Doctor is at least `88/100`, with no errors; stretch target is `90/100` if low-risk diagnostics remain. |
| Telemetry completeness | Tests or query evidence show code-agent sessions are not dropped by event type, session ID shape, pagination, or tool-class derivation. |
| Top tool classes | Frontend exposes readable top tool-class counts and filtering on the relevant telemetry/session surfaces. |
| Payload efficiency | Summary/filter/cursor routes show lower bytes or bounded row counts in fixture and, when authorized, authenticated production measurements. |
| Railway latency | Public/private measurements include the route class, backend URL source, auth/cookie presence, latency distribution, byte counts, and rollback path. |
| Safety | No production mutation occurred without authorization; HIGH/CRITICAL GitNexus impacts were reported before edits. |
| Docs | `uv run neura docs check --format json` passes after doc changes. |

## Subagent report format

Each subagent should report in this shape:

```markdown
## Finding Summary

| Rank | Finding | Evidence | Suggested slice | Risk |
|---|---|---|---|---|
| 1 | ... | file/path plus line or command | ... | LOW/MEDIUM/HIGH/CRITICAL |

## Verification

- Focused tests:
- Lint/typecheck:
- Measurement:

## Recommendation

One sentence naming the safest next orchestrator action.
```

## Railway decision rule

Using Railway private networking is a plausible server-to-server latency improvement because the Next.js frontend proxy can call the backend over Railway's internal network instead of the public backend URL. Treat that as a hypothesis until the measurement operator produces authenticated public/private artifacts. Browser-facing URLs, OAuth callbacks, and user-visible API origins must remain public unless a separate plan says otherwise.

## Pause conditions

- Authenticated measurement inputs are missing for production payload or Railway comparisons.
- GitNexus reports HIGH or CRITICAL impact and the edit is not a semantic-only or tightly tested change.
- A subagent identifies likely data loss in telemetry ingestion that needs migration or backfill design.
- A payload change requires changing an API contract without compatibility support.
- Docs metadata or Markdown/HTML parity fails.

## Next recommended run

Start with discovery fan-out, then implement one low-risk React cleanup slice and one payload measurement proof before any Railway mutation request.
