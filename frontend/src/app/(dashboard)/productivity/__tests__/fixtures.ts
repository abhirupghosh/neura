/**
 * Fixture payloads typed against API contract v1 (spec 032). Test-only:
 * production code never falls back to these.
 */

import type {
  ClarityExampleItem,
  CursorPage,
  InsightResponse,
  ReviewExampleItem,
  SessionExampleItem,
  ThemeItem,
  ProductivityBreakdownResponse,
  ProductivityCapabilities,
  ProductivityMetricsResponse,
  ProductivityPeopleResponse,
  ProductivitySummaryResponse,
  ProductivityTimeseriesResponse,
  PromptItem,
  PrItem,
  QuestionItem,
  SessionItem,
} from "@/lib/api/productivity";

export const OWN_ID = "user-self-0001";
export const OTHER_ID = "user-other-0002";

export const adminCaps: ProductivityCapabilities = {
  user_id: OWN_ID,
  is_admin: true,
  can_view_others: true,
};

export const memberCaps: ProductivityCapabilities = {
  user_id: OWN_ID,
  is_admin: false,
  can_view_others: false,
};

export const people: ProductivityPeopleResponse = {
  people: [
    {
      user_id: OWN_ID,
      email: "me@abhirupghosh.com",
      display_name: "Me Myself",
      github_login: "me",
      first_seen: "2026-08-01T00:00:00Z",
      last_seen: "2026-09-23T00:00:00Z",
    },
    {
      user_id: OTHER_ID,
      email: "ada@abhirupghosh.com",
      display_name: "Ada",
      github_login: "ada",
      first_seen: "2026-08-01T00:00:00Z",
      last_seen: "2026-09-23T00:00:00Z",
    },
  ],
};

function personMetrics(scale: number) {
  return {
    active_days: 18 * scale,
    human_prompts: 412 * scale,
    prompts_per_active_day: 22.9,
    prompt_chars_median: 184,
    engaged_hours: 61.5 * scale,
    agent_hours_all_sessions: 240 * scale,
    agent_hours_per_engaged_hour: 3.9,
    prs_merged: 14 * scale,
    agent_questions_asked: 37 * scale,
    questions_answered_pct: 91.2,
    question_answer_latency_median_min: 2.4,
    picked_first_option_pct: 64,
    human_wait_median_min: 1.8,
    median_hours_to_merge: null,
  };
}

export function summaryFor(ids: string[]): ProductivitySummaryResponse {
  return {
    from: "2026-08-25T00:00:00Z",
    to: "2026-09-24T00:00:00Z",
    freshness: { computed_through: "2026-09-24T09:00:00Z" },
    people: ids.map((id, i) => ({
      user_id: id,
      email: people.people.find((p) => p.user_id === id)?.email ?? null,
      metrics: personMetrics(i + 1),
    })),
  };
}

export const metrics: ProductivityMetricsResponse = {
  metrics: [
    { key: "human_prompts", label: "Human prompts", unit: "count", description: "Prompts a person typed.", aggregation: "sum" },
    { key: "engaged_hours", label: "Engaged hours", unit: "hours", description: "Hands-on time proxy.", aggregation: "sum" },
    { key: "agent_hours_per_engaged_hour", label: "Agent hours / engaged hour", unit: "ratio", description: "Leverage.", aggregation: "ratio" },
    { key: "avg_prompt_chars", label: "Avg prompt chars", unit: "chars", description: "Mean prompt length.", aggregation: "ratio" },
    { key: "prs_merged", label: "PRs merged", unit: "count", description: "Merged PRs.", aggregation: "sum" },
    { key: "agent_questions_asked", label: "Agent questions asked", unit: "count", description: "Questions agents asked.", aggregation: "sum" },
    { key: "agent_questions_answered", label: "Agent questions answered", unit: "count", description: "Answered questions.", aggregation: "sum" },
  ],
};

const DAYS = ["2026-09-20T00:00:00Z", "2026-09-21T00:00:00Z", "2026-09-22T00:00:00Z"];

export function timeseriesFor(metricKeys: string[], userIds: string[]): ProductivityTimeseriesResponse {
  return {
    grain: "day",
    series: metricKeys.flatMap((metric, mi) =>
      userIds.map((user_id, ui) => ({
        user_id,
        metric,
        points: DAYS.map((t, di) => ({ t, v: (mi + 1) * (ui + 1) * (di + 1) })),
      })),
    ),
  };
}

export function breakdownFor(dim: string): ProductivityBreakdownResponse {
  if (dim === "weekday_hour") {
    return {
      dim: "weekday_hour",
      rows: [
        { user_id: OWN_ID, key: "1:09", metrics: { prompts: 12 } },
        { user_id: OWN_ID, key: "3:14", metrics: { prompts: 30 } },
      ],
    };
  }
  if (dim === "length_bucket") {
    return {
      dim: "length_bucket",
      rows: [
        { user_id: OWN_ID, key: "<20", metrics: { prompts: 40 } },
        { user_id: OWN_ID, key: "20-200", metrics: { prompts: 200 } },
        { user_id: OWN_ID, key: ">500", metrics: { prompts: 30 } },
      ],
    };
  }
  if (dim === "question_tool") {
    return {
      dim: "question_tool",
      rows: [{ user_id: OWN_ID, key: "AskUserQuestion", metrics: { questions: 20 } }],
    };
  }
  return {
    dim: dim as ProductivityBreakdownResponse["dim"],
    rows: [
      { user_id: OWN_ID, key: "neura", metrics: { prompts: 300, sessions: 40, agent_hours: 120.5, prs_merged: 9, chars: 51000 } },
      { user_id: OWN_ID, key: "agent-skills", metrics: { prompts: 80, sessions: 12, agent_hours: 20, prs_merged: 3, chars: 9000 } },
    ],
  };
}

export const promptsPage: CursorPage<PromptItem> = {
  items: [
    {
      id: "p1",
      user_id: OWN_ID,
      session_id: "sess-aaaa-1111",
      ts: "2026-09-22T10:00:00Z",
      tool: "claude_code",
      repo: "neura",
      chars: 320,
      words: 55,
      agent_run_sec: 420,
      human_wait_sec: 65,
      preview: "Implement the productivity dashboard frontend",
    },
  ],
  next_cursor: "cur-2",
};

export const questionsPage: CursorPage<QuestionItem> = {
  items: [
    {
      id: "q1",
      user_id: OWN_ID,
      session_id: "sess-aaaa-1111",
      ts: "2026-09-22T10:05:00Z",
      tool: "AskUserQuestion",
      repo: "neura",
      question_preview: "Move charts to a shared folder?",
      answered: true,
      answer_latency_sec: 90,
      answer_preview: "Yes, move them",
      picked_first_option: true,
    },
  ],
  next_cursor: null,
};

export const prsPage: CursorPage<PrItem> = {
  items: [
    {
      repo: "abhirupghosh/neura",
      number: 391,
      title: "feat(productivity): dashboard",
      url: "https://github.com/abhirupghosh/neura/pull/391",
      state: "merged",
      user_id: OWN_ID,
      author_login: "me",
      created_at: "2026-09-20T10:00:00Z",
      merged_at: "2026-09-21T10:00:00Z",
      lines_changed: 1200,
      comments: 3,
      reviews: 1,
      agent_marked: true,
    },
  ],
  next_cursor: null,
};

export const sessionsPage: CursorPage<SessionItem> = {
  items: [
    {
      session_id: "sess-aaaa-1111",
      user_id: OWN_ID,
      tool: "claude_code",
      repo: "neura",
      session_class: "interactive",
      started_at: "2026-09-22T09:55:00Z",
      ended_at: "2026-09-22T12:00:00Z",
      human_prompts: 14,
      agent_minutes: 95,
    },
  ],
  next_cursor: null,
};

// ---------------------------------------------------------------------------
// Insights (project 033)
// ---------------------------------------------------------------------------

const ROWS: Record<string, [string, string, number][]> = {
  "clarity:coverage": [
    ["names_components", "Names the parts to change", 71],
    ["states_done_criteria", "Says what done looks like", 34],
    ["says_how_to_verify", "Says how to verify", 18],
    ["states_constraints", "States constraints", 42],
    ["gives_context", "Gives context", 63],
  ],
  "clarity:impact": [
    ["says_how_to_verify", "Says how to verify", 62],
    ["states_done_criteria", "Says what done looks like", 55],
  ],
  "clarity:task_type": [
    ["bugfix", "Bug fix", 58],
    ["feature", "Feature", 49],
  ],
  "sessions:outcomes": [
    ["satisfied", "Satisfied", 48],
    ["partial", "Partly done", 22],
    ["not", "Not done", 12],
    ["abandoned", "Abandoned", 8],
    ["unclear", "Unclear", 10],
  ],
  "sessions:failure_modes": [["wrong_file", "Edited the wrong file", 4]],
  "sessions:by_clarity": [
    ["satisfied", "Satisfied", 61],
    ["partial", "Partly done", 20],
    ["not", "Not done", 19],
  ],
  "review:causes": [
    ["implementation_slip", "Implementation slip", 40],
    ["spec_gap", "Spec gap", 25],
    ["verification_gap", "Verification gap", 20],
    ["context_gap", "Context gap", 5],
    ["not_linked", "Not linked to a session", 10],
  ],
  "review:preventable": [["requirement", "A requirement", 30]],
  "review:themes": [["theme-null-api", "Null handling in src/neura/*.py", 7]],
};

export function insightFor(panel: string, lens: string, compare: string, thin = false): InsightResponse {
  const rows = ROWS[`${panel}:${lens}`] ?? [];
  const n = thin ? 3 : 128;
  return {
    panel: panel as InsightResponse["panel"],
    lens,
    compare: compare as InsightResponse["compare"],
    estimated: lens !== "failure_modes",
    n,
    enough_data: !thin,
    headline: {
      value: panel === "clarity" ? 54 : panel === "sessions" ? 48 : 35,
      unit: panel === "clarity" ? "score" : "pct",
      label: panel === "clarity" ? "clarity score" : panel === "sessions" ? "ended satisfied" : "preventable by prompt",
      team_median: compare === "team" ? 50 : null,
    },
    takeaway:
      panel === "clarity"
        ? "Your prompts say how to verify 18% of the time; sessions that do end satisfied 1.6× as often."
        : null,
    rows: rows.map(([key, label, value], i) => ({
      key,
      label,
      value,
      n: key === "gives_context" ? 3 : 40 - i,
      compare_value:
        compare === "thirds" ? Math.max(0, value - 15) : compare === "team" ? value + 5 : null,
      team_median: compare === "team" ? value + 5 : null,
      lift: lens === "impact" ? 1.6 : null,
      estimated: lens !== "failure_modes",
    })),
  };
}

export const clarityExamples: CursorPage<ClarityExampleItem> = {
  items: [
    {
      session_id: "sess-aaaa-1111",
      prompt_index: 0,
      ts: "2026-09-22T10:00:00Z",
      tool: "claude_code",
      repo: "neura",
      text: "Fix the heatmap. Run the vitest suite after.",
      spec_score: 0.42,
      criteria: {
        names_components: 0.8,
        states_done_criteria: 0.2,
        says_how_to_verify: 0.91,
        states_constraints: 0.1,
        gives_context: 0.3,
      },
      outcome: "satisfied",
      highlights: [{ start: 17, end: 44, criterion: "says_how_to_verify" }],
      text_source: "preview",
      text_truncated: false,
    },
  ],
  next_cursor: "ex-2",
};

export const sessionExamples: CursorPage<SessionExampleItem> = {
  items: [
    {
      session_id: "sess-bbbb-2222",
      ts: "2026-09-21T10:00:00Z",
      tool: "codex",
      repo: "agent-skills",
      outcome: "abandoned",
      outcome_confidence: 0.7,
      first_prompt_preview: "Look into the flaky test",
      failure_modes: ["wrong_file"],
      prompts: 6,
    },
  ],
  next_cursor: null,
};

export const reviewExamples: CursorPage<ReviewExampleItem> = {
  items: [
    {
      comment_id: "c1",
      pr: { repo: "abhirupghosh/neura", number: 391, title: "feat: dashboard", url: "https://github.com/abhirupghosh/neura/pull/391" },
      body_preview: "This will throw when user is None.",
      path: "src/neura/server/api.py",
      reviewer_kind: "human",
      class: "defect",
      cause: "spec_gap",
      preventable_p: 0.7,
      missing: "constraint",
      originating_prompt_preview: "Add the endpoint",
      originating_prompt: "Add the endpoint to api.py. Scope it like /summary.",
      originating_prompt_at: "2026-09-19T09:00:00Z",
      originating_prompt_truncated: true,
    },
  ],
  next_cursor: null,
};

export const theme: ThemeItem = {
  id: "theme-null-api",
  title: "Null handling in src/neura/*.py",
  slip_type: "null_handling",
  path_area: "src/neura/*.py",
  n_comments: 7,
  n_prs: 4,
  n_authors: 2,
  addressed_rate: 0.86,
  preventable_share: 0.3,
  score: 5.2,
  last_seen: "2026-09-20T10:00:00Z",
  exemplars: [
    { comment_id: "c1", pr_url: "https://github.com/abhirupghosh/neura/pull/391", path: "src/neura/server/api.py", body_preview: "This will throw when user is None." },
  ],
  draft: {
    target: "claude_rule",
    path_glob: "src/neura/**/*.py",
    target_path: ".claude/rules/null-handling-from-api.md",
    note: null,
    markdown: "---\nname: null-handling\n---\nRule: check optional values before use.",
  },
};

export function examplesFor(panel: string, lens: string): CursorPage<unknown> {
  if (panel === "clarity") return clarityExamples;
  if (panel === "sessions") return sessionExamples;
  if (lens === "themes") return { items: [theme], next_cursor: null };
  return reviewExamples;
}

/**
 * Route a proxy URL to a fixture, honouring `user_ids` the way the backend
 * would (omitted → caller only).
 */
export function respond(url: string, caps: ProductivityCapabilities): unknown {
  const u = new URL(url, "http://localhost");
  const path = u.pathname.replace("/api/proxy/productivity/", "");
  const ids = u.searchParams.get("user_ids");
  const scopeIds = !ids ? [caps.user_id] : ids === "all" ? [OWN_ID, OTHER_ID] : ids.split(",");
  switch (path) {
    case "capabilities":
      return caps;
    case "people":
      return caps.can_view_others ? people : { people: [people.people[0]] };
    case "metrics":
      return metrics;
    case "summary":
      return summaryFor(scopeIds);
    case "timeseries": {
      const m = (u.searchParams.get("metrics") ?? "").split(",").filter(Boolean);
      const group = u.searchParams.get("group");
      return timeseriesFor(m, group === "all" ? ["ALL"] : scopeIds);
    }
    case "breakdown":
      return breakdownFor(u.searchParams.get("dim") ?? "repo");
    case "prompts":
      return promptsPage;
    case "questions":
      return questionsPage;
    case "prs":
      return prsPage;
    case "sessions":
      return sessionsPage;
    case "insights":
      return insightFor(
        u.searchParams.get("panel") ?? "clarity",
        u.searchParams.get("lens") ?? "coverage",
        u.searchParams.get("compare") ?? "none",
      );
    case "insights/examples":
      return examplesFor(u.searchParams.get("panel") ?? "", u.searchParams.get("lens") ?? "");
    case "themes":
      return { items: [theme] };
    case "efficiency":
      return efficiencyFor(scopeIds, u.searchParams.get("preview") === "true");
    case "calibration/candidates":
      return calibrationCandidates;
    default:
      return null;
  }
}

// ---------------------------------------------------------------- efficiency (035)

export const calibrationCandidates = [
  {
    root_session_id: "11111111-1111-1111-1111-111111111111",
    title: "Dedupe Claude usage records",
    tool: "claude",
    repo_name: "neura",
    family_started_at: "2026-10-18T09:00:00Z",
    family_last_activity_at: "2026-10-18T11:00:00Z",
  },
];

function efficiencyPerson(id: string, scored: boolean) {
  return {
    user_id: id,
    email: `${id}@x.ai`,
    grade: scored ? "scored" : "calibrating",
    score: scored ? 62 : null,
    efficiency: scored ? 0.6 : null,
    volume: scored ? 0.7 : null,
    useful_hours_per_cu: 3.1,
    useful_hours_per_day: 2.4,
    root_sessions: 20,
    useful_sessions: 14,
    useful_hours: 31,
    compute_units: 10,
    active_days: 13,
    merged_prs: 6,
    merged_prs_per_day: 0.46,
    cu_per_merged_pr: 1.67,
    stuck_loop_rate: 0.15,
    unpriced_tokens: 0,
    model_mix: { "claude:claude-opus-4-8": 8, "codex:gpt-6.1-sol": 2 },
  };
}

export function efficiencyFor(ids: string[], preview: boolean) {
  return {
    from: "2026-09-19T00:00:00Z",
    to: "2026-10-19T00:00:00Z",
    min_useful_sessions: 10,
    gate: {
      passed: false,
      pairs: 12,
      people: 3,
      bias_share: 0.3,
      median_ratio: 1.4,
      reasons: ["needs 30 self-reports, has 12"],
    },
    preview,
    github_available: true,
    team: {
      people_scored: preview ? ids.length : 0,
      median_hours_per_cu: 2.5,
      median_hours_per_day: 2.0,
      distribution: null,
    },
    people: ids.map((id) => efficiencyPerson(id, preview)),
  };
}
