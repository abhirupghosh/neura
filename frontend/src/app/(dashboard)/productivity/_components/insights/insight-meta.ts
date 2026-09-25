/**
 * Copy and presentation choices for the insight panels (project 033).
 *
 * One table drives every panel: the question it answers, its lenses, how
 * each lens is drawn (bars or a 100% split) and in what unit. Swapping a
 * lens swaps the dataset, never the layout.
 *
 * Copy rules: plain words, about "you" first, describe what happened
 * rather than judge it, never rank people.
 */

import type {
  ClarityCriterion,
  InsightCompare,
  InsightPanelKey,
  InsightUnit,
} from "@/lib/api/productivity";
import { formatValue } from "@/lib/productivity-metrics";

export type LensChart = "bars" | "share";

export interface LensMeta {
  label: string;
  /** One line under the chart saying how to read it. */
  hint: string;
  chart: LensChart;
  /** Unit of each row's `value`. */
  unit: InsightUnit | "ratio";
}

export interface PanelMeta {
  question: string;
  /** Same question when the view is someone else / a group (admin). */
  questionOthers: string;
  /** What `n` counts, singular / plural. */
  unitNoun: [string, string];
  /** Short name for the Overview card and the drawer. */
  name: string;
  href: string;
  homeTab: string;
  lenses: Record<string, LensMeta>;
}

export const PANEL_META: Record<InsightPanelKey, PanelMeta> = {
  clarity: {
    question: "How clear are your prompts?",
    questionOthers: "How clear are the prompts in this view?",
    unitNoun: ["prompt", "prompts"],
    name: "Prompt clarity",
    href: "/productivity/prompts",
    homeTab: "Prompts",
    lenses: {
      coverage: {
        label: "Coverage",
        hint: "Share of your prompts that meet each habit. Select one to see prompts with and without it.",
        chart: "bars",
        unit: "pct",
      },
      impact: {
        label: "Impact",
        hint: "How often sessions end satisfied when most prompts meet the habit. The chip is the lift against sessions where they don't.",
        chart: "bars",
        unit: "pct",
      },
      task_type: {
        label: "By task type",
        hint: "Average clarity score (0-100) by the kind of task.",
        chart: "bars",
        unit: "score",
      },
    },
  },
  sessions: {
    question: "How do your sessions end?",
    questionOthers: "How do sessions in this view end?",
    unitNoun: ["session", "sessions"],
    name: "Session outcomes",
    href: "/productivity/sessions",
    homeTab: "Sessions",
    lenses: {
      outcomes: {
        label: "Outcomes",
        hint: "How your sessions ended. Select a part to read those sessions.",
        chart: "share",
        unit: "pct",
      },
      failure_modes: {
        label: "Failure modes",
        hint: "Things that went wrong, counted only where a rule confirmed them.",
        chart: "bars",
        unit: "count",
      },
      by_clarity: {
        label: "By clarity",
        hint: "Outcome mix for your clearest third of sessions against your least clear third.",
        chart: "share",
        unit: "pct",
      },
    },
  },
  review: {
    question: "What do reviewers keep flagging on your PRs?",
    questionOthers: "What do reviewers keep flagging on these PRs?",
    unitNoun: ["comment", "comments"],
    name: "Review comments",
    href: "/productivity/output",
    homeTab: "Output",
    lenses: {
      causes: {
        label: "Why comments happen",
        hint: "Where review comments on your PRs likely came from. Comments with no linked session, and comments that were invalid or not acted on, are shown in grey and left out of the preventable rate.",
        chart: "share",
        unit: "pct",
      },
      preventable: {
        label: "Preventable by prompt",
        hint: "Share of linked, valid comments a clearer prompt would likely have avoided, by what the prompt was missing. Comments jev judges invalid, and comments never acted on before the PR was merged or closed, are excluded.",
        chart: "bars",
        unit: "pct",
      },
      themes: {
        label: "Recurring themes",
        hint: "Issues reviewers raised on 3+ comments across 2+ PRs. Each comes with a draft rule you can review and copy.",
        chart: "bars",
        unit: "count",
      },
      unattributed: {
        label: "Why not linked",
        hint: "Comments we could not trace to the session that wrote the code, by reason. The headline is the share that is linked.",
        chart: "bars",
        unit: "pct",
      },
    },
  },
};

export function lensMeta(panel: InsightPanelKey, lens: string): LensMeta {
  const lenses = PANEL_META[panel].lenses;
  return lenses[lens] ?? Object.values(lenses)[0];
}

export const COMPARE_LABELS: Record<InsightCompare, string> = {
  none: "None",
  team: "Team median",
  thirds: "My top vs bottom third",
};

/** Names for the main / compare series by compare mode. */
export function seriesNames(compare: InsightCompare): { value: string; compare: string } {
  if (compare === "thirds") return { value: "Your top third", compare: "Your bottom third" };
  return { value: "You", compare: "Team median" };
}

export const ESTIMATED_HELP =
  "Estimated: a model read your prompts and sessions and scored them. Good for spotting a direction, not a verdict on any one prompt.";
/** Which prompts clarity is scored over (spec: task prompts only). */
export const CLARITY_SCOPE_HELP =
  "Scored over prompts that start or redirect a task; short follow-ups like 'continue' are excluded.";
export const CONFIRMED_HELP =
  "Confirmed: counted where a deterministic rule matched, not estimated by a model.";

/** Minimum sample before any aggregate is shown (spec: hide n < 5). */
export const MIN_N = 5;

export const CRITERION_LABELS: Record<ClarityCriterion, string> = {
  names_components: "Names the parts to change",
  states_done_criteria: "Says what done looks like",
  says_how_to_verify: "Says how to verify",
  states_constraints: "States constraints",
  gives_context: "Gives context",
};

export const OUTCOME_LABELS: Record<string, string> = {
  satisfied: "Satisfied",
  partial: "Partly done",
  not: "Not done",
  abandoned: "Abandoned",
  unclear: "Unclear",
};

export const CAUSE_LABELS: Record<string, string> = {
  implementation_slip: "Implementation slip",
  spec_gap: "Spec gap",
  verification_gap: "Verification gap",
  context_gap: "Context gap",
  noise: "Invalid or not acted on (excluded)",
  not_linked: "Not linked to a session",
};

/** Why a review comment has no originating session (backend `UNATTRIBUTED_KEYS`). */
export const UNATTRIBUTED_LABELS: Record<string, string> = {
  written_by_hand: "Written by hand",
  author_no_telemetry: "Author has no telemetry",
  tool_not_captured: "Agent not captured",
  bot: "Bot-authored PR",
  no_match: "No matching session",
  pending: "Not checked yet",
};

export const DRAFT_TARGET_LABELS: Record<string, string> = {
  claude_rule: "Claude rule",
  agents_md: "AGENTS.md section",
  checklist: "Review checklist item",
  prompt_habit: "Prompt habit",
};

/** Shown when a draft has no file (a prompt habit). */
export const NO_FILE_LABEL = "Your own prompts (no file)";

/**
 * Where a draft lives. Prefers the contract's `draft.target_path`, then its
 * `note` when the path is `null` (a prompt habit); guesses the conventional
 * home for the target kind only when an older backend omits the key.
 */
export function draftLocation(
  draft: { target?: string; target_path?: string | null; note?: string | null } | undefined,
  slipType: string,
): string {
  if (draft && draft.target_path !== undefined) {
    return draft.target_path ?? draft.note ?? NO_FILE_LABEL;
  }
  return draftTargetPath(draft?.target ?? "claude_rule", slipType);
}

/** Fallback guess of a draft's home for backends that do not send `target_path`. */
export function draftTargetPath(target: string, slipType: string): string {
  switch (target) {
    case "claude_rule":
      return `.claude/rules/${slipType.replace(/_/g, "-")}.md`;
    case "agents_md":
      return "AGENTS.md";
    case "checklist":
      return ".github/pull_request_template.md";
    default:
      return NO_FILE_LABEL;
  }
}

export function formatInsight(v: number | null | undefined, unit: InsightUnit | "ratio"): string {
  if (unit === "ratio") return formatValue(v, "ratio");
  return formatValue(v, unit);
}

export function formatLift(lift: number | null | undefined): string | null {
  if (lift === null || lift === undefined || !Number.isFinite(lift)) return null;
  return `${lift.toFixed(1)}×`;
}

export function humanLabel(map: Record<string, string>, key: string | null | undefined): string {
  if (!key) return "—";
  return map[key] ?? key.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}
