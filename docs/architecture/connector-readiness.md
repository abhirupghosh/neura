---
doc_id: architecture.connector-readiness
title: Neura Connector Readiness
section: designs
type: design
doc_kind: readiness_report
status: active
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-10'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Readiness report for Neura source connectors, covering live access status, code paths, blockers, and residual work for Slack, Linear, GitHub, Outlook, Figma, Railway, Notion, Microsoft Graph, OpenRouter, OpenAI, and Better Auth.
machine_summary: Neura connector readiness report mapping Phase 1 org-brain connectors to implementation files, live probes, blocker status, OAuth scopes, ingest adapters, and test coverage.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- product
systems:
- connectors
- org-brain
- integrations
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - design.neura-org-brain
  - runbook.agent-e2e-testing
disclosure_group: designs
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: updated
  summary: Migrated to docs/architecture/ during Phase 1 of the documentation overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: updated
  summary: Migrated to docs/architecture/ during Phase 1 of the documentation overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: updated
  summary: Migrated to docs/architecture/ during Phase 1 of the documentation overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-20'
  author: codex
  change_type: updated
  summary: Replaced the generated readiness dump with a code-grounded connector matrix, current blocker list, source-file map, and verification references.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, review ownership, typed relationship fields, and initialized the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
order: 30
summary: Readiness report for Neura source connectors, covering live access status, code paths, blockers, and residual work.
source_paths:
  md: docs/architecture/connector-readiness.md
  html: docs/architecture/connector-readiness.html
---

# Neura Connector Readiness

This report is the source-connector gate for org-brain work. It combines the Phase 0 read-only probe from 2026-05-10 with the current code paths present in this worktree on 2026-05-20.

## Verdict

Connector readiness is **partially green**.

Green enough for implementation:

- GitHub App install and GitHub webhook adapter.
- Linear OAuth/API and webhook normalization.
- Slack OAuth scope defaults and Slack event normalization once the production bot token is re-consented.
- Outlook calendar/mailbox backfill code for delegated-token reads.
- Figma PAT polling skeleton for known file keys.
- Notion scoped helpers and E2E Notion chat tests.
- OpenAI fallback embeddings.

Still blocked or manually gated:

- Microsoft Graph app-token admin consent is not proven for app-level org reads.
- Teams chat and online-meeting reads are blocked until delegated or app scopes return 200.
- Slack production token must include `mpim:read`; code defaults include it, but deployed token readiness is an external admin action.
- Railway token-based ingest is blocked until `RAILWAY_API_TOKEN` can read production project metadata non-interactively.
- Figma team-level ingest needs a configured `FIGMA_TEAM_ID`, project ID, or sandbox file key for a durable probe.
- OpenRouter embeddings are not confirmed; use direct OpenAI embeddings or pause customer corpus embedding until policy and endpoint support are proven.

## Connector Matrix

| Connector | Code path | Current status | Next gate |
|---|---|---|---|
| Slack | `src/neura/server/adapters/slack.py`, `src/neura/slack/oauth.py`, `scripts/slack-reconsent-url.sh` | Code-ready; production token scope needs confirmation. | Re-consent Slack app and rerun prerequisite check through `mpim:read`. |
| Linear | `src/neura/server/adapters/linear.py`, `src/neura/linear/oauth.py`, `src/neura/linear/client.py` | Ready for API and webhook reads; admin role remains a manual marker. | Keep `NEURA_LINEAR_WORKSPACE_ADMIN_CONFIRMED=true` until a reliable admin-read probe exists. |
| GitHub | `src/neura/server/adapters/github.py`, `src/neura/server/api_github_app.py`, `src/neura/github/app_auth.py` | Ready for GitHub App ingest and PR companion metadata. | Add an installation-token smoke test when production GitHub App credentials are present. |
| Outlook Calendar | `src/neura/server/adapters/outlook_calendar.py`, `src/neura/outlook/calendar_backfill.py` | Delegated calendar reads are implemented. | Decide delegated vs app-permission model for org-wide ingest. |
| Outlook Mailbox | `src/neura/server/adapters/outlook_mailbox.py`, `src/neura/outlook_mailbox/backfill.py` | Delegated mailbox partition runner is implemented. | Same Graph consent decision as calendar. |
| Microsoft Teams | `scripts/backfill.py` Teams partition handling, Microsoft Graph probe expectations | Blocked by Graph scopes. | Get `/me/chats` and `/me/onlineMeetings` or app equivalents returning 200. |
| Figma | `src/neura/server/adapters/figma.py`, `src/neura/figma/polling.py` | PAT can be validated; team/file target is not durable. | Configure known team/project/file and add a read-only probe. |
| Railway | `src/neura/server/adapters/railway.py`, `src/neura/railway/client.py`, `src/neura/railway/polling.py` | Adapter exists; token-based API readiness blocked. | Replace or re-scope `RAILWAY_API_TOKEN`, then add project metadata probe. |
| Notion | `src/neura/notion/scoped.py`, `src/neura/notion/guard.py`, `src/neura/notion/scaffold.py` | Basic workspace install and scoped helper tests exist. | Keep workspace install marker fresh and avoid broad workspace reads. |
| OpenRouter | `src/neura/agents/openrouter_chat.py`, `src/neura/agents/openrouter_proxy.py` | Chat/model path ready; embeddings not ready. | Pin provider policy (`data_collection: deny`, ZDR where supported) and embedding fallback. |
| OpenAI | `src/neura/retrieval/providers.py`, config `OPENAI_API_KEY` | Embedding fallback ready when key can see `text-embedding-3-*`. | Store embedding model/version per chunk and reindex on change. |
| Better Auth | frontend auth proxy + `frontend/e2e/project-and-personal-chat.spec.ts` | E2E user harness is documented and tested. | Live E2E runs should create disposable `codex-e2e-*` users only. |

## Source Adapter Contract

Connector adapters should terminate in normalized, provenance-bearing ingest events. Current source adapters follow this shape:

- Slack: `build_slack_ingest_event()` writes source, source event ID, stable source ref, normalized event, raw event, team, channel, and timestamp provenance.
- Linear: `build_linear_ingest_event()` preserves action, object type, URL/source ref, organization ID, data ID, and raw payload.
- GitHub: `parse_github_event()` and ingest helpers normalize PR/comment/review events by repository and sender.
- Railway: `build_railway_ingest_event()` records project/environment/service/deployment IDs, commit payload, repository payload, actor, and a restricted visibility scope.

The org-brain plan requires later phases to add ACL snapshots, entity extraction, enrichment, and projection invalidation on top of these normalized events. Do not treat adapter normalization alone as full org-brain readiness.

## Scope Details

### Slack

Required bot scopes for Phase 1 ingest are code-defined in `src/neura/slack/oauth.py` and `scripts/slack-reconsent-url.sh`:

```text
channels:read,chat:write,groups:read,im:history,im:read,im:write,mpim:read,reactions:write,users:read,users:read.email
```

`scripts/check-prerequisites.sh` checks Slack auth, users, public channels, private channels, DMs, and MPIM visibility. A missing `mpim:read` remains a blocker even though repo defaults now include it.

### Microsoft Graph

The codebase has Outlook calendar and mailbox backfill helpers, but product readiness still depends on the auth model:

- Delegated cache can support current-user calendar/mail reads.
- Teams chats and online meetings require additional delegated or app permissions.
- App-token client credentials need tenant admin consent with actual app roles before org-wide reads are possible.

### Figma

`FIGMA_ACCESS_TOKEN` plus `/v1/me` proves only that the PAT belongs to a valid user. Durable team ingest requires a stable configured target such as `FIGMA_TEAM_ID` or a sandbox file key, then a read-only probe against teams/projects/files.

### Railway

The adapter records deployment provenance and restricted visibility scope, but token-based polling is not green until `RAILWAY_API_TOKEN` works without relying on a local CLI session.

### Model Providers

OpenRouter is acceptable for chat experiments, but customer corpus embedding should not depend on unproven provider routing. Until OpenRouter embedding support is proven with provider-policy controls, use direct OpenAI embeddings or keep enrichment paused.

## Verification References

Useful tests and scripts:

- `scripts/check-prerequisites.sh`
- `scripts/slack-reconsent-url.sh`
- `tests/test_slack_adapter.py`
- `tests/test_linear_adapter.py`
- `tests/test_github_adapter.py`
- `tests/test_outlook_calendar_adapter.py`
- `tests/test_outlook_mailbox_adapter.py`
- `tests/test_figma_adapter.py`
- `tests/test_railway_client.py`
- `tests/test_railway_polling.py`
- `tests/test_e2e_notion_chat.py`
- `frontend/e2e/project-and-personal-chat.spec.ts`

## Acceptance Before Phase 1 Is Green

- Slack prerequisite script passes, including MPIM listing.
- Microsoft Graph chosen auth model is documented and live probes return 200 for Outlook and Teams reads needed by the phase.
- Railway token probe succeeds in a non-interactive shell.
- Figma team/project/file read probe exists and passes.
- Embedding provider decision is documented with model/version persistence and reindex triggers.
- E2E test user creation is exercised through `docs/agent-e2e-testing.md` for UI-facing changes.
