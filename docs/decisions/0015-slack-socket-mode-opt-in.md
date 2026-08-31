---
doc_id: decisions.0015-slack-socket-mode-opt-in
title: 0015. Slack Socket Mode (opt-in via SLACK_APP_TOKEN)
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Neura's Slack integration runs in HTTP webhook mode by default. When
  SLACK_APP_TOKEN is present (xapp- token), Neura additionally opens a Socket Mode
  WebSocket so local development and air-gapped environments can receive Slack events
  without exposing a public webhook URL. Production runs HTTP-only; local dev runs
  HTTP + socket.
machine_summary: Slack Bolt mounted by src/neura/server/slack.py via mount_slack(app,
  bolt). Socket Mode handler started additionally when settings.SLACK_APP_TOKEN (or
  DB-sourced workspace app_token) is set, via start_socket_mode(bolt, app_token) returning
  an AsyncSocketModeHandler. Bot token + signing secret required for both modes; app
  token (xapp-...) gates socket. Both modes share the same Bolt event/reaction callbacks.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
- operator
systems:
- slack
- server
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: decisions
source_paths:
  md: docs/decisions/0015-slack-socket-mode-opt-in.md
  html: docs/decisions/0015-slack-socket-mode-opt-in.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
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
  summary: Authored ADR body — HTTP-webhook by default; Socket Mode WebSocket opens
    additionally when SLACK_APP_TOKEN is set. Same Bolt callbacks for both.
  content_changed: true
  reviewers: []
  related_pr: null
order: 150
summary: Architecture decision — Slack runs HTTP-webhook by default; Socket Mode opens
  additionally when SLACK_APP_TOKEN is present (local dev path).
---

# 0015. Slack Socket Mode (opt-in via SLACK_APP_TOKEN)

> **Companion HTML:** [0015-slack-socket-mode-opt-in.html](0015-slack-socket-mode-opt-in.html)

- Status: accepted
- Decision date: 2026-Q1 (initial Slack integration, commit `f44ef20` — "feat: wire Slack @mentions through Claude Agent SDK + OpenRouter")
- Deciders: @abhirup
- Historical ticket: none
- Shipped surface: `src/neura/server/slack.py`, `src/neura/main.py` (Slack startup wiring)

## Context

Slack event delivery has two transport modes:

1. **HTTP webhooks.** Slack POSTs events to a configured URL on the integrator's server. Requires a publicly reachable HTTPS endpoint, signing secret verification, and a 3-second ack window.
2. **Socket Mode.** The integrator opens an outbound WebSocket to Slack and receives events over it. No inbound webhook URL required; no need for a public domain. Requires a separate app-level token (`xapp-...`).

Both modes deliver the same events; the choice is operational, not functional. The constraints:

- **Production needs HTTP.** Multiple Neura instances scaling horizontally need stateless event delivery — each instance can receive any event from Slack. Socket Mode is per-connection, which doesn't scale that way.
- **Local dev wants Socket.** Iterating on Slack handlers locally requires either an ngrok-style tunnel (annoying) or a published webhook URL (a security concern and a slow iteration loop). Socket Mode just needs an `xapp-` token.
- **Air-gapped or no-public-URL environments need Socket.** Customer environments without an inbound HTTPS surface still need a Slack integration path.

The decision is whether to pick one mode and stick to it, or run both selectively.

## Decision

Neura runs Slack in HTTP webhook mode by default. When `SLACK_APP_TOKEN` (or a DB-sourced workspace-scoped `app_token`) is present, Neura additionally opens a Socket Mode WebSocket. Both modes share the same Bolt app and the same event/reaction callbacks.

### §1 — HTTP webhook is the default; bot token + signing secret are required

The Bolt app is created via `create_slack_bolt_app(bot_token, signing_secret, event_callback, reaction_callback)` in [`src/neura/server/slack.py`][slack-mod]. Without `bot_token` or `signing_secret`, Slack is disabled entirely (logged at INFO, not WARN — a Slack-less Neura is a valid deployment shape).

`mount_slack(app, bolt)` mounts the Bolt event handlers on the FastAPI app at the standard `/slack/events` route. Slack's signature verification runs on every inbound POST.

### §2 — Socket Mode is opt-in when `SLACK_APP_TOKEN` is set

In `_init_slack_bolt` ([`src/neura/main.py`][main]):

```python
if app_token:
    await start_socket_mode(bolt, app_token)
    logger.info("slack.enabled", mode="socket+http")
else:
    logger.info("slack.enabled", mode="http")
```

`start_socket_mode` constructs an `AsyncSocketModeHandler` from `slack_bolt.adapter.socket_mode.async_handler` and starts the WebSocket via the handler's connect path. The handler runs concurrently with the HTTP route — events arriving via either path hit the same Bolt callbacks.

### §3 — Token resolution: DB-sourced overrides settings

Tokens resolve in this order: DB-stored workspace tokens (multi-workspace future) > `settings.SLACK_*` env vars. The `workspace_tokens` dict carries `bot_access_token`, `signing_secret`, and `app_token` per workspace; if the DB has values, they win. This supports a future where Neura installs into multiple Slack workspaces with per-workspace tokens.

### §4 — Single Bolt app, dual-path event delivery

The Bolt app instance is one object. Events arriving via HTTP and events arriving via Socket Mode both flow through the same registered handlers (`event_callback`, `reaction_callback`). Duplicate delivery (HTTP + socket both deliver the same event) does not happen at Slack's side — Slack delivers via one channel per event. But if both are open, the dispatch is best-effort idempotent at the agent layer.

### §5 — Lifecycle: Bolt initialization happens at FastAPI startup

The `@application.on_event("startup")` hook in `main.py` resolves tokens, creates the Bolt app, mounts HTTP routes, and conditionally starts Socket Mode. The Socket Mode handler runs as a background asyncio task tied to the FastAPI app's lifetime — shutdown cancels the handler.

## Consequences

### Positive

- Production gets HTTP's stateless scaling; local dev gets Socket Mode's tunnel-free iteration. One codebase, both modes.
- The `SLACK_APP_TOKEN` opt-in is a single env var flip — no code changes to switch modes.
- The same Bolt callbacks fire for both paths, so handler logic does not branch by transport.
- Slack-less deployments are first-class (no token = Slack disabled, log at INFO).

### Negative

- Two Slack delivery paths means two failure modes to debug. A handler that works under HTTP can fail under Socket Mode if it relies on HTTP-specific request context (it shouldn't, but it can happen).
- Socket Mode is long-running. A broken `xapp-` token causes the handler to retry-loop in the background; we log the failure but the process keeps running.
- The HTTP route at `/slack/events` is always exposed even when only Socket Mode is used (e.g., local dev). Disabling the HTTP route conditionally would mean re-mounting the FastAPI app — not worth the complexity.

### Neutral

- The dual-path is rarely observed in steady state — production deploys without `SLACK_APP_TOKEN`, local dev sets it. Cross-mode bug surface area is low in practice.

## Alternatives considered

1. **HTTP-only (no Socket Mode).** Rejected because local development without a publicly reachable URL is hostile. ngrok-style tunneling works but adds friction every dev session.
2. **Socket Mode only.** Rejected because production scaling requires stateless delivery. Socket Mode per-connection model doesn't compose with multiple Neura instances behind a load balancer.
3. **Mode-detection-at-startup (auto-pick based on env).** Considered. Rejected because the failure mode of accidentally running both in prod is more confusing than the failure mode of forgetting to set `SLACK_APP_TOKEN` locally. Explicit env var is clearer.

## Implementation outline

1. `src/neura/server/slack.py` exposes `create_slack_bolt_app`, `mount_slack`, and `start_socket_mode`.
2. `_init_slack_bolt` in `main.py` (startup hook) resolves tokens, creates the Bolt app, mounts HTTP, conditionally starts Socket Mode.
3. Settings: `SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_APP_TOKEN` (optional). DB-stored workspace tokens override env vars.
4. Tests at `tests/server/test_slack.py`, `tests/slack/test_handlers.py` cover both delivery paths via mocked Bolt apps.

## Open questions

- Whether to expose Socket Mode handler health on `/healthz` separately from HTTP route health. A silent Socket Mode failure is currently only visible in logs.
- Multi-workspace support (multiple `xapp-` tokens, one per workspace) is plumbed via `workspace_tokens` but untested at scale. First customer with multi-workspace use forces validation.

[slack-mod]: ../../src/neura/server/slack.py
[main]: ../../src/neura/main.py
