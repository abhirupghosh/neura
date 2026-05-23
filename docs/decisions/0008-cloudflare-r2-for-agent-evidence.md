---
doc_id: decisions.0008-cloudflare-r2-for-agent-evidence
title: 0008. Cloudflare R2 Evidence Storage (agent_workbench)
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Agent-workbench PR evidence binaries (screenshots, e2e videos, log
  extracts) are stored in Cloudflare R2. Metadata (pr_link, pr_evidence row, kind,
  tags, presigned URL TTL) lives in Postgres. The MCP upload_evidence tool decodes
  base64 in-line, enforces a 25 MB cap, writes to R2 keyed by agents/{repo}/{pr}/{agent}/{kind}/{uuid}-{filename},
  then inserts the metadata row.
machine_summary: agent_workbench evidence storage backed by Cloudflare R2 via the
  S3-compatible API. AgentWorkbenchStorage facade (storage.py) wraps S3Storage, decodes
  base64, sanitizes filenames (alphanum/._-, 200 char cap, .. stripped, UUID prefix),
  enforces AGENT_WORKBENCH_MAX_UPLOAD_BYTES (default 25 MiB), and persists to a single
  bucket. R2 key template — agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{filename}.
  Private rows mint presigned GET URLs with 600s default TTL, 1h ceiling.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- agent-workbench
- r2
- mcp
related_docs:
  implements: []
  depends_on:
  - decisions.0001-agent-workbench-mcp
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0003-mcp-transport-streamable-http
disclosure_group: decisions
source_paths:
  md: docs/decisions/0008-cloudflare-r2-for-agent-evidence.md
  html: docs/decisions/0008-cloudflare-r2-for-agent-evidence.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-adr-author
  change_type: created
  summary: Authored ADR body — Cloudflare R2 for agent-workbench binaries with a base64-through-MCP
    v1 upload path, 25 MB cap, structured key prefix, and presigned URLs for private
    rows.
  content_changed: true
  reviewers: []
  related_pr: null
order: 80
summary: Architecture decision — Cloudflare R2 stores agent-workbench evidence binaries;
  Postgres stores metadata; MCP upload is base64-through-tool in v1.
---

# 0008. Cloudflare R2 Evidence Storage (agent_workbench)

> **Companion HTML:** [0008-cloudflare-r2-for-agent-evidence.html](0008-cloudflare-r2-for-agent-evidence.html)

- Status: accepted
- Decision date: 2026-05-18 (alongside [ADR-0001](0001-agent-workbench-mcp.md))
- Deciders: @abhirup
- Linear: [NEURA-535](https://linear.app/platform/issue/NEURA-535)
- Shipped surface: `src/neura/agent_workbench/storage.py`, `src/neura/storage/s3.py`

## Context

Coding agents produce binary evidence artifacts that must outlive the local session and surface on PRs across machines:

- Screenshots from QA / design-review runs.
- E2E test videos (Playwright `.webm` / `.mp4`).
- Compressed log extracts and JSON payload dumps.
- HTML snapshots for offline review.

Storage options:

- **GitHub release artifacts / PR comment uploads.** Caps out at 25 MB per upload, no programmatic listing API, no presigned URL surface. Hostile to agent automation.
- **Postgres `bytea`.** Inflates DB size dramatically; backups balloon; query plans get weird around large rows. Postgres is not built to be a blob store.
- **S3 / R2 / GCS object storage.** Purpose-built for blob retention; CDN-fronted; presigned URLs; cheap per-GB. Choice is between vendors.

The forcing constraints: low egress cost (videos are large; PR retrospectives re-fetch them), S3 API compatibility (so the same client code works in local dev against MinIO), and a vendor independent of Neura's existing AWS or GCP footprint (we have neither — Railway hosts compute; secrets are in Infisical).

## Decision

Use Cloudflare R2 as the blob store for all agent-workbench evidence. Postgres stores metadata (`pr_evidence` row per artifact: kind, agent_id, tags, content type, R2 key, public_url or null). The MCP `upload_evidence` tool receives base64-encoded bytes in v1, decodes, enforces caps, and writes to R2 in one operation.

### §1 — R2 is the object store; Postgres is the metadata store

R2 holds the bytes. Postgres holds the row that says "this PR has this evidence." The two are written in the order: R2 first (so a failure leaves the DB clean), then Postgres insert. A successful R2 write followed by a failed Postgres insert leaves an orphan blob — acceptable; cheap to clean up via a nightly reaper against listing-vs-DB diff.

### §2 — Key template encodes blast radius

```text
agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{sanitized_filename}
```

- `repo` keeps its embedded `/` (R2 treats it as a delimiter — fine for listing under a prefix).
- `filename` is sanitized to `[A-Za-z0-9._-]`, `..` stripped, 200-char cap. Adversarial inputs (e.g., `../../etc/passwd`) cannot escape the prefix.
- A short UUID prefix on the filename avoids collisions when two agents upload the same logical filename to the same PR.

Listing operations (`list_evidence`) prefix-scan by `(repo, pr_number)` — at most O(N evidence per PR), bounded by per-PR usage patterns we've measured at ≤ 50 artifacts.

### §3 — Base64-through-MCP for the v1 upload path

The MCP `upload_evidence` tool accepts `content_base64: str` (max ~33 MB encoded = 25 MB decoded). The tool decodes inline, validates size against `AGENT_WORKBENCH_MAX_UPLOAD_BYTES` (default 25 MiB), and writes. Over-cap returns `client:payload_too_large` with `max_bytes` and `actual_bytes` for the caller to react to. Invalid base64 returns `client:invalid_base64`.

The base64-through-MCP choice keeps the agent integration single-transport — the agent never has to negotiate a presigned PUT URL or handle a second-step HTTP upload. Trade-off: large recordings (>25 MB) must be compressed agent-side before upload.

### §4 — Private rows + presigned GETs by default; opt-in public URL

Each `pr_evidence` row has `public_url: TEXT | null`. NULL means private — `get_evidence` mints a presigned GET URL when the caller asks, with a 600-second default TTL and a one-hour ceiling. Non-null `public_url` means the artifact was uploaded with `public=True` and the URL is the directly-fetchable R2 public URL.

Default-private protects screenshots that contain customer-visible PII; explicit-public is required for use cases (status check dashboards, public bug reports) where a stable URL is valuable.

### §5 — Single bucket, no per-tenant separation

The v1 deployment is single-tenant, so all evidence lands in one R2 bucket. Tenant isolation is enforced at the metadata layer ([ADR-0005](0005-postgres-with-rls-for-multitenancy.md)) — listing or fetching evidence requires going through the MCP tool, which gates on the user's tenant via the bearer middleware. A leaked R2 key would expose the blob; the URL structure provides no list-by-tenant capability via R2 itself.

## Consequences

### Positive

- R2's free egress within the Cloudflare network and competitive cold storage pricing make video-heavy workflows financially tractable.
- S3-compatible API means the same `boto3` client used in `s3.py` works against AWS S3, R2, or MinIO with only credentials + endpoint changes.
- The structured key prefix makes manual debugging via `wrangler r2 object` straightforward.
- Default-private URLs are the safer default — opt-in public is explicit.

### Negative

- The base64-through-MCP path enforces a hard 25 MB cap. Larger artifacts (long browser session videos, 4K screenshots) must compress agent-side or split.
- Orphan blobs from R2-write-success / DB-insert-fail need a reaper task; we don't have one in production yet — orphan rate is monitored but unremediated.
- Cloudflare R2 lock-in is real if we adopt their Workers or D1 — we use neither today, but the dependency creep is worth watching.
- Presigned URLs leak via paste; the 1-hour TTL ceiling limits damage. No revocation API for issued presigned URLs.

### Neutral

- Single bucket = single backup target. Multi-bucket per-tenant would simplify per-tenant retention policy, but adds operational surface area v1 doesn't need.

## Alternatives considered

1. **AWS S3.** Considered. Rejected because egress costs are an order of magnitude higher than R2 and we have no other AWS footprint. Operationally we'd pay for that one service.
2. **Postgres `bytea`.** Rejected — backup size explosion, query plan weirdness for large rows, and pgbouncer has known issues with rows >2 MB. Not what Postgres is built for.
3. **Filesystem on Railway volume.** Rejected — Railway volumes are per-service, not shared; videos disappear on redeploy if not migrated. Not a real durability story.
4. **Presigned PUT-first uploads (skip base64).** Rejected for v1 because it forces agents to handle two-step uploads (negotiate URL via MCP, PUT via HTTP) before we know whether the cap will be hit in practice. Revisitable once we have data.

## Implementation outline

1. `src/neura/storage/s3.py` is the generic S3 client (used for R2 + AWS via endpoint override).
2. `src/neura/agent_workbench/storage.py` is the agent-workbench-specific facade: key template, base64 decode + size cap, filename sanitization.
3. `upload_evidence` MCP tool ([`src/neura/agent_workbench/evidence_mcp.py`][evidence-mcp]) wires the storage call into the MCP request flow.
4. Settings: `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`, `AGENT_WORKBENCH_MAX_UPLOAD_BYTES` (default 25 MiB).
5. Tests at `tests/agent_workbench/test_storage.py`, `tests/agent_workbench/test_size_caps.py`, `tests/agent_workbench/test_evidence_mcp.py` cover the upload happy path, oversize rejection, invalid base64 rejection, key template correctness, and presigned URL minting.

## Open questions

- Whether to introduce a reaper job for R2-vs-DB orphans. Today the orphan rate is observed but not remediated; bounded growth is acceptable until a production-scale customer arrives.
- Whether to add lifecycle policies (auto-expire after N days) on R2 for low-value evidence (raw log extracts). Current retention is forever; cost is fine at v1 scale but won't be at 10x.
- Presigned URL revocation is not possible — if we need it later, we'd need to rotate the R2 access key, which invalidates *all* outstanding presigned URLs.

[evidence-mcp]: ../../src/neura/agent_workbench/evidence_mcp.py
