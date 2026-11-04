---
doc_id: projects.035-agent-efficiency-score.spec
title: 035 — Per-employee coding-agent Efficiency Score
section: projects
type: spec
doc_kind: project_spec
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-10-19'
last_updated: '2026-10-19'
last_reviewed_at: '2026-10-19'
review_due_at: '2027-01-17'
review_cadence: 90d
human_summary: A Devin-style efficiency score per employee, built from Neura telemetry. Phase 1 (shipped) prices each lineage root in compute units. Later phases add useful-work and human-equivalent-hours digest fields, calibration, the score API and UI, and a coaching hook.
machine_summary: 'Score = 100 x (E + 0.2 V (1 - E)), with E = r(useful human-equivalent hours per CU) and V = r(useful hours per active day), where r(x) = x / (x + team median), over a 30-day window. Grade Unknown below 10 useful sessions. Phase 1: neura.telemetry.agent_pricing, ProductivityRepository.agent_cost_rows, GET /api/productivity/agent-cost. Ingest fix: fact events carry gen_ai_response_id (telemetry 032), dedupe_usage, Codex token_usage; scripts/rederive_token_usage.py. Phase 2: digest prompt version 3 fields useful_work / useful_work_reason / complexity / human_equiv_hours (telemetry 033), telemetry_effort_calibration, /api/productivity/calibration routes, neura.telemetry.efficiency.calibration_stats. Phase 3: score API and UI. Phase 4: Coach UserPromptSubmit hook in agent-skills.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- telemetry
- productivity
related_docs:
  implements: []
  depends_on:
  - projects.032-productivity-dashboard
  - projects.033-prompt-quality-and-rework
  governed_by:
  - decisions.0030-agent-cost-in-compute-units
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: project
source_paths:
  md: docs/projects/035-agent-efficiency-score/spec.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - document body
  review_required_fields:
  - owners
changelog:
- date: '2026-10-20'
  author: agent-efficiency-score
  change_type: updated
  summary: Review fixes - per-event pricing, per-field-max dedupe, Grok/Devin pricing, stricter gate, write-once self-reports, hidden estimates, team-median privacy, tagline dropped.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-19'
  author: agent-efficiency-score
  change_type: updated
  summary: Laptop-side gaps (daemon stall, EOF seeding, .zst rollouts) and the per-laptop Codex rescan procedure.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-19'
  author: agent-efficiency-score
  change_type: updated
  summary: Phase 4 coach hook shipped in agent-skills#79.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-19'
  author: agent-efficiency-score
  change_type: updated
  summary: Phase 3 score API (/api/productivity/efficiency) and Efficiency tab, gated on calibration.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-19'
  author: agent-efficiency-score
  change_type: updated
  summary: Token ingest fix (usage dedupe, Codex token_count) with re-derive plan; phase 2 effort fields and calibration API; phase 3 gate.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-19'
  author: agent-efficiency-score
  change_type: created
  summary: Design and phase plan; phase 1 (price table, cost per root, agent-cost API) implemented.
  content_changed: true
  reviewers: []
  related_pr: null
---

# 035 — Per-employee coding-agent Efficiency Score

## Why

Devin's [efficiency-based cost controls](https://devin.ai/blog/efficiency-based-cost-controls)
score each user by how much productive work they get per unit of agent spend, instead of
capping spend. Neura already captures almost every input that needs. This project turns
those inputs into a score that an engineer can act on.

## The score

```
score = 100 × (E + 0.2 · V · (1 − E))
E = r(useful human-equivalent hours / compute units)   efficiency
V = r(useful human-equivalent hours / active day)      volume
r(x) = x / (x + team median of x)                      0..1; 0.5 at the median, flattens above it
```

- **Window:** sessions whose lineage root started in the last 30 days.
- **Grade Unknown** below 10 useful root sessions in the window. No number is shown.
- `r` is relative to the team median. It needs no hand-tuned constant, and it can't run
  away for an outlier.

## Inputs

| Input | Source | State |
|---|---|---|
| Spend (CU per root) | `telemetry_fact_sessions` token columns × `agent_pricing.PRICES`, grouped by `COALESCE(lineage_root_id, id)` | **Phase 1, shipped** |
| Useful work | A linked PR merged (`telemetry_session_prs` → main-DB `github_prs.merged_at_remote`, joined in app code, no cross-DB FK), else the digest's `useful_work` verdict | Digest field shipped (phase 2); PR join in phase 3 |
| Human-equivalent hours | Digest field `human_equiv_hours`, calibrated against self-reports | **Phase 2, shipped** |
| Active days | `telemetry_fact_productivity_hourly` (MT/018) | exists |

### Price table (phase 1)

One compute unit (CU) is one USD at list price ([ADR-0030](../../decisions/0030-agent-cost-in-compute-units.md)).
The table is keyed by provider and longest model prefix, with four token classes: input,
output, cache read and cache write. Anthropic prices come from the first-party API list.
Codex reuses the gateway GPT-6 prices, and Grok uses the docs.x.ai list price. Cache
writes use the 1-hour rate (2x input), because Claude Code writes every cache entry with
the 1-hour lifetime. Devin bills ACUs: `DEVIN_USD_PER_ACU` is the contract rate and stays
unset until confirmed. Ingest doesn't capture Grok usage or Devin ACUs yet, so both still
land in `unpriced_tokens`; they never read as free, and a person whose tokens are mostly
unpriced is graded "unknown". Codex and Grok report input including cache reads, so cache
reads are subtracted before input is priced. Each usage event is priced at its own model
(the session's dominant model when the event names none), so mixed-model sessions and
the in-session coach agree.

`GET /api/productivity/agent-cost?from&to&user_ids` returns, per person: `compute_units`,
`root_sessions`, `sessions`, `cu_per_root`, `unpriced_tokens` and `model_mix`. Scope works
like every productivity route: yourself by default, and `user_ids=all` only for admins.

## Token ingest fix and re-derive plan

Checking the cached-token figures against real transcripts turned up two ingest bugs.
Both are fixed in this PR:

- **Claude usage was counted up to N times.** Claude Code writes one transcript line per
  content block of a reply, and every line repeats the reply's full `usage`. A sample
  session had 69 lines for 40 replies. Fact events now carry `gen_ai_response_id`
  (`message.id`; telemetry migration 032). `output_tokens` grows across a reply's lines
  (53% of 27,310 multi-line replies sampled; input and cache never change), so
  `dedupe_usage` keeps each record at its per-field maximum: a later line carries only
  its increase. Ingest reads what is already stored for the session, so a reply split
  across two upload batches still counts once.
- **Codex usage was never read.** The daemon ships Codex `token_count` lines as
  `token_usage` events. Ingest now reads `last_token_usage` (input, `cached_input_tokens`,
  `cache_write_input_tokens`, output). It keys the record by the cumulative total, so a
  repeated `token_count` counts once. `turn_context` and `session_meta` facts carry the
  model, so the session's dominant model resolves. Codex `input_tokens` includes cached
  tokens. That's stored as reported, and pricing subtracts the cached part.

Rows ingested before the fix keep the old counts until they are re-derived:

1. Deploy, then run telemetry migrations 032 and 033. Both only add nullable columns or a
   new table, so they make no table rewrite.
2. Dry run on a sample. It prints each session's totals before and after, and writes
   nothing:
   `infisical run -- uv run python scripts/rederive_token_usage.py --dry-run --limit 20`.
   Expect Claude cache-read totals to drop by roughly 40%, and Codex sessions to go from
   zero to non-zero.
3. Run it for real over the score window first (`--since <30 days ago>`), then for all
   history. Each session is one transaction and the script is idempotent, so it's safe to
   stop and re-run. Updates on compressed Timescale chunks are slower. Run the older
   history off-peak.
4. Check: cost per person from `/api/productivity/agent-cost` before and after. The
   productivity dashboards read the same token columns, so their token figures change by
   the same amount. Note this in the release notes.

`scripts/backfill_fact_events.py` applies the same dedupe to rows it inserts, but it
never updates existing rows. The re-derive script is what does that.

### Laptop-side gaps (found 2026-10-19)

The re-derive script only fixes rows Neura already has. Checking one laptop
(`devbox`, user `a000...0001`) against production turned up three ways Codex history
never reached Neura at all:

1. **Upload retry loop.** Production ingest takes more than 30 s on some batches, and
   the daemon's HTTP timeout is 30 s. The daemon aborts (HTTP 499 at the edge) and
   resends the same batch byte for byte, forever. The server still finishes each
   abandoned attempt (the events show up as deduped on the next try), so every retry
   repeats the full server-side work. This machine's last successful upload was
   **2026-09-25**. Two shapes are slow:
   - Batches from the prompt-history file. The server recovers each line's real
     session id from its payload, so one 1,000-line batch fans out to about 146
     sessions, handled one at a time.
   - Batches that create many new Codex sessions. About 256 KB took 30 to 40 s,
     although most batches take well under a second.

   Pre-`183b760` daemons also capped the queue at 256 MiB, above the unit's memory
   limit, so the backlog piled up behind the stuck batch. Upgrading to `3a602ff`
   cleared this machine's backlog (1.6M events in about 75 minutes) once the poison
   batch was gone. Durable fixes, not yet made: the daemon should split a batch after
   a timeout and cap distinct sessions per request, and the server should batch its
   per-session work.
2. **EOF seeding.** The Aug 8 first run started each existing file at its end, so July
   and early-August sessions were never uploaded. In a sample of 11 July sessions, 10 had
   no assistant replies in Neura.
3. **Compressed rollouts.** Codex compresses older rollouts to `.jsonl.zst`, and no daemon
   version reads `.zst`. Anything not uploaded before compression (cases 1 and 2) is
   invisible to the daemon.

**Per-laptop rescan (each engineer runs it on their own machine):**

1. Check `~/.local/state/code-telemetry/health.json` and upgrade the daemon if it is
   stalled or older than `3a602ff`. Wait for `buffered_events` to settle near zero.
2. Pick the target rollouts: `.zst` files from before the daemon's first healthy upload,
   and from any stall window.
3. Run a temporary second daemon instance under `systemd-run` (CPU 50%, `MemoryHigh`
   600M, `Nice` 15, idle IO, its own config and state file). Seed its state from the
   main daemon's, so the history file and other already-synced files aren't re-sent.
   Use `max_batch_bytes` 256 KB and `http_timeout_seconds` 150. Point its `codex_root` at a
   scratch folder, and decompress the targets into that folder 150 at a time, deleting
   each batch once its offsets show it fully synced. Never decompress into
   `~/.codex/sessions`: Codex would list the copies as sessions.
4. The server dedupes Codex lines by content hash, so overlap with what's already
   ingested is harmless. New `token_usage` lines go through the current ingest code.

Run on `devbox` from 2026-10-20 00:19 to 17:18 UTC: 3,333 files, 1,469,166 events, 0
failed uploads, system load mostly 1 to 3. A sample check against production afterwards:
12 July sessions went from 1 with replies and usage to 12, and 12 sessions from Sep 24 on
went from 8 to 12. Two lines over 4 MB (Codex `item_completed` blobs) were dropped from
the scratch copies. The daemon can't ship a line that size and halts on that file
forever, so the driver filters them while decompressing. A `code-telemetry rescan` command
that reads `.zst` directly would replace steps 2 and 3, and is the follow-up for other
laptops.

## Effort estimates and calibration (phase 2)

Digest prompt version 3 adds four fields to `telemetry_session_digests` (migration 033):
`useful_work`, `useful_work_reason`, `complexity` (`trivial|small|medium|large`) and
`human_equiv_hours`. Validation enforces three rules. No useful work means 0 hours. Hours
are clamped to the complexity ceiling (0.5, 2, 8 or 40 h). An estimate with no
complexity, or with a non-numeric value, becomes null. Inflating the hours therefore also
means claiming bigger work, which is what calibration checks.

Digests from versions 1 and 2 have null effort fields, and the score counts only version
3 and later. Regeneration costs money and isn't automatic: run
`scripts/backfill_session_digests.py --regenerate` over the 30-day window within the
digest token budget.

Calibration (`telemetry_effort_calibration`):

- `GET /api/productivity/calibration/candidates` lists the caller's recent useful families
  that have no self-report yet. It returns titles only, with no estimate, so the estimate
  can't anchor the answer.
- `POST /api/productivity/calibration` takes `{root_session_id, hours, note}`. Only the
  family's owner can report on it, admins included. Reports are write-once (409 on a
  repeat), so nobody can revise toward the estimate after seeing it.
- The digest's `human_equiv_hours` and `complexity` are withheld from
  `GET /api/telemetry/sessions/{id}/digest` (and the workbench MCP tool) until the family's
  owner has self-reported or the gate passes.
- `GET /api/productivity/calibration` returns MAE, bias and the median estimate/self ratio
  per complexity bucket and overall (5+ pairs per bucket), plus the pairs. Scope works as
  on the other routes.

**Gate for phase 3:** the score isn't shown until all of these hold:
- at least 30 pairs overall, from at least 5 engineers who each reported 3 or more times;
- no one engineer supplies more than 30% of the pairs;
- overall |bias| is at most 25% of the mean self-report, and the median ratio is between
  0.67 and 1.5;
- the medium and large buckets each have 8 or more pairs and pass the same bias and
  ratio checks on their own. If calibration fails, fix the prompt (version 4) and
recalibrate. Don't patch the number afterwards.

## Score API and UI (phase 3)

`GET /api/productivity/efficiency?user_ids&to&preview` covers the 30 days ending at
`to`:

- **Useful root:** a linked PR (`high` or `medium` confidence) that merged, looked up
  through `merged_pr_keys` on the main DB, or a digest saying `useful_work = true`.
  Hours come only from digests at prompt version 3 or later. A useful root without one
  counts toward the 10-session minimum but adds no hours.
- **Medians are org-wide** over gradeable people, whatever the caller's scope, so a score
  means the same thing whoever looks at it. A viewer gets only their own row plus team
  aggregates. The team medians, the scored count and the distribution are all withheld
  below 5 gradeable people: with 2 people, a median is the other person's figure.
- **Gate:** `calibration_gate` checks the last 90 days of self-reports. While it's
  closed, every person reads `grade = calibrating` with `score` null, and the supporting
  metrics are still returned. Admins can pass `preview=true` to see the numbers early.
  Every preview call is logged (`productivity.efficiency_preview`), and the UI labels that
  mode "Previewing uncalibrated scores".
- **UI:** `/productivity/efficiency` (the "Efficiency" tab). One person sees their score
  card with Efficiency and Volume meters against the team median, the supporting
  metrics, the model mix, and "Check our estimates", which lists their calibration
  candidates with an hours input and no estimate shown. A multi-person scope shows a
  table plus the distribution.

The "Measures, not scores" tagline was dropped (decision 2026-10-20).

## Supporting metrics (phase 3, shown next to the score)

- Merged PRs per active day.
- CU per merged PR.
- Model mix (CU share by `provider:model`).
- Stuck-loop rate: the share of roots with digest `dead_ends` or a retry state, or with
  CU above the 90th percentile and no useful work.

## Phases

1. **Price table and cost per root.** Done in this PR: `neura/telemetry/agent_pricing.py`,
   `ProductivityRepository.agent_cost_rows`, the `/agent-cost` route, and tests.
2. **Digest fields and calibration.** Done (with the ingest fix above). Add `useful_work` (bool plus reason),
   `human_equiv_hours` (float, "how long a competent engineer would take without an
   agent") and `complexity` (`trivial|small|medium|large`) to the MT/025 session digest,
   under a new `prompt_version`. Rows on an older version re-digest lazily. Calibrate on a
   small panel of engineers' self-reported hours for recent roots, and report MAE and bias
   per complexity bucket before any score is shown.
3. **Score API and UI.** Done (see above). `GET /api/productivity/efficiency` (score, E, V, grade,
   supporting metrics), plus a card on the productivity page and a team view.
4. **Coach hook.** Done in agent-skills (abhirupghosh/agent-skills#79):
   `hooks/agent-cost-coach.sh`, a `UserPromptSubmit` hook. When the session's spend
   (plus its subagents') crosses a CU threshold, it shows the user one line. When the
   agent repeats a tool call or keeps failing shell commands, it warns the user and tells
   the model. Everything is computed locally and incrementally from the transcript with
   the same per-reply dedupe and prices as ingest, so nothing leaves the machine. Claude
   Code only for now; Codex is a follow-up.

## Risks

- **Gaming the estimate.** `human_equiv_hours` comes from an LLM reading the transcript,
  so it can be inflated by prompting for "big" work. Mitigations: merged-PR gating
  dominates useful work, hours are capped per complexity bucket, and estimates are
  calibrated against self-reports and PR size.
- **Comparability across providers.** Token accounting differs by provider (cache
  semantics, reasoning tokens). CU at list price is a common yardstick, but it's not a
  perfect one. Model mix is shown so a reader can see the cause.
- **Flat-rate subscriptions vs list price.** Real marginal cost is close to zero on a seat
  plan. CU measures *how much compute the work consumed*, not what was paid. The UI must
  say so.
- **Surveillance perception.** Each person sees their own score first. Managers see team
  rollups (median and distribution), and individual drill-down needs the person to opt in
  or an admin role. The Unknown grade avoids judging thin samples.
- **Unpriced providers.** Grok usage and Devin ACUs aren't ingested yet, so heavy Grok or
  Devin users read as "unknown" until they are.
