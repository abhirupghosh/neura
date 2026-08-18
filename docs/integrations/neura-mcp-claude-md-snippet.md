---
doc_id: integrations.neura-mcp-claude-md-snippet
title: "Neura MCP \u2014 Drop-in CLAUDE.md Snippet"
section: integrations
type: concept
doc_kind: encyclopedia_concept
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Drop-in CLAUDE.md snippet that wires up Neura's hosted MCP servers (design-system, pr-evidence, agent-memory) in any Neura repo.
machine_summary: Drop-in CLAUDE.md snippet that wires up Neura's hosted MCP servers (design-system, pr-evidence, agent-memory) in any Neura repo.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- mcp
- integrations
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
  md: docs/integrations/neura-mcp-claude-md-snippet.md
  html: docs/integrations/neura-mcp-claude-md-snippet.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - docs-overhaul Phase 1 scaffold
  - audit findings in project 012 spec
  review_required_fields:
  - owners
  - systems
  - related_docs
  - human_summary
  - machine_summary
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: metadata_backfill
  summary: Added frontmatter during Phase 1 of the documentation overhaul (project 012). Body content preserved from migration.
  content_changed: false
  reviewers: []
  related_pr: null
---

# Drop-in CLAUDE.md snippet — Neura MCPs for any repo

Copy the section below into the `CLAUDE.md` of any Neura repo (or any
repo where you want Claude Code to use Neura's MCP surface). Each
developer also needs to run the one-time install commands locally.

The snippet documents two Neura MCPs:

- `/mcp/agent-workbench` — ticket claim, evidence, learnings, ask-user, and
  organizational knowledge (`ask_neura_agent`, `search_company_knowledge`,
  `query_neura_context`, `get_neura_page`).
- `/mcp/design-system` — read + write the canonical design-system Postgres.

A single Neura per-user token covers both. Do not add a separate knowledge
MCP; those reads are already on agent-workbench.

---

## Copy starts here — paste into CLAUDE.md

### Neura MCPs (agent workbench + design system)

Neura hosts Model Context Protocol servers that Claude Code should treat
as the default surfaces for cross-PR state and organizational knowledge.
They share one per-user bearer (`users.api_token` in Neura's Postgres;
mint at `https://neura.abhirupghosh.com/settings/api-keys`).

#### One-time local install

```bash
export NEURA_API_TOKEN=<paste-token-here>

# Agent workbench (tickets, evidence, learnings, organizational knowledge)
claude mcp add --scope user --transport http neura-agent-workbench \
  https://api.neura.abhirupghosh.com/mcp/agent-workbench/ \
  --header "Authorization: Bearer $NEURA_API_TOKEN"

# Design system (composable UI primitives, read + write)
claude mcp add --scope user --transport http neura-design-system \
  https://api.neura.abhirupghosh.com/mcp/design-system/ \
  --header "Authorization: Bearer $NEURA_API_TOKEN"

# Verify
claude mcp list   # both should report ✓ Connected
```

Persist `NEURA_API_TOKEN` in your shell profile so future Claude Code
sessions pick it up automatically.

#### When to use which

| Trigger | Call | Why |
|---|---|---|
| **SessionStart on a GitHub Issue branch** | `get_context(ticket_id)` | Loads the GitHub Issue (`owner/repo#number`) plus recent evidence + learnings. |
| **Discovered a non-obvious root cause / pattern / gotcha** | `record_learning(kind, title, content, tags, severity)` | Future agents on *any* PR can find it via `search_learnings`. |
| **Before implementing X** | `search_learnings(query="X", tags_any=[…])` | Cross-PR full-text + tag search. |
| **Need company context / history** | `query_neura_context` or `ask_neura_agent` | Retrieval vs synthesis. `get_neura_page(slug)` for a full page. |
| **Captured a screenshot, e2e MP4, or log** | `create_evidence_upload` → curl → `complete_evidence_upload` (tiny files: `upload_evidence`) | Large files must not be base64'd over MCP. |
| **About to open a PR** | `link_ticket(ticket_id, repo, pr_number, …)` | Records the GitHub Issue↔PR relationship (`ticket_id=owner/repo#number`). |
| **Composing UI** | `neura-design-system` tools (`search_components`, `get_section`, `add_section_component`, …) | Canonical primitives — no SQL, no hand-rolled enums. |

#### Idiomatic rules

- **Always check `get_context` at SessionStart** on any feature branch.
  Treat its `recent_learnings` as the bug journal for this PR.
- **Record learnings, don't just log them**. `kind` must be one of
  `root_cause / pattern / surprise / gotcha / decision / reference`.
- **Prefer `query_neura_context` for retrieval**; use
  `ask_neura_agent` when the question needs judgment. Do not load a
  separate knowledge MCP.
- **`upload_evidence` is base64-only and only for tiny files.** If the
  tool argument would overflow (most screenshots, any video), call
  `create_evidence_upload`, run the returned `curl_command` with
  `EVIDENCE_FILE` set (do **not** put the API token in that curl), then
  `complete_evidence_upload`. Persist the write token at
  `~/.config/neura/api-token` (mode 0600) or `$NEURA_API_TOKEN`.
  One-shot alternative: `POST /api/evidence` with
  `Authorization: Bearer $(tr -d '\n' < ~/.config/neura/api-token)`
  (25 MB). For e2e videos over 25 MB, use the presign curl (100 MB).
- **All errors are structured** `{error: {category, code, message,
  retry_after_s?, correlation_id?}}` — always check for `error` on every
  response. Don't retry on `client/*` codes; retry on `external/*` after
  the suggested wait.
- **Cache invalidation gotcha**: `claude mcp list` caches "Failed to
  connect" by server *name*. If you previously tried a name that failed
  (e.g. `neura-pr-evidence`), re-add under a different name (e.g.
  `pr-evidence`). Already covered by the install commands above.

#### Full reference

- `src/neura/workbench/docs/agent_workbench_setup.md` (Neura repo) — exhaustive tool list, error codes, scenarios.
- `src/neura/design_system/docs/MCP_CLIENT_SETUP.md` (Neura repo) — design-system surface.
- Public setup pages (no auth, curl-able):
  - `https://api.neura.abhirupghosh.com/mcp/agent-workbench/setup`
  - `https://api.neura.abhirupghosh.com/mcp/design-system/setup`

## Copy ends here

---

## Notes for the maintainer pasting this

- **Keep the bearer per-user.** Don't commit a literal token into a repo's
  `.mcp.json`. The snippet above uses user-scope (`~/.claude.json`) for
  this reason. If you want a project-scoped `.mcp.json` for the team,
  reference the env var: `"Authorization": "Bearer ${NEURA_API_TOKEN}"`.
- **Token rotation**: when a developer leaves, rotate their per-user
  token via the `/settings/api-keys` UI (or `scripts/user-api-token.py
  --email <email> --revoke`).
- **The follow-up [NEURA-536](https://linear.app/platform/issue/NEURA-536)**
  will ship `/pr-learn`, `/pr-evidence`, `/pr-context` slash commands in
  `agent-skills` so agents have idiomatic call sites for these tools.
  Once that lands, replace the "When to use which" table above with a
  pointer to the slash command docs.
