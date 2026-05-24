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

The snippet documents three Neura MCPs:

- `/mcp/pr-evidence` — link PRs to Linear tickets, upload screenshots / e2e videos / logs to R2.
- `/mcp/agent-memory` — record + search structured learnings across PRs.
- `/mcp/design-system` — read + write the canonical design-system Postgres.

A single Neura per-user token covers all three.

---

## Copy starts here — paste into CLAUDE.md

### Neura MCPs (PR evidence, agent memory, design system)

Neura hosts three Model Context Protocol servers that Claude Code should
treat as default surfaces for cross-PR state. All three share one
per-user bearer (`users.api_token` in Neura's Postgres; mint at
`https://neura.abhirupghosh.com/settings/api-keys`).

#### One-time local install

```bash
export NEURA_API_TOKEN=<paste-token-here>

# PR evidence (link Linear tickets, upload screenshots/videos/logs to R2)
claude mcp add --scope user --transport http pr-evidence \
  https://api.neura.abhirupghosh.com/mcp/pr-evidence/ \
  --header "Authorization: Bearer $NEURA_API_TOKEN"

# Agent memory (record + search learnings across PRs)
claude mcp add --scope user --transport http agent-memory \
  https://api.neura.abhirupghosh.com/mcp/agent-memory/ \
  --header "Authorization: Bearer $NEURA_API_TOKEN"

# Design system (composable UI primitives, read + write)
claude mcp add --scope user --transport http neura-design-system \
  https://api.neura.abhirupghosh.com/mcp/design-system/ \
  --header "Authorization: Bearer $NEURA_API_TOKEN"

# Verify
claude mcp list   # all three should report ✓ Connected
```

Persist `NEURA_API_TOKEN` in your shell profile so future Claude Code
sessions pick it up automatically.

#### When to use which

| Trigger | Call | Why |
|---|---|---|
| **SessionStart on a `feat/NEURA-*` branch** | `get_pr_context(repo, pr_number)` | Loads the linked Linear ticket + 5 most-recent evidence + 5 most-recent learnings for this PR. Skips work you've already done. |
| **Discovered a non-obvious root cause / pattern / gotcha** | `record_learning(kind, title, content, tags, severity)` | Future agents on *any* PR can find it via `search_learnings`. Always record before opening the PR. |
| **Before implementing X** | `search_learnings(query="X", tags_any=[…])` | Cross-PR full-text + tag search. Catches "didn't we fix this before?" |
| **Captured a screenshot, e2e MP4, or log** | `upload_evidence(repo, pr_number, kind, content_base64, …)` | Attaches the artifact to the PR (25 MB cap, base64 over MCP). |
| **About to open a PR** | `link_pr_ticket(repo, pr_number, linear_ticket_id, …)` | Records the `(repo, PR) → Linear` relationship so the PR shows up in `get_pr_context` next session. |
| **Composing UI** | `neura-design-system` tools (`search_components`, `get_section`, `add_section_component`, …) | Canonical primitives — no SQL, no hand-rolled enums. |

#### Idiomatic rules

- **Always check `get_pr_context` at SessionStart** on any feature branch.
  Treat its `recent_learnings` as the bug journal for this PR.
- **Record learnings, don't just log them**. `kind` must be one of
  `root_cause / pattern / surprise / gotcha / decision / reference`.
  Severity `warn` for things that surprised you; `blocker` only for
  things that nearly shipped a regression.
- **`upload_evidence` is base64-only and capped at 25 MB**. For e2e
  videos, compress first: `ffmpeg -i in.webm -c:v libx264 -crf 28
  -preset veryfast -an out.mp4` (≈10× compression).
- **All errors are structured** `{error: {category, code, message,
  retry_after_s?, correlation_id?}}` — always check for `error` on every
  response. Don't retry on `client/*` codes; retry on `external/*` after
  the suggested wait.
- **Cache invalidation gotcha**: `claude mcp list` caches "Failed to
  connect" by server *name*. If you previously tried a name that failed
  (e.g. `neura-pr-evidence`), re-add under a different name (e.g.
  `pr-evidence`). Already covered by the install commands above.

#### Full reference

- `src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md` (Neura repo) — exhaustive tool list, error codes, scenarios.
- `src/neura/design_system/docs/MCP_CLIENT_SETUP.md` (Neura repo) — design-system surface.
- Public setup pages (no auth, curl-able):
  - `https://api.neura.abhirupghosh.com/mcp/pr-evidence/setup`
  - `https://api.neura.abhirupghosh.com/mcp/agent-memory/setup`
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
