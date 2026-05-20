---
doc_id: design.neura-connector-readiness
title: Neura Connector Readiness
section: designs
type: design
doc_kind: readiness_report
status: active
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-10'
last_updated: '2026-05-20'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Readiness report for Phase 1 connector prerequisites across Microsoft
  Graph, Slack, Linear, GitHub, Figma, Railway, OpenRouter, OpenAI, Notion, and Better
  Auth.
machine_summary: Connector readiness evidence for org-brain Phase 1, documenting read-only
  probes, blockers, scopes, and residual integration risks.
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
disclosure_group: designs
source_paths:
  md: docs/designs/neura-connector-readiness.md
  html: docs/designs/neura-connector-readiness.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - .docs-pairs.yaml
  - existing document content
  review_required_fields:
  - owners
  - systems
  - related_docs
  - created_at
  - machine_summary
changelog:
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, review ownership, typed relationship fields, and
    initialized the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
order: 30
summary: Readiness report for Phase 1 connector prerequisites across Microsoft Graph,
  Slack, Linear, GitHub, Figma, Railway, OpenRouter, OpenAI, Notion, and Better Auth.
---

# Neura Connector Readiness

Phase 0 TODO 19 evidence, captured on 2026-05-10 from the `docs/neura-org-brain-vision`
branch. This spike used read-only metadata/list probes only. No secret values are printed
or stored here.

## Verdict

Phase 1+ connector readiness is **not yet green**.

Hard blockers:

1. Microsoft Graph client-credentials admin consent is not actually usable for app-level
   Graph reads. The token request succeeds, but the access token has no app roles and
   Graph organization/user probes return 403.
2. Microsoft Teams readiness is not granted in the delegated token cache. Existing delegated
   scopes cover Outlook calendar and mail, but `/me/chats` and `/me/onlineMeetings` return
   403.
3. Slack bot access is missing `mpim:read`. The bot can read users, public channels, private
   channels, and DMs, but multi-person DM listing returns `missing_scope`.
4. `RAILWAY_API_TOKEN` is present but not valid for Railway CLI/API access. CLI auth is valid
   via the local user session, but token-based ingest readiness is not.
5. OpenRouter is usable for chat/model metadata, but OpenRouter embedding readiness is not
   confirmed. The public models endpoint returned 367 models and zero embedding-like model
   IDs, while the Phase 0 plan expects OpenRouter-backed embeddings.

Items that are acceptable but still config/admin-confirmed rather than fully live-proven:

- Linear workspace-admin access is manually confirmed and the API key can read the workspace,
  teams, and users. The Linear API probe did not expose an admin-role bit to verify.
- Figma PAT is valid and `NEURA_FIGMA_TEAM_ACCESS_CONFIRMED=true`, but no `FIGMA_TEAM_ID`,
  project, or file probe exists. This is enough to say the personal token works, not enough
  to prove durable team-level ingest coverage.
- Better Auth E2E user creation and `agent@abhirupghosh.com` admin readiness are manually
  confirmed. This spike did not create a production E2E user because the task constrained
  external checks to non-mutating reads.

## Live-Verified Evidence

| Surface | Live read probe | Result | Readiness classification |
|---|---|---|---|
| Microsoft Graph app token | OAuth client credentials to `https://graph.microsoft.com/.default`; decoded roles; `organization` and `users` metadata probes | Token request 200, app roles empty, required roles missing, Graph probes 403 | Blocked |
| Microsoft Graph delegated cache | Existing MSAL cache at `OUTLOOK_TOKEN_CACHE_PATH`; `/me`, `/me/calendar/events`, `/me/messages`, `/me/chats`, `/me/onlineMeetings` | Delegated scopes: `Calendars.Read`, `Mail.Read`, `Mail.Send`, `User.Read`, `email`; calendar/mail 200; chats/onlineMeetings 403 | Outlook ready, Teams blocked |
| Slack bot token | `auth.test`, `users.list`, `conversations.list` for public/private/DM/MPIM | Auth/users/public/private/DM OK; MPIM failed with `missing_scope` | Blocked until `mpim:read` is granted |
| Linear API key | GraphQL `viewer`, `teams(first:1)`, `users(first:1)` using API-key auth | 200; org visible; at least one team and user visible | Config-confirmed for admin role |
| GitHub App | `gh api orgs/abhirupghosh/installations`; sandbox repo visibility and permissions | `neura` installed with `repository_selection=all`; contents/issues/pull_requests write; statuses read; sandbox repo visible with admin/push/pull | Ready |
| Figma PAT | `GET https://api.figma.com/v1/me` | 200 with user identity present | PAT ready, team access residual |
| Railway CLI | `railway whoami`; `railway status` | Local CLI session authenticated and linked to `neura` production | CLI ready |
| Railway API token | `RAILWAY_TOKEN=$RAILWAY_API_TOKEN railway whoami/status`; Railway GraphQL `me` | CLI token path unauthorized/invalid; GraphQL 403 | Blocked |
| OpenRouter key | `/api/v1/key`; `/api/v1/models` | Key 200; model metadata 200 with 367 models | Key ready |
| OpenRouter embeddings | `/api/v1/models` filtered for embedding-like model IDs | 0 embedding-like models | Residual risk |
| OpenAI fallback | `/v1/models` with `OPENAI_API_KEY` | `text-embedding-3-large` and `text-embedding-3-small` visible | Fallback key ready |
| Notion install | `GET https://api.notion.com/v1/users?page_size=1` | 200; at least one user visible | Basic workspace install ready |
| Better Auth E2E | `NEURA_BETTER_AUTH_TEST_USER_CREATION_CONFIRMED`, `NEURA_BETTER_AUTH_AGENT_ADMIN_CONFIRMED` | Both markers set true | Config-confirmed |

## Required Scopes and Residuals

### Microsoft Graph / Outlook / Teams

Required by the org-brain plan:

- `User.ReadBasic.All`
- `Calendars.Read`
- `Mail.Read`
- `Chat.Read.All`
- `OnlineMeetings.Read`

Observed:

- App-token/client-credentials path has no app roles. Missing:
  `User.ReadBasic.All`, `Calendars.Read`, `Mail.Read`, `Chat.Read.All`,
  `OnlineMeetings.Read.All`.
- Delegated cache can read the current user's Outlook calendar and mail.
- Delegated cache cannot read Teams chats or online meetings.

Human/admin action required:

- Decide whether Phase 1 Microsoft ingest is app-permission based or delegated-user based.
- If app-permission based, grant tenant admin consent for application roles:
  `User.ReadBasic.All`, `Calendars.Read`, `Mail.Read`, `Chat.Read.All`,
  `OnlineMeetings.Read.All` or the exact Microsoft-supported app-role equivalent.
- If delegated-user based, re-consent the Neura Microsoft app for Teams scopes and
  refresh the MSAL cache. Phase 1 should treat Teams as blocked until the live 403 probes
  turn into 200s.

### Slack

Required by the org-brain plan:

- `users:read`
- `channels:read`
- `groups:read`
- `im:read`
- `mpim:read`

Observed:

- `users:read`, `channels:read`, `groups:read`, and `im:read` pass.
- `mpim:read` fails with `missing_scope`.
- The repo Slack manifest and OAuth helper defaults have been updated to include the
  Phase 1 ingest scopes, including `groups:read` and `mpim:read`.

Change made:

- `scripts/check-prerequisites.sh` now verifies `users:read`, public/private channel
  visibility, DM visibility, and MPIM visibility directly. It now fails until `mpim:read`
  is granted.

Human/admin action required:

- Reinstall or re-consent the Neura Slack app from the updated manifest/OAuth scopes so
  the production bot token is reissued with `mpim:read`.
- To generate the exact re-consent URL from local non-secret config, run
  `scripts/slack-reconsent-url.sh`. The helper prints an OAuth URL using the repo's Phase 1
  ingest scopes and does not read or print the Slack client secret.
- After Slack redirects back to the configured callback URL, copy either the full callback
  URL or the `code` query parameter and run
  `scripts/slack-reconsent-url.sh --exchange-code <code-or-callback-url>`. The helper extracts
  the code, exchanges it with Slack, verifies `mpim:read` is present, and updates
  `SLACK_BOT_TOKEN` in the local env file without printing the token value.

### Linear

Required:

- API access to the Neura workspace.
- Workspace/admin readiness for creating reviewed tickets later.

Observed:

- API key can read the viewer organization, teams, and users.
- `NEURA_LINEAR_WORKSPACE_ADMIN_CONFIRMED=true`.
- The probe could not independently verify admin role because the tested GraphQL fields do
  not expose a simple admin boolean for this API key.

Residual:

- Keep the manual marker as a gate unless a known Linear admin-read endpoint is added to
  the readiness script.

### GitHub

Required:

- GitHub App installed across Neura repos.
- Read PR, commit, review metadata.
- E2E sandbox access.

Observed:

- `neura` GitHub App is installed in `abhirupghosh` with `repository_selection=all`.
- Permissions include `contents:write`, `issues:write`, `pull_requests:write`,
  `metadata:read`, and `statuses:read`, which exceed the read-only PR Companion ingest
  requirement and allow planned bot comments.
- Events include `issue_comment`, `pull_request`, `pull_request_review`,
  `pull_request_review_comment`, and `push`.
- `abhirupghosh/neura-e2e-sandbox` is visible to the authenticated `gh` user with
  admin, push, and pull permissions.

Residual:

- App installation is ready. If Phase 2a requires using the app identity rather than the
  human `gh` identity for sandbox PR creation, add an installation-token smoke test after
  GitHub App credentials are present in production config or DB.

### Figma

Required:

- Personal/team access for Phase 1 Figma ingest.

Observed:

- `FIGMA_ACCESS_TOKEN` is present and `/v1/me` returns 200.
- `NEURA_FIGMA_TEAM_ACCESS_CONFIRMED=true`.
- No `FIGMA_TEAM_ID`, `FIGMA_PROJECT_ID`, or known test file key is configured.

Verdict:

- `NEURA_FIGMA_TEAM_ACCESS_CONFIRMED` is not sufficient by itself. It proves a human
  confirmation exists, but the live check only proves the PAT belongs to a valid Figma
  user. Team access can drift when the token owner loses access, when files move, or when
  the target team changes.

Human/admin action required:

- Add a non-secret `FIGMA_TEAM_ID` or known sandbox file key, then add a read-only probe
  for `/v1/teams/{team_id}/projects` or `/v1/files/{file_key}`.

### Railway

Required:

- API token/project readiness for Railway deploy ingest as an artifact source.

Observed:

- Local Railway CLI session is authenticated and linked to project `neura`,
  environment `production`.
- `RAILWAY_API_TOKEN` is present, but using it as `RAILWAY_TOKEN` fails with unauthorized
  or invalid-token errors. Railway GraphQL `me` also returned 403.

Human/admin action required:

- Replace or re-scope `RAILWAY_API_TOKEN` with a valid token that can read the Neura
  Neura production project metadata non-interactively.
- Add a token-based project metadata probe before Phase 1 Railway ingest starts.

### OpenRouter

Sources checked on 2026-05-10:

- https://openrouter.ai/docs/guides/privacy/data-collection
- https://openrouter.ai/docs/guides/privacy/provider-logging
- https://openrouter.ai/docs/guides/features/zdr
- https://openrouter.ai/docs/guides/routing/provider-selection

Observed:

- OpenRouter key is valid.
- OpenRouter docs say prompt/response content is not stored by OpenRouter unless private
  input/output logging or input/output product-improvement use is opted in.
- OpenRouter still stores request metadata such as token counts and latency.
- Provider policies vary by endpoint. OpenRouter exposes provider filtering with
  `data_collection: "deny"` and ZDR filtering with `provider: { "zdr": true }`.
- OpenRouter's default routing uses provider fallbacks unless disabled. This helps uptime,
  but it also means provider/data-policy controls must be explicit for customer content.
- `/api/v1/models` did not expose embedding-like models in this probe.

Verdict:

- Chat/model routing readiness is good enough for Phase 0 experiments.
- Customer-content embedding readiness is not green until the implementation either:
  1. proves OpenRouter supports the selected embedding endpoint with ZDR/data-collection
     filtering, or
  2. changes the plan to use direct OpenAI for embeddings first, with OpenRouter only for
     chat/completion workloads.

Required implementation policy:

- For ACL-governed org-brain corpus calls, set provider preferences explicitly:
  `data_collection: "deny"` and `zdr: true` where supported.
- Log the exact model/provider returned by OpenRouter per request.
- Pin embedding model names and store embedding model/version on every embedded chunk.
- Trigger reindex on explicit model change, provider policy change, or measurable retrieval
  eval drift. Do not silently float to "latest" for embeddings.
- Fallback policy: if OpenRouter embedding support is unavailable or fails policy checks,
  use direct OpenAI `text-embedding-3-large`/`text-embedding-3-small` via `OPENAI_API_KEY`
  or pause the enrichment queue. The OpenAI fallback key can see both embedding models.

### Better Auth E2E

Required:

- Production `neura-auth` allows disposable `codex-e2e-<timestamp>@abhirupghosh.com` users.
- `agent@abhirupghosh.com` exists with admin role.

Observed:

- `NEURA_BETTER_AUTH_TEST_USER_CREATION_CONFIRMED=true`.
- `NEURA_BETTER_AUTH_AGENT_ADMIN_CONFIRMED=true`.
- No live user creation was attempted in this spike because the task required non-mutating
  read/list checks only.

Residual:

- The next actual E2E gate should create and clean up a disposable Better Auth user using
  `docs/agent-e2e-testing.md`. This document only confirms that the readiness markers are set.

## Linear-Ready TODO Text

Not posted to Linear because this spike is constrained to non-destructive read/list checks
and no target issue was supplied.

Title:

```text
Phase 0 TODO 19 connector readiness blockers
```

Description:

```text
Connector readiness is not green for org-brain Phase 1+.

Blockers:
- Microsoft Graph app-token admin consent is not usable yet: client-credentials token has no app roles; Graph organization/users probes return 403. Delegated cache reads Outlook calendar/mail, but Teams chats and online meetings return 403.
- Slack bot is missing mpim:read. users:read, channels:read, groups:read, and im:read pass, but MPIM listing returns missing_scope. scripts/check-prerequisites.sh now fails on this gap.
- RAILWAY_API_TOKEN is present but invalid/unauthorized for token-based Railway CLI/API access. Local CLI session is linked, but non-interactive ingest token readiness is blocked.
- Figma PAT is valid, but NEURA_FIGMA_TEAM_ACCESS_CONFIRMED is only a manual marker. Add FIGMA_TEAM_ID or a sandbox file key and verify a read-only team/file probe.
- OpenRouter key is valid and docs expose ZDR/data_collection routing controls, but embedding readiness is unproven. /api/v1/models exposed no embedding-like model IDs. Use direct OpenAI embeddings or prove OpenRouter embedding endpoint + ZDR/data_collection enforcement before customer corpus ingestion.

Acceptance:
- Graph app/delegated consent probe returns 200 for Outlook + Teams required reads.
- Slack prerequisite script passes including mpim:read.
- Railway token probe succeeds without relying on local CLI login.
- Figma team/file read probe exists and passes.
- OpenRouter embedding provider decision is documented and tested with fallback behavior.
```
