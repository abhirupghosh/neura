---
doc_id: docs.architecture.coding-harness
title: Coding Harness
section: architecture
type: reference
doc_kind: reference
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-29'
last_updated: '2026-05-29'
last_reviewed_at: '2026-05-29'
review_due_at: '2026-06-28'
review_cadence: 30d
human_summary: Background coding harness architecture — a trigger (Linear assign, Slack, cron) dispatches an arq job that runs a coding agent (Codex CLI by default, authed by a ChatGPT-account OAuth) in a Modal sandbox; the sandbox claims its Linear ticket through the existing agent-orchestrator MCP as a client, opens a PR, and moves the ticket to In Review for a human merge. Cloudflare/D1 deliberately not adopted — Neura's FastAPI + Postgres + arq/Redis are the control plane. Whole path is default-off behind CODING_HARNESS_ENABLED.
machine_summary: "Components: flows/coding_session.CodingSessionFlow (matches linear issue assigned/labelled, default-off) -> queue/jobs/coding_session.process_coding_session (arq) -> sandbox/providers/modal.ModalSandboxProvider (modal imported lazily; runs codex exec --json) + sandbox/orchestrator_client.OrchestratorClient (httpx MCP client to /mcp/agent-orchestrator; tool names isolated for the NEURA-619 rename). State in code_sessions + code_session_events (dataclass row-mirrors + raw-SQL CodeSessionRepository, migration 050). Lifecycle: pending -> dispatched(claim_token) -> running(record_progress) -> in_review(pr_url)+release, or failed. Orchestrator never modified (sandbox is a client). Codex auth model: ~/.codex/auth.json auth_mode=chatgpt tokens.{access_token,refresh_token,account_id}; per-user store is P2 via neura codex connect. Governed by ADR 0022."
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
  md: docs/architecture/coding-harness.md
  html: docs/architecture/coding-harness.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - .docs-pairs.yaml
  - neura docs new
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
changelog:
- date: '2026-05-29'
  author: neura-docs-cli
  change_type: created
  summary: Created paired Markdown and HTML documentation scaffold.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-29'
  author: plan-build-session
  change_type: updated
  summary: Filled the body — components, data flow, lifecycle, failure modes — for the P1 background coding harness (NEURA-636).
  content_changed: true
  reviewers: []
  related_pr: null
order: 999
summary: Background coding harness — Modal sandboxes running Codex CLI (ChatGPT-account auth), dispatched off Neura's webhook ingest, claiming tickets via the unchanged orchestrator MCP, opening PRs that stop at In Review.
---

# Coding Harness

A background coding agent hosted in Neura (NEURA-636). A **trigger** — a Linear issue
assigned to / labelled for the agent, a Slack mention, or a cron — dispatches an
**arq job** that runs a coding agent inside a **Modal sandbox**. The sandbox
**claims its Linear ticket through the existing `agent-orchestrator` MCP as a
client** (the orchestrator itself is never modified), writes code, opens a PR, and
moves the ticket to **In Review** — a human merges and closes. Patterns are adopted
from [ColeMurray/background-agents](https://github.com/ColeMurray/background-agents)
(Open-Inspect); Cloudflare/D1 were deliberately **not** brought in — Neura's
FastAPI + Postgres + arq/Redis play the control-plane role. The entire path is
**off by default** behind `settings.CODING_HARNESS_ENABLED`.

Governed by [ADR 0022](../decisions/0022-modal-sandbox-coding-harness.md); planned in
[project 015](../projects/015-background-coding-harness/spec.md).

## Components

| Component | Responsibility | Source |
|---|---|---|
| `CodingSessionFlow` | `FlowDefinition` that matches a Linear `issue` event assigned to `CODING_AGENT_LINEAR_USER_ID` or carrying `CODING_AGENT_TRIGGER_LABEL`; creates a pending session and enqueues the job | `src/neura/flows/coding_session.py` |
| `process_coding_session` | arq job driving one session through its lifecycle behind the provider + client seams | `src/neura/queue/jobs/coding_session.py` |
| `SandboxProvider` / `SandboxConfig` / `SandboxRunResult` | Provider contract; `run_session` returns events that mirror `codex exec --json` | `src/neura/sandbox/providers/base.py` |
| `ModalSandboxProvider` | Runs the validated P0 recipe (Node 22 + pinned `@openai/codex`, inject ChatGPT `auth.json`, `codex exec --json`). **Imports `modal` lazily** so the module loads without creds and stays test-mockable | `src/neura/sandbox/providers/modal.py` |
| `OrchestratorClient` | Async httpx MCP client to `/mcp/agent-orchestrator` (`claim_ticket`/`heartbeat`/`record_progress`→`post_progress`/`release`). Canonical tool names isolated in module constants so the [NEURA-619](https://linear.app/platform/issue/NEURA-619) `/mcp/agent-workbench` rename is a one-line change | `src/neura/sandbox/orchestrator_client.py` |
| `code_sessions` / `code_session_events` | Session state + append-only event log. Dataclass row-mirrors + raw-SQL `CodeSessionRepository` (the automations pattern — **not** SQLAlchemy ORM); enums are `TEXT`+`CHECK` | `src/neura/db/models/code_session.py`, `src/neura/db/repositories/code_session_repo.py`, migration `050_code_session.py` |

## Data flow

```
trigger (Linear assign | Slack | cron)
   → webhook adapter / scheduler  (existing ingest, HMAC-verified)
   → EventRouter.route → CodingSessionFlow.matches/execute   (default-off)
   → arq: process_coding_session
        → OrchestratorClient.claim_ticket          (claim via existing MCP)
        → ModalSandboxProvider.run_session          (codex exec --json in the sandbox)
        → OrchestratorClient.record_progress        (mirrors to Linear/Slack)
        → open PR → set status=in_review → release
   → human merges PR & closes the Linear issue
```

## Lifecycle (`code_sessions.status`)

`pending` → `dispatched` (claim_token stored) → `running` (started_at, first progress)
→ `in_review` (branch + pr_url, claim released with reason `in_review`) — or `failed`
(error captured, claim released with reason `failed`). The orchestrator's reaper also
auto-releases a claim on heartbeat timeout or terminal Linear state, so a crashed
session never wedges a ticket.

## Failure modes

- **Codex usage limit / auth** — `codex exec` returns a usage-limit error when the
  ChatGPT account is throttled (observed in the P0 spike). Per-user auth (P2,
  `neura codex connect`) spreads load across employees' own subscriptions.
- **Sandbox infra error** — `ModalSandboxProvider` returns `SandboxRunResult(ok=False, …)`
  rather than raising; the job sets `status=failed` and records progress.
- **Orchestrator unreachable** — `OrchestratorClient` raises `OrchestratorClientError`;
  progress/release calls are best-effort and swallow exceptions so a mirror failure
  never aborts the coding work.
- **Claim conflict** — another agent already owns the ticket; `claim_ticket` raises with
  `code="claim:conflict"` and the job backs off.

## Status (2026-05-29)

P0 spike proved Codex + ChatGPT-account auth headless in Modal
([findings](../projects/015-background-coding-harness/p0-spike-findings.md)). P1
plumbing (this doc's components) is built, tested, and default-off. Activation wiring
(routing Linear webhook events into the flow system) and the live, quota-gated
end-to-end run are the remaining P1 steps; OpenCode/Pi runtimes and per-user Codex
credentials land in P2.

## References

- ADR: [0022 — Modal data plane + orchestrator-as-control-plane](../decisions/0022-modal-sandbox-coding-harness.md)
- Project: [015 — Background Coding Harness](../projects/015-background-coding-harness/spec.md)
- Related architecture: [agent-orchestration.md](agent-orchestration.md), [flow-runner.md](flow-runner.md), [agent-backends.md](agent-backends.md), [webhook-fanout.md](webhook-fanout.md)

## Changelog

| Date | Author | Kind | Summary | Content changed | Reviewers |
|---|---|---|---|---|---|
| 2026-05-29 | neura-docs-cli | created | Created paired Markdown and HTML documentation scaffold. | true |  |
| 2026-05-29 | plan-build-session | updated | Filled the body — components, data flow, lifecycle, failure modes — for the P1 background coding harness (NEURA-636). | true |  |
