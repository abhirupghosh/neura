---
doc_id: projects.032-productivity-dashboard
title: 032 — Productivity dashboard
section: projects
type: spec
doc_kind: project_spec
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-09-24'
last_updated: '2026-09-24'
last_reviewed_at: '2026-09-24'
review_due_at: '2026-12-23'
review_cadence: 90d
human_summary: Live /productivity pages that show each user their own AI-assisted engineering effort and
  output over time, with admins able to view any user or the whole org; replaces the offline team-productivity-report
  workbook.
machine_summary: 'Project 032 spec: /api/productivity endpoints scoped to the caller (admin-only cross-user
  and org rollup, reusing the fail-closed telemetry capabilities check), prompt classification from src/neura/telemetry/prompt_classifier.py,
  data model, /productivity UI with customisable charts, and the frozen API contract v1.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- telemetry
- productivity
- frontend
related_docs:
  implements: []
  depends_on:
  - decisions.0023-telemetry-analytics-substrate
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.033-prompt-quality-and-rework
disclosure_group: project
source_paths:
  md: docs/projects/032-productivity-dashboard/spec.md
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
- date: '2026-09-24'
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

# 032 — Productivity dashboard

## Goal
Give every Neura user a view of their own AI-assisted engineering effort and output over time, and give
admins (today: only `abhirup.ghosh@`) the same view for everyone. This replaces the offline
`team-productivity-report` workbook (2026-09-24) with live, filterable pages and customisable charts.

## Access
- A normal user sees only their own data. `user_id` in any request is ignored/rejected unless it is theirs.
- An admin can pick any user, several users, or "everyone" (org rollup).
- Enforcement is on the backend. The existing telemetry capabilities check (`/api/telemetry/capabilities`,
  `useCanReadOrg` / `useOwnUserId`, fail closed) is reused; the UI hiding is cosmetic.

## Definitions (source of truth: `src/neura/telemetry/prompt_classifier.py`)
- **Human prompt**: a message a person typed, including slash commands. Excluded: subagent prompts
  (sidechain / `agentId`), Codex spawned subagents and `<codex_delegation>`, headless sessions
  (`codex_exec`, Codex launched by Claude Code, agent-orchestrator), Grok background calls (Grok humans are
  wrapped in `<user_query>`), Codex auto-approval reviewer prompts, Codex duplicate `response_item`
  records, hook feedback, task notifications, cross-session "Another Claude session sent a message",
  compaction resumes, skill bodies. `<system-reminder>` spans are stripped before measuring length.
- **Session classes**: interactive (steered = ≥1 human prompt), claude_subagent_transcript,
  subagent_session, headless_agent, grok_agent, guardian_review.
- **Prompt length**: characters and words of the stripped prompt text.
- **Agent run after a prompt**: prompt → last activity minute in that session before the next prompt.
- **Human wait**: end of that agent run → next prompt in the same session.
- **Engaged minutes**: all of a user's human prompts (across sessions) merged into blocks while gaps ≤ 15 min,
  +5 min per block. A proxy for hands-on time.
- **Agent minutes**: distinct minutes with any event, per session, summed (parallel sessions add up);
  split into steered vs background.
- **Concurrency**: steered sessions active in the same minute (peak per hour/day, minutes with ≥2).
- **Agent questions**: `AskUserQuestion`, `request_user_input(_async)`, `ask_user_question`, plan approvals
  (`ExitPlanMode`/`exit_plan_mode`), paired to their answer by tool_call_id: answered, latency, answer length,
  picked the first option.
- **GitHub output**: PRs opened/merged, time to merge, size, conversation comments, reviews, review threads,
  agent-attribution marker in body; issues opened; PRs reviewed/commented for others. Requires a Neura user →
  GitHub login mapping.

## Data model
Derived, not computed per request. A periodic job (worker cron) recomputes recent windows incrementally and
writes to the telemetry DB:
- `telemetry_fact_prompts` — one row per human prompt (user, session, ts, tool, repo, chars, words, class,
  agent_run_sec, human_wait_sec, preview).
- `telemetry_fact_agent_questions` — one row per agent question (+ answer fields).
- `telemetry_productivity_hourly` — (user_id, hour) × the metric set below. Daily/weekly/org rollups are
  computed from it at query time (small table).
- Session class stored alongside sessions (column or side table).
- GitHub PR/issue facts in the main DB (or telemetry DB) refreshed by the same cron.

Hourly metric set: human_prompts, slash_commands, prompt_chars, prompt_words, distinct_sessions_steered,
sessions_started_steered, engaged_minutes, agent_minutes_steered, agent_minutes_background,
agent_run_minutes_after_prompts, human_wait_minutes, peak_concurrent_steered, parallel_minutes_2plus,
subagent_runs, headless_runs, agent_questions_asked, agent_questions_answered, question_answer_minutes,
prs_opened, prs_merged, merged_lines_changed, merged_pr_comments_received, issues_opened.

## API (all under `/api/productivity`, scoped by the rules above)
- `GET /summary?users&from&to` — headline table per user (the workbook's summary sheet).
- `GET /timeseries?users&metrics&grain=hour|day|week&from&to&group=user|all` — long-format series.
- `GET /breakdown?dim=repo|tool|length_bucket|session_class|question_tool|weekday_hour&users&from&to`.
- `GET /prompts`, `/questions`, `/prs`, `/sessions` — paginated drill-down tables with filters.

## UI (`/productivity`, new sidebar entry)
- **Overview**: summary cards and a per-person comparison table (admin) or self view; period selector.
- **Trends**: chart builder — pick metrics, grain (hour/day/week), users, chart type (line/area/bar), rolling
  average; saved views (localStorage first, like the analytics composer presets). URL holds the state.
- **Work patterns**: weekday × hour heatmap, prompt-length distribution, agent-run vs wait distributions,
  parallelism.
- **Repos**: per-repo prompts, sessions, agent hours, PRs.
- **Agent questions**: rates, latency, first-option share, table with previews.
- **Output**: PRs/issues/reviews over time and table.
- **Drill-downs**: prompts, sessions, PRs tables (filterable, paginated).
Reuse the SVG chart kit from `transcripts/_components/charts/` (move to a shared location), the combobox,
toggle-group and table components. Follow `frontend/DESIGN.md` tokens.

## Non-goals (v1)
- Ranking or scoring people. The pages show measures and definitions, not a verdict.
- Real-time updates (hourly freshness is enough).

## API contract v1 (frontend and backend build against this; change only by editing this section)
Scope: `user_ids` (comma-separated) omitted → caller only. Any id other than the caller's requires admin
(`neura.server.authz.is_admin`, stored `users.role`), else 403 — reuse the `_resolve_scope` pattern in
`api_telemetry.py`. `user_ids=all` (admin only) = every user with telemetry. Times are ISO-8601 UTC;
`from`/`to` default to the last 30 days. `tz` (IANA, default `UTC`) shifts hour/day/week bucketing and
weekday/hour-of-day breakdowns.

- `GET /api/productivity/capabilities` → `{user_id, is_admin, can_view_others}`
- `GET /api/productivity/people` → `{people: [{user_id, email, display_name, github_login, first_seen, last_seen}]}`
  (admin: everyone with telemetry; otherwise just the caller)
- `GET /api/productivity/summary?user_ids&from&to&tz` →
  `{from, to, freshness: {computed_through}, people: [{user_id, email, metrics: {<summary key>: number|null}}]}`
  Summary keys: active_days, human_prompts, prompts_per_active_day, slash_commands, prompt_chars_median,
  prompt_chars_mean, prompt_chars_p90, prompt_words_median, prompts_over_500_chars_pct,
  prompts_under_20_chars_pct, total_chars_typed, steered_sessions, steered_sessions_per_active_day,
  prompts_per_session_median, prompts_per_session_mean, prompts_per_session_p90, subagent_runs,
  headless_agent_runs, agent_run_per_prompt_median_min, agent_run_per_prompt_p90_min, human_wait_median_min,
  human_wait_p75_min, engaged_hours, engaged_hours_per_active_day, agent_hours_all_sessions,
  agent_hours_per_engaged_hour, agent_questions_asked, questions_per_100_prompts, questions_answered_pct,
  question_answer_latency_median_min, picked_first_option_pct, plan_approvals, prs_opened, prs_merged,
  prs_merged_per_active_day, median_hours_to_merge, merged_lines_changed, comments_per_pr_mean,
  review_threads_per_pr_mean, reviews_per_pr_mean, agent_marked_prs_pct, issues_opened,
  prs_reviewed_for_others, merged_prs_per_engaged_hour, prompts_per_merged_pr.
- `GET /api/productivity/metrics` → `{metrics: [{key, label, unit, description, aggregation: "sum"|"max"|"ratio"}]}`
  — the catalogue of time-series metrics (the hourly set plus derived: engaged_hours, agent_hours_total,
  avg_prompt_chars, prompts_per_engaged_hour, agent_hours_per_engaged_hour, avg_wait_between_turns_min).
- `GET /api/productivity/timeseries?user_ids&metrics&grain=hour|day|week&from&to&tz&group=user|all` →
  `{grain, series: [{user_id: string|"ALL", metric, points: [{t, v}]}]}` (zero-filled buckets).
- `GET /api/productivity/breakdown?dim=repo|tool|length_bucket|session_class|question_tool|weekday_hour|hour_of_day&user_ids&from&to&tz`
  → `{dim, rows: [{user_id, key, metrics: {prompts, chars, sessions, agent_hours, prs_merged, ...}}]}`
- Drill-downs, cursor-paginated `{items, next_cursor}` with `limit` (≤500), `cursor`, `user_ids`, `from`, `to`,
  plus filters: `GET /api/productivity/prompts?repo&tool&min_chars&q`,
  `GET /api/productivity/questions?tool&answered`, `GET /api/productivity/prs?repo&state`,
  `GET /api/productivity/sessions?session_class&repo&tool`.
- Admin only: `GET/PUT /api/productivity/github-identities` (`{user_id, github_login}`) and
  `POST /api/productivity/refresh` (enqueue a recompute).

### Contract v1 clarifications (as implemented; frontend built against these)
Where the list above was silent, backend and frontend agreed on:
- **Windows.** `to` omitted → now; presets send an hour-floored `from` only, custom ranges send `to` as
  the next local midnight (exclusive). Max window 400 days; `grain=hour` max 45 days (400 otherwise).
- **Timeseries.** `t` is the bucket start as ISO-8601 with the offset of `tz` (UTC by default). Count
  and minute metrics are zero-filled; ratio metrics (`aggregation: "ratio"`) are `null` when their
  denominator is 0. Buckets come from UTC-hour rows, each attributed to the local bucket holding its
  midpoint, so with a half-hour offset (Asia/Kolkata) a day is off by up to 30 minutes at each edge
  but day totals always equal the summary. Buckets are keyed by UTC instant (a DST fall-back hour
  stays two points). At most 200k points (users x buckets x metrics) per response, else 400.
  `group=all`: sums, except
  `peak_concurrent_steered`, which is the max over users.
- **Breakdown.** `weekday_hour` key is `"<dow>:<HH>"`, dow 0-6 with 0 = Sunday (Postgres `extract(dow)`);
  `hour_of_day` key is `"HH"`. Row metrics: prompt dims carry `prompts, chars, sessions, agent_hours,
  agent_run_hours, median_chars, median_agent_run_min, median_human_wait_min`; `repo`/`tool` add
  session-based `agent_hours` and `all_sessions`; `repo` adds `prs_merged` (by repo short name) when
  GitHub data is available; `session_class` carries `sessions, prompts, chars, agent_hours`;
  `question_tool` carries `asked, answered, rejected, median_latency_min, picked_first_option,
  custom_answer, in_non_interactive_sessions`.
- **Summary.** `*_pct` values are 0-100. GitHub keys are `null` for a person with no GitHub login
  mapped (and when the main DB is unreachable). PR metrics cover PRs *created* in the window.
- **Drill-down items** (extra fields may appear): prompts `id, user_id, session_id, ts, tool, repo,
  chars, words, agent_run_sec, human_wait_sec, preview` (+ `prompt_index, kind, length_bucket`);
  questions `id, user_id, session_id, ts, tool` (the question tool name), `repo, question_preview,
  answered, answer_latency_sec, answer_preview, picked_first_option` (null when unanswered) (+
  `agent_tool, session_class, is_plan_approval, ...`); prs `repo` (owner/name), `number, title, url,
  state (open|merged|closed), user_id, author_login, created_at, merged_at, lines_changed, comments,
  reviews, agent_marked` (+ `review_threads, hours_to_merge, additions, deletions`); sessions
  `session_id, user_id, tool, repo, session_class, started_at, ended_at, human_prompts,
  agent_minutes`. `session_id` is `telemetry_sessions.id` (the `/transcripts/<id>` id). Questions'
  `tool` filter matches the question tool name or the agent tool; `answered=true|false`. Session
  classes add `interactive_no_prompt` (interactive-looking, no human prompt; counted as background).
- **Admin.** `GET /github-identities` → `{identities: [{user_id, email, github_login, source:
  "override"|"linked"|null}]}`; `PUT` body `{user_id, github_login}` (`null` clears the override) →
  one identity, or 409 when the login is already mapped to another user. Mapping precedence for a
  user: admin override, then `user_identity_links` (`provider='github'`); across users a verified
  link owns a login over another user's override. `POST /refresh?full=false&lookback_hours=24` →
  202 `{status: "queued"|"already_queued", job_id, full}` (a unique `job_id` per request).
- **Errors.** A `tz` Postgres does not recognise is 400; a query over the 20 s statement timeout is
  503; `/prompts?q=` windows are capped at 120 days.
- **Not done:** `/metrics` lists only the time-series catalogue, not the summary keys (the UI keeps
  its own copy of those).
