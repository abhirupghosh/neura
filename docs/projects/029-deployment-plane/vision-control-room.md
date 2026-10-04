---
doc_id: projects.029-deployment-plane.vision-control-room
title: 029 — Control room vision (engineering cycles)
section: projects
type: design_note
doc_kind: design_note
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-08-06'
last_updated: '2026-08-06'
last_reviewed_at: '2026-08-06'
review_due_at: '2026-11-04'
review_cadence: 90d
human_summary: 'Vision for Neura as the Neura engineering control room: one live view of health, work
  in motion, and the story of the cycle across humans, agents, PRs, previews, and incidents.'
machine_summary: 'Project 029 control-room vision: three always-visible truths (Health from Sentry/uptime/deploy
  burn, Motion from PRs/issues/agent sandboxes/stacks, Story via a Feed); sales stays vertical 2. Superseded
  for v1 UI by vision-pipelines.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- architect
- agent
systems:
- frontend
- projects
- observability
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by:
  - projects.029-deployment-plane.vision-pipelines
  related_to:
  - projects.029-deployment-plane.spec
disclosure_group: project
source_paths:
  md: docs/projects/029-deployment-plane/vision-control-room.md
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
- date: '2026-08-06'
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
---

# Control room vision — live engineering cycles

## North star

Neura is the **Neura engineering control room**: one place where anyone at the company can see *what the cycle is doing right now* — humans, agents, PRs, previews, incidents — without hunting GitHub, Railway, Sentry, Slack, and agent logs separately.

It is not a status page clone and not a second Jira. It is a **live operations floor** with three always-visible truths:

1. **Health** — are systems up and safe? (Sentry, uptime, deploy burn)
2. **Motion** — what work is in flight? (PRs, issues, agent sandboxes, stacks)
3. **Story** — what just happened that people should feel? (the Feed)

Sales remains vertical 2. Everything below is vertical 1 default.

---

## Mental model: the cycle

An engineering cycle is a closed loop. The control room makes the loop legible.

```text
Intent (issue / chat / todo)
    → Claim / agent or human
        → Sandbox / branch / commits
            → PR (unit of work)
                → Checks + previews (Railway / Vercel)
                    → Evidence (MCP screenshots, video, logs, learnings)
                        → Review + merge
                            → Production deploy + health
                                → Feed celebrates / alarms
```

Every node is clickable into a **canonical object page**. No orphan dashboards.

| Object | Canonical page |
|--------|----------------|
| Project (set of repos + bindings) | Project cockpit |
| Issue | Issue detail (GitHub-backed) |
| PR | **PR Companion** (already the richest surface) |
| Agent run / sandbox | Live session drawer (re-home coding harness as *observable*, not only “dispatch”) |
| Deploy | Side panel on PR + project Deploys |
| Incident | Health detail + link to Sentry/Better Stack |
| Artifact | Artifacts (MCP evidence + hosted docs) |

---

## Four rooms (one app)

Think spatial, not feature-list.

### 1. Floor (Ops home) — “What is the company building right now?”

Always-on for everyone: founders, eng, design-adjacent, ops.

- **Health ribbon** (never optional): prod status, error budget burn, open incidents, preview fleet red count
- **Live cycles board**: columns or swimlanes by *state of motion* (not Linear columns) — e.g. `agenting` · `in review` · `preview broken` · `merging` · `shipping`
- **Who is working**: human avatars + agent slots (sandbox provider, ticket, elapsed)
- **Attention strip**: only things that need a human decision
- **Feed teaser**: last 8 “story” events (fun + signal)

Density rule: Floor shows *counts and heat*, not full diffs.

### 2. Feed — “Keep everyone in the loop”

Social layer of engineering. Hookdeck is the plumbing; Feed is the *broadcast*.

Tone: informative first, delightful second. Not memes-only — but allowed to celebrate merges, green preview recoveries, agent finishing a claim.

Event classes:

| Class | Examples | Emotion |
|-------|----------|---------|
| Ship | merge, prod deploy | pride |
| Motion | PR open, agent claimed, sandbox booted | ambient |
| Proof | MCP evidence uploaded, e2e video | trust |
| Pain | CI red, preview down, Sentry spike, uptime open | urgency |
| Meta | Hookdeck retry, binding drift | ops |

Filters: project, provider, “mine”, “needs eyes”, “celebrations only”.

Everyone at Neura can watch; write actions stay permissioned.

### 3. Unit of work (PR Companion+) — “Can we merge this with confidence?”

PR remains the atom. Expand companion into a **mission strip**:

```text
[CI] [Previews] [Agents] [Evidence] [Health delta] [Stack]
```

- **Agents live**: sandbox provider session (Modal/etc.), claim owner, heartbeat, last tool, open questions
- **Evidence wall**: screenshots, videos, logs from `/mcp/agent-workbench` (and legacy pr-evidence) — same gallery humans and agents post into
- **Deploys**: Railway/Vercel status for this PR’s SHA/env
- **Health**: “new Sentry issues on this release?” zero / N

Agents posting via MCP is first-class UX: when `upload_evidence` fires, Feed posts “proof”, Companion gallery updates without refresh (SSE).

### 4. Systems (Health) — “Is the floor on fire?”

Not buried in Settings.

- Production services (from Railway + Vercel + Better Stack monitors)
- Sentry: unresolved, regressions, release health
- Uptime / status pages
- Preview fleet: how many PR envs red?
- Hookdeck: delivery failures

Health is a **lane on the Floor** and a dedicated page for deep dives. Incidents always deep-link back to PR/project when correlated.

---

## Agents & sandboxes as first-class citizens

Cleanup deleted the *old coding-harness product path*, but the control room **must** reintroduce agents as *visible workers*, not as a hidden Modal bill.

Capabilities:

1. **Live roster** — which agents are running, on which issue/PR, which provider (Codex/Modal/…), runtime budget
2. **Session stream** — optional tail (structured events, not raw PTY dump by default)
3. **Claim graph** — orchestrator claim/heartbeat/release already exists; surface it
4. **Evidence contract** — agents *must* be able to post screenshots/videos/logs via MCP; UI treats that as the definition of “done for review”
5. **Human handoff** — “needs decision” questions from agents pin to Attention

Sandbox providers are **integrations** (bindings), same as Railway: connect once at org/project, then runs appear on Floor + PR.

---

## Evidence as social proof and review fuel

Workbench already stores PR-scoped evidence in R2. Productize it:

- **On PR**: gallery timeline (agent | human, kind, tags)
- **On Issue**: same when linked
- **On Feed**: “proof” events with thumbnail
- **Permissions**: project members see; public share stays hosted-docs path

This is how agents “show their work” to the whole company.

---

## Data plane (how it stays real-time)

```text
Providers ──► Hookdeck (ingress, retry, sign) ──► Neura ingest
                                      │
                 Railway/Vercel/Sentry/Better Stack/webhooks or pollers
                                      │
                                      ▼
                         ops_events + projection tables
                                      │
                    ┌─────────────────┼─────────────────┐
                    ▼                 ▼                 ▼
                 Feed SSE         Floor snapshot    PR Companion
                 (story)          (cycles/health)   (mission strip)
```

- **Hot path**: Redis Streams / SSE (028 developer console direction)
- **Cold path**: Postgres for history, ACL, search
- **Correlation keys**: `project_id`, `owner/repo`, `pr_number`, `sha`, `environment_id`, `sentry_release`

---

## Interface principles (minimal but big)

1. **Three truths always**: Health · Motion · Story  
2. **One object → one page**; Floor/Feed only *point*  
3. **Empty providers invisible**; bound providers appear as chips  
4. **Fun is scoped to Feed + celebrations**, never obscures red health  
5. **Agents are people-shaped rows** in motion views (name, task, elapsed)  
6. **Evidence is not a tab graveyard** — wall on PR, pulse on Feed  
7. **Sales never paints on eng Floor** — hard vertical split  

---

## What we already have vs what we invent

| Need | Have | Build |
|------|------|-------|
| PR unit of work | PR Companion | Mission strip: deploys, agents, evidence wall |
| Multi-repo projects | ADR-0026 bindings | Railway/Vercel/Sentry bindings |
| Evidence upload | Workbench MCP + R2 | Gallery UI + live SSE |
| Claims / agent ticket state | Orchestrator MCP | Live roster + PR agent panel |
| Sandboxes | Deleted product UI; Modal patterns exist in history | Observable runs API + UI (provider-agnostic) |
| Webhook reliability | Hookdeck 028 | Normalize to ops_events + Feed |
| Deploy APIs | Railway GraphQL client | PR match + Vercel client |
| Health | Transcripts (agent-only) | Sentry + uptime bindings |
| Company loop | Slack fragments | Feed as shared pulse |

---

## Phased delivery (ambition without boil-the-ocean)

| Phase | Outcome |
|-------|---------|
| **A — Pulse** | Feed v0 (GitHub + Hookdeck) + Health ribbon (manual/Sentry first) + Floor attention |
| **B — Proof** | Evidence wall on PR Companion + live upload events |
| **C — Motion** | Live cycles board from PR+issue+claim state |
| **D — Machines** | Sandbox/provider run visibility + agent roster |
| **E — Fleet** | Railway/Vercel auto-bind + preview health on every PR |
| **F — Immune system** | Sentry/Better Stack correlation onto release/PR |

Each phase ships usable alone; the Floor densifies over time.

---

## Success criteria (feelable)

- Anyone at Neura opens Neura and answers in &lt;10s: *what’s shipping, what’s broken, who’s on it (human or agent).*  
- An agent finishing work is *visible* (claim → evidence → preview green → Feed proof).  
- Preview failures never require “check Railway tab in another tool” as the first step.  
- Feed is something people leave open — like a calm Bloomberg ticker for the company build.

Mockups: [`mockups/control-room.html`](./mockups/control-room.html).
