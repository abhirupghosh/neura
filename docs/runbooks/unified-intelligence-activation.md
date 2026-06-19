---
doc_id: runbooks.unified-intelligence-activation
title: Unified Intelligence Activation
section: runbooks
type: runbook
doc_kind: runbook
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-06-16'
last_updated: '2026-06-19'
last_reviewed_at: '2026-06-16'
review_due_at: '2026-07-16'
review_cadence: 30d
human_summary: Operator runbook for enabling the unified Neura intelligence, memory, source-refresh, Slack control, and schedule-adoption surfaces behind feature flags.
machine_summary: JSON activation evidence and procedure for PR 289 unified intelligence rollout covering feature flag order, Infisical and encrypted credential provisioning, source-refresh worker verification, Neura-owned schedule adoption, schedule execution handoff, Slack controls, deployment-status and Railway watch-pattern evidence, data-residency boundaries, and rollback.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- neura-intelligence
- slack-control
- source-ingestion
- automation
- memory
related_docs:
  implements:
  - projects.027-multi-tenancy-and-hermes.decision-readiness
  depends_on:
  - runbooks.infisical-railway-sync
  - runbooks.production-deploy
  - runbooks.production-rollback
  - projects.027-multi-tenancy-and-hermes.execution-log
  governed_by:
  - decisions.0014-infisical-secrets-management
  - decisions.0026-multi-binding-project-integrations
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.secret-rotation
  - runbooks.docs-ci-gate
disclosure_group: procedure
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-06-19'
  author: codex
  change_type: updated
  summary: Documented commit-status API input for deployment-status evidence export so operators do not need jq.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-19'
  author: codex
  change_type: updated
  summary: Added Railway watch-pattern verification guidance for docs-only no-op and share-service deploy changesets.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-19'
  author: codex
  change_type: updated
  summary: Added sanitized share watch-pattern evidence to the deployment-status evidence packet.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-16'
  author: codex
  change_type: created
  summary: Added the activation procedure for the feature-flagged unified intelligence rollout after schedule-adoption and data-residency approvals.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-16'
  author: codex
  change_type: updated
  summary: Added the operator activation evidence packet after human approvals for schedule adoption and data residency were resolved.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-16'
  author: codex
  change_type: updated
  summary: Documented the JSON activation preflight output as the evidence packet input.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-16'
  author: codex
  change_type: updated
  summary: Added machine-checkable schedule-adoption-complete and data-residency evidence activation gates.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-16'
  author: codex
  change_type: updated
  summary: Added bounded Calendar source-refresh activation guidance through the worker-backed manual request path.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-16'
  author: codex
  change_type: updated
  summary: Added bounded meeting source-refresh activation guidance through the worker-backed manual request path.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-16'
  author: codex
  change_type: updated
  summary: Documented the no-token deployment smoke check for API reachability and the unauthenticated knowledge auth boundary.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-16'
  author: codex
  change_type: updated
  summary: Documented that manual source-refresh requests are schema-limited to worker-backed sources.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-16'
  author: codex
  change_type: updated
  summary: Documented that data-residency evidence schema failures do not echo unsupported operator-provided fields or values.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-16'
  author: codex
  change_type: updated
  summary: Added a machine-checkable credential-sync evidence gate for Infisical/Railway rollout proof.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-16'
  author: codex
  change_type: updated
  summary: Added a machine-checkable source-refresh result evidence gate for worker-backed parity runs.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-19'
  author: codex
  change_type: updated
  summary: Added a machine-checkable deployment-status evidence gate for Railway service readiness without copying deployment URLs or logs.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-16'
  author: codex
  change_type: updated
  summary: Documented optional meeting participant-domain scoping for bounded meeting source refresh.
  content_changed: true
  reviewers: []
  related_pr: '289'
order: 108
summary: Operator runbook for enabling the unified Neura intelligence, memory, source-refresh, Slack control, and schedule-adoption surfaces behind feature flags.
source_paths:
  md: docs/runbooks/unified-intelligence-activation.md
  html: docs/runbooks/unified-intelligence-activation.html
---

# Unified Intelligence Activation

> **Read when:** you are enabling or rolling back Neura's unified intelligence, memory, source-refresh, Slack control, or schedule-adoption surfaces in production.

> **Companion HTML:** [unified-intelligence-activation.html](unified-intelligence-activation.html)

## Scope

This runbook covers the feature-flagged activation path for the internal Neura rollout of Neura's unified intelligence control plane.

It includes:

- Neura-native Slack control for status, sources, memory readiness, activity, review queue, schedules, and source refresh.
- Memory query readiness through Neura's existing MCP client seam and encrypted credential store.
- Source-refresh controls for Neura-owned automation rows.
- Bounded manual source refresh for GitHub, Linear, selected-page Notion, Slack access metadata, Calendar events, and meeting metadata through the source-refresh worker.
- Adoption-candidate schedules migrating into Neura-owned automation rows.
- Schedule execution handoff from hidden adoption markers to explicit runnable Neura execution rows.
- Data-residency boundaries for files, structured records, indexes, citations, audit state, and provider-neutral product surfaces.

It does not cover multi-tenant product rollout. The current activation assumption is internal Neura only, with all new mutable behavior default-off until the flags below are explicitly enabled.

## Severity

- **SEV-3** - A read-only intelligence or Slack status surface is unavailable. Keep mutable flags off and debug the missing dependency.
- **SEV-2** - Source-refresh, schedule adoption, or handoff controls are enabled but return unavailable, ambiguous, or not configured for a production operator.
- **SEV-1** - A control mutates the wrong schedule/source, persists unauthorized content, leaks a credential, or exposes implementation/provider names in a user-facing product surface. Disable mutable flags immediately and follow [production-rollback.md](production-rollback.md) if a deploy caused it.

## Prerequisites

- PR #289 or its successor has deployed to `neura-api`, `neura-worker`, and `neura-frontend`; include `neura-share` when public document sharing is part of the rollout or the PR touched the share service.
- Alembic migrations have run successfully in production.
- Infisical is the source of truth for environment variables; Railway is synchronized through [infisical-railway-sync.md](infisical-railway-sync.md).
- The operator has an active Neura admin user mapped to the Slack identity being used.
- Slack app events and `/neura` slash handling are configured in the existing Slack app/Bolt path.
- Source integrations are configured through Neura project integrations:
  - GitHub App installation and project repo bindings.
  - Linear project bindings; team-only refresh is intentionally rejected.
  - Notion project bindings with selected page ids and encrypted project token storage.
- Calendar source refresh uses `OUTLOOK_GRAPH_ACCESS_TOKEN` from Infisical on `neura-worker` and an explicit Microsoft Graph user id in `calendar_user_id` on the Neura-owned `source_refresh` row. Do not use `me` for scheduled worker-backed rows.
- Meeting source refresh uses `CIRCLEBACK_MCP_ACCESS_TOKEN` or `CIRCLEBACK_ACCESS_TOKEN` from Infisical on `neura-worker`, optionally with `CIRCLEBACK_MCP_URL` when the provider endpoint changes. Do not mount or read Hermes local token files from Neura.
- Memory service credentials are available through Infisical or will be stored through Neura's encrypted credential API.
- Adoption candidates have been reviewed in the Schedule Ownership panel or `GET /api/knowledge/schedules`.
- Any approved source schedule to be adopted has exactly one planned Neura execution target before handoff.

Do not paste secrets into Slack, logs, issue comments, or local shell history. Store secrets in Infisical or through the encrypted Neura credential API.

## Data Residency Rules

Human approval is resolved for this rollout:

- Adoption-candidate schedules should migrate into Neura-owned automation rows.
- Large files and artifacts may reside in Neura-hosted S3.
- Structured records, metadata, indexes, citations, audit state, and smaller normalized content may reside in Neura databases.
- Secrets stay encrypted at rest.
- Provenance and audit metadata must be preserved.
- Retention policy applies to stored records and artifacts.
- Product surfaces stay provider-neutral. User-facing Neura UI and Slack copy should say Knowledge, Memory, Activity, Sources, Schedules, Review Queue, Briefs, and Automations rather than naming backing implementations.

## Activation Order

Enable in this order. Stop at the first unexpected result.

### 1. Read-only Control Plane

Set these through Infisical and sync to Railway:

```bash
NEURA_INTELLIGENCE_ENABLED=true
NEURA_SLACK_CONTROL_ENABLED=true
NEURA_SLACK_CONTROL_ALLOWED_EMAIL_DOMAINS=abhirupghosh.com
```

Redeploy `neura-api` and `neura-frontend` if Railway does not restart automatically.

Verify:

```bash
curl -fsS "$NEURA_API_URL/api/knowledge/status" \
  -H "Authorization: Bearer $NEURA_USER_TOKEN" | jq '.flags'
```

Expected observation:

- `intelligence` is true.
- Mutable control flags may still be false.
- Product text is Neura-native and contains no credentials, local paths, raw automation ids, or run ids.

In Slack, verify as an admin:

```text
/neura status
/neura sources
/neura activity
/neura admin controls
```

Expected observation:

- Responses are ephemeral or scoped to the requesting channel behavior configured for the Slack app.
- Non-admin users cannot see hidden admin controls.
- Unknown commands return help instead of entering source ingestion.

If an operator bearer token is not available yet, run the no-token deployment smoke first:

```bash
NEURA_API_URL="$NEURA_API_URL" \
  uv run python scripts/check-unified-intelligence-readiness.py \
  --unauthenticated-smoke
```

Expected observation:

- `/health` passes.
- `/api/knowledge/status` rejects unauthenticated requests.
- This check does not replace the authenticated preflight; it proves only API reachability and the unauthenticated auth boundary.

For a repeatable read-only API preflight, run:

```bash
NEURA_API_URL="$NEURA_API_URL" NEURA_ADMIN_TOKEN="$NEURA_ADMIN_TOKEN" \
  uv run python scripts/check-unified-intelligence-readiness.py
```

Expected observation:

- `status`, `sources`, `store`, `activity`, `review`, `conversations`, `reasoning`, and `briefs` pass after read-only controls are enabled.
- `schedules` and `memory_credentials` may report disabled until their flags are enabled.
- The report fails if a required endpoint reports unavailable metadata or leaks raw automation/run ids, local paths, secrets, backing implementation names, or other blocked metadata.
- Source-refresh activation checks are opt-in and should be required only after source/schedule visibility and Neura-owned schedule rows are present.

### 2. Memory Readiness

If using environment-backed runtime credentials, set the MCP server/tool names plus OAuth values through Infisical:

```bash
NEURA_MEMORY_QUERY_ENABLED=true
NEURA_MEMORY_MCP_SERVER_NAME=neura-memory
NEURA_MEMORY_MCP_TOOL_NAME=query
```

Only set OAuth URL, client id, client secret, and scope in Infisical. Do not put those values in this runbook or Slack.

If using Neura's encrypted credential store, set:

```bash
NEURA_MEMORY_CREDENTIALS_ENABLED=true
NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY=<fernet-key-from-infisical>
```

Store or rotate the credential through the admin API:

```bash
curl -fsS -X POST "$NEURA_API_URL/api/knowledge/memory/credentials" \
  -H "Authorization: Bearer $NEURA_ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  --data @/path/to/local-redacted-memory-credential.json
```

Expected observation:

- API and Slack responses show only configured/revoked state, timestamp metadata, policy status, and bounded client-id suffixes.
- Token URL, client secret, full client id, raw scopes, provider payloads, ciphertext, and access tokens do not appear in API, Slack, logs, or browser responses.

Verify:

```text
/neura memory
/neura memory credentials
```

If memory queries time out or return unavailable, keep source refresh and schedule handoff disabled. Readiness failures should not block read-only status rollout.

To require memory credential readiness in the API preflight:

```bash
NEURA_API_URL="$NEURA_API_URL" NEURA_ADMIN_TOKEN="$NEURA_ADMIN_TOKEN" \
  uv run python scripts/check-unified-intelligence-readiness.py \
  --require memory-credentials
```

### 3. Source And Schedule Controls

Enable source/schedule visibility before mutable controls:

```bash
NEURA_SCHEDULE_RECONCILIATION_ENABLED=true
NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=<infisical-managed-path>
```

Optional output metadata visibility:

```bash
NEURA_MANAGED_AUTOMATION_OUTPUTS_ENABLED=true
NEURA_MANAGED_AUTOMATION_OUTPUTS_PATH=<infisical-managed-path>
```

Verify:

```bash
curl -fsS "$NEURA_API_URL/api/knowledge/schedules" \
  -H "Authorization: Bearer $NEURA_ADMIN_TOKEN" | jq '.summary'
```

Expected observation:

- Schedules are classified as Neura controlled, observed only, adoption candidate, or needs review.
- Adoption candidates preserve provenance but are not mutated yet.
- Raw scheduler commands, prompts, env values, local paths, provider ids, automation ids, and run ids are not exposed.

In Slack:

```text
/neura schedules
/neura sources
```

To require schedule readiness in the API preflight:

```bash
NEURA_API_URL="$NEURA_API_URL" NEURA_ADMIN_TOKEN="$NEURA_ADMIN_TOKEN" \
  uv run python scripts/check-unified-intelligence-readiness.py \
  --require schedules
```

### 4. Source Refresh Queue

Enable mutable source-refresh queueing only after the source-refresh automation rows exist and the worker is deployed:

```bash
AUTOMATIONS_ENABLED=true
NEURA_SLACK_SOURCE_REFRESH_ENABLED=true
```

Ensure `neura-worker` is running the arq worker with `process_source_refresh_requests` registered. The worker cron polls manual refresh requests every five minutes, but returns disabled unless both flags above are true.

Create or verify Neura-owned `source_refresh` automation rows:

- `kind`: `source_refresh`
- `kind_version`: `1`
- `inputs.source_key` or `inputs.source_keys`: explicit Neura source key.
- `inputs.ingest_mode`: `manual_request` only for GitHub, Linear, selected-page Notion, Slack access-metadata, Calendar, or meeting-metadata execution.
- The `source_refresh` schema rejects `manual_request` for Briefs, Knowledge, and Operations until a matching worker-backed execution adapter exists; keep those rows `metadata_only`.
- `inputs.project_id`: required for bounded project refresh.
- `inputs.repo_full_name`, `max_repos`, `max_bindings`, `max_pages`, `max_conversations`, `calendar_user_id`, `calendar_window_days`, `max_events`, `circleback_window_days`, `max_meetings`, and optional `meeting_participant_domains`: set to the smallest safe scope.
- Calendar source refresh requires an explicit `calendar_user_id`, uses a recent bounded window only, and does not expose a full-history switch through Slack or web controls. `calendar_user_id="me"` is intentionally rejected for Neura-owned scheduled rows because the worker uses a process-scoped Graph credential.
- The Calendar source-refresh preflight verifies row and schedule readiness. It does not prove the worker credential; record separate Infisical/Railway evidence that `OUTLOOK_GRAPH_ACCESS_TOKEN` is synced to `neura-worker` before enabling Calendar execution.
- Meeting source refresh uses a recent bounded meeting window only and enqueues sanitized meeting metadata through Neura's existing meeting materializer. The process-scoped meeting MCP token defines the upstream org-wide access boundary, so set `meeting_participant_domains` to the approved company or team email domains before enabling narrower user/team-scoped meeting imports. The worker validates the domain allowlist before creating the meeting client, filters by attendee/organizer domain before enqueueing ingest events, and records only `meeting_participant_domain_count` plus scoped content metadata in processed results. It does not persist raw meeting notes, full transcripts, action-item bodies, or the configured domain values in result evidence. Record separate Infisical/Railway evidence that the meeting MCP token is synced to `neura-worker` before enabling meeting execution.

Before enabling mutable source refresh, require each planned source in the read-only preflight:

```bash
NEURA_API_URL="$NEURA_API_URL" NEURA_ADMIN_TOKEN="$NEURA_ADMIN_TOKEN" \
  uv run python scripts/check-unified-intelligence-readiness.py \
  --require schedules \
  --require-source-refresh github \
  --require-source-refresh linear \
  --require-source-refresh notion \
  --require-source-refresh slack \
  --require-source-refresh calendar \
  --require-source-refresh circleback
```

Expected observation:

- Each `source_refresh:<key>` check passes only when the source has available source coverage, a Neura-controlled schedule ownership item, and exactly one registered ready source-refresh row.
- The preflight uses only read-only status, source, and schedule metadata; it does not enqueue source refreshes.
- The `/api/knowledge/sources#source_refresh` readiness block verifies registered `source_refresh` kind/version rows and bounded manual-request posture without exposing raw automation ids, run ids, inputs, credentials, paths, or source contents.
- If a source is still observed-only, adoption-pending, ambiguous, disabled, paused, missing ownership metadata, missing a registered source-refresh row, or marked needs-review, keep `NEURA_SLACK_SOURCE_REFRESH_ENABLED=false`.

Expected source-refresh behavior:

- GitHub refresh requires explicit project scope and bounded repo fanout.
- Linear refresh requires explicit project scope and rejects team-only bindings.
- Notion refresh requires selected page ids and encrypted project token resolution.
- Slack refresh discovers bounded conversation access metadata only. It does not request message history, transcripts, or thread data, and it does not persist or surface channel ids, channel names, or message text.
- Calendar refresh requires explicit Microsoft Graph user scope, a bounded recent window, and a bounded maximum event count.
- Meeting refresh requires a bounded recent window and maximum meeting count, can be narrowed by `meeting_participant_domains`, then persists only sanitized scoped meeting metadata: title, timing, attendees, lifecycle, source link, and content-presence/count metadata.
- Briefs, knowledge, and operations can be represented in source coverage and schedule ownership, but their `source_refresh` rows must stay `metadata_only` until a matching worker-backed execution adapter supports that source.

Verify queueing:

```text
/neura refresh source:github
/neura refresh source:linear
/neura refresh source:notion
/neura refresh source:slack
/neura refresh source:calendar
/neura refresh source:circleback
```

Expected observation:

- The response says queued, not found, ambiguous, unavailable, or not authorized.
- A queued response does not expose automation ids, run ids, raw provider payloads, repository credentials, selected page titles, or source content.
- Manual request rows store control metadata and provenance only. Refreshed source caches follow the approved Neura data-residency boundary.

### 5. Adopt Schedules

Enable adoption only for the reviewed adoption window:

```bash
NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=true
NEURA_SCHEDULE_ADOPTION_ENABLED=true
```

For each reviewed adoption candidate:

```text
/neura adopt schedule:<safe-schedule-key>
```

Expected observation:

- A Neura-owned automation row is created as a hidden paused adoption marker.
- The marker preserves safe source schedule provenance.
- The marker is not runnable and cannot be the target of run/pause/resume controls.
- Duplicate adoption attempts fail closed.

Turn `NEURA_SCHEDULE_ADOPTION_ENABLED=false` after the approved adoption batch.

Verify that the approved adoption candidates have migrated into Neura-owned rows:

```bash
NEURA_API_URL="$NEURA_API_URL" NEURA_ADMIN_TOKEN="$NEURA_ADMIN_TOKEN" \
  uv run python scripts/check-unified-intelligence-readiness.py \
  --require schedules \
  --require-schedule-adoption-complete
```

Expected observation:

- The `schedule_adoption_complete` check passes only when the schedules endpoint reports zero remaining adoption candidates and no schedule item still has adoption-candidate authority.
- The check is read-only; it does not adopt schedules, create automation rows, hand off execution, or run jobs.
- If adoption candidates remain, keep `NEURA_SCHEDULE_ADOPTION_ENABLED=false` after the approved batch and do not enable handoff for those schedules until a human reviews the remaining candidates.

### 6. Handoff Execution

Before handoff, create exactly one explicit Neura execution automation row for the adopted schedule. For source refresh schedules, the target should generally be a `source_refresh` row with:

- Matching `managed_schedule_key`.
- Matching cron.
- Timezone checked by the operator against the approved source schedule.
- Registered `source_refresh` kind and `kind_version`.
- Explicit source-key coverage.
- Valid bounded source-refresh inputs.
- `ingest_mode="manual_request"` only when the worker should perform a bounded refresh.
- For Calendar targets, include explicit `calendar_user_id`, `calendar_window_days`, and `max_events`; use the smallest recent window that proves the schedule, and verify `OUTLOOK_GRAPH_ACCESS_TOKEN` is synced to `neura-worker` before handoff.
- For meeting targets, include `circleback_window_days`, `max_meetings`, and `meeting_participant_domains` when the import should be company/team-scoped; use the smallest recent window that proves the schedule, and verify the meeting MCP token is synced to `neura-worker` before handoff.

Enable handoff:

```bash
NEURA_SCHEDULE_HANDOFF_ENABLED=true
```

Then hand off one reviewed schedule:

```text
/neura handoff schedule:<safe-schedule-key>
```

Expected observation:

- Handoff records a target pointer on the hidden adoption marker.
- Controls resolve to the target row only while reconciliation can revalidate the same contract.
- No job runs during handoff itself.
- Ambiguous, missing, stale, disabled, or invalid targets fail closed.

After handoff, verify safe schedule controls:

```text
/neura run schedule:<safe-schedule-key>
/neura pause schedule:<safe-schedule-key>
/neura resume schedule:<safe-schedule-key>
```

Use one low-risk schedule first. Keep the external/original schedule active until a human explicitly retires it; this runbook migrates Neura ownership and handoff state but does not decommission external schedulers.

## Activation Evidence Packet

Create one activation evidence packet per production rollout window. Store it in the project tracker or incident-free deployment record, not in Slack. The packet should prove that the approved posture was followed without copying secrets, provider payloads, local paths, raw source content, raw automation ids, raw run ids, or credentials.

Record:

- PR number, PR head commit, merge or deployment commit, UTC rollout window, operator, reviewer, and Railway service deployment ids.
- CI state for Docs, Lint, Test, GitNexus Impact Analysis, Frontend Accessibility, Mobile E2E, and Railway service checks. Note skipped checks explicitly.
- Feature flag state by phase. Record true/false and service scope only; do not record secret values.
- Infisical/Railway sync evidence: timestamp, operator, target services, and dry-run/apply status. The preflight credential-sync evidence file records only that those items were captured and that secret values were excluded; keep actual evidence in the rollout packet. Record secret names only when needed to explain a missing setting.
- Migration evidence: production Alembic upgrade status and any failed/retried migration identifiers.
- Read-only preflight JSON output from `scripts/check-unified-intelligence-readiness.py --json`, redacted to status, endpoint, required/optional state, unavailable counts, source-refresh readiness details, source-refresh result proof, `schedule_adoption_complete`, `credential_sync`, `deployment_status`, and `data_residency`. The `credential_sync`, `deployment_status`, `source_refresh_results`, and `data_residency` checks require metadata-only local JSON evidence files. If the safety scan finds blocked metadata in a payload, the report records generic failure detail instead of echoing the endpoint-provided detail.
- Slack verification: admin command names exercised, non-admin denial result, and timestamp. Do not paste command payloads, response URLs, source content, or user private data.
- Source-refresh readiness: planned source keys, registered-row readiness, schedule ownership state, bounded fanout limits, Calendar worker credential sync evidence when Calendar is enabled, meeting MCP credential sync evidence when meeting refresh is enabled, and worker result count/status/provenance summaries.
- Schedule adoption evidence: safe schedule key, prior authority classification, adoption command timestamp, Neura-owned row creation status, paused/non-runnable marker state, and provenance presence.
- Schedule handoff evidence: safe schedule key, validated execution target presence, matching cron result, timezone operator check, source-key coverage, and confirmation that no job ran during handoff.
- Data-residency evidence: Neura-hosted S3 bucket/lifecycle policy reference for large files/artifacts, DB storage classes used for structured records/metadata/indexes/citations/audit state/smaller normalized content, retention policy reference, and provenance field coverage.
- Rollback evidence: mutable flags disabled first during any rollback, credential revocation/rotation status if relevant, and external scheduler retirement/restoration decisions made by a human.

The approval baseline for the packet is:

- Adoption-candidate schedules migrate into Neura-owned automation rows only after explicit admin action.
- Adopted schedule rows remain paused and non-runnable until deliberate handoff validates exactly one execution target.
- Large files and artifacts may reside in Neura-hosted S3.
- Structured records, metadata, indexes, citations, audit state, and smaller normalized content may reside in Neura databases.
- Secrets remain encrypted, provenance remains attached, retention policy applies, and product surfaces remain provider-neutral.

Generate the read-only preflight evidence as JSON so reviewers can diff it without copying secrets or source content:

Create `data-residency-evidence.json` in the rollout evidence workspace, not in the repository:

```json
{
  "artifact_storage": {
    "hosting": "neura_hosted_s3",
    "lifecycle_policy": "ready"
  },
  "database_storage": {
    "storage_classes": [
      "structured_records",
      "metadata",
      "indexes",
      "citations",
      "audit_state",
      "normalized_content"
    ]
  },
  "retention_policy": {
    "status": "ready"
  },
  "provenance": {
    "status": "ready"
  },
  "credential_storage": {
    "encrypted_at_rest": true
  },
  "product_surface": {
    "provider_neutral": true
  }
}
```

The evidence file must use this exact top-level and nested-field shape. The preflight rejects extra fields so bucket names, emails, credentials, provider payloads, local paths, source text, raw ids, and private data do not enter the evidence file. Unsupported field names and unsupported storage-class values are reported as generic schema failures, not echoed into the JSON report.

Create `credential-sync-evidence.json` in the rollout evidence workspace, not in the repository:

```json
{
  "sync": {
    "dry_run": "passed",
    "apply": "applied"
  },
  "record": {
    "timestamp_recorded": true,
    "operator_recorded": true
  },
  "targets": {
    "services": [
      "neura-api",
      "neura-worker",
      "neura-share"
    ]
  },
  "secret_material": {
    "values_excluded": true
  }
}
```

The credential-sync evidence file must use this exact shape. Target services must include `neura-api` and `neura-worker`; `neura-frontend` and `neura-share` are also accepted when they are part of the rollout. When `neura-share` must be green, include it in `targets.services` and run the preflight with `--require-credential-sync-service neura-share` so the evidence check fails if the share service is omitted. The file must not include secret names, secret values, local paths, provider payloads, or deployment URLs. Unsupported fields and unsupported service names are reported as generic schema failures, not echoed into the JSON report.

Create `deployment-status-evidence.json` in the rollout evidence workspace, not in the repository. This example includes the optional `neura-share` proof block:

```json
{
  "record": {
    "timestamp_recorded": true,
    "operator_recorded": true
  },
  "services": {
    "ready": [
      "neura-api",
      "neura-worker",
      "neura-frontend",
      "neura-share"
    ],
    "failed": []
  },
  "share_service": {
    "config_as_code_path_verified": true,
    "watch_patterns_verified": true,
    "docs_only_noop_verified": true,
    "watch_pattern_check": {
      "changed_file_count": 11,
      "matched_file_count": 0,
      "should_deploy": false,
      "matched_paths_excluded": true,
      "unmatched_paths_excluded": true
    }
  },
  "content_boundary": {
    "logs_excluded": true,
    "deployment_urls_excluded": true,
    "secret_values_excluded": true
  }
}
```

The deployment-status evidence file must use this shape. The `ready` list means the latest Railway check passed or was intentionally no-op because watched paths were not modified; the `failed` list must be empty for rollout. Required services are `neura-api`, `neura-worker`, and `neura-frontend`; add `--require-deployment-service neura-share` when the share service must be green. When `neura-share` is required, `share_service` must prove that the Railway service config-as-code path is `/railway.share.toml`, the config file's narrow watch patterns were inspected, and a docs-only follow-up push left `neura-share` as no-op after the service config path was corrected. For rollouts that do not require `neura-share`, omit `neura-share` from `services.ready` and omit the `share_service` block. The file must not include deployment URLs, logs, secret names, secret values, local paths, provider payloads, or raw check output. Unsupported fields and unsupported service names are reported as generic schema failures, not echoed into the JSON report.

To generate the service-ready/failed lists from GitHub PR status contexts without
copying Railway deployment URLs or logs into the evidence packet:

```bash
PR_NUMBER="<pr-number>"

gh pr view "$PR_NUMBER" --repo abhirupghosh/neura \
  --json statusCheckRollup \
  | uv run python scripts/export-deployment-status-evidence.py \
      --checks-json - \
      --output deployment-status-evidence.json
```

If `jq` is unavailable or you want the Railway status descriptions preserved
only in the local input stream, the exporter also accepts GitHub's commit-status
API response directly:

```bash
HEAD_SHA="<head-sha>"

gh api "repos/abhirupghosh/neura/commits/$HEAD_SHA/status" \
  | uv run python scripts/export-deployment-status-evidence.py \
      --checks-json - \
      --output deployment-status-evidence.json
```

The exporter still writes only allowlisted service names and ready/failed
lists; it does not copy status descriptions, deployment URLs, logs, SHAs, or
secret values into the evidence packet.

To prove whether a follow-up changeset should have triggered `neura-share`
according to the repo config-as-code watch patterns, use an expectation that
matches the changed-file set. The example below is for a docs-only no-op proof:

```bash
BASE_SHA="<base-sha>"
HEAD_SHA="<head-sha>"

git diff --name-only "$BASE_SHA".."$HEAD_SHA" \
  | uv run python scripts/check-railway-watch-patterns.py \
      --config railway.share.toml \
      --changed-files - \
      --expect-no-deploy \
      > share-watch-pattern-raw-report.json
```

For a full PR diff or a changeset that includes share-service paths, replace
`--expect-no-deploy` with `--expect-deploy` or omit the expectation flag. In
that case, a failed Railway status is a service deployment failure to inspect
with Railway logs, not watch-pattern drift by itself.

The watch-pattern report may include matched repo-relative paths when
`should_deploy` is `true`. Do not attach that raw file to the rollout packet.
Instead, pass it through the deployment evidence exporter, which records only
counts and exclusion booleans:

```bash
gh pr view "$PR_NUMBER" --repo abhirupghosh/neura \
      --json statusCheckRollup \
  | uv run python scripts/export-deployment-status-evidence.py \
      --checks-json - \
      --share-watch-pattern-json share-watch-pattern-raw-report.json \
      --output deployment-status-evidence.json
```

If that command reports `should_deploy: false` while Railway still deploys or
fails `neura-share`, do not mark `--share-docs-only-noop-verified`; the live
Railway service config path or watch-pattern state still needs operator repair.

When `neura-share` is required and the operator has verified the live Railway
service config path plus docs-only no-op behavior, add:

```bash
--share-config-as-code-path-verified \
--share-watch-patterns-verified \
--share-docs-only-noop-verified
```

Create `source-refresh-results-evidence.json` in the rollout evidence workspace, not in the repository:

```json
{
  "record": {
    "timestamp_recorded": true,
    "operator_recorded": true
  },
  "sources": {
    "completed": [
      "github",
      "linear",
      "notion",
      "slack",
      "calendar",
      "circleback"
    ],
    "failed": []
  },
  "results": {
    "counts_recorded": true,
    "statuses_recorded": true,
    "provenance_recorded": true
  },
  "meeting_scope": {
    "content_scope": "scoped_meeting_metadata",
    "meeting_participant_domain_count": 1,
    "domain_values_excluded": true
  },
  "content_boundary": {
    "raw_content_excluded": true,
    "raw_ids_excluded": true,
    "secret_values_excluded": true,
    "provider_payloads_excluded": true,
    "local_paths_excluded": true
  }
}
```

The source-refresh result evidence file must use this exact shape, with `meeting_scope` included only when proving a scoped meeting refresh. Completed and failed source keys are limited to worker-backed source-refresh paths: `github`, `linear`, `notion`, `slack`, `calendar`, and `circleback`. The file proves that the rollout packet has count, status, and provenance summaries for each required source without including raw source content, raw ids, secret values, provider payloads, local paths, deployment URLs, or the configured meeting participant domains. Scoped meeting evidence records only `content_scope`, `meeting_participant_domain_count`, and `domain_values_excluded`; unsupported fields, unsupported source names, and unsupported meeting scope values are reported as generic schema failures, not echoed into the JSON report.

```bash
NEURA_API_URL="$NEURA_API_URL" NEURA_ADMIN_TOKEN="$NEURA_ADMIN_TOKEN" \
  uv run python scripts/check-unified-intelligence-readiness.py \
  --json \
  --require schedules \
  --require memory-credentials \
  --require-schedule-adoption-complete \
  --require-credential-sync \
  --require-credential-sync-service neura-share \
  --credential-sync-evidence credential-sync-evidence.json \
  --require-deployment-status \
  --require-deployment-service neura-share \
  --deployment-status-evidence deployment-status-evidence.json \
  --require-data-residency \
  --data-residency-evidence data-residency-evidence.json \
  --require-source-refresh github \
  --require-source-refresh linear \
  --require-source-refresh notion \
  --require-source-refresh slack \
  --require-source-refresh calendar \
  --require-source-refresh circleback \
  --require-source-refresh-result github \
  --require-source-refresh-result linear \
  --require-source-refresh-result notion \
  --require-source-refresh-result slack \
  --require-source-refresh-result calendar \
  --require-source-refresh-result circleback \
  --source-refresh-result-evidence source-refresh-results-evidence.json \
  > unified-intelligence-readiness.json
```

Store the JSON artifact in the rollout evidence location. Do not commit production evidence files, and do not paste the bearer token or shell command history into the packet.

## Verification Checklist

Run local/doc checks before promoting the PR:

```bash
uv run neura docs index check --format json
git diff --check
node .gitnexus/run.cjs detect-changes --scope staged
```

Use focused test suites for any changed runtime slice. For a docs-only activation update, docs index check and whitespace check are sufficient locally, but CI remains the source of truth after push.

Run the read-only activation preflight after enabling each rollout phase:

```bash
NEURA_API_URL="$NEURA_API_URL" NEURA_ADMIN_TOKEN="$NEURA_ADMIN_TOKEN" \
  uv run python scripts/check-unified-intelligence-readiness.py \
  --require schedules \
  --require memory-credentials \
  --require-schedule-adoption-complete \
  --require-credential-sync \
  --credential-sync-evidence credential-sync-evidence.json \
  --require-deployment-status \
  --require-deployment-service neura-share \
  --deployment-status-evidence deployment-status-evidence.json \
  --require-data-residency \
  --data-residency-evidence data-residency-evidence.json \
  --require-source-refresh github \
  --require-source-refresh linear \
  --require-source-refresh notion \
  --require-source-refresh slack \
  --require-source-refresh calendar \
  --require-source-refresh circleback \
  --require-source-refresh-result github \
  --require-source-refresh-result linear \
  --require-source-refresh-result notion \
  --require-source-refresh-result slack \
  --require-source-refresh-result calendar \
  --require-source-refresh-result circleback \
  --source-refresh-result-evidence source-refresh-results-evidence.json
```

Production checks:

- `neura-api`, `neura-worker`, and `neura-frontend` Railway deployments are green; `neura-share` is also green when public document sharing is in scope or share-service files changed.
- GitHub PR checks pass or are understood and documented.
- `/api/knowledge/status`, `/api/knowledge/sources`, `/api/knowledge/store`, `/api/knowledge/activity`, `/api/knowledge/review`, `/api/knowledge/conversations`, `/api/knowledge/reasoning`, `/api/knowledge/briefs`, `/api/knowledge/schedules`, and `/api/knowledge/memory/credentials` respond for an admin when their flags are enabled, with no unavailable metadata on required endpoints.
- `schedule_adoption_complete` passes after the reviewed adoption batch, `credential_sync` passes only when metadata-only evidence confirms dry-run/apply sync proof was recorded for required services without secret values, `deployment_status` passes only when metadata-only evidence confirms required Railway services are ready without deployment URLs or logs, `source_refresh_results` passes only when required worker-backed parity runs have count/status/provenance summaries without source content or raw ids, and `data_residency` passes only when both the policy endpoint and metadata-only evidence file are ready before persisting approved memory artifacts, structured records, metadata, indexes, citations, audit state, or smaller normalized content in Neura stores.
- `/neura status`, `/neura sources`, `/neura schedules`, `/neura memory`, and `/neura admin controls` work for a mapped admin.
- Non-admin Slack users are denied mutable controls.
- Product UI and Slack copy contain no backing implementation names, secrets, local paths, raw automation ids, raw run ids, or unbounded source content.
- Source-refresh worker results report counts, statuses, and provenance metadata rather than raw content.
- Adopted schedules remain paused until handoff; handoff validates exactly one execution target.

## Rollback

Disable write paths first:

```bash
NEURA_SCHEDULE_HANDOFF_ENABLED=false
NEURA_SCHEDULE_ADOPTION_ENABLED=false
NEURA_SLACK_SOURCE_REFRESH_ENABLED=false
NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=false
```

Then disable memory query/memory credential runtime behavior if needed:

```bash
NEURA_MEMORY_QUERY_ENABLED=false
NEURA_MEMORY_CREDENTIALS_ENABLED=false
```

Then disable read-only surfaces only if the product surface itself is degraded:

```bash
NEURA_SLACK_CONTROL_ENABLED=false
NEURA_INTELLIGENCE_ENABLED=false
```

Redeploy affected Railway services after environment changes if they do not restart automatically.

Rollback expectations:

- Existing adopted marker rows can remain as audit/provenance records while disabled.
- Do not delete Neura-owned rows during emergency rollback unless a data leak or incorrect mutation requires it.
- External schedules should not be changed by this rollback unless a human separately decides to retire or restore them.
- If credential compromise is suspected, revoke the memory credential through the admin API and rotate the upstream secret through [secret-rotation.md](secret-rotation.md).

## Escalation

Page platform/security for SEV-1. Include only safe metadata:

- PR or deploy commit.
- Railway service name.
- Enabled feature flags.
- Safe schedule key or source key.
- Control-event id, request id, or timestamp.
- Observed status or count metadata.

Do not include secrets, OAuth payloads, Slack response URLs, raw command text, raw source content, local paths, provider payloads, automation ids, or run ids in incident channels.
