---
doc_id: runbook.agent-workbench-r2-setup
title: Agent Workbench - R2 + Infisical Setup
section: runbooks
type: runbook
doc_kind: runbook
status: validated
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-20'
last_updated: '2026-05-20'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: One-time operations runbook for provisioning the Cloudflare R2 bucket
  and Infisical secrets used by Agent Workbench MCP evidence and memory services.
machine_summary: Agent Workbench R2 setup runbook covering bucket creation, scoped
  Cloudflare token creation, Infisical prod secret hydration, readiness probes, and
  provisioning log.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- agent-workbench
- r2
- infisical
- mcp
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - adr.0001.agent-workbench-mcp
disclosure_group: runbooks
source_paths:
  md: docs/ops/agent-workbench-r2-setup.md
  html: docs/ops/agent-workbench-r2-setup.html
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
order: 60
summary: One-time operations runbook for provisioning the Cloudflare R2 bucket and
  Infisical secrets used by Agent Workbench MCP evidence and memory services.
---

# Agent Workbench — R2 + Infisical Setup

One-time ops bring-up for the `/mcp/pr-evidence` and `/mcp/agent-memory` servers.
Code in `src/neura/storage/s3.py` + Settings keys (`R2_*`, `AGENT_WORKBENCH_*`)
ship in T0; this runbook covers the manual side: bucket creation + secret
hydration. Repeat the verify step after every Railway deploy that touches these
keys.

## 1. Create the bucket

In the Cloudflare dashboard -> R2 -> "Create bucket":

- **Name:** `neura-agent-workbench` (matches `R2_BUCKET` default — change in both places if you rename)
- **Location hint:** automatic
- **Default storage class:** Standard
- **Public access:** disabled (objects opt in via the MCP `public=true` flag; `R2_PUBLIC_BY_DEFAULT` stays `false`)

Leave object-lock and lifecycle rules off for v1.

## 2. Mint an API token scoped to that bucket

Cloudflare dashboard -> R2 -> "Manage API tokens" -> "Create API token":

- **Permission:** Object Read & Write
- **Specify bucket:** `neura-agent-workbench` only (do NOT grant account-wide)
- **TTL:** non-expiring is fine; rotate yearly
- **Allowed IPs:** leave blank (Railway egress IPs are dynamic)

Copy `Access Key ID`, `Secret Access Key`, and the **S3 API endpoint** (looks
like `https://<account-id>.r2.cloudflarestorage.com`). The endpoint is NOT the
public dev URL — the dev URL is optional and only goes in `R2_PUBLIC_BASE_URL`
if you later enable a public dev hostname for the bucket.

## 3. Populate Infisical `prod`

```bash
infisical secrets set --env=prod R2_ACCESS_KEY_ID=<access-key-id>
infisical secrets set --env=prod R2_SECRET_ACCESS_KEY=<secret-access-key>
infisical secrets set --env=prod R2_ENDPOINT_URL=https://<account-id>.r2.cloudflarestorage.com
# Optional — only if you turn on R2's public dev hostname for the bucket:
infisical secrets set --env=prod R2_PUBLIC_BASE_URL=https://pub-<hash>.r2.dev
```

`R2_BUCKET`, `R2_REGION`, and `R2_PUBLIC_BY_DEFAULT` keep their defaults from
`src/neura/config.py`; set them in Infisical only if you need to override.

Do **not** set values on the `dev`/`staging` Infisical envs — they import from
`prod` per the repo convention.

## 4. Verify (after T2 lands)

```bash
# Reads (shared bearer):
curl -fsS https://api.neura.abhirupghosh.com/mcp/pr-evidence/ready \
  -H "Authorization: Bearer $API_AUTH_TOKEN"
curl -fsS https://api.neura.abhirupghosh.com/mcp/agent-memory/ready \
  -H "Authorization: Bearer $API_AUTH_TOKEN"
```

Both should return `{"status":"ok","r2":{"bucket":"neura-agent-workbench","reachable":true},...}`.
If `r2.reachable=false`, double-check the access key has object read+write on
exactly this bucket and that `R2_ENDPOINT_URL` includes the scheme + account ID.

---

## Provisioning log

- 2026-05-20: bucket `neura-agent-workbench` provisioned at account `25b42697427ea6eff54959087201a7dd`; R2 credentials added to Infisical prod; `boto3` list/put/delete probe confirmed working.
