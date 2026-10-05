---
doc_id: runbooks.langfuse-debugging
title: "Runbook — Langfuse Debugging"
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
human_summary: Runbook for debugging Neura agent runs via Langfuse traces — finding a trace, slicing by user/session/release, interpreting chat-feedback scores, verifying redaction, and recovering from tracing outages.
machine_summary: Langfuse debugging runbook covering trace search by trace_id/session_id, observation tree interpretation, user-thumbs score (LANGFUSE_USER_THUMBS_SCORE_NAME), token/cost details from LLMUsage, mask_langfuse_payload secret redaction verification, and LANGFUSE_ENABLED + sample rate troubleshooting.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- observability
- langfuse
- llm
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.secret-rotation
disclosure_group: procedure
source_paths:
  md: docs/runbooks/langfuse-debugging.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: Duration-outlier guidance now refers to the Vercel AI Gateway (ADR-0029).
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
order: 60
summary: Runbook for debugging Neura agent runs via Langfuse traces.
---

# Runbook — Langfuse Debugging

## Scope

Covers using Langfuse to debug Neura agent runs — finding the right
trace, drilling into observations, interpreting chat-feedback scores,
and confirming the secret-redaction pipeline did its job. The client
boundary is at [`src/neura/observability/langfuse.py`][langfuse-source];
all Neura agent code paths funnel through `start_langfuse_observation`,
`update_langfuse_observation`, and `end_langfuse_observation`.

**In scope:** traces from `chat_agent`, MCP tool calls, flow runs
(`src/neura/flows/`), and chat-feedback scores (`user-thumbs` score).
**Out of scope:** Langfuse prompt management (we don't use it),
self-hosted Langfuse instance provisioning (we use the managed cloud
service), and metrics-only observability (Sentry / Railway logs).

## Alert / signal

Reach for this runbook when:

* **Triggered by a customer report**: "the assistant answered weirdly",
  "this response is wrong", "feedback didn't register". Get the
  conversation timestamp and user email; map to a trace.
* **Triggered by a dev question**: "why did the flow take 40s?",
  "which model did the chat use?", "did the MCP tool call succeed?".
  Langfuse is the per-run timeline.
* **Triggered by a regression**: error rate spike in Sentry, latency
  spike in Railway metrics — Langfuse is the next layer of detail.
* **Routine** — sampling 1-2 traces a day during high-traffic windows
  for unexpected redaction misses or score anomalies.

Operator-side signals that something is wrong:

* Langfuse dashboard shows zero new traces in the last 5 minutes
  during business hours (tracing outage — see Cause: tracing offline).
* A trace contains a string that looks like a secret (token, API
  key) — `mask_langfuse_payload` failed (see Cause: redaction miss).
* Many `user-thumbs` `-1` scores in a short window — model regression
  or prompt regression.

## Severity

* **SEV-3** — a single user reports a bad answer; Langfuse trace shows
  expected model + tool path but a logically wrong completion. File
  a quality ticket; no operational impact.
* **SEV-2** — Langfuse tracing is offline (`LANGFUSE_ENABLED=true` but
  no traces landing). Neura functions, observability is blind.
  Diagnose and restore within 4 hours.
* **SEV-1** — Langfuse trace contains a secret value (raw bearer
  token, raw API key) in `input` / `output` / `metadata`. Treat as a
  credential exposure: rotate the leaked credential immediately per
  [`secret-rotation`][secret-rotation] "emergency" flavor.

## Cause: finding the right trace

**Diagnosis.** Customer gave you a timestamp + email, OR a frontend
chat URL, OR nothing specific. Each maps to a different search path.

**Recovery (workflow).**

1. **Open Langfuse.** The base URL comes from the
   `LANGFUSE_BASE_URL` (or fallback `LANGFUSE_HOST`) setting; check
   Infisical:
   ```bash
   infisical secrets get LANGFUSE_BASE_URL --env=prod --plain
   ```
2. **If you have a `trace_id`** (from Sentry breadcrumb, application
   log, or persisted on a chat message row):
   ```bash
   # In production Postgres, traces are persisted on chat_message:
   # check the column that stores trace_id (varies by table).
   psql "$DATABASE_PUBLIC_URL" -c "
     SELECT id, trace_id, observation_id, created_at
       FROM chat_message
      WHERE id = '<message-id>';"
   ```
   Then paste the `trace_id` into the Langfuse "Trace" search box.
3. **If you have a user email**: in Langfuse, filter `Traces` by
   `user_id` (Neura sets this to the Neura user UUID, not the email
   — map email → UUID first via the users table).
4. **If you have a session/conversation ID**: filter by `session_id`.
5. **If you only have a rough timestamp**: filter `Traces` by
   `timestamp` ± 5 minutes; sort by user/session to narrow.

## Cause: interpreting an observation tree

**Diagnosis.** You found the trace. Now you need to understand what
happened. Langfuse observations are nested spans built by
`start_langfuse_observation(as_type="span" | "generation" | ...)`.

**Recovery.**

1. **Read the top-level span** — `name` is typically the entry point
   (`chat_agent.run`, `flow.run.<flow-name>`). `metadata` holds
   request-scoped info.
2. **Read each generation** — `as_type="generation"` is an LLM call.
   `model`, `model_parameters`, `usage_details`, `cost_details` are
   set by [`langfuse.py`][langfuse-source] helpers. Compare
   `usage_details.input_tokens` + `output_tokens` against the model's
   context window — a near-max value means the prompt was too large.
3. **Read each tool call** — MCP tool calls land as spans with
   `name = "mcp.<server>.<tool>"`. Errors land in `output` as
   `{"error": "..."}`.
4. **Check duration outliers.** A 30s+ generation is usually a high
   reasoning effort on GPT-6.1 Sol, or a gateway provider retry (the
   generation's `provider_metadata.gateway.routing` lists each attempt). A 10s+ tool call is usually
   the design-system Postgres warming up.

## Cause: chat-feedback score interpretation

**Diagnosis.** Customer left a thumbs-up/thumbs-down on a chat message;
the frontend posts to `/api/proxy/chats/:id/messages/:message_id/feedback`
which calls `submit_langfuse_user_thumbs_score` with a stable
`score_id` (see `feedback_score_id` in [`langfuse.py`][langfuse-source]).

**Recovery.**

1. **Find the score in Langfuse.** Scores are namespaced under
   `LANGFUSE_USER_THUMBS_SCORE_NAME = "user-thumbs"`. Filter `Scores`
   by `name=user-thumbs` and the trace_id or session_id.
2. **Interpret the value.**
   * `1` = thumbs up.
   * `0` = thumbs down (Langfuse BOOLEAN representation; Neura's
     internal signed score is `-1`).
3. **Check `score_id` uniqueness.** Score IDs are
   `neura:<source>:<message_id>:<user_key>`. Duplicate IDs upsert in
   Langfuse — re-submission is idempotent.
4. **For aggregate quality dashboards**, group scores by `metadata.source`
   (e.g. `chat`, `flow`) and compute thumbs-up rate per source/model.

## Cause: tracing offline (no new traces landing)

**Diagnosis.** Langfuse dashboard shows no traces in the last N
minutes during what should be active traffic. Confirm Neura *thinks*
tracing is on:

```bash
# Check the prod env's Langfuse config:
infisical secrets list --env=prod --format=json \
  | jq '.[] | select(.secretKey | test("LANGFUSE")) | .secretKey'

# Confirm LANGFUSE_ENABLED=true and keys are present.
infisical secrets get LANGFUSE_ENABLED --env=prod --plain
```

If `LANGFUSE_ENABLED=true` but no traces are landing, the SDK is
either failing to flush or failing to construct the client.

**Recovery.**

1. **Tail `neura-api` for `langfuse.` log lines** (the module logs
   non-fatal failures with the `langfuse.` prefix):
   ```bash
   railway logs --service neura-api 2>&1 \
     | grep -i 'langfuse\.' | tail -50
   ```
   Common patterns:
   * `langfuse.client_init_failed` — keys wrong or base URL
     unreachable.
   * `langfuse.observation_start_failed` — SDK exception during
     ingestion.
   * `langfuse.score_create_failed` — score path raised; usually
     a missing `trace_id`.
2. **If keys are wrong**, rotate per
   [`secret-rotation`][secret-rotation] (scheduled flavor — Langfuse
   keys are dual-active capable).
3. **If base URL is unreachable**, confirm via:
   ```bash
   curl -fsS "$LANGFUSE_BASE_URL/api/public/health"
   ```
   If Langfuse's status page is also red, no action needed — wait it
   out. Tracing failures are non-fatal to Neura.
4. **If `LANGFUSE_SAMPLE_RATE` is < 1.0**, the SDK may be sampling
   out traces. Confirm in Infisical; reset to `1.0` for production
   diagnostics.
5. **Flush manually** by deploying any benign change to `neura-api`
   — the SDK flushes on shutdown.

## Cause: redaction miss (secret in trace)

**Diagnosis.** A trace `input`, `output`, `metadata`, or
`model_parameters` field contains a string that looks like a secret
(Bearer token, `sk-`/`pk-`-prefixed key, GitHub `gh[pour]_` token,
Slack `xox[baprs]-` token). The `mask_langfuse_payload` redactor
should have replaced it with `[REDACTED]`; it didn't.

**Recovery (SEV-1 path).**

1. **Identify the leaked value.** Copy the literal string from the
   trace.
2. **Rotate the upstream credential.** Route to
   [`secret-rotation`][secret-rotation] "emergency" flavor. Do this
   before fixing the redactor — the secret is already in Langfuse's
   storage.
3. **Delete the leaked trace** from Langfuse (Trace → Delete in the
   UI; or via Langfuse API).
4. **Fix the redactor.** Inspect the secret's shape. Add a pattern
   to `_SECRET_PATTERNS` or a key name to `_SECRET_KEY_NAMES` /
   `_SECRET_KEY_SUFFIXES` in [`langfuse.py`][langfuse-source].
5. **Add a regression test** in `tests/test_langfuse.py` (or the
   nearest existing test module) that the new secret shape is
   redacted by `redact_secrets`.
6. **File a SEV-1 postmortem.** Track the time-from-introduction
   to time-from-rotation as the exposure window.

## Escalation

* **SEV-1 trigger**: secret detected in a Langfuse trace. Page
  Abhirup via Slack DM; post in `#eng-incidents`. GitHub Issue
  within 1 hour. Postmortem within 7 days.
* **SEV-2 trigger**: tracing offline for >1 hour during business
  hours. Notify on-call but do not page; Neura functions, this
  is observability degradation.
* **Code ownership**: Langfuse client boundary at
  [`src/neura/observability/langfuse.py`][langfuse-source]. Owned
  by `platform`.
* **Past incidents / linked work**: scan
  `.claude/bugs/JOURNAL.md` for `langfuse` and `redaction` tags.

## Changelog

| Date | Author | Change |
|---|---|---|
| 2026-05-23 | docs-overhaul-runbook-author | Authored content during Phase 2 of docs overhaul. |

[langfuse-source]: ../../src/neura/observability/langfuse.py
[secret-rotation]: secret-rotation.md
