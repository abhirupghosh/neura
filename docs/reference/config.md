---
doc_id: reference.config
title: Configuration & Secrets
section: reference
type: module
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-11-18'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Pydantic Settings — every environment variable neura reads, grouped
  by area (GitHub, Slack, AI providers, Postgres, Langfuse, ...). Secrets live in
  Infisical.
machine_summary: Settings class in src/neura/config.py; pydantic-settings reads from
  .env (dev) or environment (Infisical-injected in prod); fields documented inline
  with comments.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- config
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0014-infisical-secrets-management
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.webhook-github
  - api.webhook-linear
disclosure_group: reference
source_paths:
  md: docs/reference/config.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-11-18'
  author: claude-code
  change_type: updated
  summary: Added GITHUB_APP_CLIENT_SECRET and widened GITHUB_TOKEN_ENCRYPTION_KEY to the per-user GitHub App user access tokens (/api/github-user).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: OpenRouter settings replaced by AI_GATEWAY_API_KEY and the GPT-6 Luna model settings; zero data retention is always on (ADR-0029).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-reference-author
  change_type: updated
  summary: Authored content during Phase 2 of docs overhaul.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
---

# Config

Every environment variable neura reads. `Settings` is a Pydantic BaseSettings
class in [`src/neura/config.py`][src]; in dev it reads from `.env`; in prod
Infisical injects the same values via `infisical run --`.

## How to read a value

```bash
infisical secrets get GITHUB_WEBHOOK_SECRET --env=prod --plain
```

## How to set a value

```bash
infisical secrets set --env=prod KEY=value
```

Set on `prod` only — `dev` and `staging` import from `prod`.

## Required (production)

| Setting | Type | Purpose |
|---|---|---|
| `GITHUB_WEBHOOK_SECRET` | str (required) | HMAC for `/webhook/github`. |
| `AI_GATEWAY_API_KEY` | str | Vercel AI Gateway key — every LLM call ([ADR-0029](../decisions/0029-vercel-ai-gateway-gpt6.md)). |
| `SLACK_BOT_TOKEN` | str | Slack bot token. |
| `SLACK_SIGNING_SECRET` | str | Slack request signing. |

## GitHub

| Setting | Default | Purpose |
|---|---|---|
| `GITHUB_APP_ID` | `""` | GitHub App ID. |
| `GITHUB_APP_PRIVATE_KEY` | `""` | PEM private key (newlines escaped). |
| `GITHUB_APP_CLIENT_ID` | `""` | GitHub App client ID. |
| `GITHUB_APP_CLIENT_SECRET` | `""` | GitHub App client secret, env fallback for user access tokens ([`/api/github-user`](../api/github-user.md)) when `github_app_config` has none. |
| `GITHUB_APP_WEBHOOK_SECRET` | `""` | HMAC for GitHub App webhook (when distinct from `GITHUB_WEBHOOK_SECRET`). |
| `GITHUB_TOKEN_ENCRYPTION_KEY` | `""` | Fernet key for the GitHub App secrets in `github_app_config` and the per-user GitHub App user access tokens in `user_github_tokens`. |
| `REPO_OWNER` | `"abhirupghosh"` | Default repo owner. |
| `REPO_NAME` | `"platform"` | Default repo name. |

## Slack

| Setting | Default | Purpose |
|---|---|---|
| `SLACK_BOT_TOKEN` | `""` | Bot user OAuth token. |
| `SLACK_SIGNING_SECRET` | `""` | Slack signing secret for `/slack/events`. |
| `SLACK_APP_TOKEN` | `""` | Enables Slack Socket Mode when set. |
| `SLACK_USER_MAP` | `""` | JSON: Slack IDs to emails or `[canonical, ...aliases]`. |
| `SLACK_TOKEN_ENCRYPTION_KEY` | `""` | Fernet key. |
| `SLACK_OAUTH_REDIRECT_URI` | `""` | OAuth callback URL. |
| `SLACK_OAUTH_CLIENT_ID` / `SECRET` | `""` | OAuth client. |

## AI providers

| Setting | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | `""` | Anthropic API. |
| `OPENAI_API_KEY` | `""` | OpenAI direct (rare; prefer Codex MCP). |
| `AI_GATEWAY_API_KEY` | `""` | Vercel AI Gateway (chat, Slack, titles, to-do capture, sales extraction, jev). |
| `chat_title_model` | `"openai/gpt-6-luna"` | Chat title summaries. Chat/Slack defaults are fixed in `neura.llm.models` (`openai/gpt-6.1-sol`). |
| `chat_max_tool_calls` | `25` | Per-turn tool-call budget. |
| `TODO_CAPTURE_MODEL` | `"openai/gpt-6-luna"` | Slack to-do extraction model. |
| `SALES_EXTRACT_MODEL` | `"openai/gpt-6-luna"` | Sales field extraction model (was `SALES_KIMI_MODEL`). |
| `CLAUDE_CLI_PATH` | `"claude"` | Path to `claude` CLI binary. |

## Codex / Devin

| Setting | Default | Purpose |
|---|---|---|
| `CODEX_API_KEY` | `""` | Codex API-key mode. |
| `CODEX_TOKEN_ENCRYPTION_KEY` | `""` | Fernet for ChatGPT JWTs. |
| `DEVIN_TOKEN_ENCRYPTION_KEY` | `""` | Fernet for Devin API keys. |
| `NEURA_MEMORY_CREDENTIALS_ENABLED` | `false` | Enables admin storage/revoke API for encrypted Neura memory credentials and startup injection into the memory MCP runtime. |
| `NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY` | `""` | Fernet for encrypted Neura memory OAuth client secrets. |

## Postgres / Redis

| Setting | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `""` | Full DB URL (overrides POSTGRES_*). |
| `DATABASE_DIALECT` | `""` | Empty = auto-detect; `"postgres"` to force. |
| `POSTGRES_HOST` | `"localhost"` | Host. |
| `POSTGRES_PORT` | `5432` | Port. |
| `POSTGRES_USER` | `"neura"` | User. |
| `POSTGRES_PASSWORD` | `""` | Password. |
| `POSTGRES_DATABASE` | `"neura"` | DB name. |
| `POSTGRES_SSL` | `""` | SSL mode (`require`, `disable`). |
| `REDIS_URL` | `"redis://localhost:6379"` | Redis. |
| `REDIS_KEY_PREFIX` | `""` | Prefix for namespacing in shared Redis. |

## Linear

| Setting | Default | Purpose |
|---|---|---|
| `LINEAR_API_KEY` | `""` | Linear MCP key (admin). |
| `LINEAR_TEAM_ID` | `""` | Default team. |
| `LINEAR_WEBHOOK_SECRET` | `""` | HMAC for `/webhook/linear`. |
| `LINEAR_TOKEN_ENCRYPTION_KEY` | `""` | Fernet for OAuth tokens. |
| `LINEAR_OAUTH_REDIRECT_URI` / `CLIENT_ID` / `CLIENT_SECRET` | `""` | OAuth client. |

## Langfuse / Sentry / Greptile

| Setting | Default | Purpose |
|---|---|---|
| `LANGFUSE_ENABLED` | `True` | Master switch. |
| `LANGFUSE_PUBLIC_KEY` / `SECRET_KEY` / `HOST` / `BASE_URL` | `""` | Langfuse server. |
| `LANGFUSE_TRACING_ENVIRONMENT` | `"development"` | Trace tag. |
| `LANGFUSE_SAMPLE_RATE` | `1.0` | 0.0-1.0 sample rate. |
| `LANGFUSE_TIMEOUT_SECONDS` | `10` | Send timeout. |
| `SENTRY_DSN` / `ORG` / `AUTH_TOKEN` | `""` | Sentry. |
| `GREPTILE_API_KEY` | `""` | Greptile MCP. |

## Cloudflare R2 (PR evidence)

| Setting | Default | Purpose |
|---|---|---|
| `R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY` | `""` | R2 credentials. |
| `R2_ENDPOINT_URL` | `""` | Authenticated S3-compatible API endpoint, for example `https://<account-id>.r2.cloudflarestorage.com`. Not browser-safe. |
| `R2_PUBLIC_BASE_URL` | `""` | Optional browser-safe public bucket URL or custom domain. Leave empty for private buckets and presigned display URLs. |

## Networking + auth

| Setting | Default | Purpose |
|---|---|---|
| `PORT` | `7891` | Frontend port reference. |
| `BACKEND_PORT` | `7892` | API port. |
| `ALLOWED_IPS` | `""` | Comma-separated CIDRs; empty = rely on HMAC. |
| `API_AUTH_TOKEN` | `""` | Shared bearer for `/api/`. Empty = auth disabled. |
| `FRONTEND_URL` | `""` | Full frontend origin (for CORS). |

## Agent runtime

| Setting | Default | Purpose |
|---|---|---|
| `AGENT_SLOT` | `""` | Slot ID (empty = production). |
| `AGENT_BROWSER_PATH` | `"agent-browser"` | CLI binary path. |
| `WEBHOOK_FANOUT_ENABLED` | `True` | Master switch for fanout. |
| `WORKER_PORT` | `8001` | Worker process port. |
| `WORKTREE_ID` | `""` | Set by agent runtime. |
| `BROWSER_TEST_ENCRYPTION_KEY` | `""` | Fernet for browser-test credentials. |

## Misc

| Setting | Default | Purpose |
|---|---|---|
| `NOTION_TOKEN` | `""` | Notion internal connection token. |
| `NOTION_TOKEN_ENCRYPTION_KEY` | `""` | Fernet key for encrypting project-scoped Notion tokens. |
| `FIGMA_ACCESS_TOKEN` / `TEAM_ID` / `PROJECT_IDS` / `FILE_KEYS` | `""` | Figma reads. |
| `MICROSOFT_GRAPH_WEBHOOK_CLIENT_STATE` | `""` | Validates Graph webhooks. |
| `RAILWAY_API_TOKEN` / `PROJECT_ID` / `ENVIRONMENT_ID` / `SERVICE_IDS` | `""` | Railway ops. |
| `PHASE1_POLLING_ENABLED` | `True` | Phase 1 polling flag. |
| `NEURA_SKIP_DB_LIFESPAN` | `False` | Skip DB lifespan in some test modes. |
| `LOG_LEVEL` | `"INFO"` | structlog level. |

## Governing decisions

- [ADR-0014 — Infisical secrets management](../decisions/0014-infisical-secrets.md)

[src]: ../../src/neura/config.py
