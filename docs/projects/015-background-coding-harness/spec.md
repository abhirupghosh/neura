---
doc_id: projects.015-background-coding-harness
title: "015 — Background Coding Harness"
section: projects
type: spec
doc_kind: project_spec
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-28'
last_updated: '2026-05-28'
last_reviewed_at: '2026-05-28'
review_due_at: '2026-06-27'
review_cadence: 30d
human_summary: "Background coding harness for Neura, hosted in neura, adopting patterns from ColeMurray/background-agents (Open-Inspect). Background coding sessions run in Modal sandboxes; the in-sandbox runtime is Codex CLI by default (OpenCode + Pi also imaged, provider-selectable) authenticated with a ChatGPT account via OAuth brokered from Neura. The sandbox is a NEW MCP client of the unchanged agent-orchestrator MCP (claim/heartbeat/progress/release). Dispatch is an arq job (process_coding_session) enqueued by a new flows/coding_session.py off Neura's existing webhook ingest. Cron coding tasks ride the Project 014 Automations primitive (Railway-cron tick -> Redis worker), not a re-port of Open-Inspect's scheduler. Autonomy stops at In Review: the agent auto-creates and works tickets but a human merges and closes. v1 triggers are Linear assign/@mention, Slack @mention/DM, and cron; v1 reporting reuses orchestrator progress comments, with full WebSocket live-view deferred to P4. Phased P0 spike (Codex+ChatGPT headless in Modal) -> P1 vertical slice -> P2 runtime matrix -> P3 triggers/scheduler -> P4 live WS view -> P5 autonomy/fan-out."
machine_summary: "New subsystem src/neura/sandbox/: providers/modal.py (SandboxProvider impl, ported pattern from Open-Inspect control-plane/src/sandbox/provider.ts), runtime/ (ported sandbox-runtime: supervisor entrypoint + bridge streaming to Neura over WS + tools), auth token-refresh broker for Codex ChatGPT-account OAuth (encrypted tokens in Postgres/Infisical, pattern from openai-token-refresh-service.ts). Dispatch: flows/coding_session.py (FlowDefinition matching Linear assign + Slack mention) enqueues arq job process_coding_session in src/neura/queue/. State: code_session + code_session_event Postgres tables + Alembic migration. The sandbox claims tickets via the canonical orchestrator MCP (agent-orchestrator today; /mcp/agent-workbench per ADR-0021/NEURA-619) -> zero orchestrator changes. Runtime default Codex CLI; OpenCode + earendil-works/pi imaged; AgentRuntimeProvider abstraction selects per task. Codex auth via native codex login + app-server brokered by Neura. Cron coding tasks = new AutomationKind on Project 014 primitive (Railway cron -> POST /automations/tick -> Redis worker). Autonomy gate: agent works to In Review (Linear state), human merges+closes; orchestrator auto-releases claim on terminal state via on_workflow_state_transition. v1 triggers Linear+Slack+cron; Sentry+generic webhook deferred. P4 ports Open-Inspect WS hub to FastAPI WS endpoint + frontend session view."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- agents
- orchestrator
- sandbox
- automations
- frontend
- ops
related_docs:
  implements: []
  depends_on:
  - decisions.0022-modal-sandbox-coding-harness
  - decisions.0017-ticket-claim-ownership
  governed_by:
  - decisions.0016-github-app-auth-model
  - decisions.0014-infisical-secrets-management
  - decisions.0021-agent-workbench-mcp-consolidation
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.014-automations
  - projects.006-orchestrator
  - projects.011-prd-orchestration
  - projects.013-mcp-ticket-orchestration
disclosure_group: overview
source_paths:
  md: docs/projects/015-background-coding-harness/spec.md
  html: docs/projects/015-background-coding-harness/spec.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-28'
  author: plan-skill
  change_type: created
  summary: Authored via /plan after a locked design conversation with @abhirup studying ColeMurray/background-agents against Neura's surface. Four architecture forks resolved inline.
  content_changed: true
  reviewers: []
  related_pr: null
order: 15
summary: Background coding harness — Modal sandboxes running Codex CLI (ChatGPT-account OAuth), dispatched as arq jobs off Neura's existing ingest, claiming tickets via the unchanged orchestrator MCP, opening PRs that stop at In Review. Cron rides the 014 Automations primitive.
---

# 015 — Background Coding Harness

> **Companion HTML:** [spec.html](spec.html)
> **Governing ADR:** [0022 — Modal data plane + orchestrator-as-control-plane](../../decisions/0022-modal-sandbox-coding-harness.md)
> **Linear epic:** [NEURA-636](https://linear.app/platform/issue/NEURA-636) — phase tickets [NEURA-637](https://linear.app/platform/issue/NEURA-637) (P0), [NEURA-638](https://linear.app/platform/issue/NEURA-638) (P1), [NEURA-639](https://linear.app/platform/issue/NEURA-639) (P2), [NEURA-640](https://linear.app/platform/issue/NEURA-640) (P3), [NEURA-641](https://linear.app/platform/issue/NEURA-641) (P4), [NEURA-642](https://linear.app/platform/issue/NEURA-642) (P5)
> **Source of patterns:** [ColeMurray/background-agents](https://github.com/ColeMurray/background-agents) (Open-Inspect)

## Problem

Neura can *track* coding work but cannot *do* it. The `agent-orchestrator`
MCP ([ADR-0017](../../decisions/0017-ticket-claim-ownership.md), migration
037) owns "who is working on which Linear ticket" — claim, heartbeat,
progress, learnings — and Neura ingests GitHub / Linear / Slack webhooks
and runs flows. But the only thing that actually *runs an agent* in
production is the **in-process OpenRouter chat agent** (`src/neura/agents/`),
which replies in a chat turn. Nothing clones a repo, edits code, runs the
test suite, and opens a PR in an isolated environment. That work has been
done by ad-hoc local Claude Code sessions on a developer's machine.

The result: the orchestrator's claim/progress lifecycle has no production
*worker* behind it, scheduled or triggered coding cannot happen
unattended, and there is no way to "tag Neura" from Linear/Slack/the
frontend and have code get written. Separately, coding today burns
per-token API spend when a ChatGPT subscription (Codex) is already paid
for.

[ColeMurray/background-agents](https://github.com/ColeMurray/background-agents)
(Open-Inspect) is a mature, Ramp-Inspect-style solution to exactly this —
background sandboxes, Codex-via-ChatGPT auth, a cron/trigger automation
engine, and Slack/GitHub/Linear ingress. But its control plane is
Cloudflare Workers + Durable Objects + D1 and its bots are separate
Workers; adopting it wholesale forks our stack and duplicates the
orchestrator, webhook ingest, queue, and the Project 014 scheduler that
Neura already owns.

## Goal

A background coding session can be triggered from **Linear (assign/@mention),
Slack (@mention/DM), or a cron**, runs in a **Modal sandbox** with **Codex
CLI authenticated by a ChatGPT account**, **claims its Linear ticket
through the unchanged orchestrator MCP**, writes code + tests, opens a
**user-attributed PR**, and moves the ticket to **In Review** — where a
human merges and closes. The orchestrator, webhook adapters, flows, arq
queue, and the Project 014 Automations primitive are **reused unchanged**;
the only net-new surface is the sandbox, its runtime, and the Codex auth
broker.

## Non-goals

- **No Cloudflare / Durable Objects / D1 / KV.** Neura's FastAPI +
  Postgres + arq/Redis are the control plane. ([ADR-0022](../../decisions/0022-modal-sandbox-coding-harness.md))
- **No changes to the orchestrator MCP.** The sandbox is a *client* of it.
  (When NEURA-619 / [ADR-0021](../../decisions/0021-agent-workbench-mcp-consolidation.md) lands the consolidated `/mcp/agent-workbench`, the harness targets that surface — still as a client.)
- **No separate Slack/GitHub/Linear bots.** Neura already ingests all
  three; we add a dispatch path, not new Worker services.
- **No re-port of Open-Inspect's Scheduler DO.** Cron coding tasks ride
  the **Project 014** Automations primitive.
- **No auto-merge / auto-close in v1.** Autonomy stops at **In Review**;
  the human merges. (Open-Inspect's Linear bot never creates or closes
  issues at all — auto-*create* is Neura-native, added in P5, still
  gated at In Review.)
- **No Sentry / generic-webhook triggers in v1.** Deferred; the
  trigger-condition engine arrives with cron in P3.
- **No multi-tenant *repo* isolation.** Git access is single-tenant — all
  Neura repos, one shared GitHub App ([ADR-0016](../../decisions/0016-github-app-auth-model.md)).
  *Codex model credentials, however, are per-user* (see §Per-user Codex
  credentials): shared repo access, per-user model spend + PR attribution.

## Locked design decisions (from /plan conversation)

| Decision | Choice | Where recorded |
|---|---|---|
| Sandbox substrate | **Modal** (snapshot + warm-pool) | [ADR-0022](../../decisions/0022-modal-sandbox-coding-harness.md) §1 |
| Control plane | **Neura** (Postgres + arq/Redis), not Cloudflare | [ADR-0022](../../decisions/0022-modal-sandbox-coding-harness.md) §2 |
| Orchestrator coupling | Sandbox is a **new MCP client**; zero orchestrator changes | [ADR-0022](../../decisions/0022-modal-sandbox-coding-harness.md) §3 |
| In-sandbox runtime | **Codex CLI default**; OpenCode + [Pi](https://github.com/earendil-works/pi) imaged, provider-selectable; Neura in-process flows also Codex-capable | [ADR-0022](../../decisions/0022-modal-sandbox-coding-harness.md) §4 |
| Codex auth | **ChatGPT-account OAuth**, native `codex login` + app-server, **brokered from Neura** (encrypted tokens in Postgres/Infisical) — must-have day 1 | [ADR-0022](../../decisions/0022-modal-sandbox-coding-harness.md) §5 |
| Cron / triggers | Reuse Neura ingest; cron = **AutomationKind on Project 014 primitive** | [ADR-0022](../../decisions/0022-modal-sandbox-coding-harness.md) §6, [Project 014](../014-automations/spec.md) |
| Autonomy | Auto-create + work tickets, **stop at In Review**; human merges & closes | [ADR-0022](../../decisions/0022-modal-sandbox-coding-harness.md) §7 |
| Live view | **Full WebSocket** streaming of sandbox events into the frontend (P4) | This spec §Scope |
| v1 triggers | Linear assign/@mention + Slack @mention/DM + cron | This spec §Scope |
| Repo scope | Shared GitHub App across Neura repos; **P1 on `neura`** | [ADR-0016](../../decisions/0016-github-app-auth-model.md) |
| Codex credentials | **Per-user**: each employee registers their own ChatGPT/Codex auth via the **`neura codex connect`** CLI (reads local `~/.codex/auth.json`, uploads via API). Sessions run on the **actor's** subscription + usage limit. Encrypted at rest (AES-256-GCM, Infisical-held key). Promoted into **P2**. | This spec §Per-user Codex credentials, [ADR-0022](../../decisions/0022-modal-sandbox-coding-harness.md) §8 |
| Sandbox bootstrap | Supervisor clones the **target repo** *and* `abhirupghosh/agent-skills`, runs its setup, and drops the actor's Codex auth into `CODEX_HOME` — so Codex / OpenCode / Pi / Claude all see org skills + conventions. **P2**. | This spec §Per-user Codex credentials |

## User value

- **Engineers / founders** can hand a Linear ticket or a Slack ask to the
  agent and get a reviewable PR back without spinning up a local session.
- **The org** gets unattended scheduled coding (dependency bumps, doc
  sweeps, chores) on a cron.
- **Cost**: coding runs on the existing ChatGPT subscription, not
  per-token API spend.
- **The harness can build itself** — once P1 lands, subsequent phases can
  be worked by the harness through its own loop.

## Architecture at a glance

```
TRIGGERS (v1)                NEURA control plane (existing, unchanged)         DATA PLANE (new)
Linear assign  ─┐            webhook adapter ─► EventRouter/FlowRegistry        Modal sandbox
Slack @mention ─┼─ ingest ─► CodingSessionFlow ─► arq: process_coding_session ─► supervisor → clone
cron (014) ─────┘                     │                                          → Codex CLI (ChatGPT OAuth)
                            agent-orchestrator MCP  ◄── claim/heartbeat ─────────  bridge (WS) ─► Neura
                            (UNCHANGED)                  /record_progress          → edit, test, PR
                            Postgres: code_session, code_session_event            → Linear → In Review
```

## Per-user Codex credentials & sandbox bootstrap (P2)

P0 surfaced that a single ChatGPT plan's Codex quota cannot sustain an always-on /
cron harness. Resolution: **every employee registers their own Codex auth, and each
session runs on the *actor's* subscription** — dissolving the shared-account quota
wall and giving natural fan-out. This is also how Open-Inspect models credentials
(per-user tokens, attributed work).

**Actor model.** Every `code_session` carries an `actor_user_id` — whoever triggered
it (Linear assignee/mentioner, Slack author, automation owner). Dispatch resolves
actor → their encrypted Codex auth → broker injects it into the sandbox. Commits/PRs
are attributed to the actor (their GitHub identity).

**Registration — `neura codex connect`.** A CLI subcommand reads the local
`~/.codex/auth.json` (produced by a one-time browser `codex login`), validates
`auth_mode == "chatgpt"`, and uploads the `tokens` block to Neura over the
authenticated API. `neura codex status` / `neura codex disconnect` for visibility +
revocation.

**Storage & security.** New `user_codex_auth(user_id, auth_json_encrypted,
account_id, last_refresh, updated_at, revoked_at)`. Tokens encrypted at rest with a
dedicated **AES-256-GCM** key held in Infisical (the *key* is the Infisical secret;
the ciphertext lives in Postgres — we do **not** store one Infisical secret per user).
Non-negotiables: never logged, redacted in transit, decryption scoped to the dispatch
path, explicit consent on connect + one-call revoke, access audited. Refresh-token
write-back uses Open-Inspect's concurrency guard so parallel sessions don't clobber a
rotated token.

**agent-skills bootstrap.** A headless sandbox has no Claude/Codex SessionStart hook,
so the supervisor's setup step explicitly clones `abhirupghosh/agent-skills` and runs
its setup alongside the target repo, then drops the actor's auth into `CODEX_HOME`.
Because `agent-skills` symlinks into both `~/.codex/AGENTS.md` and `~/.claude/`, one
bootstrap covers Codex / OpenCode / Pi / Claude uniformly. The target repo's own
`.claude/` / `CLAUDE.md` still wins.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Data | `code_session` (id, **actor_user_id**, trigger_source, linear_issue_id, repo, branch, runtime, status, sandbox_id, snapshot_id, claim_token, model_config, cost_usd, created/started/finished) + `code_session_event` (id, session_id, seq, type, payload jsonb, ts); `user_codex_auth` added in P2; Alembic migration | `src/neura/db/models/code_session.py`, `src/neura/db/repositories/code_session_repo.py`, `src/neura/db/migrations/versions/0NN_code_session.py` |
| Backend — provider abstraction | `SandboxProvider` ABC + `ModalSandboxProvider` (port of Open-Inspect `control-plane/src/sandbox/provider.ts` + `modal-provider.ts`); `AgentRuntimeProvider` (Codex / OpenCode / Pi) selectable per task | `src/neura/sandbox/providers/base.py`, `src/neura/sandbox/providers/modal.py`, `src/neura/sandbox/runtimes/` |
| Backend — sandbox runtime | Port of `packages/sandbox-runtime`: PID-1 supervisor (clone via brokered git creds → `setup.sh`/`start.sh` → launch runtime), `bridge` streaming events to Neura over WS, agent tools (git, progress, spawn-task) | `src/neura/sandbox/runtime/entrypoint.py`, `src/neura/sandbox/runtime/bridge.py`, `src/neura/sandbox/runtime/tools/` |
| Backend — Codex auth broker (P2: per-user) | Token-refresh endpoint + **per-user** `user_codex_auth` store (AES-256-GCM, Infisical-held key); resolves a session's `actor_user_id` → decrypted ChatGPT-account auth, brokers it to the sandbox, writes back rotated tokens (concurrency-guarded); pattern from `openai-token-refresh-service.ts` | `src/neura/sandbox/auth/codex_oauth.py`, `src/neura/db/models/user_codex_auth.py`, `src/neura/server/routes/sandbox_auth.py` |
| CLI — credential registration (P2) | `neura codex connect` (reads/validates local `~/.codex/auth.json`, uploads `tokens`), `neura codex status`, `neura codex disconnect` | `src/neura/cli.py` (subcommands), `src/neura/server/routes/codex_credentials.py` |
| Sandbox bootstrap (P2) | Supervisor step: clone target repo **and** `agent-skills` + run its setup; drop actor auth into `CODEX_HOME` so all runtimes see org skills | `src/neura/sandbox/runtime/entrypoint.py` (bootstrap step) |
| Backend — dispatch | `CodingSessionFlow` (FlowDefinition: matches Linear `Issue` assign/@mention and Slack `app_mention`/DM with a coding intent) → `enqueue process_coding_session`; arq job boots the sandbox, persists `code_session`, supervises lifecycle | `src/neura/flows/coding_session.py`, `src/neura/queue/jobs/coding_session.py` |
| Backend — orchestrator client | The job/sandbox calls the canonical MCP (`claim_ticket → heartbeat → record_progress → release`) as a client; **no orchestrator code changes** | (consumes `src/neura/agent_orchestrator/` / `/mcp/agent-workbench`) |
| Backend — cron (P3) | A coding-session `AutomationKind` on the Project 014 primitive; trigger-condition concepts (auto-pause after N failures, dedup via trigger_key, run history) where 014 doesn't already cover them | `src/neura/automations/kinds/coding_session.py` |
| Backend — live WS (P4) | FastAPI WebSocket hub: sandbox `bridge` → Neura → fan-out to connected clients (port of Open-Inspect WS hub) | `src/neura/server/routes/code_session_ws.py` |
| Frontend (P4) | Coding-session view streaming sandbox lifecycle + tool-call events live (reuse existing SSE/streaming components where possible) | `frontend/src/app/.../code-sessions/`, `frontend/src/components/code-session/` |
| Ops | Modal app + image (Node 22, Python 3.12, Bun, git, gh, agent-browser, **Codex CLI + OpenCode + Pi**); Modal + Codex OAuth secrets in Infisical; Modal deploy in CI/runbook | `modal/` (or `packages/`-equivalent), `docs/runbooks/`, CI workflow |
| Docs | This spec, ADR-0022, architecture doc, encyclopedia terms, module CLAUDE.md, root CLAUDE.md MCP/agent surface update | see §Documentation impact |

## Phased delivery

| Phase | Linear | Outcome |
|---|---|---|
| **P0 Spike** | [NEURA-637](https://linear.app/platform/issue/NEURA-637) | Codex CLI + ChatGPT-account login runs headless in a Modal sandbox: clone → edit → push. Documents token persistence/refresh seam. De-risks the chief unknown. |
| **P1 Vertical slice** | [NEURA-638](https://linear.app/platform/issue/NEURA-638) | Linear assign → arq dispatch → Modal sandbox → Codex codes → claims ticket via orchestrator MCP → opens PR → Linear In Review. One repo, progress-only. **Zero orchestrator changes.** |
| **P2 Runtime matrix + per-user credentials** | [NEURA-639](https://linear.app/platform/issue/NEURA-639) | OpenCode + Pi imaged; `AgentRuntimeProvider` selectable; Neura in-process flows Codex-capable. **Plus:** per-user encrypted Codex store + `neura codex connect` CLI + actor→token resolution + agent-skills sandbox bootstrap (solves the P0 quota wall — each session runs on the actor's plan). |
| **P3 Triggers + scheduler** | [NEURA-640](https://linear.app/platform/issue/NEURA-640) | Slack @mention/DM dispatch; cron coding tasks on the 014 primitive with auto-pause + run history. |
| **P4 Live WS view** | [NEURA-641](https://linear.app/platform/issue/NEURA-641) | Port the WS hub; frontend session view streams sandbox events in real time. |
| **P5 Autonomy + fan-out** | [NEURA-642](https://linear.app/platform/issue/NEURA-642) | Auto-create tickets from triggers; multi-repo via shared GitHub App; snapshots/warm-pools; sub-task spawning. |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Async-first | Dispatch is an arq job; the sandbox bridge and orchestrator calls are async; nothing blocks a request. |
| Tenant isolation | Single-tenant by design (all Neura repos, one GitHub App); each session runs in its own ephemeral Modal sandbox with session-scoped tokens; PRs attributed to the prompting user's token. |
| Observability | Every session is a `code_session` row with an append-only `code_session_event` log; progress mirrors to Linear/Slack via the orchestrator; Langfuse tracing reused from Project 005/009 where the runtime supports it. |
| Reversibility | Agent stops at In Review — a human gates every merge. No auto-close in v1. Sessions are disposable; orchestrator claims auto-release on terminal Linear state or heartbeat timeout (reaper). |
| Secrets hygiene | Codex OAuth + Modal creds live in Infisical / encrypted Postgres, never `.env`, never baked into the image. ([ADR-0014](../../decisions/0014-infisical-secrets-management.md)) |

## Tests / verification

| Gate | How |
|---|---|
| Unit | `uv run pytest tests/test_sandbox_*` — provider lifecycle (mock Modal), `CodingSessionFlow.matches`/dispatch, code_session repo, Codex OAuth token-refresh broker (token rotation + concurrency), runtime selection. |
| Integration | `respx`-mocked Modal + orchestrator MCP: full `process_coding_session` job from enqueue → claim → progress → PR → In-Review transition, asserting **no orchestrator schema writes outside the MCP contract**. |
| E2E (P0/P1) | Real Modal sandbox on a throwaway branch of `neura`: Codex (ChatGPT OAuth) performs a scripted edit and opens a PR; assert PR exists, Linear moved to In Review, progress comments posted. |
| Manual gate | P0 spike report (auth/refresh cadence, cost signal) reviewed before P1 plumbing begins. |

## Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Codex CLI headless ChatGPT-account auth doesn't work cleanly in an ephemeral sandbox | Medium | High (blocks the must-have) | P0 spike is exactly this, before any plumbing; OpenCode codex-auth-plugin path is a documented fallback. |
| ChatGPT-account OAuth ToS / rate limits for automated/background use | Medium | High | Validate in P0; keep API-key fallback per provider; surface usage in cost tracking. |
| Modal cost / cold-start latency | Medium | Medium | Snapshots + warm-pools (P5); per-session `cost_usd`; dollar caps via orchestrator/automation grants. |
| Orchestrator consolidation (NEURA-619) lands mid-build and renames tools | Medium | Medium | Depend on the *contract* (claim/heartbeat/progress), not internals; wrap MCP calls behind one client module. |
| Scope creep into orchestrator changes | Medium | High | Non-goal + a P1 exit assertion of zero orchestrator changes; review gate. |
| Single-tenant GitHub App over-reach | Low | High | Scope App install to intended repos; user-attributed PRs; no per-user repo validation assumed (documented). |
| Full WS live-view balloons P4 | Medium | Medium | Loop works progress-only through P1–P3; WS isolated to P4; SSE-tail fallback if needed. |

## ADR Needed?

**Yes — created:** [ADR-0022](../../decisions/0022-modal-sandbox-coding-harness.md)
(Modal data plane + orchestrator-as-control-plane + Codex/ChatGPT runtime).
Reuses [ADR-0016](../../decisions/0016-github-app-auth-model.md) (GitHub App auth),
[ADR-0014](../../decisions/0014-infisical-secrets-management.md) (secrets),
[ADR-0017](../../decisions/0017-ticket-claim-ownership.md) (claim ownership),
[ADR-0021](../../decisions/0021-agent-workbench-mcp-consolidation.md) (MCP surface).

## Documentation impact

- **Architecture:** new `docs/architecture/` page for the sandbox/data-plane
  subsystem (Modal provider, runtime, bridge, dispatch seam) + its entry in
  the architecture router Modules table.
- **Encyclopedia / reference:** new terms — *coding session*, *sandbox
  runtime*, *agent runtime provider*, *Codex auth broker*.
- **Module agent guide:** new `src/neura/sandbox/CLAUDE.md`; entry added to
  the `src/neura/` parent Modules table.
- **Root `CLAUDE.md`:** update Project Structure (add `sandbox/`) and the
  agent/MCP surface description; note the harness in the workflow section.
- **Runbook:** Modal deploy + Codex OAuth setup runbook under `docs/runbooks/`.
- Each is a task inside the relevant phase ticket.

## Exit criteria

- [ ] **P0** done: Codex CLI (ChatGPT OAuth) edits + pushes from a Modal sandbox; token-refresh seam documented; spike report reviewed.
- [ ] **P1** done: assigning the agent on a `neura` Linear issue yields a PR + In-Review transition + progress comments, with a test asserting **zero orchestrator changes**.
- [ ] Codex coding runs on the **ChatGPT subscription** (no per-token API key) in the default path.
- [ ] **Per-user auth (P2):** `neura codex connect` registers an employee's Codex auth (encrypted); a session triggered by that user runs on *their* subscription/limit and attributes the PR to them; `disconnect` revokes. agent-skills bootstrap present in the sandbox for all runtimes.
- [ ] Cron and Slack triggers dispatch sandbox sessions (P3).
- [ ] Live WS view renders an in-flight session (P4).
- [ ] Auto-created tickets work end-to-end to In Review on the correct repo across ≥2 Neura repos (P5).
- [ ] Docs updated per §Documentation impact; lint/format/tests green; Greptile ≥ 4/5 on each phase PR.

## Open questions

- **Codex CLI app-server vs exec mode** for driving a session headless — settled in P0.
- **Snapshot/warm-pool economics** — measured in P0/P5; informs whether prebuilt repo images are worth it.
- **Slack "coding intent" detection** — how to distinguish "answer me" (in-process chat) from "go code this" (sandbox dispatch). Decided in P3 (explicit command/keyword vs. classifier).
- **Interaction with Project 014's run-is-a-chat model** — whether a coding session should also be a Chat row for follow-ups, or stay a distinct `code_session`. Resolved when P3 wires the AutomationKind.

## References

- ADR: [0022](../../decisions/0022-modal-sandbox-coding-harness.md), [0016](../../decisions/0016-github-app-auth-model.md), [0014](../../decisions/0014-infisical-secrets-management.md), [0017](../../decisions/0017-ticket-claim-ownership.md), [0021](../../decisions/0021-agent-workbench-mcp-consolidation.md)
- Projects: [014 Automations](../014-automations/spec.md), [006 Orchestrator](../006-orchestrator/spec.md), [011 PRD Orchestration](../011-prd-orchestration/spec.md), [013 MCP Ticket Orchestration](../013-mcp-ticket-orchestration/spec.md)
- External: [ColeMurray/background-agents](https://github.com/ColeMurray/background-agents) (Open-Inspect), [earendil-works/pi](https://github.com/earendil-works/pi)
