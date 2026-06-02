---
doc_id: runbooks.railway-private-networking
title: Railway Private Backend Routing
section: runbooks
type: runbook
doc_kind: operational_runbook
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-06-02'
last_updated: '2026-06-02'
last_reviewed_at: '2026-06-02'
review_due_at: '2026-07-02'
review_cadence: 90d
human_summary: Procedure for switching Neura frontend server-side backend calls to Railway private networking, measuring before/after latency, and rolling back.
machine_summary: "Runbook for setting neura-frontend BACKEND_URL to http://neura-api.railway.internal:8080, keeping browser/OAuth URLs public, setting UVICORN_HOST=:: only when IPv6 private networking requires it, measuring payload route latency with shared route metadata and exact capture-time readback validation, and rolling back to the public backend URL."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- operator
- agent
systems:
- railway
- frontend
- backend
- payload-efficiency
related_docs:
  implements:
  - projects.017-react-score-and-page-efficiency
  depends_on:
  - runbooks.production-deploy
  - runbooks.infisical-railway-sync
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.projects
  - api.github-prs
  - api.linear
  - api.agent-orchestrator
disclosure_group: operations
source_paths:
  md: docs/runbooks/railway-private-networking.md
  html: docs/runbooks/railway-private-networking.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - Railway private networking docs checked 2026-06-02
  - frontend/src/app/api/proxy/[...path]/route.ts
  - frontend/next.config.ts
  - frontend/Dockerfile
  review_required_fields:
  - owners
changelog:
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added stdout-only readiness and route-plan preflight mode for no-artifact production audits.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required strict production captures to verify Better Auth session proof and record only an auth user-id hash.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added readiness artifact readback fields and redacted input templates for missing production measurement inputs.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required comparison artifacts to prove public-before-private capture chronology and actual full-to-summary byte reductions.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required strict production captures to avoid saved response bodies and required non-empty telemetry summary row proof.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required telemetry summary metric headers in frontend proxy measurement gates.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Hardened frontend proxy measurements to validate route class and byte reduction across every iteration.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required Railway readback source provenance in strict frontend proxy measurement artifacts.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added backend metric columns to frontend proxy measurement artifacts.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required runtime proxy backend-route header proof in public/private measurements.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Documented the shared frontend proxy route metadata used by capture and comparison scripts.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Documented capture-time public/private Railway readback validation.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required production origin, cookie-present, and Railway readback metadata for public/private comparisons.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required representative IDs and cookie source metadata in public/private comparison artifacts.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added a no-network readiness preflight for representative IDs and cookie source presence.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required require-all comparison artifacts and status-history validation for rollout proof.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added public/private capture metadata to comparison artifacts for rollout auditability.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required strict production captures to use the production frontend base URL and private cookie-file permissions.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added same-origin, require-reductions, and iteration-count validation to the public/private artifact comparison step.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added OAuth callback redirect pass-through and blocking proof for private BACKEND_URL rollout safety.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added route-plan preflight and canonical route-set comparison guards to the rollout procedure.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Tightened the default Railway comparison command to allow zero latency regressions.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Documented sensitive response-header redaction in measurement artifacts.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added public/private phase and forbidden response text validation to the comparison gate.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added the default measurement-harness guard that fails if browser-visible responses contain railway.internal.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added the focused proxy route test that proves OAuth callbacks stay public when BACKEND_URL is private.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added public/private measurement comparison output as a rollout verification artifact.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added the strict --require-reductions guard to public/private measurement commands.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added the required public OAUTH_BACKEND_URL production variable for private BACKEND_URL rollout.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Pointed public/private measurement steps at the authenticated proxy measurement script.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Updated Railway CLI variable commands and bounded board measurement paths.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added UVICORN_HOST preflight, production API port guidance, and Better Auth cookie measurement flow.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: created
  summary: Added production change, rollback, and measurement procedure for Railway private backend routing.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Railway Private Backend Routing

> **Companion HTML:** [railway-private-networking.html](railway-private-networking.html)

Use this when moving `neura-frontend` server-side backend traffic from the
public API URL to Railway private networking. Do not expose
`*.railway.internal` domains to browser-side JavaScript.

## Prerequisites

- Railway access to the `neura` project and production environment.
- Permission to change variables on `neura-frontend`.
- The current public backend URL value for rollback.
- Representative IDs for measurement: `PROJECT_ID`, `TEAM_ID`,
  `LINEAR_ISSUE_ID`, `SESSION_ID`, and `PR_NUMBER`.
- `curl` and `jq` installed locally.
- Do not run measurement commands with `set -x`; they may include auth headers.

Railway private networking notes verified on June 2, 2026:

- Services in the same project environment receive internal
  `railway.internal` DNS names.
- Private network addresses are not reachable from browser client-side code.
- New Railway environments support internal IPv4 and IPv6; legacy environments
  may be IPv6-only.
- Services should listen on `::` when IPv6 compatibility is required.
- Private networking is unavailable during build phase, so build steps must not
  fetch from the private backend.
- `Dockerfile` exposes `UVICORN_HOST`, defaulting to `0.0.0.0`; set it to `::`
  only when the target environment needs an IPv6-compatible private listener.

## Procedure

1. Record the current frontend backend URL.

```bash
railway variable list --service neura-frontend --environment production --kv | rg '^BACKEND_URL='
```

Expected output as of June 2, 2026: `BACKEND_URL=https://api.neura.abhirupghosh.com`.
Store it in the rollout notes as `ROLLBACK_BACKEND_URL`.

2. Check whether the backend listener needs IPv6 compatibility.

```bash
railway variable list --service neura-api --environment production --kv | rg '^UVICORN_HOST=' || true
```

Expected output: either no line, which means the image default
`UVICORN_HOST=0.0.0.0` is in effect, or an explicit `UVICORN_HOST=` line.
If private-network connection tests time out in an IPv6-only legacy
environment, set `UVICORN_HOST=::` on `neura-api`, redeploy the backend, and
verify public `/health` before changing frontend routing.

```bash
railway variable set --service neura-api --environment production "UVICORN_HOST=::"
railway up --service neura-api
```

Expected output: Railway confirms the variable update and the backend deploy
passes the existing `/health` check.

3. Capture public-route baseline measurements before changing variables.

```bash
BASE="https://neura.abhirupghosh.com"
PUBLIC_BACKEND_URL_READBACK="https://api.neura.abhirupghosh.com"
PUBLIC_BACKEND_URL_READBACK_SOURCE="railway-cli"
export PROJECT_ID="<representative-project-id>"
export SESSION_ID="<representative-telemetry-session-id>"
export TEAM_ID="<representative-linear-team-id>"
export LINEAR_ISSUE_ID="<representative-linear-issue-id>"
export PR_NUMBER="<representative-github-pr-number>"

GITHUB_WEBHOOK_SECRET=ci-test-secret \
uv run python scripts/measure_frontend_proxy_payloads.py \
  --phase public \
  --base-url "$BASE" \
  --print-route-plan \
  --stdout-only

read -rsp "Better Auth Cookie header: " COOKIE_HEADER; echo
export BETTER_AUTH_COOKIE="$COOKIE_HEADER"

GITHUB_WEBHOOK_SECRET=ci-test-secret \
uv run python scripts/measure_frontend_proxy_payloads.py \
  --phase public \
  --base-url "$BASE" \
  --check-readiness \
  --backend-url-readback "$PUBLIC_BACKEND_URL_READBACK" \
  --backend-url-readback-source "$PUBLIC_BACKEND_URL_READBACK_SOURCE" \
  --require-all \
  --stdout-only

GITHUB_WEBHOOK_SECRET=ci-test-secret \
uv run python scripts/measure_frontend_proxy_payloads.py \
  --phase public \
  --base-url "$BASE" \
  --iterations 3 \
  --backend-url-readback "$PUBLIC_BACKEND_URL_READBACK" \
  --backend-url-readback-source "$PUBLIC_BACKEND_URL_READBACK_SOURCE" \
  --require-all \
  --require-reductions
```

Expected output: `--print-route-plan` and `--check-readiness` do not make
network requests. With `--stdout-only`, they print Markdown, preserve the same
non-zero validation for missing IDs/readiness failures, and do not create the
requested output directory. Without `--stdout-only`, `--print-route-plan`
writes `route-plan.json` and `route-plan.md`, and `--check-readiness` writes
`readiness.json` and `readiness.md`. The measurement run writes a Markdown
table plus an output directory under `/tmp/neura-payload-measurements/*-public`
containing `measurements.json` and `measurements.md`. Readiness exits non-zero
unless every representative ID and a non-empty env/file cookie source are
present, and when `--require-all` is set it also reports non-production
`--base-url` values and missing or mismatched readback/source prerequisites
before route sampling. It records `require_all`, readback values, readback
sources, and a redacted shell input template for missing IDs and the cookie
source, but never writes the cookie value or echoes already supplied IDs. If you use `--cookie-file`, set it to owner-only
permissions first with `chmod 600 <cookie-file>`; group- or world-readable
cookie files fail readiness and capture before network requests. Do not paste or
print the cookie into logs.
The public measurement artifact must also record the current Railway
`BACKEND_URL` readback as `https://api.neura.abhirupghosh.com` and a non-empty
readback source such as `railway-cli`; with `--require-all`, capture fails
before network requests if `--base-url` is not `https://neura.abhirupghosh.com`, or if
this readback or its source is absent or different.
Strict public/private captures also verify the same cookie through the frontend
Better Auth proxy at `/api/auth/get-session` before route sampling, write only
safe auth preflight metadata to `auth-session.json`, and record
`auth_session_verified=true` plus a SHA-256 `auth_user_id_hash` in
`measurements.json`. Raw user IDs, session IDs, and cookie values are not
written.
The comparison gate rejects public artifacts that claim the private backend was
already active, omit readback source provenance, or record saved response
bodies instead of `save_bodies=false`. Strict public/private captures must not
use `--save-bodies`.

4. Confirm representative baseline calls were included.

The script measures full and summary pairs for telemetry sessions/events,
project tasks/sessions, GitHub project/org PRs, Linear issues/boards, and
agent-orchestrator project/team/ticket boards. If a route is skipped, provide
the missing ID and rerun with `--require-all`. If a route returns `401`, `302`,
or another non-2xx status, refresh the Better Auth session cookie from a
session-safe environment without printing it; redirects usually mean the run is
measuring the login flow rather than authenticated proxy payloads.

`--require-reductions` makes the command fail if any executed summary route is
not smaller than its full route. Keep it enabled for the final public and
private measurement evidence.

The measurement harness also scans every measured response body for
`railway.internal` by default. With `--require-all`, any browser-visible private
domain leak fails the measurement without writing or printing the body. Response
header artifact files redact credential-bearing headers such as `Set-Cookie`,
`Cookie`, `Authorization`, and `Proxy-Authorization`.

The frontend proxy also emits `x-neura-proxy-backend-route` on ordinary proxy
responses. The value is a non-secret route class, not the backend URL:
`public`, `private`, or `local`. Public captures must record `public`, private
captures must record `private`, and `measurements.md` includes a `Proxy route`
column for fast review. The measurement and comparison scripts fail closed when
the required public/private route class is missing or wrong.
Capture artifacts retain per-iteration byte counts and route-class header
history, so strict captures and comparisons reject transient wrong route classes
and transient summary byte regressions instead of trusting only the final
sample.

The same `measurements.md` table includes `Full rows`, `Summary rows`,
`Summary backend bytes`, and `Projection` columns when backend metric headers
are present. Telemetry summary routes should populate these from
`X-Neura-Row-Count`, `X-Neura-Serialized-Bytes`, and
`X-Neura-Projection-Mode`; routes that do not emit those headers leave the
cells blank. Strict capture and comparison gates require those three summary
metric headers for telemetry session and event routes across every recorded
iteration.

5. Set the frontend server-side backend URL to the private API service and keep
   OAuth proxy traffic public.

```bash
railway variable set --service neura-frontend --environment production "OAUTH_BACKEND_URL=https://api.neura.abhirupghosh.com"
railway variable set --service neura-frontend --environment production "BACKEND_URL=http://neura-api.railway.internal:8080"
```

Expected output: Railway confirms the variable update.

`OAUTH_BACKEND_URL` is required because the Next.js proxy falls back to
`BACKEND_URL` for GitHub and Linear OAuth proxy routes when it is unset. As of
the June 2, 2026 read-only production audit, `OAUTH_BACKEND_URL` was unset, so
switching only `BACKEND_URL` would route OAuth proxy traffic through the private
origin too.

The route-level contract is covered by
`frontend/src/app/api/proxy/[...path]/route.test.ts`: ordinary proxy traffic
uses `BACKEND_URL`, while GitHub and Linear OAuth callbacks use
`OAUTH_BACKEND_URL` and keep `redirect: "manual"` so backend redirects reach
the browser. The same test proves allowed app-origin redirects pass through,
non-302 3xx statuses are preserved, and invalid or unexpected redirect origins
are blocked.

6. Keep OAuth and browser-visible URLs public.

```bash
railway variable list --service neura-frontend --environment production --kv | rg '^(OAUTH_BACKEND_URL|NEXT_PUBLIC_)='
```

Expected output: public origins only, including
`OAUTH_BACKEND_URL=https://api.neura.abhirupghosh.com`. Do not set `NEXT_PUBLIC_*`
variables to `*.railway.internal`.

7. Redeploy `neura-frontend`.

```bash
railway up --service neura-frontend
```

Expected output: a successful frontend deployment. This matters because
`frontend/next.config.ts` rewrites are evaluated during build and
`frontend/Dockerfile` treats `BACKEND_URL` as both a build-time and runtime
variable.

8. Capture private-route measurements after deploy.

```bash
PRIVATE_BACKEND_URL_READBACK="http://neura-api.railway.internal:8080"
OAUTH_BACKEND_URL_READBACK="https://api.neura.abhirupghosh.com"
PRIVATE_BACKEND_URL_READBACK_SOURCE="railway-cli"
OAUTH_BACKEND_URL_READBACK_SOURCE="railway-cli"

GITHUB_WEBHOOK_SECRET=ci-test-secret \
uv run python scripts/measure_frontend_proxy_payloads.py \
  --phase private \
  --base-url "$BASE" \
  --check-readiness \
  --backend-url-readback "$PRIVATE_BACKEND_URL_READBACK" \
  --backend-url-readback-source "$PRIVATE_BACKEND_URL_READBACK_SOURCE" \
  --oauth-backend-url-readback "$OAUTH_BACKEND_URL_READBACK" \
  --oauth-backend-url-readback-source "$OAUTH_BACKEND_URL_READBACK_SOURCE" \
  --require-all \
  --stdout-only

GITHUB_WEBHOOK_SECRET=ci-test-secret \
uv run python scripts/measure_frontend_proxy_payloads.py \
  --phase private \
  --base-url "$BASE" \
  --iterations 3 \
  --backend-url-readback "$PRIVATE_BACKEND_URL_READBACK" \
  --backend-url-readback-source "$PRIVATE_BACKEND_URL_READBACK_SOURCE" \
  --oauth-backend-url-readback "$OAUTH_BACKEND_URL_READBACK" \
  --oauth-backend-url-readback-source "$OAUTH_BACKEND_URL_READBACK_SOURCE" \
  --require-all \
  --require-reductions
```

Expected output: a new output directory under
`/tmp/neura-payload-measurements/*-private` with the same route set. Run the
private readiness preflight first so an expired or missing cookie source is
caught before collecting private-route evidence. With `--require-all`, capture
fails before network requests unless `--base-url` is
`https://neura.abhirupghosh.com`, `--backend-url-readback` is
`http://neura-api.railway.internal:8080`, `--oauth-backend-url-readback` is
`https://api.neura.abhirupghosh.com`, both matching readback source flags are
non-empty, and any `--cookie-file` is owner-only readable and writable.
Strict private captures also reject `--save-bodies`; production evidence must
use metric/header artifacts instead of archived authenticated response bodies.

9. Compare public and private measurement artifacts.

```bash
export PUBLIC_MEASUREMENTS_JSON="<path-to-public-measurements.json>"
export PRIVATE_MEASUREMENTS_JSON="<path-to-private-measurements.json>"

GITHUB_WEBHOOK_SECRET=ci-test-secret \
uv run python scripts/compare_frontend_proxy_measurements.py \
  --public "$PUBLIC_MEASUREMENTS_JSON" \
  --private "$PRIVATE_MEASUREMENTS_JSON" \
  --max-regressed-routes 0 \
  --output-dir /tmp/neura-payload-measurements/railway-private-comparison
```

Expected output: `comparison.md` and `comparison.json` summarizing paired
full/summary route health, public/private summary bytes, and p50 latency
deltas. The JSON also records `public_capture` and `private_capture` metadata
for phase, `base_url`, iteration count, require-all guard, reduction guard,
forbidden-text guard, present IDs, cookie source, cookie-present proof, Railway
readbacks, and measurement timestamp. The private capture timestamp must be
later than the public baseline timestamp, and both timestamps must include a
timezone.
The comparison command also rejects artifacts with the wrong phase label,
duplicate route names or missing route paths, incomplete canonical route sets,
public/private route path mismatches, non-production frontend `base_url`,
different `base_url` or iteration values, missing representative ID metadata,
missing authenticated cookie source metadata, missing `cookie_present=true`,
missing `railway.internal` forbidden-response guard, missing `--require-all` or
`--require-reductions` capture settings, public artifacts without public
`BACKEND_URL` readback, private artifacts without private `BACKEND_URL` readback
and public `OAUTH_BACKEND_URL` readback, route samples without the expected
`x-neura-proxy-backend-route` value, route samples that recorded forbidden
response text such as `railway.internal`, telemetry summary samples missing
row-count, serialized-byte, or projection-mode metric headers, telemetry summary
samples with missing, malformed, or zero row counts, artifacts that do not
record `save_bodies=false`, artifacts with missing, malformed, or timezone-less
capture timestamps, private artifacts captured before or at the same time as
the public baseline, artifacts whose recorded summary bytes are not smaller than
their paired full bytes, and any full or summary sample history with a non-2xx
iteration status. The measurement command
records every iteration status, so a transient non-2xx sample cannot be hidden
by a later successful sample. The capture and comparison scripts both import
route names, paths, required IDs, and Railway URL constants from
`scripts/frontend_proxy_route_metadata.py`, so the canonical route set has one
source of truth. Keep the default `--max-summary-regression-pct 0` unless
rollout notes explicitly explain why a small route-level regression is
acceptable.

## Verification

Success requires all of the following:

- Frontend `/health` remains healthy.
- Representative proxy calls return `status=200`.
- Public/private artifacts include one unique row per measured route, with both
  `full_path` and `summary_path` recorded.
- Public/private artifacts include the full canonical production route set from
  the measurement harness.
- Public/private readiness preflights pass before measurement, proving the same
  representative IDs, a non-empty cookie source, and strict readback/source
  prerequisites are available without making network requests or writing the
  cookie value. Use `--stdout-only` for dry audits that should also avoid
  writing readiness or route-plan artifacts.
- Public/private artifacts have matching route paths, proving the same
  representative IDs were used for both phases.
- Public/private artifacts record timezone-aware `generated_at` values, and the
  private capture is later than the public baseline.
- Public/private artifacts record the full representative ID set and a
  non-empty authenticated cookie source in `measurements.json`.
- Public/private artifacts record `auth_session_verified=true` and a non-empty
  `auth_user_id_hash`, proving the cookie resolved to a Better Auth session
  without exposing the raw user ID or cookie.
- Public/private artifacts record `cookie_present=true`, the production
  frontend `base_url`, and the expected Railway `BACKEND_URL`/`OAUTH_BACKEND_URL`
  readbacks plus non-empty readback source fields for their phase. Capture
  commands with `--require-all` reject missing or mismatched readbacks or
  missing source provenance before route sampling.
- Public/private artifacts record `save_bodies=false`; strict capture commands
  reject `--save-bodies` before route sampling.
- Public/private artifacts record `x-neura-proxy-backend-route=public` for the
  public baseline and `x-neura-proxy-backend-route=private` for the private
  capture on every recorded full and summary route sample.
- Public/private artifacts record per-iteration byte counts, and every recorded
  summary sample is smaller than its paired full sample when
  `require_reductions=true`.
- The comparison step independently validates the recorded full-to-summary byte
  reductions for both artifacts, rather than trusting only the
  `require_reductions=true` metadata.
- Measurement Markdown artifacts surface backend row-count, serialized-byte,
  and projection-mode headers in the `Full rows`, `Summary rows`,
  `Summary backend bytes`, and `Projection` columns when routes emit them.
- Telemetry session and event summary artifacts include `x-neura-row-count`,
  `x-neura-serialized-bytes`, and `x-neura-projection-mode` in every recorded
  summary header sample, with parseable telemetry row counts of at least 1.
- Public/private artifacts have the same frontend `base_url`, the same
  iteration count, `require_all=true`, and `require_reductions=true`.
- Each summary proxy route is smaller than its paired full route.
- No browser-visible response contains `railway.internal`; the measurement
  harness checks this by default when `--require-all` is enabled.
- The comparison script exits successfully, or any allowed regressed routes are
  documented with the threshold and reason in rollout notes. The comparison
  must use a `phase=public` artifact for `--public` and a `phase=private`
  artifact for `--private`.
- The before/after measurement table is copied into
  `docs/projects/017-react-score-and-page-efficiency/spec.md`.

## Rollback

1. Restore the previous public backend URL.

```bash
railway variable set --service neura-frontend --environment production "BACKEND_URL=${ROLLBACK_BACKEND_URL}"
```

Expected output: Railway confirms the variable update.

2. Redeploy `neura-frontend`.

```bash
railway up --service neura-frontend
```

Expected output: a successful frontend deployment.

3. Re-run the baseline measurement calls from step 3.

Expected output: routes return to the previous public-backend latency and
status profile.

## Troubleshooting

- `ENOTFOUND neura-api.railway.internal`: confirm both services are in the same
  Railway project and environment.
- Connection timeout in a legacy environment: confirm the backend binds to `::`
  or an IPv6-compatible host by setting `UVICORN_HOST=::` on `neura-api` and
  redeploying the backend before changing frontend routing.
- OAuth callback failure: restore or set `OAUTH_BACKEND_URL` to the public API
  origin.
- Build failure after setting private URL: confirm build steps do not fetch from
  the private backend; Railway private networking is runtime-only for service
  traffic.

## Related docs

- [Project 017 spec](../projects/017-react-score-and-page-efficiency/spec.md)
- [Production deploy runbook](production-deploy.md)
- [Infisical / Railway sync](infisical-railway-sync.md)
- Railway private networking: <https://docs.railway.com/private-networking>
- Railway best practices: <https://docs.railway.com/overview/best-practices>
