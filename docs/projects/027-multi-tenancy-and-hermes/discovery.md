---
doc_id: projects.027-multi-tenancy-and-hermes.discovery
title: 027. Multi-Tenancy and Hermes Personalization Discovery
section: projects
type: discovery
doc_kind: project_discovery
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-06-15'
last_updated: '2026-06-16'
last_reviewed_at: '2026-06-16'
review_due_at: '2026-06-22'
review_cadence: 7d
human_summary: Discovery for making Neura multi-tenant and bridging Neura to the Hermes/Gbrain personalization
  system on this VM.
machine_summary: Maps Neura's existing tenant/RLS scaffold, personalization primitives, MCP seams, project
  integration fan-out, encrypted credential pattern, verified Hermes/Gbrain local interfaces, and later
  human-approved schedule-adoption plus data-residency decisions.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- architect
- reviewer
systems:
- tenant-isolation
- org-brain
- mcp
- hermes
- gbrain
related_docs:
  implements: []
  depends_on:
  - decisions.0004-better-auth-and-per-user-tokens
  - decisions.0005-postgres-with-rls-for-multitenancy
  - decisions.0023-telemetry-analytics-substrate
  - decisions.0026-multi-binding-project-integrations
  governed_by:
  - architecture.tenant-context-propagation
  - architecture.org-brain
  verified_by:
  - runbooks.rls-verification
  supersedes: []
  superseded_by: []
  related_to:
  - reference.mcp.router
disclosure_group: project
source_paths:
  md: docs/projects/027-multi-tenancy-and-hermes/discovery.md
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
- date: '2026-06-15'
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

# 027. Multi-Tenancy and Hermes Personalization Discovery

Discovery date: 2026-06-15. Branch: `docs/multi-tenancy-hermes-discovery`.
This is discovery only. Do not treat this document as an approved design or implementation plan.

## Executive Summary

Neura already chose the right broad tenant-isolation direction in ADR-0005: row-level security on tenant-scoped rows, keyed by transaction-local Postgres GUCs. The current implementation is still single-tenant in practice because request-time tenant resolution is hardcoded to `platform`, most OLTP tables predate the tenant/RLS scaffold, and many repository paths still use raw `_execute` transactions without tenant context.

Hermes/Gbrain is present on this VM and exposes two integration shapes:

- `gbrain` CLI at `/home/abhirup/.bun/bin/gbrain`, backed by a Postgres `GBRAIN_DATABASE_URL` in the environment.
- Gbrain MCP operations via `gbrain serve --http --port <port>` with OAuth 2.1 support, but no HTTP Gbrain server, OAuth client, or MCP request log is currently provisioned on this VM.

The cleanest future seam is therefore: Neura consumes Hermes/Gbrain as an MCP client for read/delegation operations, and uses a separate ingestion job for selected Gbrain data replicated into Neura-owned stores. Direct DB reads from Gbrain should be avoided except for one-off migration/spike diagnostics because they bypass OAuth scopes and audit.

## Discovery Method

Read first:

- `CLAUDE.md`
- `src/neura/db/tenant_context.py`
- migrations `028`, `029`, `030`, `032`, `037`, `052`, `058`
- ADRs `0004`, `0005`, `0023`, `0026`
- docs CLI reading plan via `/home/abhirup/.hermes/bin/uv run neura docs plan ...`
- docs CLI reads for `runbooks.rls-verification` and `architecture.tenant-context-propagation`

Verified on the VM:

- `gbrain --help`, `gbrain doctor --json --fast`, `gbrain --tools-json`
- `gbrain sources list`, `gbrain stats`, `gbrain search`, `gbrain query`
- Postgres catalog reads against the Gbrain DB using the existing environment, without printing credentials
- `hermes --help`, `hermes mcp list`, process table, listening sockets

GitNexus note: `.mcp.json` configures GitNexus, but this Codex session did not expose GitNexus MCP tools. The CLI fallback reported "Repository not indexed"; `npx -y gitnexus@1.5.3 analyze` exited non-zero and did not register the repo. No implementation edits were made, so symbol impact analysis was not required for code changes.

## Neura: Existing Tenancy Scaffold

Core tenant helper: `src/neura/db/tenant_context.py`.

- `DEFAULT_TENANT_ID = "platform"`.
- GUCs: `app.current_tenant_id`, `app.current_owner_user_id`.
- `tenant_scope(conn, tenant_id, owner_user_id=None)` requires an active transaction, then sets both GUCs with `set_config(..., true)`.
- `with_tenant(pool, tenant_id=DEFAULT_TENANT_ID, owner_user_id=None)` acquires an asyncpg connection, opens a transaction, applies tenant context, and yields the connection.
- MySQL path is a no-op, but production docs now treat Postgres as the active path.

Request source today:

- `TenantContextMiddleware` in `src/neura/server/middleware.py` sets `request.state.tenant_id` to the default only.
- It does not inspect Better Auth, bearer token identity, project membership, subdomain, headers, or any `tenants` table.
- `src/neura/server/app.py` has a local `_get_tenant_id(request)` fallback that returns request state or literal `"platform"`.

Existing auth/membership primitives that could feed future tenant identity:

- `users` table: user id, email, role, active flag, API token.
- Better Auth proxy identity is mapped into `request.state.user` by `api_auth_dependency`.
- `project_members` maps users to projects, not tenants.
- `user_identity_links` maps a Neura user to external provider person identities, currently provider-open but not tenant-aware.

## Neura: RLS Coverage Verified From Migrations

Covered by migration `029_org_brain_rls`:

- Tenant scoped: `source_acl_state`, `entities`, `edges`, `entity_audit_log`, `person_identifier`, `projection_dependency`, `ambiguous_reference`, `redactions`, `fact_schema`, `typed_facts`, `ingest_events`, `enrich_queue`.
- Tenant scoped with extra check: `retrieval_audit_log` requires both `tenant_id` and `asker_tenant_id` to match the current tenant GUC.
- Personal scoped: `entities_personal`, `edges_personal` require both tenant and owner-user GUCs.

Covered by migration `030_meeting_user_preferences`:

- `meeting_user_preferences`
- `meeting_brief_deliveries`

Important correction to the prompt's assumptions:

- `032_edges_pr_linear_lookup_index` does not add RLS; it adds an index on `edges`.
- `037_agent_orchestrator` does not add RLS. It creates the `agent_orchestrator` schema and a nullable `tenant_id` on `ticket_claim`; the checked-in schema reference says "no RLS in v1." This is a tenant-isolation gap, not completed scaffold.

Known not covered by the org-brain RLS migration, per `architecture.tenant-context-propagation.md`:

- `users`
- `projects`
- `project_members`
- `project_integrations`
- conversations/messages
- token/config tables
- telemetry DB tables
- design-system DB tables
- agent-workbench tables
- most legacy OLTP repositories using `BaseRepository._execute`

## Neura: Personalization Primitives

Org-brain schema, migration `028_org_brain_schema`:

- Entity registry: `entities`, `person_identifier`.
- Relationship graph: `edges`, `edges_personal`.
- Personal encrypted tier: `entities_personal` and `edges_personal` include `owner_user_id`, ciphertext columns, and source metadata.
- Fact store: `fact_schema`, `typed_facts`.
- Event/audit: `ingest_events`, `entity_audit_log`, `retrieval_audit_log`.
- ACL and visibility: `source_acl_state`, `visibility_scope`, `redactions`.
- Projection invalidation: `projection_dependency`, `ambiguous_reference`, `enrich_queue`.

Runtime/read primitives:

- `EntityReadRepository.get_entity(...)` reads `entities` through `with_tenant(...)` and strips private property keys before returning public properties.
- `_visible_to_asker(...)` performs additional visibility filtering from `visibility_scope`.
- `PersonIdentityRepository` and `AdminPurgeRepository` have tenant-aware paths and owner-aware personal-table paths.
- `meeting_user_preferences` provides per-tenant/per-user preferences.
- Legacy `UserMemoryStore` supports per-user memory by `scope='user'`, but it is not tenant-aware and still names MySQL in comments.

## Neura: Integration and Extensibility Seams

MCP client seam:

- `src/neura/mcp/server_config.py` loads YAML configs from `mcp_servers/*.yaml`, supports `http` and `stdio`, resolves `${VAR}` and `${VAR:-default}` from env or module overrides.
- `src/neura/mcp/client_manager.py` starts transports, discovers tools, and calls tools through `tools/call`.
- `src/neura/mcp/registry.py` caches tool lists in memory and Redis for 300 seconds.
- Existing HTTP configs include Linear, Greptile, Sentry, and loopback Neura MCP servers.

Hosted MCP surfaces:

- `/mcp/design-system`
- `/mcp/pr-evidence`
- `/mcp/agent-memory`

Project integration seam:

- ADR-0026 and migration `058` make `project_integrations` multi-binding with no primary integration.
- This is the correct pattern for tenant/project-level Hermes bindings: model bindings as rows, not singleton columns.

Encrypted-at-rest credential pattern:

- Migration `052_user_codex_auth` creates `user_codex_auth`.
- `UserCodexAuthRepository` stores ciphertext only, soft-revokes rows, and guards refresh write-back by `last_refresh`.
- `api_codex_credentials.py` requires per-user auth and explicit consent before storing credentials.
- Hermes/Gbrain client credentials should mirror this pattern rather than living in plaintext config or project integration JSON.

## Hermes/Gbrain: Verified Local State

Processes:

- Hermes agent process running from `/home/abhirup/.hermes/hermes-agent/venv/bin/hermes`.
- Hermes gateway running via `python -m hermes_cli.main gateway run --replace`.
- A cron-launched Hermes worker was active during discovery for Product Meetings autofill.

Configured Hermes MCP clients:

- `hermes mcp list` shows only `circleback` enabled.
- No Gbrain MCP client is configured in Hermes at this moment.

Gbrain CLI:

- Binary: `/home/abhirup/.bun/bin/gbrain`.
- Version from help: `0.42.26.0`.
- DB URL source: `GBRAIN_DATABASE_URL` environment variable. Credential value was not copied into this doc.
- `gbrain call whoami '{}'` returns local transport with no scopes.

Gbrain source and size:

- `gbrain sources list`: one `default` federated source at `/home/abhirup/company-brain`, last sync `2026-06-15T00:03:47.919Z`.
- `gbrain stats`: 3153 pages, 25971 chunks, 25971 embeddings, 3916 links, 53120 timeline entries.
- Top page types include `github-pr-source`, `linear-issue-source`, `concept`, `note`, `person`, `project`, and `slack`.

Observed latency:

- `gbrain search "Neura tenant"`: about 1.14 seconds wall-clock.
- `gbrain query "What does the brain know about Neura multi tenancy?" --no-expand`: about 1.02 seconds wall-clock.
- These are local CLI timings, not HTTP MCP timings.

Gbrain health:

- `gbrain doctor --json --fast` returned unhealthy score 70.
- Brain checks were 100; main issues were skill resolver/conformance warnings and skipped DB checks due to `--fast`.
- This does not block read bridge exploration, but it should be tracked before production reliance.

Gbrain Postgres tables observed:

- Core knowledge: `pages`, `content_chunks`, `links`, `timeline_entries`, `tags`, `raw_data`, `files`.
- Hot memory/facts: `facts`, `takes`, `take_proposals`, calibration tables.
- Code graph: `code_edges_chunk`, `code_edges_symbol`, `code_traversal_cache`.
- Jobs/delegation: `minion_jobs`, `minion_inbox`, `subagent_messages`, `subagent_tool_executions`, budget tables.
- MCP/auth/audit: `oauth_clients`, `oauth_tokens`, `access_tokens`, `mcp_request_log`, `mcp_spend_log`.

Gbrain access policy observed:

- `pg_policies` returned zero rows. Gbrain is not enforcing tenant/source isolation with Postgres RLS.
- `oauth_clients` has source-binding and budget columns: `source_id`, `federated_read`, `bound_tools`, `bound_source_id`, `bound_brain_id`, `bound_slug_prefixes`, `bound_max_concurrent`, `budget_usd_per_day`.
- `mcp_request_log` exists with `operation`, `latency_ms`, `status`, params, and error fields.
- At discovery time, `oauth_clients`, `access_tokens`, and `mcp_request_log` were empty. No Neura client has been registered yet.

Gbrain MCP/tool surface from `gbrain --tools-json`:

- Page operations: `get_page`, `put_page`, `delete_page`, `list_pages`, `restore_page`.
- Retrieval: `search`, `query`, `search_by_image`, `find_experts`, `get_recent_salience`, `find_anomalies`, `think`.
- Graph/timeline: `add_link`, `remove_link`, `get_links`, `get_backlinks`, `traverse_graph`, `add_timeline_entry`, `get_timeline`.
- Facts/hot memory: `extract_facts`, `recall`, `forget_fact`, `find_contradictions`, `find_trajectory`.
- Jobs/delegation: `submit_job`, `get_job`, `list_jobs`, `submit_agent`.
- Code intelligence: `code_def`, `code_refs`, `code_callers`, `code_callees`, `code_blast`, `code_flow`.
- Schema: `get_active_schema_pack`, `schema_stats`, `schema_lint`, `schema_graph`, `schema_apply_mutations`.
- Identity/audit: `whoami`, `get_brain_identity`, `run_doctor`.

Gbrain docs recommend:

- Use HTTP MCP plus OAuth for MCP-equivalent ops such as search/query/page/facts/delegation.
- Use local CLI or shell jobs only for `localOnly` operations such as sync/embed/extract/dream/doctor/autopilot/init/secrets.
- Do not pass secrets in job `env`; use `inherit` when submitting shell jobs.

## Integration Seams

Best seam for read/personalization:

- Add a `gbrain` MCP server config to Neura using HTTP transport, OAuth bearer headers, and per-tenant/per-user credentials loaded from encrypted storage.
- Treat Gbrain as a remote intelligence/retrieval provider with strict timeouts and graceful degradation.

Best seam for ingestion:

- Pull selected Gbrain pages/facts/timeline entries into Neura's `org_brain` tables using an explicit ingestion job.
- Store provenance: source brain id, source id, source slug, source row id or content hash, retrieved_at, visibility/data-residency classification.
- Key imported data by Neura `tenant_id` and optional `owner_user_id`.

Best seam for outsourcing intelligence:

- Use Gbrain `query`, `think`, `find_experts`, `recall`, and potentially `submit_agent` through MCP.
- Do not let Gbrain directly mutate Neura.
- Persist only data allowed by the approved Neura residency boundary: large files/artifacts in Neura-hosted S3; structured records, metadata, indexes, citations, audit state, and smaller normalized content in Neura DBs; secrets encrypted; provenance and retention policy applied.

## Resolved Human Decisions

- Adoption-candidate schedules should migrate into Neura-owned automation rows. The migration path must preserve provenance, keep observed-only and needs-review schedules non-mutating, and keep adopted rows non-runnable until an explicit Neura execution handoff validates exactly one execution target.
- Neura data residency is approved for the unified intelligence layer. Large files/artifacts may reside in Neura-hosted S3; structured records, metadata, indexes, citations, audit state, and smaller normalized content may reside in Neura DBs. Secrets remain encrypted, provenance remains attached, retention policy applies, and product surfaces stay provider-neutral.

## Risks

- Tenant identity is unresolved. The current user/project model cannot answer "which tenant is this request for" without a new tenant membership source.
- RLS coverage is partial. Org-brain tables are covered; most OLTP tables are not.
- Repository context is inconsistent. Some protected paths use `with_tenant`; many legacy paths use `BaseRepository._execute`.
- Prompt ground-truth mismatch: `agent_orchestrator` is not RLS-protected today despite the prompt listing it as protected.
- Design-system DB is explicitly single-tenant today. Tenant scoping it may contradict current schema docs unless the decision says it remains global.
- Telemetry DB is a separate Timescale substrate and has logical, not FK/RLS, links to users.
- Direct Gbrain DB reads would bypass Gbrain OAuth scopes and audit.
- Gbrain has no active OAuth clients/logs yet. Production use requires client registration and secret handling before any Neura runtime dependency.
- Gbrain has no Postgres RLS. Its source scoping is application/OAuth-layer only.
- Latency budget is unknown. Local CLI reads are about one second; HTTP MCP plus LLM-bearing `think`/`submit_agent` will be slower.
- Data residency/privacy policy is approved, but each ingestion path still needs concrete provenance, retention, redaction, and storage-class enforcement before persisting memory-derived content.
- Failure posture is undefined. Neura needs timeouts, circuit breakers, stale cache behavior, and provider-neutral unavailable UX before synchronous use.

## Resolved Review Questions

- Data residency for internal Neura scope is approved: large files/artifacts may reside in Neura-hosted S3; structured records, metadata, indexes, citations, audit state, and smaller normalized content may reside in Neura DBs, with encrypted secrets, provenance, retention, and provider-neutral product surfaces.

## Questions for Human Review

1. What is the authoritative tenant source at request time: user membership, organization table, auth subject/domain, subdomain, project, or explicit workspace selector?
2. Should a user be allowed to belong to multiple tenants concurrently? If yes, what selects the active tenant for browser/API/MCP calls?
3. Is the design-system DB global across tenants, tenant-partitioned, or forked per tenant only for white-label customers?
4. Should telemetry be tenant-scoped at ingest, or remain user/repo-scoped with tenant derived in read models?
5. Which Hermes/Gbrain operations may run synchronously inside a user request, and what is the latency budget?
6. Should Neura call Hermes the agent, Gbrain the memory server, or both? If both, what is delegated to each?
7. Should Hermes/Gbrain credentials be tenant-level service credentials, per-user credentials, or both?
8. What is the first second tenant to onboard end-to-end, and what data sources must be included for that tenant?

## Recommended Next Artifacts

After this discovery is reviewed:

1. ADR-0027: multi-tenancy isolation model.
2. ADR-0028: Hermes personalization bridge.
3. Phase plan with feature flags and rollout gates.
4. Optional vertical spike: Neura MCP client calls local Gbrain HTTP MCP for one read-only personalized response, scoped to one tenant and one user, with persistence disabled except for audit/latency logs.
