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
