/**
 * Fixture payloads typed against API contract v1 (spec 032). Test-only:
 * production code never falls back to these.
 */

import type {
  CursorPage,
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
    default:
      return null;
  }
}
