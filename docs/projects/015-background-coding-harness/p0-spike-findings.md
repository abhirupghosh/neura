---
doc_id: projects.015-background-coding-harness.p0-spike-findings
title: P0 Spike Findings — Codex CLI + ChatGPT auth, headless in Modal
section: projects
type: spike
doc_kind: project_note
status: complete
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-28'
last_updated: '2026-08-31'
last_reviewed_at: '2026-08-31'
review_due_at: '2026-11-29'
review_cadence: 90d
human_summary: 'Result of the NEURA-637 spike: Codex CLI authenticated with a ChatGPT subscription runs
  headless inside a Modal sandbox; the only blocker to a full clone-edit-push run was the account''s usage
  quota.'
machine_summary: 'NEURA-637 P0 spike for epic NEURA-636 (project 015). Verdict: Codex CLI with ChatGPT OAuth
  (~/.codex/auth.json) installs and runs headless in Modal via codex exec --json; completion blocked only
  by account usage limits. Spike code scripts/spikes/p0_codex_modal.py (throwaway).'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- coding-harness
- sandbox
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.015-background-coding-harness
  - decisions.0022-modal-sandbox-coding-harness
disclosure_group: project
source_paths:
  md: docs/projects/015-background-coding-harness/p0-spike-findings.md
metadata_quality:
  state: needs_human_review
  inferred_from:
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
---

# P0 Spike Findings — Codex CLI + ChatGPT auth, headless in Modal

> **Ticket:** NEURA-637 · **Epic:** NEURA-636 · **Spec:** [015 spec](spec.md) · **ADR:** [0022](../../decisions/0022-modal-sandbox-coding-harness.md)
> **Spike code:** `scripts/spikes/p0_codex_modal.py` (throwaway) · **Date:** 2026-05-28

## Verdict: core unknown PASSES; completion blocked only on account usage quota

The chief P0 risk — *"can Codex CLI authenticated with a ChatGPT subscription run
headless inside a Modal sandbox?"* — is **answered yes**. The only thing preventing a
completed clone→edit→push is that the ChatGPT/Codex account hit its usage limit.

## What we proved

| Question | Result |
|---|---|
| Codex CLI installs + runs in a Modal sandbox | ✅ Image `debian_slim` + Node 22 + `npm i -g @openai/codex@0.135.0`; `codex --version` → `codex-cli 0.135.0` |
| ChatGPT-account auth works headless (no browser in-sandbox) | ✅ Injected local `~/.codex/auth.json` → `CODEX_HOME/auth.json`; Codex authenticated and reached the backend |
| Auth was **accepted** (not the failure mode) | ✅ Backend returned a **usage-limit** error, not a 401/auth error — the account was recognized and policy-checked |
| `codex exec --json` produces a usable event stream | ✅ Emitted `thread.started`, `turn.started`, `turn.failed`, `error` as JSONL — the future bridge feed |
| Completed code edit + push | ⛔ Blocked — usage limit, see below |

## The blocker

```
error: You've hit your usage limit. Visit https://chatgpt.com/codex/settings/usage
to purchase more credits or try again at May 30th, 2026 8:13 PM.
```

This is an **account/billing** condition, not an architecture problem. To finish P0:
- **Wait** until the limit resets (**2026-05-30 ~20:13**), then re-run with `--push`; or
- **Add Codex credits** to the ChatGPT account at the link above; or
- Use a **second ChatGPT account / API-key fallback** to validate the edit+push path now
  (note: the harness's *purpose* is subscription auth, so API key is only a path-proof).

## Auth model (the broker contract)

`~/.codex/auth.json` for a ChatGPT login (`codex login status` → "Logged in using ChatGPT"):

```
auth_mode:       "chatgpt"
OPENAI_API_KEY:  null
tokens:
  id_token:      <JWT>
  access_token:  <JWT>
  refresh_token: <opaque, ~90 chars>
  account_id:    <uuid>
last_refresh:    <ISO-8601 timestamp>
```

- This is the **exact token shape** the harness will store encrypted (Postgres/Infisical)
  and broker into sandboxes — matches Open-Inspect's `openai-token-refresh-service.ts`.
- `token_refreshed=false` in the run with a 9-day-old `last_refresh`, yet auth was still
  accepted → the `access_token` was either still valid or refreshed in-memory without
  rewriting the file. **Open question for the broker:** confirm refresh-write behavior on a
  genuinely expired token (re-run after quota resets and watch `last_refresh`).

## Codex CLI invocation (validated flags, v0.135.0)

```bash
codex exec --json \
  --skip-git-repo-check \
  --dangerously-bypass-approvals-and-sandbox \   # Modal IS the external sandbox
  -C <workdir> \
  -o <last_message_file> \
  "<prompt>"            # or pipe via stdin
# CODEX_HOME relocates auth.json/config; --ephemeral avoids persisting sessions;
# --ignore-user-config skips config.toml (auth still uses CODEX_HOME).
```

## How to re-run

```bash
# Dry-run (public repo, no push) — proves auth + headless again:
infisical run -- uv run modal run scripts/spikes/p0_codex_modal.py

# Full path (private neura, pushes a throwaway spike/* branch):
infisical run -- uv run modal run scripts/spikes/p0_codex_modal.py --push
```

Modal creds (`MODAL_TOKEN_ID`/`MODAL_TOKEN_SECRET`) and the GitHub token come from
Infisical / `gh auth token`. **Cleanup** after a `--push` run: delete the pushed
`spike/p0-codex-*` branch and stop the `neura-p0-codex-spike` Modal app.

## Implications for P1+

- The token-broker design is confirmed viable; build it around the `tokens` block + refresh.
- `codex exec --json` is the event source for the P4 WebSocket bridge.
- Image recipe (Node 22 + `@openai/codex`) is the base for the P2 multi-runtime image
  (add OpenCode + Pi).
- **Action item:** decide credit/quota strategy for an always-on background harness —
  a single ChatGPT plan's Codex quota may not sustain unattended/cron volume. Track usage
  (`cost_usd` / event accounting) from P1.
