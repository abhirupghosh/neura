---
doc_id: projects.033-prompt-quality-and-rework.insights-ui
title: 033 — Insights in /productivity (UI + API)
section: projects
type: design_note
doc_kind: design_note
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-09-25'
last_updated: '2026-09-25'
last_reviewed_at: '2026-09-25'
review_due_at: '2026-12-24'
review_cadence: 90d
human_summary: 'How project 033 insights surface inside /productivity without new pages: one reusable
  InsightPanel pattern with a shared Lens and Compare control, helping people prompt better and spot review
  comments a skill or rule could prevent.'
machine_summary: 'Project 033 insights UI and API: InsightPanel (question, headline, chart, drawer of
  examples), Lens segmented control swapping datasets, Compare control (none, team median, my top vs bottom
  third), drawer drill-down, and the API shapes the panels read.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- productivity
- frontend
- telemetry
related_docs:
  implements:
  - projects.033-prompt-quality-and-rework
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: project
source_paths:
  md: docs/projects/033-prompt-quality-and-rework/insights-ui.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - document body
  - git history
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
  - last_reviewed_at
changelog:
- date: '2026-09-25'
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
- clarity score = mean spec_score×100 over jev-scored **task prompts** (telemetry_fact_prompt_jev join
  telemetry_prompt_quality_effective). Criterion present = its probability ≥ 0.5.
- task prompt (deterministic, `insights.is_task_prompt` / SQL twin `insights.task_prompt_sql`): the first
  human prompt of each session, plus any later human prompt with ≥ 12 words (`TASK_MIN_WORDS`) that is not a
  pure approval / continuation — a prompt made up entirely of `continue`, `go ahead`, `yes`, `ok`, `lgtm`,
  `merged`, `ship it`, `proceed`, `do it`, `looks good`, `thanks` and punctuation
  (`insights.APPROVAL_PATTERN`, case-insensitive). Every clarity read uses it: headline, coverage, impact,
  task_type, thirds (and so sessions/by_clarity), the summary `clarity_score`, the timeseries
  `clarity_score` / `verification_rate`, and the clarity examples drawer. UI copy for the Estimated
  tooltip: "Scored over prompts that start or redirect a task; short follow-ups like 'continue' are
  excluded."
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
  gives_context: prob}, outcome, highlights: [{start, end, criterion}]}
  `highlights` is the ONE highlight format: character offsets into `text` (`text[start:end]` is the span),
  computed server-side by locating each deterministic feature snippet (`telemetry_fact_prompt_features.matches`)
  in the returned `text` (exact, then case-insensitive; every occurrence), mapped feature → criterion
  (`insights.FEATURE_CRITERIA`: path/identifier refs → names_components, acceptance criteria →
  states_done_criteria, verification → says_how_to_verify, constraints → states_constraints, error trace /
  examples / repro steps / links → gives_context; `vague` / `asks` are not highlighted). Sorted,
  non-overlapping, ≤ 50; `[]` when nothing is found. The raw `matches` dict is no longer returned.
- sessions: {session_id, ts, tool, repo, outcome, outcome_confidence, first_prompt_preview,
  failure_modes: [mode], prompts: n}
- review: {comment_id, pr: {repo, number, title, url}, body_preview, path, reviewer_kind, class, cause,
  preventable_p, missing, originating_prompt_preview, originating_prompt, originating_prompt_at,
  originating_prompt_note}
  Originating prompts follow the prompt scope rule: a non-admin only gets prompts from sessions they own. When a
  comment's originating sessions all belong to someone else the prompt fields are null and
  `originating_prompt_note` = "Originating prompt belongs to another person." (nothing of theirs is read).
- themes: see /themes item.

### GET /themes?user_ids&repo&from&to&limit
Deterministic recurring-issue clusters over eligible review comments (default window 90 days):
```
{items: [{id, title, slip_type, path_area, n_comments, n_prs, n_authors, addressed_rate,
          preventable_share, score, last_seen, exemplars: [{comment_id, pr_url, path, body_preview}],
          draft: {target: "claude_rule"|"agents_md"|"checklist"|"prompt_habit", path_glob,
                  target_path: string|null, note: string|null, markdown}}]}
```
- `draft.target_path` is the repo-relative file the draft belongs in: `claude_rule` →
  `.claude/rules/<slip-type>.md` (slip_type with `_` → `-`), scoped by the `paths:` glob in the draft's
  frontmatter; `agents_md` → `AGENTS.md`; `checklist` → `.github/pull_request_template.md`;
  `prompt_habit` → `null` with `note` telling the reader to use it as a prompt habit (no file). Clients
  show `target_path` (or `note` when null) and only fall back to guessing when the key is absent.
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

## Implementation notes (backend, `feat/insights-api`)
- **Summary keys.** `/summary` returns `clarity_score`, `satisfied_rate`, `preventable_comment_share` per
  person for the Overview comparison table, computed by `insights.summary_headlines` from the same loads as
  `/insights` (clarity/coverage, sessions/outcomes, review/preventable headlines) — null when n < 5.
Code: `src/neura/server/api_productivity_insights.py` (routes), `src/neura/telemetry/insights.py` (panel
math, takeaways), `src/neura/github/review_themes.py` (themes + drafts), repository reads in
`src/neura/db/repositories/productivity_repo.py`. Clarifications and small deviations from the contract above:

- **Row semantics per lens.** clarity/coverage: value = % of scored prompts meeting the criterion, `lift` filled
  too (the takeaway uses it). clarity/impact: value = satisfied rate of sessions meeting the criterion, n = those
  sessions, `lift` as defined. clarity/task_type: value = clarity score of that task type, n = prompts.
  sessions/outcomes: value = % of sessions with an outcome (unclear included in the mix; the headline excludes
  it). sessions/failure_modes: value = sessions with the confirmed mode (count), headline = total confirmed
  (session, mode) pairs, `estimated=false`. sessions/by_clarity: value = outcome % in the top clarity third,
  `compare_value` = bottom third, whatever `compare` is. review/causes: value = % of all eligible comments
  (incl. `not_linked`), headline = preventable share of linked comments. review/preventable: rows keyed by
  `missing` (requirement, constraint, verification, context), value = % of linked comments. review/themes:
  rows = top 10 themes, value = n_comments, `estimated=false`.
- **Compare.** `thirds`: row `value` = the top clarity third, `compare_value` = the bottom third (headline and
  `n` stay overall); for review, a comment belongs to a third through its originating sessions. Not applied to
  by_clarity (already paired) or themes. `team`: `compare_value` = `team_median` = the per-row median over users
  with row n ≥ 5; `headline.team_median` likewise. Allowed for non-admins (numbers only). sessions/by_clarity
  keeps `compare_value` = the bottom third under `team` too; the team comparison is only in `team_median`.
- **Suppression.** Panel n < 5 → `enough_data=false`, headline/rows/lift null, `takeaway=null`. A row whose own
  denominator is < 5 is nulled individually. Lift needs ≥ 5 rated sessions on each side. The review headline
  (preventable share) is judged on its own denominator — linked comments — not on all comments (`Core.headline_n`),
  for the panel, the team-median inputs and the summary key alike.
- **Causes mapping.** `linked` = an objective row exists with ≥ 1 originating session. Every `preventable_p < 0.5`
  is `implementation_slip` (the contract left non-defect, missing≠none, low-preventable comments unassigned).
  Preventable with `missing` = none/NULL → `spec_gap`.
- **Examples.** `key` is optional (omitted → all). clarity: coverage/impact key = criterion → prompts *missing*
  it; task_type key = task type; extra `order=asc|desc` (default asc = lowest score first) and an extra
  `task_type` field. `text` is the FULL prompt: for the page's rows only, the `user_message` events within 2 s of
  each stored prompt are re-extracted with the derivation's path (`extract_user_text` + `classify_message`,
  human classes) and matched on preview, capped at 20,000 chars (`text_truncated`); `text_source` is
  `events`, or `preview` (the stored 160-char preview) when the events are gone. Same self/admin scope rule as
  `/prompts`; `matches` carries the deterministic feature spans. sessions: outcomes key = outcome, failure_modes key =
  mode, by_clarity key = outcome (items from top then bottom third, clearest first; extra `clarity` field).
  review: causes key = cause, preventable key = missing kind, themes key = theme `id`. Review items carry an
  extra `ts`; `originating_prompt_preview` / `originating_prompt` (full text, capped at 4,000 chars,
  `originating_prompt_truncated`) / `originating_prompt_at` = the originating sessions' human prompt sent most
  recently before the comment.
  Cursors are opaque; limit ≤ 50 (422 above).
- **Review comment rows** are deduped on `(repo_full_name, pr_number, github_comment_id, kind)` in SQL
  (`github_prs` fans out one row per linked project), preferring an evaluated copy, before any aggregate,
  theme or example.
- **Themes.** Only comments on PRs authored by the scoped users; `repo` matches `owner/name` or `name`.
  Clusters are scored first; exemplars (typicality over a deterministic ≤ 60-comment sample per cluster, by
  sha1 of the comment id) and drafts are built only for the themes returned. Drafts treat paths and comment
  text as untrusted: YAML frontmatter via `yaml.safe_dump`, the check's directory `shlex.quote`d (single line),
  heading / Don't text markdown-escaped (backticks, brackets, parentheses, angle brackets), the code fence longer
  than any backtick run in the check, and evidence limited to well-formed `https://` URLs in `<...>`.
  Theme `id` = first 12 hex of sha1(`slip_type|path_area`) (stable across calls). Draft Don't = the typical
  exemplar's first sentence quoted; `agents_md` / `checklist` targets are reserved (not emitted yet).
- **Timeseries.** `/metrics` gains the six keys; `clarity_score` has `aggregation="mean"`, units add
  `score`/`pct`. Prompts bucket by `occurred_at`, sessions by `last_active_at`, preventable share by comment
  time, `review_comments_per_pr` = eligible comments on PRs opened in the bucket ÷ PRs opened in the bucket.
  Ratios are null on an empty bucket; `confirmed_failure_modes` is zero-filled. The four estimated metrics
  (`clarity_score`, `verification_rate`, `satisfied_rate`, `preventable_comment_share`) are null in any bucket
  where their own denominator (scored task prompts / rated sessions / linked comments) is < 5.
