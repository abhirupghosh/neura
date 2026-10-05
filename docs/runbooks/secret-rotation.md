---
doc_id: runbooks.secret-rotation
title: "Runbook — Secret Rotation"
section: runbooks
type: runbook
doc_kind: runbook
status: validated
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-10-04'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-21'
review_cadence: 90d
human_summary: Runbook for rotating Infisical-managed secrets (API_AUTH_TOKEN, AI_GATEWAY_API_KEY, GITHUB_WEBHOOK_SECRET, third-party API keys) and propagating to Railway + reseeding affected services with zero-downtime overlap windows.
machine_summary: Secret rotation runbook covering scheduled (yearly) and emergency (compromise) flavors, Infisical-as-source-of-truth pattern, dual-write overlap windows for tokens with active sessions, Railway propagation via infisical-railway-sync, and per-token recovery branches.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- secrets-management
- infisical
- railway
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.infisical-railway-sync
  - runbooks.agent-workbench-r2-setup
disclosure_group: procedure
source_paths:
  md: docs/runbooks/secret-rotation.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: OPENROUTER_API_KEY replaced by AI_GATEWAY_API_KEY (ADR-0029).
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
- date: '2026-05-23'
  author: docs-overhaul-runbook-author
  change_type: updated
  summary: Authored body content during Phase 2 of docs overhaul.
  content_changed: true
  reviewers: []
  related_pr: null
order: 20
summary: Runbook for rotating Infisical-managed secrets and propagating to Railway + reseeding affected services with zero-downtime overlap windows.
---

# Runbook — Secret Rotation

## Scope

Covers rotating a secret stored in Infisical `prod` and consumed by one
or more Railway services. The canonical pattern is:

1. Generate the new value at the upstream provider.
2. Store it in Infisical alongside the old value during an overlap
   window (when applicable).
3. Sync Infisical → Railway via
   [`infisical-railway-sync`][infisical-sync].
4. Wait for in-flight sessions to drain.
5. Delete the old value from both Infisical and the upstream provider.

**In scope:** `API_AUTH_TOKEN` (shared bearer for hosted MCP servers),
per-user Neura API tokens, `AI_GATEWAY_API_KEY`, `GITHUB_WEBHOOK_SECRET`,
`LINEAR_WEBHOOK_SECRET`, `SLACK_SIGNING_SECRET`, `SLACK_BOT_TOKEN`,
`SENTRY_AUTH_TOKEN`, `LANGFUSE_PUBLIC_KEY` + `LANGFUSE_SECRET_KEY`,
`R2_ACCESS_KEY_ID` + `R2_SECRET_ACCESS_KEY`, `GREPTILE_API_KEY`,
`NOTION_TOKEN`.

**Out of scope:** rotating `DATABASE_URL` (route to
[`railway-postgres-cutover`][postgres-cutover]), Better Auth signing
keys (handled by Better Auth migration), and Cloudflare R2 bucket-level
ACLs (handled in [`agent-workbench-r2-setup`][r2-setup]).

## Alert / signal

Rotation is triggered, not paged. Reach for this runbook when:

* **Scheduled (yearly):** the secret's `last_rotated` field in our
  internal tracker is >12 months old.
* **Compromise (emergency):** secret appeared in a public commit, in
  Sentry breadcrumbs (check `tests/` for accidental leaks), in a
  customer-facing log, or in a Langfuse trace that escaped the
  `mask_langfuse_payload` redactor (see
  [`langfuse.py`][langfuse-source]).
* **Provider-mandated:** Cloudflare/GitHub/Slack rotate their signing
  keys; we need to match.
* **Departure:** an engineer with access to per-user tokens leaves the
  team — rotate the per-user MCP tokens they could have seen.

Operator-side confirmation that a rotation is needed:

```bash
# Check who can read the secret in Infisical (audit log).
infisical secrets log --env=prod --key=<KEY> | head -20

# Search recent git history for accidental commits.
git log --all -p -S '<the-secret-value>' 2>/dev/null | head -20
```

## Severity

* **SEV-3** — scheduled rotation. Overnight window, no customer impact
  expected. Use the dual-write overlap pattern below.
* **SEV-2** — secret appears in an internal log or trace. Rotate within
  4 hours; sessions can drain during overlap.
* **SEV-1** — secret confirmed public (committed to a public repo,
  leaked in a customer screenshot). Rotate **immediately**, skip the
  overlap window, accept the in-flight failures. File a security
  postmortem.

## Cause: scheduled rotation (dual-write overlap)

**Diagnosis.** No compromise. Inventory the secret's consumers before
rotating:

```bash
# What's in Infisical prod that mentions this key?
infisical secrets list --env=prod --format=json \
  | jq -r '.[].secretKey' | grep -i '<KEY-prefix>'

# What's in Railway that mentions it?
for svc in neura-api neura-worker neura-frontend neura-auth; do
  railway variables --service "$svc" --kv 2>/dev/null \
    | grep -i '<KEY>' && echo "  -> in $svc"
done
```

**Recovery.**

1. **Mint a new secret at the upstream provider.**
   * `API_AUTH_TOKEN`: `openssl rand -hex 32`.
   * `AI_GATEWAY_API_KEY`: Vercel dashboard → AI Gateway → API Keys →
     "Create key", name it `neura-prod-<date>`. The same key also serves
     jev (`telemetry/jev.py`), so one rotation covers both.
   * `GITHUB_WEBHOOK_SECRET`: `openssl rand -hex 32`, then update
     GitHub App → Settings → Webhooks → "Webhook secret".
   * `SLACK_SIGNING_SECRET` / `SLACK_BOT_TOKEN`: Slack App → Install
     App → Reinstall, or Slack App → Basic Information → Signing
     Secret → Regenerate.
   * `R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY`: Cloudflare → R2 →
     Manage API tokens → Roll. Bind to the same `neura-agent-workbench`
     bucket only.
   * For tokens that **don't** support dual-active (most webhook
     secrets, our exact-match `API_AUTH_TOKEN`), skip to step 4 —
     there is no overlap window.
2. **For tokens that DO support dual-active** (most provider API
   keys), write the new value under a parallel key first:
   ```bash
   infisical secrets set --env=prod <KEY>_NEXT="<new-value>"
   ```
3. **Stage the swap.** Update the application code to accept either
   value (a one-line PR), land it, deploy. Then:
   ```bash
   infisical secrets set --env=prod <KEY>="<new-value>"
   infisical secrets delete --env=prod <KEY>_NEXT
   ```
   For most secrets we skip step 2-3 because the consumer doesn't
   support dual-active — see step 4.
4. **For single-active secrets, set + sync atomically:**
   ```bash
   infisical secrets set --env=prod <KEY>="<new-value>"
   scripts/sync-secrets-to-railway.sh --service=neura-api --dry-run
   scripts/sync-secrets-to-railway.sh --service=neura-api
   ```
   Run the dry-run first. Confirm only the rotated key is in the
   `UPDATE` column.
5. **Redeploy affected services.** The sync script uses
   `--skip-deploys`; trigger restarts manually:
   ```bash
   railway up --service neura-api
   # Repeat for neura-worker, neura-auth, neura-frontend as needed.
   ```
6. **Revoke the old value at the upstream provider.** Wait at least
   5 minutes after redeploy so in-flight requests using the old
   token's cached client finish. Then delete the old key in
   Vercel AI Gateway/Cloudflare/GitHub/Slack.
7. **Smoke-test.** Run the appropriate verification:
   * `API_AUTH_TOKEN`: `curl -fsS -H "Authorization: Bearer
     $API_AUTH_TOKEN" https://api.neura.abhirupghosh.com/mcp/agent-workbench/ready`
   * `GITHUB_WEBHOOK_SECRET`: send a test webhook from the GitHub App
     settings and confirm a non-401 in `neura-api` logs.
   * `AI_GATEWAY_API_KEY`: send a deterministic chat message through
     the frontend; confirm a successful `neura.gateway.chat_completion`
     generation in Langfuse and a new `vercel-ai-gateway` row in
     `llm_usage_events`.

## Cause: emergency rotation (compromise)

**Diagnosis.** Secret value is confirmed exposed (public commit,
customer log, screenshot in a public chat). The cost of an outage
during rotation is lower than the cost of continued exposure.

**Recovery.**

1. **Mint the new secret at the upstream provider** (same as scheduled
   step 1).
2. **Revoke the old secret at the upstream provider FIRST.** Do this
   before updating Infisical. Yes, this causes a brief outage — the
   alternative is leaving a known-compromised credential active while
   you set up the new one.
3. **Write the new value to Infisical and sync to Railway:**
   ```bash
   infisical secrets set --env=prod <KEY>="<new-value>"
   scripts/sync-secrets-to-railway.sh --service=neura-api
   railway up --service neura-api
   ```
4. **Audit blast radius.** Pull the audit log for the old secret:
   * GitHub: GitHub App → Advanced → Recent deliveries → look for
     anomalous IPs.
   * Cloudflare R2: Cloudflare audit log → filter by API token.
   * Vercel AI Gateway: dashboard → AI Gateway → Usage / Generations,
     filtered by the rotated key name.
5. **File a SEV-1 postmortem** under `docs/projects/` with timeline,
   blast radius, and remediation. Add an entry to the bug journal
   (`/log-bug`) so future agents see the root cause.

## Cause: per-user Neura API token

**Diagnosis.** A specific user's Neura per-user bearer (used for MCP
writes) is suspected leaked, OR the user departed the team.

**Recovery.**

1. **Revoke the user's existing token:**
   ```bash
   uv run python scripts/user-api-token.py --revoke --email <user@abhirupghosh.com>
   ```
2. **Mint a replacement** if the user is still active:
   ```bash
   uv run python scripts/user-api-token.py --mint --email <user@abhirupghosh.com>
   ```
   The script prints the new token once; capture it through 1Password,
   not Slack DM.
3. **Confirm revocation took effect:**
   ```bash
   curl -fsS -H "Authorization: Bearer <old-token>" \
     https://api.neura.abhirupghosh.com/mcp/agent-workbench/ready
   # Expected: 401.
   ```

Shared `API_AUTH_TOKEN` is **not** rotated by this flow — it covers
read-only MCP reads; rotate it via "scheduled rotation" above.

## Escalation

* **SEV-1 trigger**: secret confirmed public (in a public repo, gist,
  customer screenshot, or social media). Page Abhirup, post in
  `#eng-incidents`. Linear ticket within 1 hour. Postmortem within 7
  days.
* **SEV-2 trigger**: secret in an internal-only log/trace, no
  external exposure confirmed. Email/DM team, rotate within 4 hours.
* **Code ownership**: rotation script and Infisical config owned by
  `platform`. Token-handling code owned by the module that consumes
  the secret (e.g. `GITHUB_WEBHOOK_SECRET` →
  `src/neura/server/webhooks/github.py`).
* **Past incidents / linked work**:
  * Always check the bug journal at `.claude/bugs/JOURNAL.md` for
    prior secret-handling regressions before authoring a postmortem.

## Changelog

| Date | Author | Change |
|---|---|---|
| 2026-05-23 | docs-overhaul-runbook-author | Authored content during Phase 2 of docs overhaul. |

[infisical-sync]: infisical-railway-sync.md
[postgres-cutover]: railway-postgres-cutover.md
[r2-setup]: agent-workbench-r2-setup.md
[langfuse-source]: ../../src/neura/observability/langfuse.py
