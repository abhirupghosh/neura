# 033 — Insights in /productivity (UI + API)

Goal: help each person learn (1) how to prompt better and (2) which recurring review comments could be
prevented by a skill/rule, using the data project 033 already derives. **No new pages or tabs.**

## Principles (from research, 2026-09-25)
- One reusable pattern everywhere — **InsightPanel**: question → headline → chart → drawer with examples.
  Users learn it once; a **Lens** segmented control swaps the dataset, never the layout.
  A **Compare** control (none · team median · my top vs bottom third) is shared by every panel.
- Loop to support (DX Agent Experience Score): see your weakest dimension → compare your best vs worst
  examples → change one habit / adopt one rule → measure again.
- Self view by default. Team shown only as a faint median ("ghost") mark — never a ranked list of names.
- Every jev-derived number carries an **Estimated** badge and `n=`. Hide aggregates with n < 5
  (show "not enough data"). Rule-confirmed counts are labelled **Confirmed**.
- Rules/skills only help when narrow, path-scoped and human-approved (ETH 2602.11988; review-to-rule
  deployment 2607.13091). Drafts are suggestions to copy, never auto-applied; measure recurrence after.

## InsightPanel (frontend component)
Props: `panel`, `lenses[]`, `defaultLens`, `href` (home tab), `compact` (Overview card mode).
- Header: question text · Lens segmented control (≤5) · Compare picker · Estimated/Confirmed badge · n.
- L1 headline: one number + one-line deterministic takeaway (server-provided) + team-median ghost.
- L2 chart: horizontal bar list (new shared `BarList` in components/charts, also replaces the hand-rolled
  repos list) or 100% stacked bar; paired bars when Compare ≠ none. Clicking a bar opens the drawer.
- L3 drawer (`components/ui/sheet.tsx`): examples for the clicked key, paginated, each rendered by a
  per-panel example renderer (annotated prompt · session summary · review comment beside its originating
  prompt · theme with draft rule).
- State (panel, lens, compare, selected key) lives in the URL so views are shareable.

## Placement (existing tabs only)
- **Overview**: three compact InsightPanels — Prompt clarity, Session outcomes, Review comments — each
  linking to its home tab. Admin multi-person view keeps the comparison table; add 3 rows (clarity score,
  satisfied rate, preventable share) — no ranking.
- **Prompts**: InsightPanel `clarity` above the table. Lenses: *Coverage* (share of prompts meeting each
  of the 5 criteria), *Impact* (satisfied-outcome rate when criterion present vs absent — "lift"),
  *By task type*. Drawer: annotated prompts (criteria met/missing chips; highlight matched spans from
  deterministic features where available), lowest and highest scoring first.
- **Sessions**: InsightPanel `sessions`. Lenses: *Outcomes* (satisfied/partial/not/abandoned/unclear),
  *Failure modes* (confirmed per mode), *By clarity* (outcome mix for top vs bottom third clarity).
- **Output**: InsightPanel `review` above PRs. Lenses: *Why comments happen* (implementation slip /
  spec gap / verification gap / context gap), *Preventable by prompt*, *Recurring themes*. The themes
  lens drawer shows exemplar comments + a **Draft rule/skill** block (copy button; target file shown).
- **Trends**: new catalogue metrics usable in the chart builder: `clarity_score`, `verification_rate`,
  `satisfied_rate`, `confirmed_failure_modes`, `preventable_comment_share`, `review_comments_per_pr`.

## API contract (all under /api/productivity; same scoping as today — user_ids omitted → self;
others/all → admin; from/to/tz as elsewhere)

### GET /insights?panel=&lens=&compare=&user_ids&from&to&tz
panel ∈ {clarity, sessions, review}; lens per panel:
- clarity: coverage | impact | task_type
- sessions: outcomes | failure_modes | by_clarity
- review: causes | preventable | themes
compare ∈ {none, team, thirds} (thirds = the person's own top vs bottom third by clarity).
Response:
```
{panel, lens, compare, estimated: bool, n: int, enough_data: bool,
 headline: {value: number|null, unit: "pct"|"score"|"count", label, team_median: number|null},
 takeaway: string|null,
 rows: [{key, label, value: number|null, n, compare_value: number|null, team_median: number|null,
         lift: number|null, estimated: bool}]}
```
Takeaways are deterministic templates filled from rows, e.g. "Your prompts say how to verify 18% of the
time; sessions that do end satisfied 1.6× as often." (only when both sides have n ≥ 5).

Definitions:
- clarity score = mean spec_score×100 over jev-scored human prompts (telemetry_fact_prompt_jev join
  telemetry_prompt_quality_effective). Criterion present = its probability ≥ 0.5.
- satisfied rate = outcome='satisfied' / sessions with an outcome (excluding 'unclear').
- impact lift = satisfied rate of sessions where ≥ half the prompts meet the criterion ÷ where < half.
- confirmed failure modes = rows in telemetry_session_failure_modes_effective with confirmed.
- review causes: comment classes eligible for the objective analysis. implementation_slip =
  preventable_p < 0.5 AND missing='none' OR issue is defect with preventable_p < 0.5; spec/verification/
  context gap = preventable_p ≥ 0.5 by `missing` (requirement+constraint → spec gap). Comments with no
  originating session go in `not_linked` (shown, greyed).

### GET /insights/examples?panel=&lens=&key=&user_ids&from&to&limit(≤50)&cursor
```
{items: [...], next_cursor}
```
Item shapes:
- clarity: {session_id, prompt_index, ts, tool, repo, text (full prompt; self or admin only),
  spec_score, criteria: {names_components, states_done_criteria, says_how_to_verify, states_constraints,
  gives_context: prob}, outcome, matches (deterministic spans, optional)}
- sessions: {session_id, ts, tool, repo, outcome, outcome_confidence, first_prompt_preview,
  failure_modes: [mode], prompts: n}
- review: {comment_id, pr: {repo, number, title, url}, body_preview, path, reviewer_kind, class, cause,
  preventable_p, missing, originating_prompt_preview}
- themes: see /themes item.

### GET /themes?user_ids&repo&from&to&limit
Deterministic recurring-issue clusters over eligible review comments (default window 90 days):
```
{items: [{id, title, slip_type, path_area, n_comments, n_prs, n_authors, addressed_rate,
          preventable_share, score, last_seen, exemplars: [{comment_id, pr_url, path, body_preview}],
          draft: {target: "claude_rule"|"agents_md"|"checklist"|"prompt_habit", path_glob, markdown}}]}
```
- Keys: slip_type (curated lexicon over the classifier's output + comment text: null_handling,
  error_handling, concurrency, async_await, sql_query, security_input, type_contract, resource_cleanup,
  tests_missing, performance, other) × path_area (first two dirs + extension).
- Keep clusters with ≥3 comments across ≥2 PRs. score = n_comments_90d × (0.5 + preventable_share) ×
  exp(-age_days/30) × (1 + log(n_prs)).
- Draft markdown is template-filled (no generative model): frontmatter (name, description naming the
  situation/files, paths glob), one Rule sentence from a per-slip_type template, Why (counts), Do/Don't
  (from the most typical exemplar), a runnable Check line per slip_type, Evidence (3 PR links). target =
  prompt_habit when preventable_share ≥ 0.5 (route to prompt coaching), else claude_rule.
- Recurrence tracking (later): record adopted themes; show "since adopted: n recurrences".

### Timeseries catalogue additions
clarity_score (mean), verification_rate (pct), satisfied_rate (pct), confirmed_failure_modes (count),
preventable_comment_share (pct), review_comments_per_pr (ratio). Computed at query time from the fact
tables (no hourly rollup change) and bucketed like existing metrics.
