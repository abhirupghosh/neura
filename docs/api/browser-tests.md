---
doc_id: api.browser-tests
title: Browser Tests Router — /api/browser-tests
section: api
type: api-route
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: 'Reference for /api/browser-tests: define automated browser tests,
  store per-user credentials, trigger runs, fetch run metadata, screenshots, and recorded
  videos.'
machine_summary: FastAPI router at /api/browser-tests; bearer or session auth; CRUD
  over browser_tests + browser_test_credentials + browser_test_runs; signed webhook
  trigger; SSE artifacts streamed from Redis.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- browser-testing
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.browser-tests
  - encyclopedia.db.browser-test-runs
  - encyclopedia.db.browser-test-credentials
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.flows.coding-task
disclosure_group: reference
source_paths:
  md: docs/api/browser-tests.md
  html: docs/api/browser-tests.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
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

# Browser Tests Router — /api/browser-tests

> **Companion HTML:** [browser-tests.html](browser-tests.html)

Define browser tests, store per-user credentials, trigger runs, and fetch run metadata,
screenshots, and recorded video. Runs execute out-of-process; the API persists state
and streams completion via Redis.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/browser-tests` |
| Source | [`src/neura/server/api_browser_tests.py`][src] |
| Auth | bearer (`API_AUTH_TOKEN`) OR session cookie; webhook trigger uses signed HMAC |
| Audience | engineer, agent |

## Routes

| Method | Path | Auth | Source |
|---|---|---|---|
| `POST` | `/api/browser-tests/credentials` | bearer/session | [`create_credential`][r1] |
| `GET` | `/api/browser-tests/credentials` | bearer/session | [`list_credentials`][r2] |
| `DELETE` | `/api/browser-tests/credentials/{cred_id}` | bearer/session | [`delete_credential`][r3] |
| `GET` | `/api/browser-tests/runs/{run_id}` | bearer/session | [`get_run`][r4] |
| `POST` | `/api/browser-tests/runs/{run_id}/cancel` | bearer/session | [`cancel_run`][r5] |
| `GET` | `/api/browser-tests/runs/{run_id}/video` | bearer/session | [`get_run_video`][r6] |
| `GET` | `/api/browser-tests/runs/{run_id}/screenshots/{idx}` | bearer/session | [`get_run_screenshot`][r7] |
| `POST` | `/api/browser-tests/webhook/trigger` | HMAC | [`webhook_trigger`][r8] |
| `POST` | `/api/browser-tests` | bearer/session | [`create_test`][r9] |
| `GET` | `/api/browser-tests` | bearer/session | [`list_tests`][r10] |
| `GET` | `/api/browser-tests/{test_id}` | bearer/session | [`get_test`][r11] |
| `PUT` | `/api/browser-tests/{test_id}` | bearer/session | [`update_test`][r12] |
| `DELETE` | `/api/browser-tests/{test_id}` | bearer/session | [`delete_test`][r13] |
| `POST` | `/api/browser-tests/{test_id}/run` | bearer/session | [`run_test`][r14] |
| `GET` | `/api/browser-tests/{test_id}/runs` | bearer/session | [`list_runs`][r15] |

## Schemas

- `BrowserTestCreateRequest` / `BrowserTestResponse` — name, target URL, steps JSON, env vars, credential ID.
- `BrowserTestRunResponse` — status, started/finished timestamps, artifacts, error message.
- `BrowserTestRunListResponse` — paginated runs.
- `CredentialCreateRequest` / `CredentialResponse` — provider, label, encrypted payload (never echoed in plaintext).
- `WebhookTriggerRequest` — signed payload that starts a run from CI.

Artifact paths (screenshots, videos) are validated by `_validate_artifact_path` to
prevent path traversal.

## Failure modes

- `401` — auth missing.
- `403` — caller does not own the test/credential.
- `404` — test/run/credential not visible to caller.
- `409` — cancel called on already-finished run.
- `422` — invalid body OR invalid artifact path index.

## Source-of-truth tables

- `browser_tests` — test definitions.
- `browser_test_credentials` — per-user encrypted credentials.
- `browser_test_runs` — run history with artifact pointers.

[src]: ../../src/neura/server/api_browser_tests.py
[r1]: ../../src/neura/server/api_browser_tests.py#L374
[r2]: ../../src/neura/server/api_browser_tests.py#L417
[r3]: ../../src/neura/server/api_browser_tests.py#L441
[r4]: ../../src/neura/server/api_browser_tests.py#L466
[r5]: ../../src/neura/server/api_browser_tests.py#L479
[r6]: ../../src/neura/server/api_browser_tests.py#L500
[r7]: ../../src/neura/server/api_browser_tests.py#L513
[r8]: ../../src/neura/server/api_browser_tests.py#L532
[r9]: ../../src/neura/server/api_browser_tests.py#L617
[r10]: ../../src/neura/server/api_browser_tests.py#L656
[r11]: ../../src/neura/server/api_browser_tests.py#L674
[r12]: ../../src/neura/server/api_browser_tests.py#L681
[r13]: ../../src/neura/server/api_browser_tests.py#L718
[r14]: ../../src/neura/server/api_browser_tests.py#L731
[r15]: ../../src/neura/server/api_browser_tests.py#L790

