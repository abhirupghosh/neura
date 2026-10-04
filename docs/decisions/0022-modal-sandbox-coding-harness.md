---
doc_id: decisions.0022-modal-sandbox-coding-harness
title: '0022 — Background coding harness: Modal data plane + orchestrator-as-control-plane'
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-28'
last_updated: '2026-05-28'
last_reviewed_at: '2026-05-28'
review_due_at: '2027-05-28'
review_cadence: 365d
human_summary: 'Background coding agent design: an arq job runs Codex CLI (ChatGPT-subscription auth)
  inside a Modal sandbox, which claims its ticket through the existing agent-orchestrator MCP as a client,
  opens a PR, and hands review to a human.'
machine_summary: 'ADR-0022 (NEURA-636). Coding harness under src/neura/sandbox/: trigger (Linear, Slack,
  cron via Project 014 automations) -> arq job -> Modal sandbox running codex exec --json; orchestrator
  MCP stays unchanged and is used as a client; gated by CODING_HARNESS_ENABLED; Cloudflare/D1 from Open-Inspect
  deliberately not adopted.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- coding-harness
- sandbox
- agent-orchestration
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0021-agent-workbench-mcp-consolidation
  - projects.015-background-coding-harness
disclosure_group: overview
source_paths:
  md: docs/decisions/0022-modal-sandbox-coding-harness.md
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
- date: '2026-05-28'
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
date: '2026-05-28'
deciders: Abhirup Ghosh
consulted: []
informed: Neura engineering
linear: NEURA-636
---

# 0022 — Background coding harness: Modal data plane + orchestrator-as-control-plane

## Context and problem statement

Neura needs a **background coding agent** — something that clones a repo,
edits code, runs tests, and opens a PR detached from any request
lifecycle, triggered from Linear / Slack / the frontend or a cron.
Today Neura's only "agents" are the **in-process OpenRouter chat agent**
(`src/neura/agents/`); nothing in production executes code in an isolated
environment. Ticket ownership *is* tracked — the `agent-orchestrator`
MCP (migration 037, [ADR-0017](0017-ticket-claim-ownership.md)) owns
claim / heartbeat / progress / learnings — but the actual coding has been
done by ad-hoc local Claude Code sessions.

[ColeMurray/background-agents](https://github.com/ColeMurray/background-agents)
(Open-Inspect, a Ramp-Inspect-style system) solves exactly this, but its
control plane is **Cloudflare Workers + Durable Objects + D1**, with the
inbound integrations as **separate Cloudflare-Worker bots**. Adopting it
wholesale would fork our stack and duplicate infrastructure Neura already
owns (FastAPI, Postgres, arq/Redis, webhook adapters, the orchestrator,
the Project 014 Automations primitive).

The decision: **what do we adopt, and where does the control plane live?**

## Decision drivers

- Keep the existing `agent-orchestrator` MCP (and its in-flight
  consolidation into `/mcp/agent-workbench`, [ADR-0021](0021-agent-workbench-mcp-consolidation.md) / NEURA-619) **unchanged** — the harness must not require orchestrator changes.
- Reuse Neura's webhook ingest, flows, arq/Redis queue, and the Project
  014 scheduler rather than re-porting equivalents.
- Code on a **ChatGPT subscription** (Codex) rather than per-token API
  keys — explicit cost driver, must-have for v1.
- Single-tenant trust model (all Neura repos, one GitHub App) — matches
  Open-Inspect's design assumption.

## Decision

1. **Data plane = Modal.** Background sessions run in **Modal** sandboxes
   (snapshot + warm-pool support, Python-native, least porting since
   Open-Inspect's `sandbox-runtime` already targets it). The
   `sandbox-runtime` (supervisor + bridge + tools) is ported to
   `src/neura/sandbox/runtime/`; the bridge streams events to **Neura**,
   not Cloudflare.

2. **Control plane = Neura, not Cloudflare.** Session state lives in
   **Postgres** (`code_session` + `code_session_event` tables); dispatch
   is an **arq job** (`process_coding_session`) enqueued by a new
   `flows/coding_session.py`. We do **not** introduce Durable Objects /
   D1 / KV.

3. **The sandbox is a new MCP client of the existing orchestrator.** It
   calls `claim_ticket → heartbeat → record_progress → release` over the
   canonical MCP surface (today `agent-orchestrator`; `agent-workbench`
   once NEURA-619 lands). **Zero orchestrator code changes.**

4. **Runtime = Codex CLI by default**, with **OpenCode** and
   **[Pi](https://github.com/earendil-works/pi)** also baked into the
   image and selectable via an `AgentRuntimeProvider` abstraction (ported
   from Open-Inspect's `SandboxProvider`/provider-factory pattern). Neura's
   in-process flows also gain Codex as a selectable provider.

5. **Codex auth = ChatGPT-account OAuth, brokered from Neura.** We use
   Codex CLI's native `codex login` + app-server. We reuse Open-Inspect's
   **token-refresh *pattern*** — a control-plane endpoint that holds the
   OAuth tokens (encrypted in Postgres / Infisical) and brokers
   short-lived access to the sandbox — but point it at Codex CLI's auth
   rather than porting the OpenCode `codex-auth-plugin`.

6. **Triggers reuse Neura's ingest; crons reuse Project 014.** Inbound
   Linear / Slack events flow through existing webhook adapters + flows.
   Scheduled coding tasks are a new **AutomationKind on the Project 014
   primitive** (Railway-cron tick → Redis worker), not a re-port of
   Open-Inspect's Scheduler DO.

7. **Autonomy stops at "In Review."** The agent may auto-create and work
   tickets, but always halts at In Review for a human merge. The
   orchestrator already auto-releases the claim on terminal Linear state.

8. **Codex credentials are per-user (Codex is multi-tenant; the GitHub App
   stays shared).** Each session carries an `actor_user_id`; it runs on
   that employee's own ChatGPT/Codex subscription, dissolving the
   single-account quota wall P0 hit. Employees register via the
   **`neura codex connect`** CLI (reads local `~/.codex/auth.json`); tokens
   are stored in `user_codex_auth`, encrypted at rest with an AES-256-GCM
   key held in Infisical (ciphertext in Postgres — not one Infisical secret
   per user), never logged, decryption scoped to dispatch, with consent +
   one-call revoke and audited access. The **git/SCM** side remains the
   single shared GitHub App ([ADR-0016](0016-github-app-auth-model.md)) —
   so the trust boundary is: shared repo access, per-user model spend +
   PR attribution. The sandbox supervisor also bootstraps
   `abhirupghosh/agent-skills` so every runtime sees org skills/conventions.

## Consequences

**Positive**

- No stack fork; one deploy target (Railway) + one sandbox vendor (Modal).
- Orchestrator, webhooks, flows, queue, and the 014 scheduler are reused
  as-is. The net-new surface is the sandbox + runtime + Codex auth broker.
- Coding runs on the ChatGPT subscription from day 1.
- The harness can eventually build *itself* phase-by-phase through its own
  loop.

**Negative / risks**

- New vendor relationship + cost surface (Modal). Mitigation: P0 spike
  proves it on a throwaway task before committing plumbing.
- Codex CLI headless ChatGPT-account auth in an ephemeral sandbox is
  unproven for us — the chief unknown. Mitigation: that *is* P0.
- Full WebSocket live-view (chosen for v1) is a non-trivial
  frontend/transport build. Mitigation: isolated to P4, after the loop
  works progress-only.
- Single-tenant trust model: the shared GitHub App can reach every repo it
  is installed on. Mitigation: scope the App install to intended repos;
  PRs are user-attributed via the prompting user's token.

## Alternatives considered

- **Run Open-Inspect's Cloudflare control plane alongside Neura.**
  Rejected: forks the stack, duplicates the orchestrator/webhooks/queue,
  two deploy models.
- **Railway/self-hosted Docker sandboxes instead of Modal.** Rejected for
  v1: no native FS-snapshot/warm-pool; more lifecycle code to own. Kept
  open via the `SandboxProvider` abstraction.
- **OpenCode as the default runtime (gets Codex-OAuth plugin for free).**
  Rejected as default: Codex CLI now supports native ChatGPT login, and
  Codex is the chosen default; OpenCode remains an installed, selectable
  provider.
- **Keep coding in-process (no sandbox).** Rejected: no isolation, no full
  dev environment, can't run untrusted long jobs safely.
