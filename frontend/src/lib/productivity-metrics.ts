/**
 * Labels, units and one-line definitions for the productivity summary keys
 * (project 032). Time-series metrics get their labels/descriptions from
 * `GET /api/productivity/metrics`; summary keys are not in that catalogue,
 * so their copy lives here, derived from the spec's "Definitions" section.
 * When `/metrics` does carry a key, its description wins (see `describe`).
 */

import type { ProductivityMetricDef, SummaryKey } from "@/lib/api/productivity";

export type SummaryUnit = "count" | "pct" | "min" | "hours" | "chars" | "ratio" | "score";

export interface SummaryMetricMeta {
  label: string;
  unit: SummaryUnit;
  group: SummaryGroup;
  description: string;
}

export type SummaryGroup =
  | "Effort"
  | "Prompts"
  | "Sessions"
  | "Time"
  | "Agent questions"
  | "Output"
  | "Insights";

export const SUMMARY_GROUPS: readonly SummaryGroup[] = [
  "Effort",
  "Prompts",
  "Sessions",
  "Time",
  "Agent questions",
  "Output",
  "Insights",
];

export const SUMMARY_METRICS: Record<SummaryKey, SummaryMetricMeta> = {
  active_days: { label: "Active days", unit: "count", group: "Effort", description: "Days with at least one human prompt." },
  human_prompts: { label: "Human prompts", unit: "count", group: "Effort", description: "Messages a person typed, including slash commands. Subagent, headless and system traffic excluded." },
  prompts_per_active_day: { label: "Prompts / active day", unit: "ratio", group: "Effort", description: "Human prompts divided by active days." },
  slash_commands: { label: "Slash commands", unit: "count", group: "Prompts", description: "Human prompts that were slash commands." },
  prompt_chars_median: { label: "Prompt length (median)", unit: "chars", group: "Prompts", description: "Median characters per prompt after stripping system reminders." },
  prompt_chars_mean: { label: "Prompt length (mean)", unit: "chars", group: "Prompts", description: "Mean characters per prompt." },
  prompt_chars_p90: { label: "Prompt length (p90)", unit: "chars", group: "Prompts", description: "90th-percentile characters per prompt." },
  prompt_words_median: { label: "Prompt words (median)", unit: "count", group: "Prompts", description: "Median words per prompt." },
  prompts_over_500_chars_pct: { label: "Prompts > 500 chars", unit: "pct", group: "Prompts", description: "Share of prompts longer than 500 characters." },
  prompts_under_20_chars_pct: { label: "Prompts < 20 chars", unit: "pct", group: "Prompts", description: "Share of prompts shorter than 20 characters." },
  total_chars_typed: { label: "Characters typed", unit: "chars", group: "Prompts", description: "Total characters across all human prompts." },
  steered_sessions: { label: "Steered sessions", unit: "count", group: "Sessions", description: "Interactive sessions with at least one human prompt." },
  steered_sessions_per_active_day: { label: "Steered sessions / active day", unit: "ratio", group: "Sessions", description: "Steered sessions divided by active days." },
  prompts_per_session_median: { label: "Prompts / session (median)", unit: "ratio", group: "Sessions", description: "Median human prompts per steered session." },
  prompts_per_session_mean: { label: "Prompts / session (mean)", unit: "ratio", group: "Sessions", description: "Mean human prompts per steered session." },
  prompts_per_session_p90: { label: "Prompts / session (p90)", unit: "ratio", group: "Sessions", description: "90th-percentile human prompts per steered session." },
  subagent_runs: { label: "Subagent runs", unit: "count", group: "Sessions", description: "Subagent sessions spawned from the person's sessions." },
  headless_agent_runs: { label: "Headless agent runs", unit: "count", group: "Sessions", description: "Headless sessions (codex exec, orchestrator, Codex launched by Claude Code)." },
  agent_run_per_prompt_median_min: { label: "Agent run / prompt (median)", unit: "min", group: "Time", description: "From a prompt to the session's last activity before the next prompt." },
  agent_run_per_prompt_p90_min: { label: "Agent run / prompt (p90)", unit: "min", group: "Time", description: "90th percentile of agent run time after a prompt." },
  human_wait_median_min: { label: "Human wait (median)", unit: "min", group: "Time", description: "From the end of an agent run to the next prompt in the same session." },
  human_wait_p75_min: { label: "Human wait (p75)", unit: "min", group: "Time", description: "75th percentile of human wait time." },
  engaged_hours: { label: "Engaged hours", unit: "hours", group: "Effort", description: "Prompts merged into blocks while gaps are 15 min or less, plus 5 min per block. A proxy for hands-on time." },
  engaged_hours_per_active_day: { label: "Engaged hours / active day", unit: "hours", group: "Effort", description: "Engaged hours divided by active days." },
  agent_hours_all_sessions: { label: "Agent hours", unit: "hours", group: "Effort", description: "Distinct minutes with any event, per session, summed. Parallel sessions add up." },
  agent_hours_per_engaged_hour: { label: "Agent hours / engaged hour", unit: "ratio", group: "Effort", description: "Leverage: agent hours for every hour of hands-on time." },
  agent_questions_asked: { label: "Agent questions", unit: "count", group: "Agent questions", description: "AskUserQuestion, request_user_input, ask_user_question and plan approvals raised by agents." },
  questions_per_100_prompts: { label: "Questions / 100 prompts", unit: "ratio", group: "Agent questions", description: "Agent questions per hundred human prompts." },
  questions_answered_pct: { label: "Questions answered", unit: "pct", group: "Agent questions", description: "Share of agent questions paired with an answer." },
  question_answer_latency_median_min: { label: "Answer latency (median)", unit: "min", group: "Agent questions", description: "Median time from a question to its answer." },
  picked_first_option_pct: { label: "Picked first option", unit: "pct", group: "Agent questions", description: "Share of answered questions where the first offered option was chosen." },
  plan_approvals: { label: "Plan approvals", unit: "count", group: "Agent questions", description: "ExitPlanMode / exit_plan_mode requests." },
  prs_opened: { label: "PRs opened", unit: "count", group: "Output", description: "Pull requests opened by the person's GitHub login." },
  prs_merged: { label: "PRs merged", unit: "count", group: "Output", description: "Pull requests merged in the period." },
  prs_merged_per_active_day: { label: "PRs merged / active day", unit: "ratio", group: "Output", description: "Merged PRs divided by active days." },
  median_hours_to_merge: { label: "Time to merge (median)", unit: "hours", group: "Output", description: "Median hours from PR open to merge." },
  merged_lines_changed: { label: "Merged lines changed", unit: "count", group: "Output", description: "Additions plus deletions across merged PRs." },
  comments_per_pr_mean: { label: "Comments / PR", unit: "ratio", group: "Output", description: "Mean conversation comments per PR." },
  review_threads_per_pr_mean: { label: "Review threads / PR", unit: "ratio", group: "Output", description: "Mean review threads per PR." },
  reviews_per_pr_mean: { label: "Reviews / PR", unit: "ratio", group: "Output", description: "Mean reviews per PR." },
  agent_marked_prs_pct: { label: "Agent-marked PRs", unit: "pct", group: "Output", description: "Share of PRs whose body carries an agent-attribution marker." },
  issues_opened: { label: "Issues opened", unit: "count", group: "Output", description: "GitHub issues opened." },
  prs_reviewed_for_others: { label: "PRs reviewed for others", unit: "count", group: "Output", description: "Other people's PRs this person reviewed or commented on." },
  merged_prs_per_engaged_hour: { label: "Merged PRs / engaged hour", unit: "ratio", group: "Output", description: "Merged PRs per hour of hands-on time." },
  prompts_per_merged_pr: { label: "Prompts / merged PR", unit: "ratio", group: "Output", description: "Human prompts per merged PR." },
  clarity_score: { label: "Prompt clarity (est.)", unit: "score", group: "Insights", description: "Estimated. Mean clarity score (0-100) of task prompts (ones that start or redirect a task; short follow-ups like 'continue' are excluded), read by a model against five criteria: names components, says what done looks like, says how to verify, states constraints, gives context." },
  satisfied_rate: { label: "Sessions ending satisfied (est.)", unit: "pct", group: "Insights", description: "Estimated. Share of sessions with a clear outcome that ended with the person satisfied." },
  preventable_comment_share: { label: "Review comments preventable by prompt (est.)", unit: "pct", group: "Insights", description: "Estimated. Share of linked review comments a clearer prompt would likely have avoided." },
};

/**
 * Definitions for the Trends catalogue metrics added by project 033. The
 * backend `/metrics` description wins when present; this is the fallback.
 */
export const INSIGHT_TREND_METRICS: Record<string, { label: string; unit: string; description: string }> = {
  clarity_score: { label: "Prompt clarity score", unit: "score", description: "Estimated. Mean clarity score (0-100) of task prompts; short follow-ups like 'continue' are excluded." },
  verification_rate: { label: "Prompts saying how to verify", unit: "pct", description: "Estimated. Share of prompts that say how to check the work." },
  satisfied_rate: { label: "Sessions ending satisfied", unit: "pct", description: "Estimated. Satisfied sessions / sessions with a clear outcome." },
  confirmed_failure_modes: { label: "Confirmed failure modes", unit: "count", description: "Failure modes confirmed by rules, not estimated." },
  preventable_comment_share: { label: "Preventable review comments", unit: "pct", description: "Estimated. Share of linked review comments a clearer prompt would likely have avoided." },
  review_comments_per_pr: { label: "Review comments per PR", unit: "ratio", description: "Review comments received per PR." },
};

/** Headline cards on Overview. */
export const HEADLINE_KEYS: readonly SummaryKey[] = [
  "human_prompts",
  "active_days",
  "engaged_hours",
  "agent_hours_all_sessions",
  "agent_hours_per_engaged_hour",
  "prompt_chars_median",
  "prs_merged",
  "agent_questions_asked",
];

const NUMBER = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });
const INTEGER = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });
/**
 * Durations and ratios: one fixed decimal below 100 so a column reads
 * 3.0 / 1.2 rather than 3 / 1.2, whole numbers from 100 up (1,485 h).
 */
const FIXED1 = new Intl.NumberFormat(undefined, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const measured = (v: number) => (Math.abs(v) >= 100 ? INTEGER.format(v) : FIXED1.format(v));

/** Format a value by unit. `null`/`undefined`/non-finite → an em dash. */
export function formatValue(v: number | null | undefined, unit: string): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  switch (unit) {
    case "pct":
    case "percent":
      // Contract `_pct` keys are 0-100.
      return `${NUMBER.format(v)}%`;
    case "min":
    case "minutes":
      return `${measured(v)} min`;
    case "hours":
    case "h":
      return `${measured(v)} h`;
    case "score":
      return INTEGER.format(v);
    case "count":
    case "chars":
      return Math.abs(v) >= 100 ? INTEGER.format(v) : NUMBER.format(v);
    default:
      return measured(v);
  }
}

export function summaryLabel(key: string): string {
  return (SUMMARY_METRICS as Record<string, SummaryMetricMeta>)[key]?.label ?? humanize(key);
}

export function summaryUnit(key: string): string {
  return (SUMMARY_METRICS as Record<string, SummaryMetricMeta>)[key]?.unit ?? "count";
}

/** Definition for a key: `/metrics` description first, local copy second. */
export function describe(key: string, catalogue?: ProductivityMetricDef[]): string | undefined {
  const fromApi = catalogue?.find((m) => m.key === key)?.description;
  return (
    fromApi ||
    (SUMMARY_METRICS as Record<string, SummaryMetricMeta>)[key]?.description ||
    INSIGHT_TREND_METRICS[key]?.description
  );
}

export function humanize(key: string): string {
  const s = key.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}
